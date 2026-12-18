# 维护、网络调优与 HTTPS

[返回 README](../README.md) | [English](maintenance.en.md)

以下命令在已部署 VPS 的 SSH 窗口中以 root 执行。下载仓库不会自动修改 VPS。初次安装使用菜单 1；已有部署使用维护选项，不要重复安装。

## 入口与版本

新部署安装了 `vps-manage`。旧部署可下载 README 中的 `bootstrap.sh`，执行 `bash /root/bootstrap-vps.sh` 打开相同菜单；也可将本文命令的 `vps-manage` 替换成 `bash /root/bootstrap-vps.sh`。

入口将部署脚本和辅助工具固定到同一提交。若需重现某一版，使用该版的入口和完整 SHA。

```bash
VPS_DEPLOY_REF=YOUR_FULL_COMMIT_SHA bash /root/bootstrap-vps.sh
```

新装所用的版本及 SHA256 在安装脚本中固定。`deployment.json` 记录初始项目与节点程序版本。`upgrade` 要求指定稳定版本，并检查官方资产的 SHA256。若官方接口未提供摘要，需通过 `--sha256` 指定自行核对的校验值。

## 先检查和备份

```bash
vps-manage check --google
vps-manage backup
```

检查包含服务、TCP / UDP 443 监听、Xray 配置、出站策略、敏感文件权限、HY2 证书有效期及原生节点指纹/凭据一致性。本机订阅 GET 必须与磁盘内容一致；启用 HTTPS 后还检查证书信任、域名和内容。不会输出 UUID、密码或订阅随机路径。

Google 诊断分别报告 IPv4 DNS 与 HTTPS 状态。`204` 通常表示连通性端点成功，Accounts 可能返回重定向。它不是两种代理的公网握手测试，也不是 IP 地区鉴定。使用客户端分别选择两个节点，查看实际网页与搜索页底部的位置来源；客户端提前解析出的 IPv6 地址、浏览器位置权限和账户状态需要分别排查。

快照保存在 `/root/vps-backups/时间戳-随机串/`，目录 700、文件 600，含 SHA256 清单。包含项目配置、原生/聚合节点、证书私钥、程序和服务文件；不递归复制聚合工具的历史备份，不包含整个操作系统。文件级复制不是一致性磁盘快照，保留多个可用快照，并在恢复后复查证书和服务。

## 旧部署迁移 IPv4 策略和 REALITY 握手设置

先按 README 下载新版入口，以下命令使用入口自带的管理工具。不要向命令传入服务器 IP。

```bash
bash /root/bootstrap-vps.sh update
bash /root/bootstrap-vps.sh update --apply
```

先预览，再应用。以下内容按需更新。

- Xray `direct/freedom` 的 `streamSettings.sockopt.domainStrategy=ForceIPv4`。
- HY2 默认 `direct` 出站的字符串 `mode: "4"`。
- 旧版订阅服务的监听表达式，保留原有监听地址并支持后续迁移到回环。
- 本机节点、来源快照和两份 Clash 配置中缺少的 `reality-opts.support-x25519mlkem768` 设为 `true`。保留已设置的 `false`、自定义字段及路由。更新后重新拉取订阅，分别测试 VLESS 和 HY2。

原有三个核心服务需要运行。应用前自动备份，仅重启配置有变动的服务。只修复客户端配置时无需重启节点。端口、凭据、证书和订阅 URL 保留。第三方 YAML、自定义 HY2 ACL 和复杂出站可能需要人工审阅。此操作不替换已安装的管理工具，也不把旧 HTTP 链接自动迁移到 HTTPS。

## 稳定优先的网络调优

新装自动提高缓冲区上限，内核已列出 BBR 时一并启用。手动维护时可如下预览和应用。

```bash
vps-manage network
vps-manage network --apply

# 可选：只有内核已报告支持 BBR 时才设置
vps-manage network --bbr
vps-manage network --bbr --apply
```

缓冲区只调整 `net.core.rmem_max`、`net.core.wmem_max`，目标至少为 `16777216`。BBR 额外调整 `net.ipv4.tcp_congestion_control`。专用配置文件是 `/etc/sysctl.d/90-vps-deploy.conf`；若已有同名非项目文件，会停止而不覆盖。

不修改其它 sysctl 文件、不安装新内核、不强行加载模块、不替换现有网卡队列、不关闭 IPv6，也不改系统 DNS、MTU 或防火墙。BBR 不直接控制 HY2 的 QUIC。实际收益取决于线路、CPU、丢包和内存；需要用相同节点、时段和测试文件比较。恢复修改前快照可还原记录的运行值及项目专用文件。

## 小内存主机

`vps-tune` 预览，`vps-tune --apply` 应用。新装时自动执行。非容器主机内存不超过 1 GiB 时，为 Xray 和 HY2 设置 `GOMEMLIMIT=90MiB`，订阅 Caddy 为 `56MiB`。这些是软目标。系统日志默认限制为磁盘 96 MiB、运行时 24 MiB、最长 14 天，已有显式设置优先。启用 rsyslog 且 journald 保留记录时，抑制节点本地重复日志。

仅当没有现有交换配置、根文件系统为 ext4 或 XFS，且创建后仍有至少 1 GiB 可用时，才为 `/vpsdeploy.swapfile` 分配 512 MiB。交换文件和对应的 systemd swap 单元不随项目备份恢复。用 `swapon --show` 和 `journalctl --disk-usage` 复查。

