# Evoxt 从零部署指南

**简体中文** | [English](evoxt.en.md) · [返回 README](../README.md)

本指南以 **Windows 电脑 + Evoxt 新 VPS + Ubuntu 24.04** 为例。已有网站、面板或节点的服务器请先查阅[维护说明](maintenance.zh-CN.md)。将 `YOUR_PUBLIC_IPV4` 换成 VPS 的公网 IPv4。

## 1. 先理解几个词

| 名词 | 含义 |
|---|---|
| VPS | 一台远程 Linux 服务器 |
| SSH | 电脑连接并操作远程服务器的方式 |
| root | Linux 管理员账号 |
| 节点 | 客户端连接服务器所用的一组地址、协议和凭据 |
| 订阅 | 一个下载客户端配置的地址，可以包含很多节点 |
| 主订阅服务器 A | 收集各服务器节点并提供统一订阅的机器 |

一个 VPS 生成两种协议节点，仍然是同一台服务器和同一条线路。多买一台 VPS 才会增加一个独立服务器出口。

## 2. 注册并创建 Evoxt VPS

1. 打开 [Evoxt 官网](https://evoxt.com/)，自行注册、登录。
2. 进入控制台的部署页面，选择区域与套餐。区域名称不能保证你所在网络到它的延迟。先参考测试 IP 或厂商支持信息。
3. 操作系统选择 **Ubuntu 24.04**，不要选 Windows 或预装面板镜像。
4. 设置便于区分的主机名，例如 `proxy-tokyo-01`。保存 SSH 密钥或控制台给出的登录信息。
5. 确认套餐、计费周期和结算金额。如有优惠码，提交订单前核对是否真正生效。
6. 完成购买，等待实例变为 Online / Running，再记录公网 IPv4、SSH 用户名和实际 SSH 端口。

优惠码与推广链接目前**尚未提供**，不需要为了使用脚本填写它们。不要在 GitHub Issue、截图或聊天中公开 root 密码、SSH 私钥。

控制台布局可能变化，详细入口以 [Evoxt 官方创建指南](https://evoxt.com/guides/how-to-deploy-a-evoxt-vm-with-10-simple-steps/) 为准。本文不保证某款套餐当前的价格和库存。

## 3. 设置 Evoxt 云防火墙

进入对应 VPS 的管理页面，找到 Firewall。启用前先确认 SSH 规则和控制台/VNC 备用访问方式。Evoxt 官方文档说明，启用云防火墙后其他入站协议默认被阻止，并为 Linux 默认添加 TCP 22 管理规则。**如果改过 SSH 端口，必须手动放行实际端口**。

新装默认需要以下入站规则。

| 动作 | 协议 | 目标端口 | 来源建议 |
|---|---|---:|---|
| Allow / Accept | TCP | 实际 SSH 端口，通常 22 | 自己的公网 IP。不固定时按实际需求设置 |
| Allow / Accept | TCP | 443 | `0.0.0.0/0` 或客户端来源 IP |
| Allow / Accept | UDP | 443 | `0.0.0.0/0` 或客户端来源 IP |
| Allow / Accept | TCP | 80 | `0.0.0.0/0`，供 Let's Encrypt 签发和续期 |
| Allow / Accept | TCP | 8443 | `0.0.0.0/0` 或下载 HTTPS 订阅的来源 IP |

分别放行 TCP 和 UDP 443，保持正常出站访问。订阅后端仅监听 `127.0.0.1:8080`，不要向公网开放。只通过 SSH 导入时，可省略 80 和 8443，并在第 6 步关闭 IP HTTPS。

云防火墙和 UFW 都要检查，详见 [Evoxt 官方防火墙指南](https://evoxt.com/evoxt/evoxt-firewall-guide/)。

## 4. 从 Windows 登录服务器

在开始菜单打开 **PowerShell**，用 SSH 登录。

```powershell
ssh root@YOUR_PUBLIC_IPV4
```

自定义 SSH 端口时加 `-p`，以下以 2222 为例。

```powershell
ssh -p 2222 root@YOUR_PUBLIC_IPV4
```

首次连接出现主机指纹提示时，与可信控制台信息核对后接受。输入密码时屏幕不显示字符是正常的，输入完成按回车。不要把提示符 `PS C:\...>` 或 `root@...:~#` 一起复制进命令。

看到 `root@主机名:~#` 后，在该 SSH 窗口运行后续 Bash 命令。非 root 用户需先执行 `sudo -i`。

检查系统并安装基础工具。

```bash
cat /etc/os-release
apt-get update && apt-get install -y curl ca-certificates python3 util-linux
```

## 5. 部署前检查 Ubuntu UFW

如果已启用 UFW，先添加缺少的放行规则。以下示例供新启用 UFW 时使用。保持当前 SSH 连接，把 22 改成实际 SSH 端口。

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

确认提示时输入 `y`。另开一个 PowerShell 窗口测试 SSH 仍可登录，再关闭原连接。不要为了测试节点直接关闭所有防火墙。

## 6. 下载与部署

先确认 TCP 80 和 8443 空闲。用 `Tokyo` 或 `Seoul` 标记节点，填写 VPS 的公网 IPv4 后执行安装命令。

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh YOUR_PUBLIC_IPV4 "Tokyo"
```

如需先阅读脚本或只通过 SSH 导入，改用以下分步操作。在 `less` 中按 `q` 返回。

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh
less /root/bootstrap-vps.sh
VPS_IP_HTTPS=0 bash /root/bootstrap-vps.sh YOUR_PUBLIC_IPV4 "Tokyo"
```

分步示例的最后一行只生成本地配置，不提供公网订阅地址。需要默认 IP HTTPS 时去掉 `VPS_IP_HTTPS=0`。

入口从同一 Git 提交下载项目脚本并检查语法。新装固定 Xray `v26.11.9`、Hysteria `v2.14.1`、Caddy `v2.11.9` 和 acme.sh `3.1.8`，校验下载程序的 SHA256。已有 Caddy 会复用。请等待最终检查完成。

脚本调整收发缓冲区，在内核支持时启用 BBR。内存不超过 1 GiB 的非容器主机还会限制日志和 Go 内存占用，满足条件时增加 512 MiB 交换文件。详见[维护说明](maintenance.zh-CN.md)。

## 7. 检查成功并取出订阅

```bash
vps-manage check --google
systemctl is-active xray hysteria-server vps-sub vps-sub-https vps-ip-cert.timer
ss -lntp 'sport = :443'
ss -lnup 'sport = :443'
vps-nodes url
```

默认模式应有五行 `active`，Xray 监听 TCP 443，Hysteria 监听 UDP 443。`--google` 测试 VPS 原生 IPv4 出口。脚本核验证书、IP 和订阅正文后才保存 HTTPS 地址，最后一条命令会显示私密链接。

仅 SSH 模式只需检查前三个服务，跳过 `vps-nodes url`。在 Windows PowerShell 下载配置后，导入本地文件。

```powershell
scp root@YOUR_PUBLIC_IPV4:/root/vps-nodes/clash.yaml "$env:USERPROFILE\Desktop\vps-clash.yaml"
```

自定义 SSH 端口时，`scp` 使用大写 `-P`，例如 `scp -P 2222 ...`。下载到本地的文件同样含凭据。

## 8. 在 Clash Verge / Mihomo 客户端使用

1. 从你信任的客户端官方发行页安装支持 VLESS Reality 和 Hysteria2 的 Mihomo 客户端。旧版不支持这些协议的 Clash 不能直接使用。
2. 打开“订阅 / Profiles”，添加 HTTPS 订阅并粘贴完整地址，或导入刚下载的本地配置。
3. 启用配置。在 `PROXY` 中，新订阅默认选中 `Auto / local`，优先 HY2，失败时回退到 VLESS。按需检查间隔为 60 秒，超时为 4 秒。
4. 打开系统代理。首次测试无需启用 TUN。
5. 手动选择 `Tokyo-VLESS` 和 `Tokyo-HY2`，每次都用浏览器发起新请求，并核对客户端连接记录。
6. 测试完成后可切回 `Auto / local`。切换时已有连接可能需要重连。

默认配置不内置国内直连规则。选择 `DIRECT` 会直连。客户端的程序接管范围由系统代理或 TUN 决定。若其他软件手动设置了旧的代理端口，需要自行同步，配置的本地端口是 7890。

## 9. 添加第二、第三台 VPS

每台新机器分别部署，节点名称建议不同。在其中一台选择主订阅，按[多服务器教程](multi-server.zh-CN.md)导入其他机器的导出文件。以后客户端只保留主订阅即可，不需要在每台 VPS 上安装 3X-UI。

## 排错与部署经验

核对当前状态和最近 60 行日志，分享前遮盖私密信息。

```bash
systemctl status xray hysteria-server vps-sub vps-sub-https vps-ip-cert.timer --no-pager -l
journalctl -u xray -u hysteria-server -u vps-sub -u vps-sub-https -u vps-ip-cert -n 60 --no-pager
ss -lntup | grep -E ':(80|443|8080|8443)\b'
```

| 现象 | 判断与处理 |
|---|---|
| `unknown option -- -` | 曾因上游移除 `-u` 参数出现。当前入口已移除，核对是否下载了最新版和实际执行的文件路径 |
| HY2 `200/CHDIR` | 进入工作目录失败。本版使用 `/var/lib/vps-hy` 与对应 StateDirectory，查看 systemd 实际配置，不要改成 root 运行来掩盖问题 |
| `permission denied` | 检查日志具体文件路径和服务用户。不要把密钥权限一律改成 777 |
| 无法解析密钥输出 | 上游输出格式可能变化。本版兼容四种已知公钥字段，不要公开 `xray x25519` 原始输出 |
| 发现已有配置 | 脚本主动停止避免覆盖。先备份并判断是正常部署还是安装残留，不要直接删除目录 |
| 本机验证通过，客户端超时 | 检查云防火墙、UFW、IP、客户端支持情况和实际握手日志 |
| VLESS 报 `REALITY authentication failed` | 检查 TCP 443，更新订阅并核对 `reality-opts.support-x25519mlkem768`。新版默认补齐 `true`，保留显式的 `false`。再检查公钥、SNI、short-id 和客户端版本 |
| VLESS 可用，HY2 不可用 | 检查 UDP 443、HY2 服务状态以及客户端证书指纹是否完整 |
| 两个节点已安装，IP 证书签发失败 | 检查 TCP 80 是否空闲且公网可达，核对 8443 和 ACME 报错。修复后重跑同一条安装命令，重试待完成步骤并保留原凭据 |
| HTTPS 订阅下载失败 | 检查 TCP 8443、证书、`vps-sub-https` 和 `vps-sub`。`vps-ip-cert.timer` 每天检查两次，续期仍需公网 TCP 80 |
| 换区域后延迟不同 | 同厂商、同国家也可能路由不同。先比较基础网络，重装脚本无法保证降低延迟 |

在 Windows 测试 TCP 连接。

```powershell
Test-NetConnection YOUR_PUBLIC_IPV4 -Port 443
Test-NetConnection YOUR_PUBLIC_IPV4 -Port 8443
```

这不是 UDP 测试。不要把旧日志中的错误当成当前状态。结合时间戳判断。

## 10. 后续维护

- 服务默认开机自启。正常重启服务器后不需要重新部署。
- 修改现有 IP 或服务凭据时，需要同步客户端配置和导入到主服务器的快照，本版没有自动换 IP 命令。
- 通过维护菜单指定稳定版本升级，并校验 SHA256、备份与检查。不要盲目追随 latest，失败时检查回滚结果。
- 旧部署按[迁移步骤](multi-server.zh-CN.md#6-旧版脚本的迁移)更新配置与聚合工具，保留原订阅地址。需要自有域名时参阅[可选 HTTPS](maintenance.zh-CN.md#可选-https)。
- 备份配置时务必包含证书、私钥、节点凭据和订阅设置，并保存到私密加密位置。单独备份 README 无法恢复节点。

文档更新于 2026-12-19。自动测试不覆盖公网证书签发及客户端实机验收。
