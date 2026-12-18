# Maintenance, network tuning and HTTPS

[README](../README.en.md) | [简体中文](maintenance.zh-CN.md)

Run these commands as root in the deployed VPS's SSH session. Downloading the repository does not modify the VPS. Use fresh installation only on a new host; choose maintenance for an existing deployment.

## Entry point and versions

Fresh installations include `vps-manage`. Older hosts can download `bootstrap.sh` from the README and run `bash /root/bootstrap-vps.sh` for the menu. Replace `vps-manage` in the examples with `bash /root/bootstrap-vps.sh` when using the downloaded launcher.

The launcher pins the deployment script and its helpers to one commit. To reproduce a revision, use the launcher from that revision and its full SHA.

```bash
VPS_DEPLOY_REF=YOUR_FULL_COMMIT_SHA bash /root/bootstrap-vps.sh
```

Fresh installation pins upstream versions and SHA256 digests. `deployment.json` records the initial project and node versions. Use an explicit stable version for `upgrade`. It checks the official asset digest. If the release API omits it, pass an independently verified official checksum with `--sha256`.

## Check and back up first

```bash
vps-manage check --google
vps-manage backup
```

Checks cover services, TCP/UDP 443 sockets, Xray configuration, outbounds, sensitive-file permissions, HY2 certificate validity and native pin/credential consistency. The local subscription body must match the saved configuration. Configured HTTPS also checks certificate trust, hostname and body. UUIDs, passwords and secret URL paths are withheld.

Google diagnostics report IPv4 DNS and HTTPS status separately. A connectivity endpoint commonly returns 204, while Accounts may redirect. This is neither a public handshake test for both proxies nor a location assessment. Test each node in the client and inspect Google's location source. Client-resolved literal IPv6 addresses, browser permissions and account state need separate diagnosis.

Snapshots live under `/root/vps-backups/TIMESTAMP-random/`, with directories 700, files 600 and a SHA256 manifest. They include project configuration, native/aggregated nodes, certificates and private keys, tools, binaries and units. Nested aggregation-backup history and the entire OS are excluded. File copying is not a consistent disk snapshot; keep multiple working snapshots and recheck certificates and services after restoration.

## Migrate IPv4 and REALITY settings on older deployments

Download the current launcher as shown in the README. Omit the server IP to use its bundled management tool.

```bash
bash /root/bootstrap-vps.sh update
bash /root/bootstrap-vps.sh update --apply
```

Preview first, then apply. The migration adjusts these fields as needed.

- Xray direct/freedom `streamSettings.sockopt.domainStrategy=ForceIPv4`.
- The default HY2 direct outbound's string `mode: "4"`.
- The legacy subscription bind expression, preserving its address and allowing a later move to loopback.
- Missing `reality-opts.support-x25519mlkem768` fields in native nodes, source snapshots and both Clash profiles are set to `true`. Explicit `false`, custom fields and routes survive. Refresh the subscription and test both nodes separately.

Keep all three core services running. The tool backs up before applying changes and restarts only affected services. Client-only fixes leave nodes running. Ports, credentials, certificates and subscription URLs remain intact. Third-party YAML, custom HY2 ACLs or complex outbounds can require manual review. This step leaves installed helpers and existing HTTP links in place.

## Conservative network tuning

Fresh installations automatically raise buffer ceilings and enable BBR if the kernel already lists it. Use the commands below for manual maintenance.

```bash
vps-manage network
vps-manage network --apply

# Optional: only when the kernel reports BBR availability
vps-manage network --bbr
vps-manage network --bbr --apply
```

Only `net.core.rmem_max` and `net.core.wmem_max` are raised to at least `16777216`. Opt-in BBR also sets `net.ipv4.tcp_congestion_control`. The dedicated persistent file is `/etc/sysctl.d/90-vps-deploy.conf`; an existing file without the project marker is not overwritten.

Other sysctl files, kernels, modules, current interface queues, IPv6, system DNS, MTU and firewall rules are unchanged. TCP BBR does not control HY2 QUIC congestion. Compare the same node, time period and test object; performance depends on routing, CPU, loss and memory. Restoring the preceding snapshot reverts recorded runtime values and the dedicated project file.

## Low-memory hosts

Use `vps-tune` to preview and `vps-tune --apply` to apply. Fresh installs do this automatically. Outside containers, hosts with up to 1 GiB of RAM get `GOMEMLIMIT=90MiB` for Xray and HY2 and `56MiB` for subscription Caddy. These are soft targets. Default journal limits are 96 MiB on disk, 24 MiB at runtime and 14 days of retention. Explicit settings take precedence. When rsyslog is active and journald retains logs, duplicate local node records are suppressed in rsyslog.

A 512 MiB `/vpsdeploy.swapfile` is created only with no existing swap configuration, ext4 or XFS on root, and at least 1 GiB free afterwards. The swap file and its systemd unit are outside project backups. Check `swapon --show` and `journalctl --disk-usage`.

