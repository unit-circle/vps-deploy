# Multiple VPS instances in one subscription

[简体中文](multi-server.zh-CN.md) | **English** · [README](../README.en.md)

## Deployment and publishing are different

Deploying nodes installs proxy software on each VPS. Publishing a subscription gathers the client connection settings into one file. A subscription URL does not provision another VPS or install software on it.

Deploy two nodes each on A, B and C. A acts as the hub and imports B/C snapshots while retaining its native nodes. The client imports only A's URL to see six nodes. Proxy traffic goes directly to the selected node, not through A.

| Server | Native protocols | Role |
|---|---|---|
| A | VLESS + HY2 | Hub publishing all six A/B/C nodes |
| B | VLESS + HY2 | Additional endpoint; its native subscription is optional for the client |
| C | VLESS + HY2 | Additional endpoint; its native subscription is optional for the client |

The hub URL stays stable only while A's address/domain, port and random path stay unchanged. Changing A's IP does not automatically update an IP-based URL. Trusted HTTPS on your own domain helps future migration; see [optional HTTPS](maintenance.en.md#optional-https).

## 1. Deploy A and B separately

Run the README deployment command as root on each VPS. Use labels such as `Seoul` for A and `Tokyo` for B. Pass each server's own public IP.

Verify local services and an actual client handshake on both before merging. Aggregation does not repair a broken node. See the [two-VPS troubleshooting notes](#8-troubleshooting-notes-from-a-two-vps-evoxt-deployment).

## 2. Export native nodes on B

On B:

```bash
vps-nodes export /root/b-native.json
```

The export contains credentials and has mode 600. It includes only B's native nodes, even if B has previously imported C.

Export refuses an existing target to avoid overwrites. Use a fresh filename for later exports:

```bash
vps-nodes export /root/b-native-v2.json
```

## 3. Copy B's file securely to A

Run this **inside A's SSH session**, not on B or in local PowerShell:

```bash
scp root@B_PUBLIC_IPV4:/root/b-native.json /root/b-native.json
chmod 600 /root/b-native.json
```

Verify B's host fingerprint before accepting it. Authenticate with B's password or a previously configured SSH key. For a custom SSH port:

```bash
scp -P 2222 root@B_PUBLIC_IPV4:/root/b-native.json /root/b-native.json
```

No SSH private key belongs in GitHub. A does not need B's port 8080 for this transfer; it uses SSH. If server-to-server SSH is unavailable, transfer via your own computer using two `scp` operations and keep the files private.

## 4. Import on A and refresh the client

```bash
vps-nodes import tokyo /root/b-native.json
vps-nodes list
vps-nodes url
```

`tokyo` is a source ID: 1–32 letters, digits, underscores or hyphens, excluding `local`. Imported names receive a `[tokyo]` prefix to avoid collisions with native names.

A publishes four nodes at its existing URL. Update **A's subscription** in the client. Do not redeploy A or restart Xray/HY2. The subscription service reads the new file on the next request.

`vps-nodes list` prints source counts without credentials. `vps-nodes url` prints the secret URL; do not publish it.

## 5. Add C, refresh B or remove B

Export on C, copy its file to A, then on A:

```bash
vps-nodes import singapore /root/c-native.json
```

To refresh B, export a new file on B, copy it to A and use the **same source ID**:

```bash
vps-nodes import tokyo /root/b-native-v2.json
```

The existing source is replaced rather than duplicated. If B is reinstalled or its IP/keys change, update its snapshot. There is no scheduled remote polling.

To remove B from A's subscription:

```bash
vps-nodes remove tokyo
```

This removes A's stored snapshot and republishes the subscription. It does not uninstall B, stop its server or revoke its credentials. Clients must refresh; existing connections may continue.

To rebuild from native nodes and stored snapshots:

```bash
vps-nodes rebuild
```

The tool owns the `PROXY` group and rebuilds its member list. Existing hub routing rules remain; imported rules/groups are ignored. Do not expect manually added `PROXY` members to survive rebuilding.

## 6. Migrate an older deployment

If the previous `deploy-vps.sh` deployment works but lacks `vps-nodes`, do not redeploy the whole VPS. Download only the tool:

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/scripts/vps-nodes.py -o /root/vps-nodes-tool.py
python3 -m py_compile /root/vps-nodes-tool.py
install -m 755 /root/vps-nodes-tool.py /usr/local/sbin/vps-nodes
```

If the old configuration has never been aggregated, extract the native pair:

```bash
python3 <<'PY'
import json, os
from pathlib import Path
state = Path('/root/vps-nodes')
target = state / 'local-nodes.json'
if target.exists():
    raise SystemExit('local-nodes.json already exists; unchanged')
c = json.loads((state / 'clash.yaml').read_text())
nodes = c['proxies']
if len(nodes) != 2 or {n['type'] for n in nodes} != {'vless', 'hysteria2'}:
    raise SystemExit('Not the original native pair; migration stopped')
if len({n['server'] for n in nodes}) != 1:
    raise SystemExit('The pair does not share one server address; stopped')
fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as f:
    json.dump({'proxies': nodes}, f, ensure_ascii=False, indent=2)
print('Native snapshot created')
PY
```

You must independently confirm both nodes belong to this VPS before migrating. Do not use this extraction for previously merged or third-party configurations. Earlier `seoul-sub` / `/root/seoul-nodes/` layouts are different and are not migrated by these commands.

## 7. Backups and limits

- Imports/removals/rebuilds back up affected previous files under `/root/vps-nodes/backups/`. Backups contain credentials.
- Writes are staged, then replaced, preserving the published file's group and permissions. Failed replacement attempts roll back changed files. This is not a database transaction guarantee against power loss or filesystem failures.
- Invalid JSON, duplicate names and invalid source IDs are rejected before publication. Only project VLESS Reality/HY2 JSON is supported, up to 200 nodes per source and 1000 combined.
- `links.txt` still contains only the native two URIs; the full node list is in `clash.yaml` and the hub subscription.
- Snapshot merging is not scheduled synchronization, load balancing, combined bandwidth, account revocation or automatic failover.
- If A is unavailable, new subscription downloads fail. Previously cached configuration may still connect directly to B/C, depending on client behavior.
- The default endpoint uses HTTP. Secure SSH import does not encrypt the client's HTTP download; enable [optional HTTPS](maintenance.en.md#optional-https) on the hub and update its client subscription URL.

Scheduled synchronization or a panel requires separate future work and is not an existing capability.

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

Run `hysteria client -c /path/to/private-hy2-test.yaml`, then make a request in a second terminal:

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
