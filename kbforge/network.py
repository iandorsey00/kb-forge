"""Discover interfaces and configure network access for KB Forge."""

import argparse
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from http.server import ThreadingHTTPServer
from ipaddress import IPv4Address, IPv6Address, ip_address
import os
from pathlib import Path
import re
import socket
from socketserver import TCPServer
import subprocess
import sys
from urllib.parse import urlsplit

IP = IPv4Address | IPv6Address
WORKSPACE_HEALTH = b"KB Forge workspace\n"
READER_HEALTH = b"KB Forge published reader\n"
DNS_NAME = re.compile(
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*",
    re.ASCII,
)


@dataclass(frozen=True)
class Address:
    ip: IP
    netmask: str | None

    @property
    def prefix(self):
        if self.netmask is None:
            return None
        try:
            mask = type(self.ip)(self.netmask)
        except ValueError:
            return None
        bits = f"{int(mask):0{self.ip.max_prefixlen}b}"
        return bits.count("1") if "01" not in bits else None


@dataclass(frozen=True)
class Interface:
    name: str
    up: bool | None
    kind: str
    addresses: tuple[Address, ...]


def mac_hardware_ports():
    if sys.platform != "darwin":
        return set()
    try:
        result = subprocess.run(
            ["/usr/sbin/networksetup", "-listallhardwareports"],
            capture_output=True, text=True, errors="replace", check=True, timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    return set(re.findall(r"^Device: (.+)$", result.stdout, re.MULTILINE))


def interface_kind(name, flags, addresses, hardware_ports):
    """Identify common interface types when the OS or interface name gives a hint."""
    label = name.casefold()
    if "loopback" in flags or any(item.ip.is_loopback for item in addresses):
        return "loopback"
    if "pointopoint" in flags or re.match(r"(?:utun|tun|tap|wg|ppp|tailscale|vpn)", label):
        return "VPN/tunnel"
    if sys.platform.startswith("linux"):
        interface = Path("/sys/class/net") / name
        if (interface / "device").exists():
            return "physical"
        if interface.resolve().is_relative_to("/sys/devices/virtual/net"):
            return "virtual"
    if re.match(r"(?:bridge|veth|docker|virbr|vboxnet|vmnet|vEthernet|awdl|llw)", label, re.I):
        return "virtual"
    return "physical" if name in hardware_ports else "unknown"


def discover_interfaces():
    try:
        import psutil
    except ImportError as error:
        raise ValueError(
            "Install interface discovery with python -m pip install -r requirements-network.txt."
        ) from error
    assigned = psutil.net_if_addrs()
    status = psutil.net_if_stats()
    hardware_ports = mac_hardware_ports()
    interfaces = []
    for name in sorted(assigned.keys() | status.keys()):
        stats = status.get(name)
        flags = (stats.flags or "").split(",") if stats else ()
        addresses = tuple(
            Address(ip_address(item.address), item.netmask)
            for item in assigned.get(name, ())
            if item.family in (socket.AF_INET, socket.AF_INET6)
        )
        interfaces.append(
            Interface(
                name, stats.isup if stats else None,
                interface_kind(name, flags, addresses, hardware_ports), addresses,
            )
        )
    return interfaces


def browser_address(ip):
    return (
        not (ip.is_unspecified or ip.is_multicast)
        and not (ip.version == 6 and (ip.is_link_local or ip.scope_id or ip.ipv4_mapped))
    )


def authority(ip, port):
    host = f"[{ip}]" if ip.version == 6 else str(ip)
    return f"{host}:{port}"


class AddressHTTPServer(ThreadingHTTPServer):
    """Bind exactly one numeric address without looking up its DNS name."""

    allow_reuse_address = os.name != "nt"

    def __init__(self, ip, port, handler):
        self.address_family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
        super().__init__((str(ip), port), handler)

    def server_bind(self):
        if self.address_family == socket.AF_INET6:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        TCPServer.server_bind(self)
        self.server_name, self.server_port, *_ = self.server_address


def require_assigned_address(ip, interfaces):
    if not any(
        item.ip == ip for interface in interfaces if interface.up is not False
        for item in interface.addresses
    ):
        raise ValueError(
            f"IP address {ip} is unavailable. Run network status, then "
            "reconnect the interface or select its current address."
        )


def normalize_base_url(value):
    try:
        url = urlsplit(value)
        host, port = url.hostname, url.port
        if (
            url.scheme not in ("http", "https")
            or url.path not in ("", "/")
            or value != value.strip()
            or any(char in value for char in "\t\r\n?#")
            or not host
            or (port is not None and port == 0)
        ):
            raise ValueError
        try:
            parsed = ip_address(host)
        except ValueError:
            if len(host) > 253 or not DNS_NAME.fullmatch(host):
                raise ValueError from None
        else:
            if not browser_address(parsed):
                raise ValueError
        default_port = 443 if url.scheme == "https" else 80
        host = f"[{host}]" if ":" in host else host
        if url.netloc.lower() != (f"{host}:{port}" if port else host):
            raise ValueError
        suffix = f":{port}" if port and port != default_port else ""
        return f"{url.scheme}://{host}{suffix}", port or default_port
    except ValueError:
        raise ValueError(
            "--base-url requires an HTTP or HTTPS origin such as https://kb.example.org."
        ) from None


@dataclass(frozen=True)
class Deployment:
    mode: str
    ip: IP
    port: int
    configured: str
    base_url: str | None = None
    proxy: bool = False

    @property
    def access_policy(self):
        if self.mode == "local":
            return "Local authoring and administration. Host access and form token."
        if self.proxy:
            return "Read-only. Authentication and HTTPS must be enforced by the reverse proxy."
        return "Read-only. Anonymous access explicitly enabled."

    def candidates(self, interfaces):
        if self.proxy:
            return [self.base_url]
        ips = [self.ip]
        if self.ip.is_unspecified:
            ips = [ip_address("127.0.0.1" if self.ip.version == 4 else "::1")]
            ips.extend(
                item.ip
                for interface in interfaces if interface.up is not False
                for item in interface.addresses
                if item.ip.version == self.ip.version and browser_address(item.ip)
                and not item.ip.is_loopback
            )
        urls = [f"http://{authority(ip, self.port)}" for ip in dict.fromkeys(ips)]
        if self.base_url:
            urls.insert(0, self.base_url)
        return urls


def configure(args, interfaces):
    port = args.port if args.port is not None else (8765 if args.mode == "local" else 8766)
    if not 1 <= port <= 65535:
        raise ValueError("--port must be between 1 and 65535.")
    if args.mode == "local":
        if args.command == "serve" or any(
            (args.host, args.interface, args.family, args.base_url, args.behind_proxy, args.allow_anonymous_read)
        ):
            raise ValueError("Start local authoring with python -m kbforge COLLECTION [--port PORT].")
        return Deployment("local", ip_address("127.0.0.1"), port, "127.0.0.1")
    if not (args.behind_proxy or args.allow_anonymous_read):
        raise ValueError("Choose --allow-anonymous-read or --behind-proxy explicitly.")
    if args.family and not args.interface:
        raise ValueError("--family requires --interface.")
    configured = args.host
    if args.interface:
        family = 6 if args.family == "ipv6" else 4
        interface = next((item for item in interfaces if item.name == args.interface), None)
        if interface is None or interface.up is False:
            raise ValueError(
                f"Interface {args.interface} is unavailable or down. "
                "Run network status and reconnect or select another interface."
            )
        addresses = {
            item.ip for item in interface.addresses
            if item.ip.version == family and browser_address(item.ip)
            and not item.ip.is_loopback
        }
        if len(addresses) != 1:
            found = ", ".join(str(ip) for ip in sorted(addresses)) or "none"
            raise ValueError(
                f"Interface {args.interface} needs one usable IPv{family} address (found {found}). "
                "Reconnect the interface or select its address explicitly with --host."
            )
        ip = addresses.pop()
        configured = f"interface {args.interface} (IPv{family})"
    else:
        if not args.host:
            raise ValueError(
                "Select a listening IP with --host or an interface with --interface. "
                "Run network status to list addresses."
            )
        try:
            ip = ip_address(args.host)
        except ValueError:
            raise ValueError("--host requires a numeric IPv4 or IPv6 address. Use --base-url for a browser hostname.") from None
        if (ip.version == 6 and ip.scope_id) or (not ip.is_unspecified and not browser_address(ip)):
            raise ValueError("Choose a unicast IP address. Scoped and link-local IPv6 addresses are unsupported.")
        if args.mode == "lan" and ip.is_loopback:
            raise ValueError("LAN mode requires a non-loopback listening address.")
        if not (ip.is_unspecified or ip.is_loopback):
            require_assigned_address(ip, interfaces)
    base_url = base_port = None
    if args.base_url:
        base_url, base_port = normalize_base_url(args.base_url)
    if args.behind_proxy:
        if args.mode != "server" or not ip.is_loopback or not (base_url or "").startswith("https://"):
            raise ValueError("--behind-proxy requires server mode, a loopback --host and an HTTPS --base-url.")
    elif base_url and (not base_url.startswith("http://") or base_port != port):
        raise ValueError("Direct HTTP requires an http:// --base-url using the listening port. For HTTPS use --behind-proxy.")
    return Deployment(args.mode, ip, port, configured, base_url, args.behind_proxy)


def print_interfaces(interfaces, selected=None):
    for interface in interfaces:
        addresses = [
            item for item in interface.addresses
            if selected is None or item.ip == selected
            or (selected.is_unspecified and item.ip.version == selected.version)
        ]
        if selected is not None and not addresses:
            continue
        state = {True: "up", False: "down", None: "status unavailable"}[interface.up]
        print(f"  Interface: {interface.name} ({interface.kind}, {state})")
        for item in addresses:
            mask = ""
            if item.ip.version == 4:
                mask = f" | Subnet mask: {item.netmask or 'unavailable'}"
            prefix = f" | Prefix length: /{item.prefix}" if item.prefix is not None else ""
            print(f"    IPv{item.ip.version} address: {item.ip}{mask}{prefix}")


def print_deployment(settings, interfaces, *, listening=False):
    print(f"Deployment mode: {settings.mode.upper()}")
    print(f"Configured listening address: {settings.configured}")
    label = "Listening address" if listening else "Selected address"
    print(f"{label}: {settings.ip}")
    print(f"Port: {settings.port}")
    print(f"Access policy: {settings.access_policy}")
    authentication = {
        "local": "Operating system access to this host",
        "proxy": "Delegated to the reverse proxy and unverified by KB Forge",
        "anonymous": "None",
    }
    key = "local" if settings.mode == "local" else "proxy" if settings.proxy else "anonymous"
    print(f"Authentication: {authentication[key]}.")
    if settings.ip.is_unspecified:
        print(f"Network access: All IPv{settings.ip.version} interfaces, including interfaces added later.")
    elif settings.ip.is_loopback:
        print("Network access: Through the reverse proxy." if settings.proxy else "Network access: Host only.")
    else:
        print("Network access: Enabled on the selected address.")
    if listening:
        print_interfaces(interfaces, settings.ip)
    print("Candidate browser access URLs:")
    for url in settings.candidates(interfaces):
        print(f"  {url}/")


def probe_health(ip, port, marker):
    # Connect directly to the numeric local address, without DNS or a client proxy.
    connection = HTTPConnection(str(ip), port, timeout=1)
    try:
        connection.request("GET", "/health", headers={"Host": authority(ip, port)})
        response = connection.getresponse()
        if response.status == 200 and response.read(len(marker) + 1) == marker:
            return None
        return f"Unexpected health response (HTTP {response.status}). Check which service owns this port."
    except (OSError, HTTPException):
        return "No health response. Check the listener, selected address and port."
    finally:
        connection.close()


def print_status(settings):
    loopback = ip_address("127.0.0.1" if settings.ip.version == 4 else "::1")
    if not settings.ip.is_loopback and not settings.ip.is_unspecified:
        print("Loopback test: Outside the configured reader scope.")
    ip = loopback if settings.ip.is_unspecified else settings.ip
    marker = WORKSPACE_HEALTH if settings.mode == "local" else READER_HEALTH
    result = probe_health(ip, settings.port, marker)
    print(f"Local HTTP health check at {authority(ip, settings.port)}: {result or 'OK'}")
    if result is None:
        print("A KB Forge listener responded at the tested address. The configured bind scope could not be verified by this request.")
    if settings.ip.is_unspecified:
        print("For a host-side network-address test, request /health at one of the interface URLs.")
    if settings.proxy:
        print("Test proxy HTTPS and authentication separately at the advertised URL.")
    print("Remote connectivity: Test /health from a second device.")
    return int(result is not None)


def main(argv):
    parser = argparse.ArgumentParser(
        prog="python -m kbforge network", description="Serve or diagnose published documentation."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("serve", "status"):
        options = commands.add_parser(command)
        options.add_argument(
            "--mode", choices=("local", "lan", "server"),
            default="local" if command == "status" else None,
            required=command == "serve", help="Deployment profile",
        )
        bind = options.add_mutually_exclusive_group()
        bind.add_argument("--host", help="Numeric listening address")
        bind.add_argument("--interface", help="Select the single usable address on this interface")
        options.add_argument("--family", choices=("ipv4", "ipv6"), help="Interface address family (default IPv4)")
        options.add_argument("--port", type=int, help="Listening port")
        options.add_argument("--base-url", help="Browser origin, including scheme and optional port")
        access = options.add_mutually_exclusive_group()
        access.add_argument("--allow-anonymous-read", action="store_true", help="Share published content over HTTP without authentication")
        access.add_argument("--behind-proxy", action="store_true", help="Delegate HTTPS and authentication to a reverse proxy")
        if command == "serve":
            options.add_argument("--site", type=Path, required=True, help="Static export or managed publication directory")
    args = parser.parse_args(argv)
    try:
        try:
            interfaces = discover_interfaces()
        except (OSError, ValueError) as error:
            if args.mode != "local":
                raise
            print(f"Interface discovery unavailable: {error}")
            interfaces = []
        if args.command == "status":
            print("Network interfaces:")
            print_interfaces(interfaces)
        settings = configure(args, interfaces)
        if args.command == "status":
            print_deployment(settings, interfaces)
            return print_status(settings)
        from .reader import serve

        return serve(args.site, settings, interfaces)
    except (OSError, ValueError) as error:
        print(f"KB Forge: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