## Default IP certificate

[Let's Encrypt IP certificates](https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability/) last 160 hours. For client handshake settings, see the [Mihomo TLS reference](https://wiki.metacubex.one/config/proxies/tls/).

Fresh installs request a Let's Encrypt IPv4 certificate with the acme.sh `shortlived` profile. Keep `80/TCP` publicly reachable and allow clients to reach `8443/TCP`. `vps-ip-cert.timer` checks twice daily. Port `8080` stays on loopback if issuance or validation fails. Fix connectivity and repeat the install command, or use `vps-ip-https --apply` on a current installation with Caddy installed.

```bash
systemctl list-timers vps-ip-cert.timer
journalctl -u vps-ip-cert.service -n 20 --no-pager
journalctl -u vps-sub --since "3 days ago" --no-pager
vps-manage check
```

The new backend logs successful download source IPs without the secret path. Local checks can appear as `127.0.0.1`. Devices can share an IP or switch networks. Download logs cannot establish a device count or prove proxy use. Backups of `/root/vps-ip-acme/` contain account state and private keys. Recheck the certificate and renewal timer after restoration.

## Optional HTTPS

For a custom hostname use `VPS_IP_HTTPS=0` during initial setup. Review any existing HTTPS configuration before changing it.

1. Use a dedicated subscription hostname whose A records point only to this VPS. This workflow requires no AAAA record for that hostname and direct DNS resolution.
2. Allow TCP 80 for ACME HTTP-01 issuance/renewal and TCP 8443 for subscriptions. Node port 443 remains unchanged.
3. Select a stable version from [Caddy Releases](https://github.com/caddyserver/caddy/releases), install it through menu 7 or the commands below, and replace all placeholders.

```bash
vps-manage upgrade caddy --version YOUR_CADDY_VERSION
vps-manage upgrade caddy --version YOUR_CADDY_VERSION --apply
vps-manage https --domain sub.example.com --email admin@example.com
vps-manage https --domain sub.example.com --email admin@example.com --apply
```

Versions must use an explicit `vX.Y.Z`-style stable tag, not `latest`. Setup stops for conflicting listeners, mismatched DNS, missing Caddy or a legacy backend without loopback-binding support. Run `update` first for that backend.

The feature owns `/etc/vps-sub-https/Caddyfile` and `vps-sub-https.service`, leaving `/etc/caddy/Caddyfile` intact. Caddy runs as `vps-sub`, storing certificate data under `/var/lib/vps-sub-https/`. TLS-ALPN challenge is disabled to avoid TCP 443; HTTP-01 still requires public TCP 80. Only HTTP/1.1 and HTTP/2 are enabled, avoiding another UDP listener. Caddy log output is disabled to avoid secret request-path logging.

Issuance may take about two minutes. The tool verifies the normal certificate chain, hostname and body over loopback, without bypassing TLS checks. Failed verification attempts to restore the old URL, binding and service state. Successful setup restricts the backend to `127.0.0.1:8080` and publishes the new HTTPS URL.

```bash
cat /root/vps-nodes/subscription.txt
```

This displays a private URL. Replace the client's old subscription URL, then restrict public 8080. Repeated setup does not overwrite an existing HTTPS domain; back up and inspect existing certificates/configuration before changing it.

## Explicit-version upgrades and restoration

```bash
# Replace YOUR_VERSION with a tag from the official release
vps-manage upgrade xray --version YOUR_VERSION
vps-manage upgrade xray --version YOUR_VERSION --apply
vps-manage upgrade hysteria --version YOUR_VERSION --apply

# Preview before restoring an actual snapshot directory
vps-manage restore /root/vps-backups/YOUR_SNAPSHOT
vps-manage restore /root/vps-backups/YOUR_SNAPSHOT --apply
```

Upgrades support explicit stable x86_64/aarch64 releases. The tool selects the expected official GitHub asset, verifies SHA256 and reads only the expected executable from an archive. It does not follow latest or rerun the entire installer. Previous binaries are backed up, configuration/credentials retained, and failures in binary-version checks, Xray validation or restarting an originally active service trigger a rollback attempt.

Restoration verifies paths and hashes, backs up the current state and restores file metadata, service state and recorded network values. The preview lists any project network file or stale subscription URL to be removed. If the restored HTTPS service fails certificate or subscription validation, the tool attempts rollback. After restoring a loopback-only snapshot from before issuance, use `vps-ip-https --apply` to enable IP HTTPS again. Manage users, dependencies and swap separately.

See [Xray Releases](https://github.com/XTLS/Xray-core/releases), [Hysteria Releases](https://github.com/HyNetworks/hysteria/releases), [Hysteria performance](https://v2.hysteria.network/docs/advanced/Performance/), [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https).
