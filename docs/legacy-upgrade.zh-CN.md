# 旧版 Hysteria 双订阅升级

新版会自动增加手机 Clash Meta 静态订阅。下文的双文件检查针对原来两份订阅。保留生成的手机目录及 `/root/vps-backups/legacy-mobile/mobile.json` 私有记录，供下次同步使用。确认发布端禁止匿名列目录。升级后在发布机用新版 `bash /root/bootstrap-vps.sh mobile-link` 取回地址。旧版脚本可能无法识别新增目录。

独立 `seoul-sub` 会进入[手机订阅迁移](../README.md#手机-clash-meta-订阅)，不执行下文的程序升级。

[English](legacy-upgrade.en.md) · [返回首页](../README.md)

**每次只升级运行命令的节点。** 适用于 Hysteria 在 `8443/TCP` 直接提供两份 HTTPS 订阅的旧部署。若使用 Caddy 和 `vps-sub`，请看[维护指南](maintenance.zh-CN.md)。

## 运行前核对

- **节点机**使用 `x86_64` 或 `aarch64` 架构，运行 Linux 和 systemd。以 root 执行，需有 `curl`、系统 CA、OpenSSL、`ip`、`ss`、`sysctl` 和 `systemd-run`。两台机器都需安装 Python 3.10+ 和 PyYAML，可用 `python3 -I -c 'import yaml'` 检查导入。
- **节点配置**应为 `/usr/local/etc/xray/config.json` 和 `/etc/hysteria/config.yaml`。`xray.service` 在 `443/TCP` 提供单用户 VLESS REALITY Vision，`hysteria-server.service` 在 `443/UDP` 使用密码认证。两者都应已运行，程序是 `/usr/local/bin/` 下 root 所有的普通文件，无文件能力。HY2 需使用受信任且覆盖节点公网 IPv4 的证书，剩余有效期至少 30 分钟。
- **发布机**的 `/etc/hysteria/sub/` 下应恰有两个非空普通文件，每个最多 1 MiB，由 root 所有，权限如 `0600` 或 `0640`，无额外硬链接、ACL 或扩展属性。允许空文件。一份是 Clash YAML 或 JSON，另一份是 Base64 编码的 URI 列表。每份中目标节点的 VLESS 和 HY2 条目都应各有一条。通过 `127.0.0.1:8443` 获取的正文必须与原文件一致，证书需覆盖发布机公网 IPv4。
- 发布机需有 `curl`、系统 CA、`/usr/local/bin/xray` 和 `/usr/local/bin/hysteria`，能通过目标节点访问 Cloudflare 并以节点公网 IPv4 出站。同机模式也要能从本机连接自己的公网地址。升级时暂停其他订阅编辑，给节点重启留出短暂中断时间。

## 在节点机上选择一条命令

建议先去掉末尾的 `--apply` 预览。引导脚本会下载代码并显示提交版本。预览会检查运行状态、订阅与证书，列出目标版本、系统调整和待修改文件数，不改线上配置。确认后用含 `--apply` 的命令执行。要复用已核对的版本，可在预览输出的本地 `deploy-vps.sh` 路径上执行相同的 `legacy-upgrade` 参数。

### 节点与发布机是同一台

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh legacy-upgrade --apply
```

### 节点与发布机分开

将 `PUBLISHER_IPV4` 换成发布机公网 IPv4。先在节点机上通过可信渠道核验并保存发布机的 SSH 主机密钥，确认能以 root 登录。SSH 默认使用端口 22，自定义端口可加 `--publisher-port 2222`。

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh legacy-upgrade --publisher PUBLISHER_IPV4 --apply
```

分机模式在发布机以 root 运行临时助手，仅同步当前节点条目并做验证。即使预览也会通过 SSH 传送该节点的 UUID、REALITY 公开参数和 HY2 密码的 SHA256 摘要。仅连接可信发布机。REALITY 私钥留在节点机，其他节点的订阅凭据留在发布机。

如果本机有多个公网 IPv4，用 `--ip NODE_IPV4` 指定已分配的地址。仅在确认节点换过地址时加 `--previous-ip OLD_IPV4`，允许两份订阅分别匹配旧地址或新地址。该参数不会为发布机旧地址设置转发。以下示例在下载过入口脚本后预览分机迁移。

```bash
bash /root/bootstrap-vps.sh legacy-upgrade --ip NODE_IPV4 --publisher PUBLISHER_IPV4 --publisher-port 2222 --previous-ip OLD_IPV4
```

## 执行与验收

1. 保留现有订阅文件名和 URL、分组、规则及 `dialer-proxy`。目标 VLESS 的过期 UUID 与服务端对齐，补齐缺失的 `reality-opts.support-x25519mlkem768: true`，保留显式 `false`。遇到重复节点、REALITY 身份或 HY2 密码不符、禁用证书校验、混淆或不支持的格式会停止。脚本不轮换认证信息、不重签证书。
2. 按需把收发缓冲区上限提高至至少 16 MiB，内核已提供 BBR 时启用。HY2 当前为 `Restart=no` 时可补充失败重启策略。仅在标准本地日志配置中确认重复记录后才抑制对应的 rsyslog 副本并重启 rsyslog。
3. 目标版本为 Xray `26.11.9` 和 Hysteria `2.14.1`。下载后校验 SHA256，拒绝降级，只依次重启更换了程序的服务。若 HY2 同时负责发布，重启期间订阅下载也会短暂中断。
4. 发布机用两个独立原生客户端分别验证 HTTP 204 和出口 IPv4，并经回环 HTTPS 核对两份订阅。成功后在实际客户端用原 URL 刷新，分别手选 VLESS 和 HY2 访问 HTTPS 并核对出口，再验证常用的代理链。自动测试未覆盖公网下载路径、手机网络和客户端分流规则。

## 备份与回退

- 节点机的 `/root/vps-backups/legacy-node-*` 保存配置副本，按需包含 `runtime/` 下的新旧程序及 `legacy-host.json` 中的系统调整。发布机仅在订阅有变动时将两份原文件备份到 `/root/vps-backups/legacy-sub-*`。备份含凭据，保留在各自主机的私密目录。
- 正常失败会尝试还原已替换的程序和本次系统调整。发布机在提交前收到中断或会话结束时尝试还原已改的订阅。首次更换程序前启用的 10 分钟 systemd 临时计时器只保护未提交的程序替换，无法恢复订阅或系统设置。
- 若连接中断或提示手动恢复，先检查两台机器的实际状态和对应备份。核对 `runtime/state.json`、服务与 443 监听、系统调整和两份 HTTPS 正文，仅恢复确认仍需回退的项，保留原文件权限，再分别测试。跨机提交可能只完成一侧。配置副本供核查，避免覆盖已续期证书或现有账户。这些目录不适用 `vps-manage restore`。
