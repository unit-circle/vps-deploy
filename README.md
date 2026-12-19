# VPS Deploy

**简体中文** | [English](README.en.md)

为新安装的 Ubuntu / Debian VPS 部署 **VLESS Reality + Hysteria2**，生成 Clash / Mihomo 订阅，并通过菜单完成检查、备份、配置更新和指定版本升级。

新装默认使用 VPS 原生 IPv4 出口，自动调优网络，并用公网 IPv4 申请 HTTPS 订阅证书。无需购买域名。

### 双协议自动切换与可选维护

新订阅默认选中 `PROXY` 中的 `Auto / local`，优先 HY2，失败时回退到 VLESS。Mihomo 每 60 秒按需检查，超时为 4 秒。仍可手动选择节点。两个协议共享出口，已有连接可能需要重连。新版 `vps-nodes rebuild` 保留可用的首选项，并为同一来源、同一主机的一对 HY2 和 VLESS 创建 `Auto / 来源ID`。

Mihomo 订阅为 VLESS REALITY 补齐 `reality-opts.support-x25519mlkem768: true`，避免部分客户端出现 `REALITY authentication failed`。导入、重建和迁移时保留显式的 `false`。更新后请重新拉取订阅，分别选中两个节点发起真实请求。`vps-stability` 的 DNS 和监测功能仍需[手动启用](docs/stability.md)。

> 验证范围包括配置生成、订阅服务、重试和回滚。自动测试不在公网申请证书，也不替代新机安装和客户端验收。本项目由社区维护。

## 手机 Clash Meta 订阅

新部署启用 HTTPS 后，原订阅和独立的 `clash-meta.yaml` 同时可用。在**发布机**的私密 root 终端执行下面的命令取回手机链接。脚本先验证 HTTPS，再显示地址。手机端选择「配置 → ＋ → 从 URL 导入」。请勿分享终端里的完整链接。

```bash
curl --proto '=https' --tlsv1.2 -fsSL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh mobile-link
```

已有部署若尚未提供手机链接，请在节点机上下载新版入口，按下表选择一行。去掉 `--apply` 可以预览，执行后在发布机重新运行 `bash /root/bootstrap-vps.sh mobile-link`。

| 部署方式 | 节点机命令 | 更新范围 |
|---|---|---|
| 项目管理的 `vps-sub` | `bash /root/bootstrap-vps.sh update --apply` | 迁移配置并增加动态手机订阅，`upgrade` 也会补齐 |
| Hysteria 发布 YAML 和 Base64 | `bash /root/bootstrap-vps.sh legacy-upgrade --apply` | 升级程序并同步手机订阅。分机时加 `--publisher PUBLISHER_IPV4`，详见[旧版升级说明](docs/legacy-upgrade.zh-CN.md) |
| 独立 `seoul-sub` | `bash /root/bootstrap-vps.sh legacy-upgrade --apply` | 自动识别，只增加或核查手机 HTTPS 服务，保留原 `8080` 和两个节点的程序版本 |

手机配置保留节点、分组、规则和代理链，关闭局域网共享。动态订阅跟随原配置，Hysteria 静态订阅在每次升级时同步。重复执行沿用手机地址。独立 `seoul-sub` 需要系统 Python 3.10+、PyYAML、systemd、OpenSSL 和 curl。首次安装下载并校验 acme.sh，使用 `80/TCP` 验证公网 IPv4，`8443/TCP` 提供 HTTPS，每天检查两次续期。仅有旧链接摘要时会保留旧入口并增加可取回的地址。

仅回环监听的 `vps-sub` 需先启用 HTTPS，才会显示公网手机地址。导入后请分别手选 VLESS 和 HY2 实测。

## 快速开始

以 root 登录全新 VPS。先在云防火墙和主机防火墙放行实际 SSH 端口、`443/TCP`、`443/UDP`、`80/TCP` 和 `8443/TCP`。缺少基础工具时先执行

```bash
apt-get update && apt-get install -y curl ca-certificates python3 util-linux
```