## 默认 IP 证书

[Let's Encrypt 的 IP 证书](https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability/)有效期为 160 小时。排查客户端握手时可对照 [Mihomo TLS 配置](https://wiki.metacubex.one/config/proxies/tls/)。

首次安装用 acme.sh 的 `shortlived` 配置申请 Let's Encrypt IPv4 证书。保持公网 `80/TCP` 畅通，客户端通过 `8443/TCP` 获取订阅。`vps-ip-cert.timer` 每天检查两次。签发或验证失败时，`8080` 仍仅绑定回环。修复后重跑原安装命令，或在已安装 Caddy 的新版主机执行 `vps-ip-https --apply`。

```bash
systemctl list-timers vps-ip-cert.timer
journalctl -u vps-ip-cert.service -n 20 --no-pager
journalctl -u vps-sub --since "3 days ago" --no-pager
vps-manage check
```

新后端记录成功下载的来源 IP，省略私密路径。`127.0.0.1` 可能来自本机检查。多个设备可以共用出口，同一设备也能更换 IP。统计结果只代表下载来源，不能用来确定设备数或证明代理实际使用。备份中的 `/root/vps-ip-acme/` 包含账户和私钥，恢复后应检查证书与续期计时器。

## 可选 HTTPS

使用自有域名时，首次安装设置 `VPS_IP_HTTPS=0` 跳过 IP 证书。已有 HTTPS 配置需要先人工检查，不能直接覆盖。

1. 准备专用订阅域名，所有 A 记录只指向本 VPS；本自动流程要求该域名没有 AAAA 记录。使用直接 DNS 解析。
2. 放行 TCP 80 和 TCP 8443。80 用于证书签发和自动续期，8443 用于订阅；原有节点 443 不变。
3. 从 [Caddy 官方 Releases](https://github.com/caddyserver/caddy/releases) 选择稳定版本，通过菜单 7 安装，或使用下列命令。将占位符换成真实值。

```bash
vps-manage upgrade caddy --version YOUR_CADDY_VERSION
vps-manage upgrade caddy --version YOUR_CADDY_VERSION --apply
vps-manage https --domain sub.example.com --email admin@example.com
vps-manage https --domain sub.example.com --email admin@example.com --apply
```

命令只接受 `vX.Y.Z` 一类明确版本，不接受 `latest`。已有服务占用 80 / 8443、域名不匹配、缺少 Caddy 或旧订阅后端尚未迁移时，设置会停止。旧后端先执行上一节的 `update`。

使用独立的 `/etc/vps-sub-https/Caddyfile` 和 `vps-sub-https.service`，不会改写系统原有 `/etc/caddy/Caddyfile`。Caddy 使用 `vps-sub` 用户，证书数据存放在 `/var/lib/vps-sub-https/`。关闭 TLS-ALPN challenge，避免使用节点 TCP 443；HTTP-01 仍需公网 TCP 80。HTTPS 只开 HTTP/1.1、HTTP/2，不额外开放 UDP 8443。Caddy 日志输出关闭，避免记录私密请求路径。

证书签发可能需要约两分钟。程序通过回环地址验证正常证书链、域名和订阅正文，不跳过 TLS 验证。验证失败则尝试恢复旧 URL、后端监听和服务。验证通过后后端只监听 `127.0.0.1:8080`，外部只能使用新 HTTPS 地址。

```bash
cat /root/vps-nodes/subscription.txt
```

此命令显示私密地址。将客户端旧订阅替换为它，再收紧公网 8080。域名配置不能通过重复启用来覆盖；更换域名前先备份、审阅现有证书和配置。

## 指定版本升级与恢复

```bash
# 用官方 Release 中的版本替换 YOUR_VERSION
vps-manage upgrade xray --version YOUR_VERSION
vps-manage upgrade xray --version YOUR_VERSION --apply
vps-manage upgrade hysteria --version YOUR_VERSION --apply

# 先预览再恢复某个实际快照目录
vps-manage restore /root/vps-backups/YOUR_SNAPSHOT
vps-manage restore /root/vps-backups/YOUR_SNAPSHOT --apply
```

升级仅支持 x86_64 / aarch64 的明确稳定版。从对应官方 GitHub Release 获取匹配资产，校验 SHA256 后，只读取压缩包中预期的程序文件。没有自动追随 latest，也不重新运行整个安装器。备份旧程序，保留配置和凭据；程序版本验证、Xray 配置验证或原活跃服务的重启检查失败时尝试回滚。

恢复时先验证快照路径与摘要，再备份现状，按原权限恢复文件、服务状态和记录的网络值。预览会列出待移除的项目专用网络文件或失效订阅地址。若恢复到已启用 HTTPS 的状态，证书或订阅校验失败会触发回滚。恢复到签发前的仅本机模式后，可用 `vps-ip-https --apply` 重新启用 IP 证书。系统用户、依赖和交换文件需要另行管理。

官方参考包括[Xray Releases](https://github.com/XTLS/Xray-core/releases)、[Hysteria Releases](https://github.com/HyNetworks/hysteria/releases)、[Hysteria 性能指南](https://v2.hysteria.network/docs/advanced/Performance/)、[Caddy 自动 HTTPS](https://caddyserver.com/docs/automatic-https)。
