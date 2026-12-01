"""Exercise configuration, read-only HTTP behavior and published-site integration."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stdout
from hashlib import sha256
from http.client import HTTPConnection
from importlib.util import find_spec
from io import StringIO
from ipaddress import ip_address
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import json
import shutil
import socket
import tempfile
import threading
import unittest

from kbforge import app
from kbforge.network import (
    Address, Deployment, Interface, READER_HEALTH, WORKSPACE_HEALTH, configure,
    discover_interfaces, probe_health,
)
from kbforge.publishing import export_html
from kbforge.reader import PublishedSite, ReaderServer
from kbforge.repository import Repository, load_article, save_article, write_json
from kbforge.site_release import landing_page


OFFICE = Interface("office", True, "physical", (
    Address(ip_address("10.20.30.40"), "255.255.252.0"),
    Address(ip_address("fd00::40"), "ffff:ffff:ffff:ffff::"),
))
VIRTUAL = Interface("bridge-demo", True, "virtual", (
    Address(ip_address("172.20.1.10"), "255.255.240.0"),
))
VPN = Interface("utun-demo", True, "VPN/tunnel", (
    Address(ip_address("192.168.50.10"), "255.255.255.128"),
))
DISCONNECTED = Interface("offline", False, "physical", (
    Address(ip_address("192.168.60.10"), "255.255.255.0"),
))
FIXTURES = [OFFICE, VIRTUAL, VPN, DISCONNECTED]
EXAMPLE = Path(__file__).resolve().parents[1] / "example"


def options(**changes):
    return SimpleNamespace(**{
        "command": "serve", "mode": "lan", "port": None, "host": None,
        "interface": None, "family": None, "base_url": None,
        "behind_proxy": False, "allow_anonymous_read": True, **changes,
    })


class NetworkConfigurationTest(unittest.TestCase):
    def test_select_addresses_and_advertise_hostnames(self):
        for interface, prefix in zip(FIXTURES[:3], (22, 20, 25)):
            with self.subTest(interface=interface.name):
                address = interface.addresses[0]
                settings = configure(options(host=str(address.ip), port=8080), FIXTURES)
                self.assertEqual(settings.ip, address.ip)
                self.assertEqual(address.prefix, prefix)
                self.assertEqual(settings.candidates(FIXTURES), [f"http://{address.ip}:8080"])
        settings = configure(
            options(
                mode="server", interface=OFFICE.name, family="ipv6", port=8080,
                base_url="http://KB.example.org:8080/",
            ),
            FIXTURES,
        )
        self.assertEqual(OFFICE.addresses[1].prefix, 64)
        self.assertEqual(settings.candidates(FIXTURES), [
            "http://kb.example.org:8080", "http://[fd00::40]:8080",
        ])
        self.assertIsNone(Address(ip_address("192.0.2.10"), None).prefix)
        self.assertIsNone(Address(ip_address("192.0.2.10"), "0.255.255.0").prefix)
        self.assertEqual(Address(ip_address("192.0.2.10"), "0.0.0.0").prefix, 0)

    def test_interface_selection_uses_current_address_and_refuses_ambiguity(self):
        moved = Address(ip_address("10.20.31.5"), "255.255.252.0")
        updated = Interface(OFFICE.name, True, OFFICE.kind, (moved,))
        settings = configure(options(interface=OFFICE.name), [updated, VIRTUAL])
        self.assertEqual(settings.ip, moved.ip)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            configure(options(host=str(OFFICE.addresses[0].ip)), [updated, VIRTUAL])
        ambiguous = Interface(OFFICE.name, True, OFFICE.kind, (*OFFICE.addresses, moved))
        with self.assertRaisesRegex(ValueError, "one usable"):
            configure(options(interface=OFFICE.name), [ambiguous])

    def test_invalid_configurations_do_not_fall_back(self):
        for values, message in (
            ({}, "Select a listening IP"),
            ({"host": "kb.example.org"}, "numeric"),
            ({"host": "127.0.0.1"}, "non-loopback"),
            ({"host": "192.168.60.10"}, "unavailable"),
            ({"interface": DISCONNECTED.name}, "unavailable or down"),
            ({"interface": "missing"}, "unavailable or down"),
            ({"host": "fe80::5%office"}, "unicast"),
            ({"host": "::%office"}, "unicast"),
            ({"host": "0.0.0.0", "port": 65536}, "between"),
            ({"host": "0.0.0.0", "allow_anonymous_read": False}, "explicitly"),
            ({"host": "0.0.0.0", "base_url": "https://kb.example.org"}, "Direct HTTP"),
            ({"host": "0.0.0.0", "base_url": "http://kb.example.org/path"}, "origin"),
            ({"host": "0.0.0.0", "base_url": "http://user:pass@kb.example.org"}, "origin"),
            ({"host": "0.0.0.0", "base_url": "http://kb.example.org"}, "listening port"),
            ({"mode": "server", "host": "0.0.0.0", "behind_proxy": True,
              "allow_anonymous_read": False, "base_url": "https://kb.example.org"}, "loopback"),
        ):
            with self.subTest(values=values), self.assertRaisesRegex(ValueError, message):
                configure(options(**values), FIXTURES)

    def test_workspace_cli_requires_an_assigned_non_wildcard_address(self):
        with patch("kbforge.app.discover_interfaces", return_value=FIXTURES), patch(
            "kbforge.app.AddressHTTPServer"
        ) as server, patch("kbforge.app.shutil.which", return_value="pandoc"), patch(
            "threading.Thread"
        ), patch("sys.stdout"), patch("sys.stderr"):
            for value in ("example.org", "127.0.0.1", "0.0.0.0", "::", "192.168.60.10", "192.0.2.10"):
                with self.subTest(value=value):
                    self.assertEqual(app.main([str(EXAMPLE), "--allow-anonymous-workspace", value]), 1)
                    server.assert_not_called()
            listener = server.return_value
            listener.server_port = 8765
            self.assertEqual(app.main([str(EXAMPLE), "--allow-anonymous-workspace", "10.20.30.40"]), 0)
            server.assert_called_once()
            self.assertEqual(server.call_args.args[:2], (ip_address("10.20.30.40"), 8765))
            listener.serve_forever.assert_called_once()

    def test_default_and_explicit_wildcard_scope(self):
        local = configure(options(command="status", mode="local", allow_anonymous_read=False), [])
        self.assertEqual((str(local.ip), local.port), ("127.0.0.1", 8765))
        for ip, expected in (
            ("0.0.0.0", ["127.0.0.1", "10.20.30.40", "172.20.1.10", "192.168.50.10"]),
            ("::", ["[::1]", "[fd00::40]"]),
        ):
            settings = configure(options(host=ip), FIXTURES)
            self.assertEqual(settings.candidates(FIXTURES), [f"http://{host}:8766" for host in expected])

    @unittest.skipUnless(find_spec("psutil"), "Optional network discovery dependency is missing")
    def test_discovery_uses_operating_system_masks_types_and_status(self):
        interface_stats = {
            "demoEthernet": SimpleNamespace(isup=True, flags="up,running"),
            "utun-demo": SimpleNamespace(isup=True, flags="up,pointopoint"),
            "bridge-demo": SimpleNamespace(isup=False, flags=""),
            "loop": SimpleNamespace(isup=True, flags="loopback"),
            "unaddressed": SimpleNamespace(isup=False, flags=""),
        }
        system_addresses = {
            "demoEthernet": [
                SimpleNamespace(family=socket.AF_INET, address="10.20.30.40", netmask="255.255.252.0"),
                SimpleNamespace(family=socket.AF_INET6, address="fd00::40", netmask="ffff:ffff:ffff:ffff::"),
            ],
            "utun-demo": [SimpleNamespace(family=socket.AF_INET, address="192.168.50.10", netmask="255.255.255.128")],
            "bridge-demo": [SimpleNamespace(family=socket.AF_INET, address="172.20.1.10", netmask="255.255.240.0")],
            "loop": [SimpleNamespace(family=socket.AF_INET, address="127.0.0.1", netmask="255.0.0.0")],
        }
        with patch("psutil.net_if_addrs", return_value=system_addresses), patch(
            "psutil.net_if_stats", return_value=interface_stats
        ), patch("kbforge.network.mac_hardware_ports", return_value={"demoEthernet"}):
            interfaces = {item.name: item for item in discover_interfaces()}
        self.assertEqual(interfaces["demoEthernet"].kind, "physical")
        self.assertEqual(interfaces["demoEthernet"].addresses, OFFICE.addresses)
        self.assertEqual(interfaces["utun-demo"], VPN)
        self.assertEqual(interfaces["loop"].kind, "loopback")
        self.assertEqual(interfaces["bridge-demo"].kind, "virtual")
        self.assertFalse(interfaces["bridge-demo"].up)
        self.assertEqual(interfaces["unaddressed"].addresses, ())


@contextmanager
def running(server):
    with server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join()


def request(server, path="/", *, method="GET", headers=None, body=None):
    ip, port, *_ = server.server_address
    connection = HTTPConnection(ip, port, timeout=4)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


class ReaderTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.site = self.root / "export"
        self.make_site(self.site)

    def make_site(self, directory, release_id=None, title="Fictional publication"):
        (directory / "articles" / "DEMO-000001").mkdir(parents=True)
        stem = "articles/DEMO-000001/en-US"
        (directory / f"{stem}.html").write_text(title, encoding="utf-8")
        (directory / f"{stem}.pdf").write_bytes(b"%PDF-demo")
        (directory / "style.css").write_text("body {}", encoding="utf-8")
        (directory / "index.html").write_text(title, encoding="utf-8")
        (directory / "manifest.json").write_text(json.dumps({
            "version": 1, "release_id": release_id, "editions": [{
                "id": "DEMO-000001", "language": "en-US",
                "html": f"{stem}.html", "pdf": f"{stem}.pdf",
            }],
        }), encoding="utf-8")

    def listener(self, site=None, *, ip="127.0.0.1", origin=None, proxy=False):
        settings = Deployment("server", ip_address(ip), 0, ip, origin, proxy)
        return ReaderServer(settings, PublishedSite(site or self.site))

    def test_http_read_only_and_host_origin_controls(self):
        (self.site / "secret.txt").write_text("Private test fixture", encoding="utf-8")
        with running(self.listener()) as server:
            self.assertEqual(server.server_address[0], "127.0.0.1")
            self.assertIsNone(probe_health(ip_address("127.0.0.1"), server.server_port, READER_HEALTH))
            self.assertIsNotNone(probe_health(ip_address("127.0.0.1"), server.server_port, WORKSPACE_HEALTH))
            self.assertEqual(request(server, "/health")[2], READER_HEALTH)
            self.assertEqual(request(server, "/", method="HEAD")[2], b"")
            host = f"127.0.0.1:{server.server_port}"
            self.assertEqual(request(server, headers={"Origin": f"http://{host}"})[0], 200)
            self.assertEqual(request(server, headers={"Host": "wrong.example.org"})[0], 400)
            self.assertEqual(request(server, headers={"Host": "wrong.example.org", "X-Forwarded-Host": host})[0], 400)
            self.assertEqual(request(server, headers={"Origin": "https://wrong.example.org"})[0], 403)
            self.assertEqual(request(server, headers={"Authorization": "Basic dummy"})[0], 400)
            for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
                self.assertEqual(request(server, "/edit", method=method)[0], 405)
            for route in (
                "/edit", "/updates", "/catalog", "/validate", "/source/demo.md", "/manifest.json",
                "/secret.txt", "/kbforge.yaml", "/styles/", "/../secret.txt",
                "/%2e%2e%2fsecret.txt", "/articles/DEMO-000001/draft.md",
            ):
                with self.subTest(route=route):
                    self.assertEqual(request(server, route)[0], 404)
            status, headers, body = request(server, "/articles/DEMO-000001/en-US.pdf")
            self.assertEqual((status, body), (200, b"%PDF-demo"))
            self.assertEqual(headers["Content-Type"], "application/pdf")
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertNotIn("Access-Control-Allow-Origin", headers)
            self.assertNotIn("Set-Cookie", headers)
            with ThreadPoolExecutor(max_workers=6) as pool:
                self.assertTrue(all(status == 200 for status, _, _ in pool.map(
                    lambda _: request(server, "/articles/DEMO-000001/en-US.html"), range(18)
                )))

    def test_proxy_origin_required_and_forwarded_headers_untrusted(self):
        with running(self.listener(origin="https://kb.example.org", proxy=True)) as server:
            self.assertEqual(request(server)[0], 400)
            self.assertEqual(request(server, headers={
                "X-Forwarded-Host": "kb.example.org", "X-Forwarded-Proto": "https",
                "Forwarded": "host=kb.example.org;proto=https",
            })[0], 400)
            self.assertEqual(request(server, headers={"Host": "kb.example.org"})[0], 200)
            self.assertEqual(request(server, "/edit", headers={"Host": "kb.example.org"})[0], 404)
            self.assertEqual(request(server, headers={
                "Host": "kb.example.org", "Origin": "http://kb.example.org",
            })[0], 403)
            self.assertEqual(request(server, headers={
                "Host": "kb.example.org", "Origin": "https://kb.example.org",
            })[0], 200)
            self.assertEqual(request(server, "/health")[0], 200)

    def test_live_publication_switch_and_rollback(self):
        managed = self.root / "managed"
        first, second = "20260101T000000Z-abcd1234", "20260102T000000Z-abcdef12"
        self.make_site(managed / "releases" / first, first, "First publication")
        self.make_site(managed / "releases" / second, second, "Second publication")
        pointer = managed / "index.html"
        pointer.write_text(landing_page(first), encoding="utf-8")
        with running(self.listener(managed)) as server:
            self.assertEqual(request(server)[2], b"First publication")
            staged = managed / ".publish.lock"
            staged.write_text(landing_page(second), encoding="utf-8")
            staged.replace(pointer)
            self.assertEqual(request(server)[2], b"Second publication")
            self.assertEqual(request(server, f"/releases/{first}/index.html")[0], 404)
            pointer.write_text(landing_page(first), encoding="utf-8")
            self.assertEqual(request(server)[2], b"First publication")

    def test_manifest_cannot_add_unpublished_paths_or_links(self):
        document = self.site / "articles/DEMO-000001/en-US.html"
        private = self.root / "private.html"
        private.write_text("Private", encoding="utf-8")
        with running(self.listener()) as server:
            document.unlink()
            try:
                document.symlink_to(private)
            except OSError:
                self.skipTest("Symlink creation unavailable")
            self.assertEqual(request(server, "/articles/DEMO-000001/en-US.html")[0], 404)
        manifest = self.site / "manifest.json"
        content = json.loads(manifest.read_text(encoding="utf-8"))
        content["editions"][0]["html"] = "../private.html"
        manifest.write_text(json.dumps(content), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Invalid article path"):
            PublishedSite(self.site)

    def test_port_collision_does_not_change_binding(self):
        with self.listener() as first:
            settings = Deployment("server", ip_address("127.0.0.1"), first.server_port, "127.0.0.1")
            with self.assertRaises(OSError):
                ReaderServer(settings, PublishedSite(self.site))

    @unittest.skipUnless(socket.has_ipv6, "IPv6 sockets unavailable")
    def test_ipv6_loopback_listener(self):
        try:
            listener = self.listener(ip="::1")
        except OSError as error:
            self.skipTest(f"IPv6 loopback unavailable: {error}")
        with running(listener) as server:
            self.assertEqual(server.socket.getsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY), 1)
            self.assertEqual(request(server, "/health")[2], READER_HEALTH)

    def test_real_export_serves_search_and_published_images(self):
        published = self.root / "rendered"
        export_html(Repository(EXAMPLE), published, include_pdfs=False)
        with running(self.listener(published)) as server:
            home = request(server)[2]
            self.assertIn(b"id=\"reader-query\"", home)
            self.assertIn(b"sha256-", home)
            self.assertIn(b"data-search=", home)
            page = request(server, "/articles/FIELD-000001/zh-CN.html")[2]
            self.assertIn(b"data:image/png;base64,", page)
            self.assertEqual(request(server, "/style.css")[0], 200)
            self.assertEqual(request(server, "/articles/FIELD-000004/en-US.html")[0], 404)
            self.assertEqual(request(server, "/api/v1/catalog.json")[0], 404)

    def test_published_api_catalog_and_edition_are_available_by_http(self):
        collection = self.root / "collection"
        shutil.copytree(EXAMPLE, collection)
        repo = Repository(collection)
        repo.config["catalog"] = {
            "default_group": "language",
            "category_aliases": {"Hardware": ["Equipment"]},
        }
        write_json(collection / "kbforge.yaml", repo.config)
        article = repo.article_path("FIELD-000001", "en-US")
        metadata, body = load_article(article)
        save_article(
            article,
            {**metadata, "owner": "Fictional private field", "categories": ["Equipment", "Hardware", "Setup"]},
            body,
            raw_body=True,
        )
        path = repo.article_path("FIELD-000003", "zh-CN")
        metadata, body = load_article(path)
        save_article(path, {**metadata, "status": "retired"}, body)
        site = self.root / "api-site"
        with redirect_stdout(StringIO()):
            self.assertEqual(app.main([
                str(collection), "--export-site", "--html-only", "--include-api", "--output", str(site)
            ]), 0)

        with running(self.listener(site)) as server:
            self.assertIn(b'<option value="language" selected>Language</option>', request(server, "/")[2])
            status, headers, data = request(server, "/api/v1/catalog.json")
            self.assertEqual(status, 200)
            self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
            self.assertEqual(headers["Cache-Control"], "no-store")
            catalog = json.loads(data)
            self.assertEqual(catalog["version"], 1)
            self.assertEqual(
                {(item["id"], item["language"]) for item in catalog["articles"]},
                {("FIELD-000001", "en-US"), ("FIELD-000001", "zh-CN"), ("FIELD-000002", "en-US")},
            )
            edition = next(item for item in catalog["articles"] if item["id"] == "FIELD-000001" and item["language"] == "en-US")
            self.assertEqual(edition["groups"]["categories"], ["Hardware", "Setup"])
            self.assertNotIn("pdf", edition)
            self.assertNotIn("text", edition)
            status, _, data = request(server, "/" + edition["document"])
            self.assertEqual(status, 200)
            self.assertEqual(sha256(data).hexdigest(), edition["sha256"])
            record = json.loads(data)
            self.assertIn("No signal", record["text"])
            self.assertEqual(record["groups"]["categories"], ["Hardware", "Setup"])
            self.assertNotIn("Fictional private field", data.decode())
            self.assertEqual(record["html"], "articles/FIELD-000001/en-US.html")
            for article in ("FIELD-000003/zh-CN", "FIELD-000004/en-US"):
                self.assertEqual(request(server, f"/api/v1/articles/{article}.json")[0], 404)
            self.assertEqual(request(server, "/api/v1/catalog.json", method="POST")[0], 405)


if __name__ == "__main__":
    unittest.main()