将 `YOUR_PUBLIC_IPV4` 替换为服务器公网 IPv4，`Seoul` 可换成自己的节点名。一条命令安装双节点并生成订阅

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh YOUR_PUBLIC_IPV4 "Seoul"
```

入口从同一 Git 提交下载脚本并检查语法。新装固定 Xray `v26.11.9`、Hysteria `v2.14.1`、Caddy `v2.11.9` 和 acme.sh `3.1.8`，核对下载的安装器和程序的 SHA256。已有 Caddy 会复用。脚本适用于使用 systemd 的 x86_64 / aarch64 Ubuntu 22.04、24.04 和 Debian 12、13，建议使用 Ubuntu 24.04。

需要打开维护菜单时，不带参数运行

```bash
bash /root/bootstrap-vps.sh
```

安装完成后在 SSH 终端运行 `vps-nodes url` 查看私密地址。若两个节点已装好但 IP 证书签发失败，修复端口或网络后重跑同一条安装命令即可重试，原凭据保留。已有部署按下文维护步骤迁移。

## 菜单能做什么

| 选项 | 行为 |
|---|---|
| 新服务器安装 | 检查系统、IP、名称和端口，安装双协议，生成订阅并检查本机服务 |
| 状态和 Google 检查 | 查看服务、监听端口、IPv4 策略、权限、证书与原生 IPv4 HTTPS 连通 |
| 私密完整备份 | 备份本项目的配置、凭据、证书、辅助工具、服务配置和节点程序 |
| 配置更新 | 按需迁移 IPv4 出站，补齐订阅中的 REALITY 握手选项和旧版后端监听支持 |
| 网络调优 | 预览缓冲区上限；可选择内核已支持的 BBR |
| 自有域名 HTTPS | 为尚未配置 HTTPS 的部署启用域名证书及自动续期 |
| 指定版本升级 | 指定 Xray / Hysteria / Caddy 稳定版本，校验 SHA256 后替换单个程序 |
| 恢复备份 | 校验快照，先备份当前状态，再恢复同一主机的项目文件 |
| 显示私密订阅 | 显示包含凭据的订阅 URL |

配置更新、调优、HTTPS、版本升级和恢复默认先预览，菜单中输入 `APPLY` 才执行。失败时尝试恢复被修改的文件和原服务状态，并保留备份路径。备份只是本地文件创建，不要求 `--apply`。

## 加密与订阅

- VLESS 使用 Reality / Vision；配置中的 `decryption: none` 不表示 Reality 传输没有加密。
- Hysteria2 使用 TLS 和随机认证密码。无域名模式采用自签名证书，客户端必须保留证书 `fingerprint` / URI 的 `pinSHA256`，配套的 `skip-cert-verify` 不能单独作为认证保障。
- 节点服务使用专用用户、限制文件权限和 systemd 保护选项。检查命令会核对证书有效期、指纹和原生客户端凭据的一致性。
- 默认通过 `https://公网IPv4:8443/随机路径/clash.yaml` 下载。订阅后端仅监听 `127.0.0.1:8080`。证书、IP 和订阅正文校验通过后才保存地址。请妥善保管完整链接。

`80/TCP` 用于 Let's Encrypt HTTP-01 验证，续期时也要保持公网可达。`vps-ip-cert.timer` 每天检查两次。若希望只通过 SSH 获取 `/root/vps-nodes/clash.yaml`，首次安装时执行 `VPS_IP_HTTPS=0 bash /root/bootstrap-vps.sh YOUR_PUBLIC_IPV4 "Seoul"`。

