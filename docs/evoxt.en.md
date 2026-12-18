# Evoxt beginner deployment guide

[简体中文](evoxt.zh-CN.md) | **English** · [README](../README.en.md)

This walkthrough uses **Windows + a fresh Evoxt VPS + Ubuntu 24.04**. See [maintenance](maintenance.en.md) first if you already have a site, panel or proxy service. Replace `YOUR_PUBLIC_IPV4` with the VPS's public IPv4.

## 1. Basic terms

| Term | Meaning |
|---|---|
| VPS | A remote Linux server |
| SSH | A way to connect to and administer the server |
| root | The Linux administrator account |
| Node | An address, protocol and credentials used by a proxy client |
| Subscription | A URL that downloads client configuration containing one or more nodes |
| Hub A | A server publishing the combined subscription |

Two protocols on one VPS still share one machine and route. A separate VPS adds an independent server endpoint.

## 2. Create an Evoxt VPS

1. Visit [Evoxt](https://evoxt.com/), register and sign in yourself.
2. Open the deployment page and choose a region and plan. Region labels do not guarantee latency from your network. Consult provider test IPs or support.
3. Select **Ubuntu 24.04**.
4. Choose a recognizable hostname such as `proxy-tokyo-01`. Save your SSH key or the supplied access details.
5. Review the plan, billing cycle and final amount. If a coupon is available, confirm its effect before ordering.
6. Complete the order, wait for Online / Running, then record the public IPv4, SSH account and actual SSH port.

The maintainer has **not supplied a coupon or referral link yet**. Neither is required by the script. Never post root passwords or SSH private keys in Issues, screenshots or chat.

The UI may change. Consult the [official Evoxt deployment guide](https://evoxt.com/guides/how-to-deploy-a-evoxt-vm-with-10-simple-steps/). This document makes no current price or stock guarantees.

## 3. Configure Evoxt's cloud firewall

Open the VPS management page and find Firewall. Confirm the SSH rule and an alternate console/VNC access method first. Evoxt documents that enabling its cloud firewall blocks other inbound protocols while adding TCP 22 for Linux administration. If SSH uses a different port, allow that actual port yourself.

Allow the following inbound traffic for a default installation.

| Action | Protocol | Destination port | Suggested source |
|---|---|---:|---|
| Allow / Accept | TCP | Actual SSH port, usually 22 | Your public IP when practical |
| Allow / Accept | TCP | 443 | `0.0.0.0/0` or client source IPs |
| Allow / Accept | UDP | 443 | `0.0.0.0/0` or client source IPs |
| Allow / Accept | TCP | 80 | `0.0.0.0/0` for Let's Encrypt issuance and renewal |
| Allow / Accept | TCP | 8443 | `0.0.0.0/0` or HTTPS subscription clients' source IPs |

Keep outbound access and add separate TCP and UDP rules for 443. Keep the backend on `127.0.0.1:8080` private. For SSH-only import, omit 80 and 8443 and disable IP HTTPS in step 6.

See the [official firewall guide](https://evoxt.com/evoxt/evoxt-firewall-guide/). Cloud rules and the VPS's UFW are separate layers.

## 4. Connect from Windows

Open **PowerShell** from the Start menu and connect over SSH.

```powershell
ssh root@YOUR_PUBLIC_IPV4
```

Use `-p` for a custom SSH port such as 2222.

```powershell
ssh -p 2222 root@YOUR_PUBLIC_IPV4
```

On first connection, verify the host fingerprint against trusted console information before accepting. Password input is invisible. Type it and press Enter. Do not copy prompt text such as `PS C:\...>` or `root@...:~#` into commands.

Once you see `root@hostname:~#`, run the Bash commands in that SSH session. A non-root administrator should run `sudo -i` first.

Check the OS and install prerequisites.

```bash
cat /etc/os-release
apt-get update && apt-get install -y curl ca-certificates python3 util-linux
```

## 5. Check Ubuntu UFW before installation

If UFW is already active, add any missing allow rules first. To enable UFW on a new host, keep the SSH session open and replace 22 with the actual SSH port.

```bash
apt-get install -y ufw
ufw allow 22/tcp
ufw allow 443/tcp
ufw allow 443/udp
ufw allow 80/tcp
ufw allow 8443/tcp
ufw default deny incoming
ufw default allow outgoing
ufw enable
ufw status verbose
```

Replace 22 if needed and answer `y` to the prompt. Test a second SSH connection before closing the original session. Do not disable every firewall as a connectivity test.

## 6. Download and deploy

Check that TCP 80 and 8443 are free. Choose a node label such as `Tokyo` or `Seoul` and use the VPS's public IPv4.

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh YOUR_PUBLIC_IPV4 "Tokyo"
```

To review the script first or use SSH-only import, follow these steps instead. Press `q` to exit `less`.

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh
less /root/bootstrap-vps.sh
VPS_IP_HTTPS=0 bash /root/bootstrap-vps.sh YOUR_PUBLIC_IPV4 "Tokyo"
```

The last line above generates a local profile without a public URL. Omit `VPS_IP_HTTPS=0` to enable the default IP HTTPS setup.

The launcher fetches project scripts from one Git commit and checks their syntax. New installs pin Xray `v26.11.9`, Hysteria `v2.14.1`, Caddy `v2.11.9` and acme.sh `3.1.8` and verify SHA256 for downloads. Existing Caddy installations are reused. Wait for the final checks.

The script tunes network buffers and enables BBR when available. Non-container hosts with up to 1 GiB RAM also get log limits, Go memory targets and a 512 MiB swap file when eligible. See [maintenance](maintenance.en.md).

## 7. Verify services and obtain the subscription

```bash
vps-manage check --google
systemctl is-active xray hysteria-server vps-sub vps-sub-https vps-ip-cert.timer
ss -lntp 'sport = :443'
ss -lnup 'sport = :443'
vps-nodes url
```

The default setup should show five `active` lines, Xray on TCP 443 and Hysteria on UDP 443. `--google` tests the VPS's native IPv4 egress. The installer saves the HTTPS URL after verifying the certificate, IP and subscription body. The last command prints the private URL.

For SSH-only deployments, check only the first three services and skip `vps-nodes url`. Download the profile in Windows PowerShell and import it as a local file.

```powershell
scp root@YOUR_PUBLIC_IPV4:/root/vps-nodes/clash.yaml "$env:USERPROFILE\Desktop\vps-clash.yaml"
```

`scp` uses uppercase `-P` for a custom SSH port, for example `scp -P 2222 ...`. The downloaded file also contains credentials.

## 8. Configure Clash Verge / a Mihomo client

1. Install a trusted client from its official releases that supports VLESS Reality and Hysteria2. Old incompatible Clash builds will not work.
2. Open Profiles and paste the complete HTTPS URL or import the downloaded file.
3. Activate the profile. New profiles default to `Auto / local` in `PROXY`. It prefers HY2 and falls back to VLESS, with on-demand checks every 60 seconds and a 4-second timeout.
4. Enable the system proxy. TUN is optional for the initial test.
5. Select `Tokyo-VLESS` and `Tokyo-HY2` one at a time. Make a new browser request and check the client connection log for each.
6. Switch back to `Auto / local` if desired. Existing connections may need to reconnect.

There are no built-in country-based direct rules. Selecting `DIRECT` bypasses the proxy. System proxy / TUN controls which applications are captured. Applications with manually configured proxy ports may need updating. The generated local mixed port is 7890.

## 9. Add a second or third VPS

Deploy every new server separately, preferably with different labels. Pick one hub and follow the [multi-server guide](multi-server.en.md). The client can keep one hub subscription. There is no need for 3X-UI on each VPS.

## Troubleshooting and lessons learned

Check the current state and the last 60 log lines. Redact private information before sharing.

```bash
systemctl status xray hysteria-server vps-sub vps-sub-https vps-ip-cert.timer --no-pager -l
journalctl -u xray -u hysteria-server -u vps-sub -u vps-sub-https -u vps-ip-cert -n 60 --no-pager
ss -lntup | grep -E ':(80|443|8080|8443)\b'
```

| Symptom | What to check |
|---|---|
| `unknown option -- -` | Upstream removed `-u`. This version omits it. Confirm the downloaded and executed file paths |
| HY2 `200/CHDIR` | Working-directory access failure. This version sets `/var/lib/vps-hy` with StateDirectory. Inspect the effective unit and the service user |
| `permission denied` | Identify the exact path and service user. Do not apply 777 to keys |
| Key-output parsing failure | Upstream output may change. Four known public-key labels are handled. Never publish raw `xray x25519` output |
| Existing configuration detected | Intentional protection. Back up and distinguish a running installation from partial files before modifying anything |
| Local checks pass, client times out | Check both firewalls, public IP, client capabilities and handshake logs |
| VLESS reports `REALITY authentication failed` | Check TCP 443, refresh the profile and inspect `reality-opts.support-x25519mlkem768`. New scripts fill missing values with `true` and preserve explicit `false`. Check the public key, SNI, short ID and client version |
| VLESS works but HY2 fails | Inspect UDP 443, HY2 service and the client's complete certificate fingerprint |
| Both nodes installed but IP certificate issuance failed | Check that TCP 80 is free and publicly reachable. Check 8443 and ACME errors. After fixing the issue, repeat the same install command to retry pending steps with existing credentials |
| HTTPS subscription download fails | Check TCP 8443, certificate validity, `vps-sub-https` and `vps-sub`. `vps-ip-cert.timer` checks twice daily. Renewal still requires public TCP 80 |
| Different latency after changing regions | Provider/country labels do not guarantee routes. Reinstalling cannot guarantee lower base network latency |

Test TCP connectivity from Windows.

```powershell
Test-NetConnection YOUR_PUBLIC_IPV4 -Port 443
Test-NetConnection YOUR_PUBLIC_IPV4 -Port 8443
```

These do not test UDP. Use timestamps so old log errors are not mistaken for current failures.

## 10. Maintenance

- Services start at boot. Normal VPS reboots do not require redeployment.
- IP or credential changes require updating client configuration and the hub's imported snapshots. There is no automatic IP-change command.
- Use the maintenance menu for explicit stable-version upgrades with SHA256 verification, backups and checks. Do not blindly follow latest. Inspect rollback results after failure.
- Follow the [migration steps](multi-server.en.md#6-migrate-an-older-deployment) to update old profiles and aggregation tools while retaining the URL. For custom domains, see [optional HTTPS](maintenance.en.md#optional-https).
- Private backups must include credentials, certificate/key material and subscription settings. A README backup alone cannot restore nodes.

Updated 2026-12-19. Automated tests do not cover public certificate issuance or real client acceptance.
