# Network access and shared deployments

English · [简体中文](network.zh-CN.md)

| Profile | Listening address | Browser access |
| --- | --- | --- |
| Local, the default | `127.0.0.1`, port 8765 by default | Author and administer the collection on the host, including while offline. |
| LAN | An explicitly selected IP address or interface, port 8766 for the reader or 8765 for the workspace by default | Share a published site or explicitly enable the full workspace on an access-controlled LAN. |
| Server | An explicitly selected IP address or interface, port 8766 by default | Use a same-host reverse proxy for HTTPS and authenticated reading. Direct anonymous HTTP is also available by explicit configuration. |

A reader runs separately from the authoring workspace. It serves the same HTML, search, images, fonts, and optional PDFs produced by [site export](../README.md#export-a-static-site). Use the workspace to author, validate and administer the collection, and publish when the material is ready to share. Browsers can read the published site. Add the optional [published documentation API](api.md) for machine ingest under the same access policy.

## Quick start on a LAN

From the KB Forge checkout, install the optional network dependency into the Python environment you use for KB Forge. The example uses a disposable, fictional collection. Use the existing [setup instructions](../README.md#get-started) for Python and Pandoc. On Windows use `py` and `Copy-Item -Recurse`, and choose a temporary directory outside the checkout.

```sh
python3 -m pip install -r requirements-network.txt
DEMO_DIR="$(mktemp -d)"
cp -R example "$DEMO_DIR/collection"
python3 -m kbforge "$DEMO_DIR/collection" --export-site --html-only --output "$DEMO_DIR/site"
python3 -m kbforge network status
```

Select an interface that is up and connected to the network the readers will use. Check its IP address and subnet mask. A health check for the local editor will fail if the editor is stopped. The interface list is still valid. Replace the fictional interface name `en-demo` below with the name you selected. Quote names containing spaces. If the interface has several IPv4 addresses, use `--host` with the exact IP instead.

```sh
python3 -m kbforge network serve --mode lan --interface en-demo \
  --port 8766 --site "$DEMO_DIR/site" --allow-anonymous-read
```

Open a candidate URL from the startup message in a browser on the second computer. Search for `FIELD-000001` and open an edition with an image. Replace `--html-only` with the default PDF-enabled export after installing `requirements-pdf.txt` if readers need PDFs. Press Ctrl+C on the host to stop sharing.

## Full workspace on a LAN

Use this option when the LAN client needs the entire workspace, including article editing, drafts, validation, publication preview, and the Updates page. The workspace uses HTTP and each client that can connect has editing and administration access. Use it on an access-controlled test LAN. Limit inbound traffic to the intended computers in the host firewall.

Save your edits and stop the running workspace. Install `requirements-network.txt` and use `network status` to identify an IP assigned to an active LAN interface. In the Windows PowerShell example below, replace the collection path and enter that IP when prompted.

```powershell
$collection = "$HOME\dev\kbforge-collections\my-collection"
$lanIp = Read-Host "LAN IP address"
py -3.13 -m kbforge "$collection" --allow-anonymous-workspace "$lanIp" --port 8765
```

On macOS or Linux, use `python3` and pass the equivalent collection path and IP. Run a single workspace process for the collection. The option binds one address, so use the printed LAN URL on the host too. The workspace requires the exact numeric browser address, with brackets around IPv6 addresses. If the IP changes, select its new address and restart. Omitting the option on the next launch restores the default loopback bind.

For a two-computer test, use a disposable demo collection. Open the printed URL and its `/health` endpoint from the host first. Then open both from the second computer. Confirm that `/health` says **KB Forge workspace**, open the catalog and Updates page, and create and save a test draft. The regular `network status` health check without options still probes the loopback workspace, and the LAN reader's check expects the published-reader marker.

## Configuration reference

Keep launch commands, service definitions, firewall rules, proxy configuration, and secrets outside the code checkout. Use a restricted operator directory for diagnostic output. The ignored `.kbforge-local/` directory can hold local scratch files. The reader takes its settings from its launch arguments, so portable collections need no network configuration or migration.

| Option | Behavior |
| --- | --- |
| `--mode lan` or `--mode server` | Select a reader profile with `network serve`. `network status` defaults to checking the local workspace. |
| `--host IP` | Bind one literal IPv4 or IPv6 address. A specific network address must be assigned to an available interface. |
| `--interface NAME` | Select the interface's single usable address in the requested family at startup. Default family is IPv4. Use `--family ipv6` for IPv6 or `--host` when several addresses are available. |
| `--port PORT` | Choose a TCP port from 1 through 65535. The editor and the reader can run concurrently on different ports. |
| `--site DIRECTORY` | Use a KB Forge static export or the dedicated root of a managed publication. For collaboration snapshots, use the `site/` folder. |
| `--allow-anonymous-read` | Enable credential-free HTTP. Limit access at the network layer and share only material suitable for every client that can connect. |
| `--behind-proxy` | Use server mode, a loopback backend, and an HTTPS `--base-url`. The proxy performs authentication. |
| `--base-url ORIGIN` | Advertise and accept a specific browser origin, for example `http://kb.example.org:8766` or `https://kb.example.org`. Use the scheme and hostname, with the port when needed. Deploy at the root of a dedicated hostname. Direct HTTP uses the same port as the reader. |

The address used for **listening** belongs to the host. A **browser URL** can use a hostname that resolves to that address or to a reverse proxy. `127.0.0.1` and `::1` are loopback addresses. From another device they refer to that device itself. A private IP can be reachable on a LAN, over a VPN, or across routed subnets, depending on firewall and routing policies. A private IP supplies no access control.

The IPv4 **Subnet mask** comes from the operating system. For example, `255.255.252.0` has 22 leading one bits and is shown with the supplementary prefix length `/22`. The first octet does not determine the mask. Networks can use different prefix lengths even within the same address range. IPv6 ordinarily uses prefix lengths such as `/64`. A physical interface can be Ethernet or Wi-Fi. A virtual interface can be a software bridge, virtual adapter, or VPN tunnel. Type labels are best effort and can be unknown. The OS may omit some masks or status fields.

`--host 0.0.0.0` listens on **all IPv4 interfaces**, including interfaces added later. `--host ::` does the same for IPv6 only. These are wildcard listening addresses. Open one of the concrete candidate URLs in the browser instead. Wildcards increase exposure across Ethernet, Wi-Fi, virtual networks, and VPNs. Prefer an exact address or interface unless you need wildcard scope. Use unscoped IPv6 addresses for IPv6 deployments. Scoped/link-local IPv6 is listed where available and cannot be selected for browser service.

A manually configured address and an address leased by DHCP work the same way while assigned. If an address changes, a running specific-address listener keeps its original bind. Check the new assignment, stop the listener, and restart with the corrected `--host` or with the intended `--interface`. The app refuses missing, down, or ambiguous selections at startup. Consider a DHCP reservation and internal DNS for stable access.

## Troubleshooting and access controls

```sh
# Use your own host address in these examples.
python3 -m kbforge network status --mode lan --interface en-demo \
  --port 8766 --allow-anonymous-read
curl --noproxy '*' --fail --max-time 5 http://10.20.30.40:8766/health
```

| Check | What it establishes |
| --- | --- |
| HTTP 200 at `/health` with the expected KB Forge service marker | The responding workspace or reader process can handle an HTTP request. Open the home page separately to verify the publication. |
| Request to `127.0.0.1` or `::1` from the host | Loopback works when the listener is bound there. This says nothing about Ethernet, Wi-Fi, routing, or client connectivity. |
| Request to the selected network address from the host | The host can reach the local listener on that address. The request may be handled entirely inside the host OS. |
| Request to the published URL from a second device | That device can reach the URL over the tested route. Repeat for each authorized subnet or VPN that matters. |

If the port is busy, choose a different one and update client URLs and any proxy configuration. If the host succeeds and the second device times out, verify the actual address and port, firewall policy, client isolation on Wi-Fi, and the route or VPN in both directions. A refusal commonly indicates a stopped service, wrong port, or active rejection. HTTP 400 can indicate an unexpected Host header. Use the printed URL and check the proxy's forwarded Host. Diagnostics use direct, local HTTP and report the selected configuration and local response separately. They do not establish the process's full listening scope, modify operating system settings, or send a diagnostic report anywhere.

On the host firewall, scope inbound access to the selected port and approved clients or routed subnets using your normal operating system or organizational controls. Listening on one address selects where the socket receives traffic. A firewall, VPN, or authenticated proxy determines who can reach or use it. Do not enable direct public internet access or router port forwarding for this setup. Use an authorized VPN for remote access.

## Persistent server deployments

Run the reader as an unprivileged service on an always-on host with a dedicated, read-only view of the publication directory. Use your system service manager, such as launchd on macOS or systemd on Linux, with the working directory set to the checkout or installed version and absolute paths to Python and the site. Restart on failure and stop the service before replacing the application. Keep the editor on loopback and operate it from the authoring host. Never reverse proxy the workspace port.

```sh
python3 -m kbforge network serve --mode server --host 127.0.0.1 --port 8766 \
  --site /srv/kbforge/published --base-url https://kb.example.org --behind-proxy
```

Set internal DNS and provision a certificate trusted by the clients. Configure the proxy on the same host to authenticate and authorize readers over HTTPS for all paths, including search pages, PDFs, and `/health`. Proxy the dedicated virtual host to `http://127.0.0.1:8766` and set the upstream `Host` to the advertised authority (in this example, `kb.example.org`). Preserve the request path. Strip client-supplied `Forwarded` and `X-Forwarded-*` and avoid forwarding credentials or session cookies to the reader. The reader does not use forwarded headers or verify proxy identity. Anyone who can reach the loopback backend and supply the configured Host can bypass the proxy. Use a trusted host or isolate the proxy and reader together from untrusted local users and workloads. Keep certificates, identity configuration, and secrets in the proxy's operator-controlled configuration.

Use a [managed publication destination](../README.md#publish-and-roll-back-a-site) to pick up publish and rollback changes without restarting the reader. The reader serves files from the active release only. For a standalone export, build a new directory, change the service's `--site` path, and restart. Give write access to publication directories only to trusted publishers. The reader serves generated files listed in the manifest and assumes those files are controlled by the publisher. A process health check can succeed while a publication is temporarily unavailable.

Keep source collections and their [scheduled backups](scheduled-backups.md) separate from the served directory and app installation. Confirm a backup by restoring to a fresh path, opening the restored collection locally, and checking its articles and images. Back up before an update. Stop the service, update the app from its own checkout or install the new version separately, and restart using the unchanged collection and publication paths. Check health, search, a published image, and a PDF after updating. Offline exports remain usable as complete folders or ZIPs.

For an app rollback, stop the workspace and reader and start the previous app checkout with the arguments supported by that version. Check health and a known article before reopening access. To restore original article IDs after a bulk renumber, open the pre-migration backup in a fresh directory. Review changes made after the backup before using the restored copy.

## Two-computer acceptance procedure

Perform one step at a time. Record the result before continuing. Use the fictional demo, a host computer and a separate client computer. Keep real addresses and findings in the operator's private notes.

1. **Prepare on the host.** From the checkout, install Python and Pandoc as described in the README and run the commands below. They create a disposable collection and build a full export with PDFs.
   ```sh
   python3 -m pip install -r requirements-network.txt -r requirements-pdf.txt
   DEMO_DIR="$(mktemp -d)"
   cp -R example "$DEMO_DIR/collection"
   python3 -m kbforge "$DEMO_DIR/collection" --export-site --output "$DEMO_DIR/site"
   printf '%s\n' "$DEMO_DIR"
   ```
2. **Verify local mode.** In a second host terminal, paste the printed temporary directory in place of `/path/from/step-1`, then start the editor.
   ```sh
   python3 -m kbforge /path/from/step-1/collection
   ```
   On the host, open `http://127.0.0.1:8765/` and `http://127.0.0.1:8765/health`. Confirm that the editor is usable and health reads **KB Forge workspace**. On an isolated test host, repeat this check with network connectivity disconnected.
3. **Verify interface and editor scope.** Back in the first terminal run `python3 -m kbforge network status`. Identify the interface, IP address and subnet mask for the test LAN. From the client, try `http://HOST_IP:8765/health` after replacing `HOST_IP` with that IP. The client must not reach the workspace. Separately confirm that startup lists `127.0.0.1` as the editor's listening address.
4. **Launch the reader.** In the first terminal, substitute the literal interface name for `en-demo`. Keep the editor running in its other terminal.
   ```sh
   python3 -m kbforge network serve --mode lan --interface en-demo \
     --port 8766 --site "$DEMO_DIR/site" --allow-anonymous-read
   ```
   The startup message should identify the selected IP, port, mask where available, and anonymous read-only policy.
5. **Test from the host.** In a third terminal paste a printed candidate URL, omitting its trailing slash in `READER_URL`.
   ```sh
   READER_URL='http://10.20.30.40:8766'
   curl --noproxy '*' --fail --max-time 5 "$READER_URL/health"
   curl --noproxy '*' --silent --output /dev/null --write-out '%{http_code}\n' "$READER_URL/edit"
   ```
   Expect **KB Forge published reader** and HTTP 404. Verify that the workspace is still accessible on its local URL.
6. **Test from the second device.** Open the same reader URL with `/health` appended, then open its homepage. Search for `FIELD-000001`, open the English and Chinese editions, confirm the embedded image and styling, and open a PDF. Try `/edit`, `/catalog`, and `/kbforge.yaml` and expect HTTP 404. Open two pages at the same time on the client and host. The pages should load independently.
7. **Check scope and recovery.** Stop the reader with Ctrl+C, confirm the second device can no longer reach it, and repeat startup with an unassigned numeric IP or nonexistent interface. Expect an error and no new listener. Restore the correct arguments. If the test environment permits, compare the selected interface's current address after a DHCP change or disconnect and repeat the host and client checks. Have the network operator perform a restricted firewall or routed/VPN test on an approved test network if required.
8. **For a server deployment.** Repeat the client tests through your configured HTTPS hostname. Confirm that an unauthenticated browser is redirected to sign-in or denied, authenticated readers can open all expected assets, and the backend port is inaccessible from the client. Record HTTPS, VPN, and each routed subnet tested separately.
9. **Finish.** Stop the test services. Confirm the exported site still opens directly from its `index.html`. Keep the recorded host and client results with your deployment notes.

Run automated regression tests separately with `python3 -m unittest discover -s tests`. Simulated configurations and host-side HTTP tests do not replace the second-device checks.