要使用自己的域名，首次安装时也可设置 `VPS_IP_HTTPS=0`，然后按[维护说明](docs/maintenance.zh-CN.md#可选-https)安装 Caddy 和配置域名。已有 HTTPS 配置不会被覆盖。

## 网络与 Google

新生成的配置包含：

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

Xray 的策略作用于目标域名解析，没有 IPv4 结果时不会回退 IPv6；它不能把客户端直接传来的 IPv6 地址转换成 IPv4。Hysteria2 的 `"4"` 模式仅使用 IPv4。[Xray 官方说明](https://xtls.github.io/config/transports/sockopt.html)、[Hysteria2 官方说明](https://v2.hysteria.network/docs/advanced/Full-Server-Config/#customizing-direct-outbound)。

新装将 `net.core.rmem_max` 和 `net.core.wmem_max` 至少提高到 16 MiB，并在内核已列出 BBR 时启用它。BBR 只影响 TCP。脚本不修改 DNS、MTU、IPv6 或防火墙。小于等于 1 GiB 内存的非容器主机会额外限制日志占用、设置 Go 内存软目标，并在条件满足时创建 512 MiB 交换文件。详见[资源设置](docs/maintenance.zh-CN.md)和 [Hysteria2 性能说明](https://v2.hysteria.network/docs/advanced/Performance/)。

Google 检查分别测试域名 IPv4 解析及 Google、Accounts、Gstatic 的 HTTPS 响应。它检查的是 **VPS 原生出口**，客户端仍需分别选择 VLESS / HY2 测试代理请求。地区还可能受 IP 数据、设备位置和账户活动影响；脚本不伪造地区、不更换出口，也不保证 Gmail 入口或地区显示。[Google 的位置说明](https://support.google.com/websearch/answer/179386?hl=zh-Hans)。

## 必须放行的端口

| 协议 | 端口 | 用途 |
|---|---:|---|
| TCP | 实际 SSH 端口，常见为 22 | 远程登录 |
| TCP | 443 | VLESS Reality |
| UDP | 443 | Hysteria2 |
| TCP | 80 | IP 证书签发及续期，允许公网访问 |
| TCP | 8443 | HTTPS 订阅，可限制为下载客户端的来源 IP |
| TCP | 8080 | 仅回环后端，无需公网放行 |

云防火墙和 UFW 同时启用时，先在两层放行所需端口。仅使用 SSH 导入时可省略 80 和 8443。

## 部署后的使用与维护

在 Clash Verge / Mihomo 中添加订阅，选择 `PROXY` 分组，分别测试 VLESS 和 HY2。TUN 不是首次测试的必要条件。

新安装的服务器可直接执行：

```bash
vps-manage check --google
vps-manage backup
vps-manage update
vps-manage network
```

配置更新和网络调优默认仅预览，不会重启服务。真正执行时使用菜单确认，或按[维护说明](docs/maintenance.zh-CN.md)追加 `--apply`。不提供无版本号的自动升级；升级单个程序前先阅读对应官方 Release 说明。

旧部署先下载最新版 `bootstrap.sh`，不加 IP 执行 `bash /root/bootstrap-vps.sh update` 预览，再执行 `bash /root/bootstrap-vps.sh update --apply` 备份并迁移。已有订阅 URL 保持不变。聚合主机还应按[聚合教程](docs/multi-server.zh-CN.md)更新 `vps-nodes` 工具，以便以后重建时沿用兼容设置。

## 旧版 Hysteria 双订阅一键升级

仅适用于 Hysteria 在 `8443/TCP` 直接通过 HTTPS 发布 `/etc/hysteria/sub/` 下的 YAML 和 Base64 两份订阅。新版 `vps-manage` 部署请使用上方维护流程。先核对[升级前提和回滚步骤](docs/legacy-upgrade.zh-CN.md)，节点机和发布机均需 Python 3.10+ 和 PyYAML。

在聚合订阅发布机上以 root 执行，脚本自动识别公网 IPv4。每次只升级当前主机。

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh legacy-upgrade --apply
```

若节点机和发布机分开，在节点机上核验并信任发布机的 SSH 主机密钥，确认可登录后，将 `PUBLISHER_IPV4` 换成发布机地址。脚本通过 SSH 同步该节点的订阅条目。

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh legacy-upgrade --publisher PUBLISHER_IPV4 --apply
```

若节点已换 IP 且知道旧地址，可追加 `--previous-ip OLD_IPV4`。省略 `--apply` 可只读预览。

## 多台服务器，一个订阅

每台服务器先独立部署。B 导出自己的两个节点，在 A 导入：

```bash
# B
vps-nodes export /root/b-native.json

# A，替换 B_PUBLIC_IPV4
scp root@B_PUBLIC_IPV4:/root/b-native.json /root/b-native.json
vps-nodes import tokyo /root/b-native.json
vps-nodes list
```

更新 A 的订阅即可看到四个节点。相同来源 ID 再次导入会替换快照。聚合只合并客户端配置，不中转流量、不叠加带宽、不定时同步远程节点。导出文件包含凭据。详见[聚合教程](docs/multi-server.zh-CN.md)。

## 文件与恢复边界

| 路径 | 内容 |
|---|---|
| `/root/vps-nodes/subscription.txt` | 验证通过的私密订阅地址，仅 SSH 模式下无此文件 |
| `/root/vps-nodes/local-nodes.json` | 本机原生节点 |
| `/root/vps-nodes/clash.yaml` | 合并后的客户端配置 |
| `/root/vps-nodes/deployment.json` | 初次部署版本及最近受控升级记录 |
| `/usr/local/etc/xray/config.json` | Xray 服务端配置 |
| `/etc/hysteria/` | HY2 配置、证书与私钥 |
| `/etc/vps-sub/` | 订阅设置与发布内容 |
| `/etc/vps-sub-https/`、`/root/vps-ip-acme/` | Caddy 配置、IP 证书和私密签发状态 |
| `/etc/sysctl.d/90-vps-deploy.conf` | 本项目的网络调优 |
| `/root/vps-backups/` | 本机维护快照，含凭据和程序 |
| `/root/vps-nodes/backups/` | 聚合工具的变更备份 |

项目的 `.yaml` 文件实际为 JSON，不需要额外 YAML 依赖。维护工具不会自动重写任意第三方 YAML。

本机快照仅供 root 读取，未加密，可能占用数十至数百 MiB。恢复仅适用于同一已部署主机，会恢复保存的文件和网络参数。若快照中没有项目调优文件，或仅限本机访问且没有订阅地址，恢复会移除对应的调优文件或失效链接。先检查预览。系统用户、依赖和交换文件需另行管理。外传备份前请加密。

## 文档与检查

- [Evoxt 从购买到客户端连接](docs/evoxt.zh-CN.md)
- [维护、HTTPS、升级与恢复](docs/maintenance.zh-CN.md)
- [多服务器聚合](docs/multi-server.zh-CN.md)

```bash
bash -n bootstrap.sh
bash -n deploy-vps.sh
python3 -m unittest discover -s tests -v
```

Windows 可用 `python -X utf8 -m unittest discover -s tests -v`；测试会使用 Git for Windows 的 Bash / OpenSSL，并跳过 Linux 权限和聚合锁测试。GitHub Actions 提供 Ubuntu 22.04 / 24.04 检查。单元测试不安装服务、不下载节点程序、不连接现有 VPS，也不替代实机验收。

## Evoxt 优惠信息

优惠码和推广链接待维护者提供；如包含返佣会注明。实际优惠、套餐和有效期以厂商结算页面为准，不影响脚本功能。

维护版本为 2026-12-19。切勿提交真实节点、密码、私钥或订阅地址。
