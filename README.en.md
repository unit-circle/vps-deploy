# VPS Deploy

[简体中文](README.md) | **English**

Deploy **VLESS Reality + Hysteria2** on a fresh Ubuntu / Debian VPS, generate a Clash / Mihomo subscription, and use a menu for checks, backups, configuration migrations and explicit-version upgrades.

Fresh installs use the VPS's native IPv4 egress, tune the network and request an HTTPS subscription certificate for the public IPv4 address. No domain purchase is required.

> Tests cover configuration generation, subscription handling, retries and rollback. Verify public certificate issuance and both client connections on the target VPS. This is a community project.

### Protocol fallback and optional maintenance

Fresh profiles select `Auto / local` first in `PROXY`. Mihomo prefers HY2 and falls back to VLESS, with on-demand checks every 60 seconds and a four-second timeout. Manual selection is still available. Both protocols share one exit and existing connections may need to reconnect. The updated `vps-nodes rebuild` preserves a valid first choice and adds `Auto / source-id` for a single HY2/VLESS pair on the same server per source.

Mihomo subscriptions set `reality-opts.support-x25519mlkem768: true` for VLESS REALITY to address `REALITY authentication failed` on affected clients. Imports, rebuilds and migrations preserve an explicit `false`. Refresh the profile and test each node separately. DNS and monitoring via `vps-stability` remain [opt-in](docs/stability.md#english).

## Mobile Clash Meta profiles

New HTTPS installations provide the original subscription and a separate `clash-meta.yaml`. Retrieve the verified address in a **private root terminal on the publisher**. Choose Profiles → + → Import from URL on the phone. Keep the output private.

```bash
curl --proto '=https' --tlsv1.2 -fsSL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh mobile-link
```

If the link is missing, download the latest bootstrap on the node and choose one migration below. Omit `--apply` for a preview. Run `bash /root/bootstrap-vps.sh mobile-link` again on the publisher afterwards.

| Installation | Run on the node | Changes |
|---|---|---|
| Managed `vps-sub` | `bash /root/bootstrap-vps.sh update --apply` | Migrate the configuration and add the dynamic mobile endpoint. Component upgrades also add it. |
| Hysteria serving YAML and Base64 | `bash /root/bootstrap-vps.sh legacy-upgrade --apply` | Upgrade binaries and sync the mobile profile. For separate hosts add `--publisher PUBLISHER_IPV4`. See [legacy upgrades](docs/legacy-upgrade.en.md). |
| Standalone `seoul-sub` | `bash /root/bootstrap-vps.sh legacy-upgrade --apply` | Automatically detect and add or verify mobile HTTPS only. Keep port 8080 and both proxy versions unchanged. |

The mobile profile keeps nodes, groups, rules and proxy chains and disables LAN sharing. Dynamic profiles follow the source. Static Hysteria profiles sync during upgrades. Reruns reuse the link. Standalone hosts need system Python 3.10+, PyYAML, systemd, OpenSSL and curl. Initial setup downloads and verifies acme.sh, validates the IP on TCP 80 and serves HTTPS on TCP 8443 with twice-daily renewal checks. Existing digest-only URLs remain valid alongside a retrievable alias.

Loopback-only `vps-sub` deployments need HTTPS before a public mobile link can be displayed. Test each protocol after importing.

## Quick start

Log in to a fresh VPS as root. Allow your SSH port, `443/TCP`, `443/UDP`, `80/TCP` and `8443/TCP` in both firewalls. Install missing prerequisites if needed.

```bash
apt-get update && apt-get install -y curl ca-certificates python3 util-linux
```

Replace `YOUR_PUBLIC_IPV4` with the public IPv4 address. Change `Seoul` to your preferred label. Run this command to install both nodes and generate the subscription.

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh YOUR_PUBLIC_IPV4 "Seoul"
```

The launcher fetches one Git revision and checks syntax. Fresh installs pin Xray `v26.11.9`, Hysteria `v2.14.1`, Caddy `v2.11.9` and acme.sh `3.1.8` and check the SHA256 of downloaded installers and binaries. An existing Caddy binary is reused. Targets include x86_64 and aarch64 Ubuntu 22.04 / 24.04 and Debian 12 / 13 with systemd. Ubuntu 24.04 is recommended.

For the maintenance menu, run the downloaded launcher without arguments.

```bash
bash /root/bootstrap-vps.sh
```

Use `vps-nodes url` in your private SSH session to retrieve the URL. If IP certificate issuance fails after both nodes are installed, fix connectivity and rerun the same command. Pending steps resume with the original credentials. Use the migration instructions below for existing hosts.

## Menu actions

| Action | Behavior |
|---|---|
| Fresh installation | Validate the OS, IP, label and ports; install both protocols and verify local services |
| Status and Google checks | Inspect services, sockets, IPv4 settings, permissions, certificate consistency and native IPv4 HTTPS |
| Private full backup | Save project configuration, credentials, certificates, tools, units and node binaries |
| Migration | Update IPv4 outbounds, add missing REALITY compatibility settings and support legacy backend binding |
| Network tuning | Preview buffer maxima and optionally select BBR already available in the kernel |
| Custom domain HTTPS | Configure a domain certificate and renewal when HTTPS has not yet been set up |
| Explicit-version upgrade | Select a stable Xray / Hysteria / Caddy version and verify SHA256 before replacing one binary |
| Restore backup | Verify a same-host snapshot, back up the present state and restore saved files |
| Show private subscription | Display the credential-bearing URL |

Configuration migrations, tuning, HTTPS, binary upgrades and restores preview first. Type `APPLY` in the menu to execute. On failure, the tool attempts to restore touched files and previous service state, retaining the backup location. A backup only creates local private files and does not require `--apply`.

## Encryption and subscriptions

- VLESS uses Reality / Vision. The `decryption: none` setting does not mean the Reality transport is unencrypted.
- Hysteria2 uses TLS and a random authentication password. Without a domain, clients must retain the self-signed certificate's `fingerprint` / URI `pinSHA256`; `skip-cert-verify` alone is not an authentication guarantee.
- Services use dedicated users, restricted file permissions and systemd protection options. Checks compare certificate validity, pins and native client credentials.
- The default URL is `https://PUBLIC_IPV4:8443/random-path/clash.yaml`. The backend listens on `127.0.0.1:8080` only. Certificate trust, the IP and the profile body are checked before saving the URL. Keep it private.

Keep `80/TCP` publicly reachable for Let's Encrypt HTTP-01 validation and renewal. `vps-ip-cert.timer` checks twice a day. For SSH-only retrieval of `/root/vps-nodes/clash.yaml`, use `VPS_IP_HTTPS=0 bash /root/bootstrap-vps.sh YOUR_PUBLIC_IPV4 "Seoul"` on the first install.

For a custom hostname, start with `VPS_IP_HTTPS=0` and follow the [Caddy and domain instructions](docs/maintenance.en.md#optional-https). The domain workflow stops if HTTPS is already configured.

## Networking and Google

Generated configurations include:

```json
{
  "protocol": "freedom",
  "tag": "direct",
  "streamSettings": {
    "sockopt": {"domainStrategy": "ForceIPv4"}
  }
}
```

```yaml
outbounds:
  - name: direct
    type: direct
    direct:
      mode: "4"
```

Xray applies this strategy to destination domain resolution, without falling back to IPv6 when no IPv4 result exists. It does not convert a literal IPv6 destination supplied by a client to IPv4. Hysteria2's `"4"` mode uses IPv4 only. [Xray reference](https://xtls.github.io/config/transports/sockopt.html), [Hysteria2 reference](https://v2.hysteria.network/docs/advanced/Full-Server-Config/#customizing-direct-outbound).

Fresh installs raise `net.core.rmem_max` and `net.core.wmem_max` to at least 16 MiB and enable BBR when the kernel already lists it. BBR only affects TCP. DNS, MTU, IPv6 and firewall settings remain unchanged. On non-container hosts with at most 1 GiB of RAM, the installer also bounds logs, sets Go memory targets and adds 512 MiB of swap when safe. See the [resource settings](docs/maintenance.en.md) and [Hysteria2 performance guide](https://v2.hysteria.network/docs/advanced/Performance/).

Google checks test IPv4 DNS and HTTPS responses from Google, Accounts and Gstatic through the **native VPS exit**. Clients must still test actual requests through VLESS and HY2 separately. Location can also depend on IP data, device location and account activity. The script does not falsify location, replace the exit or guarantee Gmail links or regional identification. [Google location help](https://support.google.com/websearch/answer/179386?hl=en).

## Required ports

| Protocol | Port | Purpose |
|---|---:|---|
| TCP | Actual SSH port, commonly 22 | Administration |
| TCP | 443 | VLESS Reality |
| UDP | 443 | Hysteria2 |
| TCP | 80 | Public IP certificate issuance and renewal |
| TCP | 8443 | HTTPS subscription, optionally restricted to client IPs |
| TCP | 8080 | Loopback backend only, no public rule needed |

Allow required ports in both the cloud firewall and UFW when both are enabled. SSH-only installations can omit ports 80 and 8443.

## Use and maintenance

Add the subscription in Clash Verge / Mihomo, select the `PROXY` group and test VLESS and HY2 separately. TUN is optional for the first connection test.

Fresh installations provide:

```bash
vps-manage check --google
vps-manage backup
vps-manage update
vps-manage network
```

Migration and tuning previews do not restart services. Execute through menu confirmation or add `--apply` as described in [maintenance](docs/maintenance.en.md). There is no unversioned automatic upgrade; read the selected upstream release notes first.

On older hosts, download the current `bootstrap.sh` and run `bash /root/bootstrap-vps.sh update` without an IP to preview changes. Run `bash /root/bootstrap-vps.sh update --apply` to back up and migrate. Existing subscription URLs stay intact. Also [update the aggregation tool](docs/multi-server.en.md) on hubs to retain compatibility on future rebuilds.

## One-command upgrade for legacy Hysteria subscriptions

Use this only when Hysteria serves one YAML and one Base64 subscription directly over HTTPS on `8443/TCP` from `/etc/hysteria/sub/`. For newer `vps-manage` deployments, follow the maintenance steps above. Check the [prerequisites and rollback guide](docs/legacy-upgrade.en.md) first. Both the node and publisher need Python 3.10+ and PyYAML.

Run as root on the subscription publisher. The script detects the public IPv4 address and upgrades only the current host.

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh legacy-upgrade --apply
```

For a separate node, verify and trust the publisher's SSH host key on the node and confirm SSH access. Run this command on the node with the publisher's address in place of `PUBLISHER_IPV4`. The script updates this node's subscription entries over SSH.

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh legacy-upgrade --publisher PUBLISHER_IPV4 --apply
```

If the node's address changed and you know its old IP, append `--previous-ip OLD_IPV4`. Omit `--apply` for a read-only preview.

## Multiple servers, one subscription

Deploy each server independently. Export B's native pair, then import on A:

```bash
# B
vps-nodes export /root/b-native.json

# A; replace B_PUBLIC_IPV4
scp root@B_PUBLIC_IPV4:/root/b-native.json /root/b-native.json
vps-nodes import tokyo /root/b-native.json
vps-nodes list
```

Refresh A's subscription for four nodes. Reusing a source ID replaces its snapshot. Aggregation only combines client configuration; it does not relay traffic, combine bandwidth or periodically synchronize remote nodes. Exports contain credentials. See the [aggregation guide](docs/multi-server.en.md).

## Files and restore limits

| Path | Contents |
|---|---|
| `/root/vps-nodes/subscription.txt` | Verified private URL, absent in SSH-only mode |
| `/root/vps-nodes/local-nodes.json` | Native nodes |
| `/root/vps-nodes/clash.yaml` | Aggregated client configuration |
| `/root/vps-nodes/deployment.json` | Initial versions and recent controlled upgrade metadata |
| `/usr/local/etc/xray/config.json` | Xray server configuration |
| `/etc/hysteria/` | HY2 configuration, certificate and private key |
| `/etc/vps-sub/` | Subscription settings and published configuration |
| `/etc/vps-sub-https/` and `/root/vps-ip-acme/` | Caddy configuration, IP certificate and private ACME state |
| `/etc/sysctl.d/90-vps-deploy.conf` | Project network tuning |
| `/root/vps-backups/` | Private maintenance snapshots, including binaries and credentials |
| `/root/vps-nodes/backups/` | Aggregation-tool backups |

Project `.yaml` files contain JSON and require no YAML dependency. Maintenance does not automatically rewrite arbitrary third-party YAML.

Root-only snapshots are unencrypted and can take tens to hundreds of MiB. Restore files and network values on the same deployed host. Review the preview for removal of a project tuning file absent from the snapshot or a stale URL when restoring a loopback-only profile. Manage users, dependencies and swap separately. Encrypt backups before transfer.

## Guides and checks

- [Evoxt account to client connection](docs/evoxt.en.md)
- [Maintenance, HTTPS, upgrades and restoration](docs/maintenance.en.md)
- [Multi-server aggregation](docs/multi-server.en.md)

```bash
bash -n bootstrap.sh
bash -n deploy-vps.sh
python3 -m unittest discover -s tests -v
```

On Windows, use `python -X utf8 -m unittest discover -s tests -v`. Tests locate Git for Windows Bash / OpenSSL and skip Linux ownership and aggregation-lock tests. GitHub Actions provides Ubuntu 22.04 / 24.04 checks. Unit tests do not install services, download node binaries or connect to existing VPS instances; they do not replace real-host acceptance.

## Evoxt promotion

Coupon and referral details await the maintainer. Any commission relationship will be disclosed. Actual terms and eligibility come from the provider checkout and do not affect script functionality.

Maintenance version 2026-12-19. Never commit real nodes, passwords, private keys or subscription URLs.
