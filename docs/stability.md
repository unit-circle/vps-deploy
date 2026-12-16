# 双协议节点的稳定性维护

[English](#english)

## 适用范围

适用于使用 systemd 的 Debian / Ubuntu，预期 `xray` 监听 TCP 443，`hysteria-server` 监听 UDP 443。命令均在服务器上运行。先确认已有服务、端口和 DNS。不要在已有网站的机器上重跑全新安装。工具不修改防火墙、系统 DNS 或订阅中的节点凭据。

新安装已包含维护工具。在旧机器上，请在已审查的仓库副本根目录执行下方命令。若目标文件已存在，先比较版本、保留原件，再决定是否更新。

```bash
test ! -e /usr/local/sbin/vps-stability && install -m 0755 scripts/vps-stability.py /usr/local/sbin/vps-stability
vps-stability --help
```

## 分步启用

先用不带 `--apply` 的命令预览。每次应用 DNS 配置会重启对应节点，已有连接可能中断。如果 HY2 同时提供订阅，刷新也可能短暂失败。先验证第一项，再继续第二项。

```bash
vps-stability dns xray
vps-stability dns xray --apply
systemctl is-active xray
```

从客户端通过 VLESS 实际访问 HTTPS 并核对出口。通过后再执行下列命令并验证 HY2 和订阅。

```bash
vps-stability dns hysteria-server
vps-stability dns hysteria-server --apply
systemctl is-active hysteria-server
```

工具保留 DNS 顺序，对两个服务使用同一份 `/etc/vps-deploy-dns/resolv.conf` 快照。通过 `95-vps-dns.conf` 只读挂载，设置 `options timeout:1 attempts:2`。这是单次等待和尝试参数，整体耗时还取决于解析器和上游。只配置一个 DNS 或本地存根时，第二次查询可能仍由同一服务处理。若主机通过 DHCP 变更解析器，需要人工检查快照。校验或重启失败会尝试撤回本次新增的服务配置并恢复进程。冲突的文件会保留并停止操作。

## 监测与证书

将示例域名替换成当前 REALITY 目标域名。监测每两分钟从主机访问 Cloudflare、Google 和该域名，记录服务状态、端口、证书剩余时间检查、主机计数器和请求结果。每次检查都会产生少量外部请求。日志中的四个毫秒数依次为从开始到 DNS、TCP、TLS 和请求完成的累计耗时。主机探测使用主机 DNS，不能代替通过两个节点的客户端测试。监测不会主动重启节点。

```bash
vps-stability sample --reality-host www.cloudflare.com
vps-stability monitor --reality-host www.cloudflare.com
vps-stability monitor --reality-host www.cloudflare.com --apply
journalctl -t vps-node-health -n 5 --no-pager
```

仅针对已用 acme.sh 管理且已受信任的公网 IPv4 证书。默认自签名指纹配置、Caddy 订阅证书均跳过。先确认已安装的 HY2 证书和密钥路径与下方一致，保留原续期命令和证书配置。运行 `vps-stability check-cert YOUR_PUBLIC_IPV4`。验证通过后，如果现有钩子只负责重启 HY2，可以将其替换为下方的验证命令。原钩子还有其他职责时需保留这些步骤。示例假定 ECC 证书；安装命令会立即写入指定证书文件。

```bash
# Existing ECC IP certificate only. Set IP to its actual IPv4 address first.
test -n "${IP:-}" && vps-stability check-cert "$IP" &&
  /root/.acme.sh/acme.sh --install-cert -d "$IP" --ecc \
    --key-file /etc/hysteria/server.key \
    --fullchain-file /etc/hysteria/server.crt \
    --reloadcmd "/usr/local/sbin/vps-stability check-cert $IP"
```

[Hysteria 的文件证书](https://v2.hysteria.network/docs/advanced/Full-Server-Config/#tls)在握手时读取。验证命令检查文件可读性、证书链、IP、有效期、密钥匹配和服务状态。下一次自然续期后，用新连接验证并检查进程号。若校验失败，需检查已安装文件和权限，钩子本身不会还原证书。

## 回退

逐项移走本次新建的 `/etc/systemd/system/<服务>.service.d/95-vps-dns.conf` 到私密备份目录，运行 `systemctl daemon-reload`，逐个重启受影响服务。先核对文件归属，保留仍被引用的 DNS 快照。用 `systemctl disable --now vps-node-health.timer` 停止监测。恢复原 ACME 钩子时保留其他续期步骤。订阅可继续手动选择原节点。保留被服务及证书钩子引用的程序。

## English

On systemd hosts with Xray on TCP 443 and Hysteria on UDP 443, review the command blocks above in order. Fresh installs provide the tool. On existing servers, install only the reviewed helper from a repository checkout. Preserve existing files before upgrading. Do not rerun the fresh server installer over a live site.

Preview each DNS change without `--apply`. Applying it restarts one service. Test that protocol from a client before proceeding. A HY2-hosted subscription can be briefly unavailable. The resolver list is a snapshot. Recheck it after DHCP changes. The private one-second timeout and two attempts do not guarantee a total time limit. A local stub or single resolver may retry the same endpoint. A failed check attempts to roll back the new drop-in. Conflicting files require manual review.

Set the REALITY hostname in the sample and monitor commands above. Every two minutes, the timer checks listeners, service state, certificate lifetime and host counters. It makes outbound requests to Cloudflare, Google and the REALITY host using the host resolver. Timings are cumulative DNS, TCP, TLS and total milliseconds. These checks do not test the client path or trigger restarts.

For an existing trusted ECC IP certificate only, save the old ACME settings and run `vps-stability check-cert YOUR_PUBLIC_IPV4`. The acme.sh example writes the certificate and key immediately. Use it only for matching paths and a restart-only hook. Preserve other hook duties. Skip self-signed fingerprint deployments and Caddy. [Hysteria reads certificate files on each handshake](https://v2.hysteria.network/docs/advanced/Full-Server-Config/#tls). Check a fresh connection after renewal. The hook validates readability, chain, IP, lifetime, matching key and service state. It does not restore files on failure.

To undo DNS changes, move only the new `95-vps-dns.conf` drop-ins to a private backup, reload systemd and restart affected services one at a time. Stop monitoring with `systemctl disable --now vps-node-health.timer`. Restore the original renewal command if needed. Retain the helper and private DNS file while referenced.
