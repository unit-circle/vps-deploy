# Multiple VPS instances in one subscription

[简体中文](multi-server.zh-CN.md) | **English** · [README](../README.en.md)

## Deployment and publishing are different

Deploying nodes installs proxy software on each VPS. Publishing a subscription gathers the client connection settings into one file. A subscription URL does not provision another VPS or install software on it.

Deploy two nodes each on A, B and C. A acts as the hub and imports B/C snapshots while retaining its native nodes. The client imports A's URL to see six nodes. Proxy traffic goes directly to the selected node.

| Server | Native protocols | Role |
|---|---|---|
| A | VLESS + HY2 | Hub publishing all six A/B/C nodes |
| B | VLESS + HY2 | Additional endpoint with an optional subscription |
| C | VLESS + HY2 | Additional endpoint with an optional subscription |

The hub URL depends on A's address or domain, port and random path. Changing A's IP does not automatically update an IP-based URL. Consider [custom domain HTTPS](maintenance.en.md#optional-https) if you plan to migrate.

## 1. Deploy A and B separately

Follow the [README](../README.en.md) on each host with its own public IPv4. Use labels such as `Seoul` for A and `Tokyo` for B. Allow the actual SSH port, `443/TCP` and `443/UDP` on each host. Default HTTPS also needs public `80/TCP` for issuance and renewal and `8443/TCP` for subscription downloads. Keep `127.0.0.1:8080` private.

If B only exports nodes, use `VPS_IP_HTTPS=0 bash /root/bootstrap-vps.sh B_PUBLIC_IPV4 "Tokyo"` on first install to omit 80 and 8443 on B.

Run `vps-manage check` on both hosts before merging. On the client, make real requests through VLESS and HY2 separately. See the [two-VPS troubleshooting notes](#8-troubleshooting-notes-from-a-two-vps-evoxt-deployment).

## 2. Export native nodes on B

Export the native nodes on B.

```bash
vps-nodes export /root/b-native.json
```

The export contains credentials and has mode 600. It includes only B's native nodes, even if B has previously imported C.

Export refuses an existing target. Choose a fresh filename for later exports.

```bash
vps-nodes export /root/b-native-v2.json
```

## 3. Copy B's file securely to A

Run the copy command **inside A's SSH session**.

```bash
scp root@B_PUBLIC_IPV4:/root/b-native.json /root/b-native.json
chmod 600 /root/b-native.json
```

Verify B's SSH fingerprint on first connection. Use `-P` for a custom SSH port such as 2222.

```bash
scp -P 2222 root@B_PUBLIC_IPV4:/root/b-native.json /root/b-native.json
```

The transfer only requires SSH. If server-to-server SSH is unavailable, use two `scp` operations via your own computer. Keep the files private.

## 4. Import on A and refresh the client

```bash
vps-nodes import tokyo /root/b-native.json
vps-nodes list
vps-nodes url
```

A source ID such as `tokyo` must start with a letter or digit. Use 1–32 ASCII letters, digits, underscores or hyphens. The name `local` is reserved. Imported node names receive a `[tokyo]` prefix.

Refresh **A's subscription** in the client. Check for four nodes and the `Auto / local` and `Auto / tokyo` groups. The URL stays the same and no node restart is needed. Each group covers a single same-host pair from one source, preferring HY2 and falling back to VLESS. Checks run on demand every 60 seconds with a 4-second timeout.

`vps-nodes list` counts native and imported snapshots only. Keep the private URL from `vps-nodes url` secret.

## 5. Add C, refresh B or remove B

To add C, export its nodes, copy the file to A and import it on A.

```bash
vps-nodes import singapore /root/c-native.json
```

To refresh B, export a new file on B, copy it to A and import it on A under the **same source ID**.

```bash
vps-nodes import tokyo /root/b-native-v2.json
```

The new snapshot replaces the previous one. Refresh it manually after a reinstall, IP change or key rotation on B.

Before removing B from A's subscription, check A's custom groups and rules for references to B.

```bash
vps-nodes remove tokyo
```

This removes A's stored snapshot and republishes the subscription. It does not uninstall B, stop its server or revoke its credentials. Clients must refresh. Existing connections may continue.

To republish, rebuild the profile from native nodes and saved snapshots.

```bash
vps-nodes rebuild
```

The updated tool keeps A's routing rules, custom groups, custom nodes with names distinct from managed nodes and the first available choice in `PROXY`. Managed nodes come from snapshots. Remote rules and groups are ignored. Reserve `Auto / SOURCE_ID` names for generated groups.

Import and rebuild fill in missing `reality-opts.support-x25519mlkem768: true` on VLESS snapshot entries and preserve explicit `false`. Refresh the subscription and test both protocols, especially nodes that reported `REALITY authentication failed`.

## 6. Migrate an older deployment

Back up the old configuration privately and confirm `/root/vps-nodes/.deploy-complete` exists. If `/root/vps-nodes/local-nodes.json` exists, skip extraction and proceed to the migration preview. Otherwise extract the pair only after confirming that `clash.yaml` contains the original, unmerged native pair for this host.

```bash
python3 <<'PY'
import json, os
from pathlib import Path
state = Path('/root/vps-nodes')
target = state / 'local-nodes.json'
if target.exists():
    raise SystemExit('local-nodes.json already exists. Unchanged')
c = json.loads((state / 'clash.yaml').read_text())
nodes = c['proxies']
if len(nodes) != 2 or {n['type'] for n in nodes} != {'vless', 'hysteria2'}:
    raise SystemExit('Not the original native pair. Migration stopped')
if len({n['server'] for n in nodes}) != 1:
    raise SystemExit('The pair does not share one server address. Stopped')
fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as f:
    json.dump({'proxies': nodes}, f, ensure_ascii=False, indent=2)
print('Native snapshot created')
PY
```

Earlier `seoul-sub` and `/root/seoul-nodes/` layouts require a separate migration. For completed project installations, download the current launcher and preview the configuration migration.

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh update
```

`update` leaves installed tools unchanged. After reviewing the preview, set `bundle` to the directory containing the printed local entry point (`本地入口`). Use that same revision to back up, migrate and update A's aggregation tool.

```bash
bundle=/root/vps-deploy-XXXXXXXX
bash "$bundle/deploy-vps.sh" backup && \
  bash "$bundle/deploy-vps.sh" update --apply && \
  install -m 755 "$bundle/scripts/vps-nodes.py" /usr/local/sbin/vps-nodes && \
  vps-nodes rebuild && \
  bash "$bundle/deploy-vps.sh" check
```

Existing subscription URLs stay unchanged. Legacy HTTP URLs keep using HTTP. Refresh the client and test each node. See [maintenance](maintenance.en.md).

## 7. Backups and limits

- Imports/removals/rebuilds back up affected previous files under `/root/vps-nodes/backups/`. Backups contain credentials.
- Writes are staged, then replaced, preserving the published file's group and permissions. Failed replacement attempts roll back changed files. This is not a database transaction guarantee against power loss or filesystem failures.
- Invalid JSON, duplicate names and invalid source IDs are rejected before publication. Only project VLESS Reality/HY2 JSON is supported, up to 200 nodes per source and 1000 combined.
- `links.txt` still contains only the native two URIs. The full node list is in `clash.yaml` and the hub subscription.
- Snapshots need manual refresh. Automatic fallback covers only a same-host protocol pair within a single source. Select another host manually.
- If A is unavailable, new subscription downloads fail. Previously cached configuration may still connect directly to B/C, depending on client behavior.

## 8. Troubleshooting notes from a two-VPS Evoxt deployment

Osaka and Seoul each supplied a VLESS node and a HY2 node. The hub published the four client configurations. When migrating away from a panel-hosted subscription, verify the new subscription and its routing before switching clients. Test subscription download, profile import, node connectivity and application traffic separately.

| Symptom | First checks |
|---|---|
| Subscription refresh fails | Check that the client can fetch the hub's HTTPS URL and verify its certificate. Confirm that the response is a complete Mihomo profile. |
| The group is empty or only shows `COMPATIBLE` | Check the format and whether the proxy provider loaded. When migrating a legacy profile, you can list all four entries directly under `proxies` and reference them by name in `proxy-groups`. Refresh and verify the node names and count. |
| HY2 returns `authentication error` | Confirm that the client reached the intended server and that the subscription password matches the configuration used by the running service. Both legacy exports and `vps-nodes export` can contain stale data. The latter reads the stored native snapshot without querying the running Hysteria service. |
| HY2 handshake times out | Check the listening address, UDP port, cloud and host firewalls, and the phone network's UDP path. If obfuscation is configured, check settings on both ends. The defaults are TCP 443 for VLESS and UDP 443 for HY2. Test them separately. |
| HY2 reports `x509` | Check certificate expiry, client time, the trust chain, and the name or IP covered by the certificate. Keep the verified certificate pin for a self-signed deployment. Check that conversion retained SNI, the pin and any other applicable TLS fields. |

Both servers received HY2 handshakes and rejected stale passwords from the subscription. After checking the running configurations and updating the client snapshots, both nodes authenticated and returned HTTP 204 through the proxy from the Cloudflare test endpoint. The hub URL was then fetched again and its contents checked against the published update. After a credential rotation, bring the native snapshot into sync with the service and import it under the same source ID. Keep a private backup, validate staged output, then replace the published profile. Keep credentials, live subscription URLs and credential-bearing logs private.

### 8.1. Test HY2 with a real request

From a test machine authorized to connect to both VPSes, use the native Hysteria client to test each node. Create a test file readable only by the current user. Replace the placeholder with the verified private HY2 URI, including the TLS settings for the deployment.

```yaml
server: "REPLACE_WITH_PRIVATE_HY2_URI"
http:
  listen: "127.0.0.1:18990"
```

Run `hysteria client -c /path/to/private-hy2-test.yaml` and make a request in a second terminal.

```bash
curl --noproxy '' --proxy http://127.0.0.1:18990 \
  --max-time 10 --silent --show-error --output /dev/null \
  --write-out 'HTTP %{http_code}\n' https://cp.cloudflare.com/generate_204
```

Confirm the connection succeeds and the endpoint returns `HTTP 204`. Stop that client before testing the second node. This isolates node connectivity from subscription parsing and routing. See the [Hysteria 2 client configuration](https://v2.hysteria.network/docs/advanced/Full-Client-Config/) and [troubleshooting guide](https://v2.hysteria.network/docs/advanced/Troubleshooting/).

### 8.2. Routing rules and phone acceptance

With only `MATCH,PROXY`, traffic reaching Mihomo in rule mode uses the `PROXY` group. To send LAN and mainland China traffic direct, add the following rules in order and keep the catch-all last. The repository generates JSON-formatted YAML files. Preserve that format when editing the generated profile.

```yaml
mode: rule
rules:
  - GEOSITE,private,DIRECT
  - GEOIP,LAN,DIRECT,no-resolve
  - GEOSITE,cn,DIRECT
  - GEOIP,CN,DIRECT,no-resolve
  - MATCH,PROXY
```

If the group uses a custom name such as `Evoxt`, use that name in the final rule. The client needs the corresponding Geo data. For a subscription managed by this project, back up and edit the mode and rules in `/root/vps-nodes/clash.yaml`, then run `vps-nodes rebuild` to publish. Validate with `mihomo -t -f /path/to/clash.yaml`. In the client logs, verify that LAN and Baidu match `DIRECT` and the Cloudflare probe matches the proxy group. A route match and a successful request are separate checks. See [Mihomo route rules](https://wiki.metacubex.one/en/config/rules/).

On the phone, refresh the hub subscription in FlClash and select **Rule** mode. Test Osaka HY2 and Seoul HY2 on Wi-Fi, then turn Wi-Fi off and repeat on mobile data. Record the node, network, time and relevant error for each failure to distinguish authentication, TLS and UDP timeouts. In this incident, both HY2 nodes passed the server-side request test and the Mihomo logs confirmed rule matches. Phone acceptance remained open, and the VLESS TCP port issue required separate investigation.
