# Upgrade legacy Hysteria subscriptions

This workflow adds a static mobile Clash Meta profile. The two-file checks below describe the original subscriptions. Keep the generated directory and its private inventory at `/root/vps-backups/legacy-mobile/mobile.json` for future syncs. Disable anonymous directory listing. Retrieve the link on the publisher with the latest `bash /root/bootstrap-vps.sh mobile-link`. Older scripts may reject the extra directory.

Standalone `seoul-sub` hosts run the [mobile migration](../README.en.md#mobile-clash-meta-profiles) only, skipping the binary upgrades below.

[简体中文](legacy-upgrade.zh-CN.md) · [Back to the README](../README.en.md)

**Each run upgrades only the node where you start the command.** Use this procedure for legacy installations where Hysteria serves two HTTPS subscriptions directly on `8443/TCP`. For Caddy and `vps-sub` installations, see the [maintenance guide](maintenance.en.md).

## Before you start

- **Node.** Run as root on Linux with systemd and an `x86_64` or `aarch64` CPU. The node needs `curl`, system CA certificates, OpenSSL, `ip`, `ss`, `sysctl` and `systemd-run`. Both hosts need Python 3.10+ and PyYAML. Check the import with `python3 -I -c 'import yaml'`.
- **Node services.** The expected configs are `/usr/local/etc/xray/config.json` and `/etc/hysteria/config.yaml`. Both services must be running. `xray.service` serves one VLESS REALITY Vision user on `443/TCP`. `hysteria-server.service` uses password authentication on `443/UDP`. Both executables must be regular files owned by root under `/usr/local/bin/` without file capabilities. HY2 needs a trusted certificate covering the node's public IPv4 with at least 30 minutes left.
- **Publisher.** Expect exactly two nonempty regular files under `/etc/hysteria/sub/`, each at most 1 MiB, owned by root with permissions such as `0600` or `0640` and no extra hard links, ACLs or extended attributes. Empty files are allowed. One file is a Clash YAML or JSON profile and the other is a Base64 URI list. Each must contain exactly one VLESS and one HY2 entry for the target node. HTTPS responses from `127.0.0.1:8443` must match the files and the certificate must cover the publisher's public IPv4.
- The publisher needs `curl`, system CA certificates, `/usr/local/bin/xray` and `/usr/local/bin/hysteria`. It must reach Cloudflare through the node with the node's public IPv4 as the exit. A combined host must also reach its own public address. Pause other subscription edits and allow a brief interruption for service restarts.

## Choose one command on the node

Omit the final `--apply` first to preview. The bootstrap script downloads the code and prints the revision. The preview checks the running services, subscriptions and certificates, then lists target versions, host changes and the number of files to edit without changing live settings. After review, run the command with `--apply`. To use the exact revision you reviewed, run the local `deploy-vps.sh` path printed during preview with the same `legacy-upgrade` arguments.

### The node also publishes the subscriptions

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh legacy-upgrade --apply
```

### The node uses a separate publisher

Replace `PUBLISHER_IPV4` with the publisher's public IPv4. On the node, verify the publisher's SSH host key through a trusted channel, save it and confirm root access. SSH defaults to port 22. For a custom port, add `--publisher-port 2222`.

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh legacy-upgrade --publisher PUBLISHER_IPV4 --apply
```

A temporary helper runs as root on the publisher to update this node's entries and verify them. Even preview sends the node's UUID, public REALITY parameters and a SHA256 digest of the HY2 password over SSH. Use only a trusted publisher. The REALITY private key stays on the node. The other nodes' subscription credentials stay on the publisher.

If the node has multiple public IPv4 addresses, select an assigned address with `--ip NODE_IPV4`. Only add `--previous-ip OLD_IPV4` for a known address change. This lets each subscription match either the old or current node IP. It does not forward traffic from a publisher's old address. After downloading the bootstrap script, you can preview a migration with a separate publisher as follows.

```bash
bash /root/bootstrap-vps.sh legacy-upgrade --ip NODE_IPV4 --publisher PUBLISHER_IPV4 --publisher-port 2222 --previous-ip OLD_IPV4
```

## Changes and verification

1. Existing subscription filenames, URLs, groups, rules and `dialer-proxy` settings stay intact. The tool aligns stale target VLESS UUIDs with the server and adds missing `reality-opts.support-x25519mlkem768: true` while preserving explicit `false`. Duplicate targets, REALITY identity or HY2 password mismatches, disabled certificate verification, obfuscation and unsupported layouts stop the upgrade. The tool leaves server credentials and certificate issuance unchanged.
2. The node raises send and receive buffer limits to at least 16 MiB as needed and enables BBR when the kernel already offers it. HY2 can gain a restart-on-failure policy if currently set to `Restart=no`. The tool suppresses duplicate rsyslog copies and restarts rsyslog only after confirming duplicates in a standard local logging setup.
3. The targets are Xray `26.11.9` and Hysteria `2.14.1`. Downloads are checked against pinned SHA256 digests. The tool refuses downgrades and restarts only services with replaced executables, one at a time. When HY2 also publishes subscriptions, downloads briefly pause during its restart.
4. On the publisher, two isolated native clients independently check HTTP 204 and the exit IPv4. Both subscription bodies are checked over loopback HTTPS. After success, refresh the existing URLs in your own client. Manually select VLESS and HY2 in turn, test HTTPS and the exit address, then check your usual proxy chains. Public subscription access, mobile networks and client routing rules need separate verification.

## Backups and recovery

- On the node, `/root/vps-backups/legacy-node-*` holds config copies and, when needed, old and new executables under `runtime/` and host settings in `legacy-host.json`. If either subscription changes, the publisher saves both originals in `/root/vps-backups/legacy-sub-*`. Backups contain credentials. Keep them private on their respective hosts.
- On a handled failure the node attempts to restore replaced executables and undo host changes. If the publisher receives an interruption or the session ends before commit, it attempts to restore edited subscriptions. A transient 10-minute systemd timer starts before the first binary replacement and covers only uncommitted executable changes. It cannot restore subscriptions or host settings.
- After a disconnect or a manual recovery warning, inspect both hosts and their backups. Check `runtime/state.json`, services and port 443 listeners, host changes and both HTTPS responses. Restore only the items that still need recovery, preserve original permissions and repeat both protocol tests. A cross-host commit can finish on only one side. The config copies are for inspection. Avoid overwriting renewed certificates or current accounts. These directories are incompatible with `vps-manage restore`.
