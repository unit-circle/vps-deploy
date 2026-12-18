# 一条订阅管理多台 VPS

**简体中文** | [English](multi-server.en.md) · [返回 README](../README.md)

## 先区分两件事

**部署节点**是在每台服务器安装代理程序。**发布订阅**是把客户端连接这些节点的参数集中到一个文件。一个订阅 URL 本身不能帮你创建另一台 VPS 或在它上面安装程序。

A、B、C 各部署两个节点。A 作为主订阅服务器，保留本机节点并导入 B、C 的快照。客户端导入 A 的 URL 后可以看到六个节点，代理流量直连所选节点。

| 服务器 | 本机协议 | 是否发布主订阅 |
|---|---|---|
| A | VLESS + HY2 | 是，最终含 A/B/C 六个节点 |
| B | VLESS + HY2 | 可有本机订阅，但客户端不必导入 |
| C | VLESS + HY2 | 可有本机订阅，但客户端不必导入 |

主订阅地址取决于 A 的 IP 或域名、端口和随机路径。换掉 A 的 IP 后，基于 IP 的旧链接不会自动跟随。计划迁移时可考虑[自有域名 HTTPS](maintenance.zh-CN.md#可选-https)。

## 1. 在 A、B 上分别部署

按 [README](../README.md#快速开始) 分别部署，使用各自的公网 IPv4。A 可命名 `Seoul`，B 可命名 `Tokyo`。两台都要放行实际 SSH 端口、`443/TCP` 和 `443/UDP`。默认 HTTPS 还需公网 `80/TCP` 签发和续期、`8443/TCP` 下载订阅。`127.0.0.1:8080` 只供本机访问。

若 B 只导出节点，可在首次安装时使用 `VPS_IP_HTTPS=0 bash /root/bootstrap-vps.sh B_PUBLIC_IPV4 "Tokyo"`，省去 B 的 80 和 8443。

聚合前在两台主机分别执行 `vps-manage check`。在客户端逐一选择 VLESS 和 HY2 发起实际请求。参见[双服务器排障实录](#8-evoxt-双服务器排障实录)。

## 2. 在 B 导出本机节点

在 B 上导出原生节点。

```bash
vps-nodes export /root/b-native.json
```

导出文件权限为 600，包含凭据。导出只含 B 的本机节点，即使 B 自己曾导入过 C，也不会把 C 再次嵌套导出。

目标路径必须尚不存在。再次导出时换一个文件名。

```bash
vps-nodes export /root/b-native-v2.json
```

## 3. 在 A 安全复制 B 的文件

在 **A 的 SSH 窗口**执行复制命令。

```bash
scp root@B_PUBLIC_IPV4:/root/b-native.json /root/b-native.json
chmod 600 /root/b-native.json
```

首次连接时先核对 B 的 SSH 主机指纹。使用自定义端口时加 `-P`，以下以 2222 为例。

```bash
scp -P 2222 root@B_PUBLIC_IPV4:/root/b-native.json /root/b-native.json
```

复制只需 SSH。若不允许服务器之间 SSH，可以通过自己的电脑分两次 `scp`，文件同样需要私密保存。

## 4. 在 A 导入并更新客户端

```bash
vps-nodes import tokyo /root/b-native.json
vps-nodes list
vps-nodes url
```

来源 ID 如 `tokyo` 必须以英文字母或数字开头，限 1–32 位英文字母、数字、下划线或短横线，不能叫 `local`。远程节点名自动添加 `[tokyo]` 前缀。

更新客户端中 **A 的订阅**，确认四个节点和 `Auto / local`、`Auto / tokyo` 两组。URL 保持不变，无需重启节点。每组只在同一来源的两个同主机节点之间切换，优先 HY2，失败时回退到 VLESS。按需检查间隔 60 秒，超时 4 秒。

`vps-nodes list` 只统计本机和导入的快照。`vps-nodes url` 会显示私密地址，请勿公开。

## 5. 导入 C、更新 B、移除 B

新增 C 时，先在 C 导出并复制到 A，再在 A 导入。

```bash
vps-nodes import singapore /root/c-native.json
```

更新 B 时，在 B 重新导出到新文件名，复制到 A 后使用**相同来源 ID** 导入。

```bash
vps-nodes import tokyo /root/b-native-v2.json
```

同名来源会整体替换。如果 B 重装或更换 IP 或密钥，需要手动更新快照。

要从 A 的订阅中移除 B，先检查 A 的自定义分组和规则是否仍引用 B，再执行移除命令。

```bash
vps-nodes remove tokyo
```

这只删除 A 保存的 `tokyo` 快照并重建订阅，不会卸载 B、关闭 B 或撤销 B 上的凭据。客户端需要更新订阅，已有连接也不一定立即结束。

需要重新发布时，可用当前原生节点和来源快照重建订阅。

```bash
vps-nodes rebuild
```

新版工具保留 A 的路由规则、自定义分组、与受管节点不同名的自定义节点，以及 `PROXY` 中仍可用的首选项。受管节点来自快照，远程分组和规则不会导入。避免用 `Auto / 来源ID` 命名自定义分组。

导入和重建会为快照中的 VLESS 补齐 `reality-opts.support-x25519mlkem768: true`，保留显式的 `false`。刷新订阅后分别验证两个协议，尤其是之前报 `REALITY authentication failed` 的节点。

## 6. 旧版脚本的迁移

先私密备份旧配置，确认 `/root/vps-nodes/.deploy-complete` 存在。已有 `/root/vps-nodes/local-nodes.json` 时跳过下面的提取步骤，从下方下载入口并预览配置迁移。旧版缺少此文件时，只有确认 `clash.yaml` 是未聚合的本机原始双节点配置，才可提取快照。

```bash
python3 <<'PY'
import json, os
from pathlib import Path
state = Path('/root/vps-nodes')
target = state / 'local-nodes.json'
if target.exists():
    raise SystemExit('local-nodes.json 已存在，不修改')
c = json.loads((state / 'clash.yaml').read_text())
nodes = c['proxies']
if len(nodes) != 2 or {n['type'] for n in nodes} != {'vless', 'hysteria2'}:
    raise SystemExit('不是预期的原始双节点配置，停止自动迁移')
if len({n['server'] for n in nodes}) != 1:
    raise SystemExit('两节点不属于同一地址，停止自动迁移')
fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as f:
    json.dump({'proxies': nodes}, f, ensure_ascii=False, indent=2)
print('本机节点快照已生成')
PY
```

更早的 `seoul-sub` 和 `/root/seoul-nodes/` 布局不适用以下步骤。对本项目已完成安装的主机，先下载新版入口并预览配置迁移。

```bash
curl --proto '=https' --tlsv1.2 -fL --retry 3 https://raw.githubusercontent.com/unit-circle/vps-deploy/main/bootstrap.sh -o /root/bootstrap-vps.sh && bash /root/bootstrap-vps.sh update
```

`update` 不替换已安装的工具。确认预览后，将 `bundle` 换成本次输出的“本地入口”所在目录，用同一提交备份、迁移并更新 A 的聚合工具。

```bash
bundle=/root/vps-deploy-XXXXXXXX
bash "$bundle/deploy-vps.sh" backup && \
  bash "$bundle/deploy-vps.sh" update --apply && \
  install -m 755 "$bundle/scripts/vps-nodes.py" /usr/local/sbin/vps-nodes && \
  vps-nodes rebuild && \
  bash "$bundle/deploy-vps.sh" check
```

原有订阅地址不变。旧 HTTP 地址不会自动升级到 HTTPS。更新客户端后逐个测试节点，详见[维护说明](maintenance.zh-CN.md)。

## 7. 备份与限制

- 每次导入/删除/重建前，修改涉及的旧文件会备份到 `/root/vps-nodes/backups/`。备份同样含凭据。
- 写入先暂存，再替换，保留已发布文件的用户组与权限。失败时尝试回滚已替换文件。断电或文件系统故障不能视为有数据库级事务保障。
- 无效 JSON、重复节点名、错误来源 ID 在发布前拒绝。只接受本项目的 VLESS Reality / HY2 JSON，单来源最多 200 个节点、聚合最多 1000 个。
- `links.txt` 仍只有本机两条 URI。多服务器聚合看 `clash.yaml` 与主订阅，不要误认为 URI 文件也会自动扩展。
- 快照需要手动更新。自动切换仅适用于同一来源的同主机协议对，跨主机切换需手动选择。
- A 不可用时无法下载新的主订阅。客户端缓存的节点配置通常仍可直接连接 B/C，取决于客户端行为。

## 8. Evoxt 双服务器排障实录

大阪和韩国各提供 VLESS 与 HY2，主订阅只发布四个节点的客户端配置。迁移已有面板订阅时，先在新订阅验证节点和分流，再让客户端切换。下载订阅、导入配置、连接节点和访问目标网站应分别验证。

| 现象 | 优先检查 |
|---|---|
| 订阅更新失败 | 确认客户端能访问主订阅的 HTTPS 地址并验证证书。核对响应内容是否为完整 Mihomo 配置。 |
| 客户端只显示 `COMPATIBLE` 或分组为空 | 核对订阅格式，以及代理提供者是否真的加载。迁移旧配置时，可在 `proxies` 中直接列出四个节点，并在 `proxy-groups` 中引用这些名称。刷新后核对节点名和数量。 |
| HY2 报 `authentication error` | 核对确实连到了目标服务器，以及订阅密码和运行服务所用的认证配置是否一致。旧导出和 `vps-nodes export` 都可能读到过期快照。后者读取的是本机节点快照，并不会查询运行中的 Hysteria 服务。 |
| HY2 握手超时 | 检查监听地址、UDP 端口、云防火墙、系统防火墙和手机网络到服务器的 UDP 路径。如果使用混淆，也要核对客户端和服务端设置。默认 VLESS 是 TCP 443，HY2 是 UDP 443，分别验证。 |
| HY2 报 `x509` | 核对证书有效期、客户端时钟、信任链及证书覆盖的名称或 IP。自签名部署保留已核对的证书指纹，并核对订阅转换是否保留 SNI、指纹和相关 TLS 字段。 |

两台机器当时都收到了 HY2 握手，随后拒绝了订阅中的旧密码。核对服务实际使用的配置，并用当前密码更新客户端快照后，两条 HY2 都完成了认证，并分别通过代理访问 Cloudflare 测试端点，返回 HTTP 204。最后重新下载主订阅，核对下载内容与本次发布一致。凭据轮换时，先对齐本机节点快照和服务配置，再用原来源 ID 重新导入。发布时保留私密备份，先校验暂存文件，再替换线上订阅。节点密码、真实订阅地址和带凭据的日志应只保存在私密位置。

### 8.1 用真实请求验证 HY2

在有权访问这两台服务器的测试机上，用原生 Hysteria 客户端分别测试节点。创建只有当前用户可读的测试配置，把占位值换成刚校验过的私密 HY2 URI，包含该部署原有的 TLS 参数。

```yaml
server: "REPLACE_WITH_PRIVATE_HY2_URI"
http:
  listen: "127.0.0.1:18990"
```

运行 `hysteria client -c /path/to/private-hy2-test.yaml`，在第二个终端用以下命令发起请求。

```bash
curl --noproxy '' --proxy http://127.0.0.1:18990 \
  --max-time 10 --silent --show-error --output /dev/null \
  --write-out 'HTTP %{http_code}\n' https://cp.cloudflare.com/generate_204
```

确认客户端连接成功、目标返回 `HTTP 204` 后，停止本次客户端，再换另一条节点。这样可以把订阅问题和 HY2 连接问题分开定位。参考 [Hysteria 2 客户端配置](https://v2.hysteria.network/docs/advanced/Full-Client-Config/)和[官方故障排查](https://v2.hysteria.network/docs/advanced/Troubleshooting/)。

### 8.2 客户端分流与手机验收

只有 `MATCH,PROXY` 时，规则模式下进入 Mihomo 的流量都会走 `PROXY` 分组。需要局域网和中国大陆直连时，可将以下规则按顺序加入主订阅，末尾保留兜底规则。仓库生成的文件使用 JSON 表示 YAML，编辑时保留原文件格式。

```yaml
mode: rule
rules:
  - GEOSITE,private,DIRECT
  - GEOIP,LAN,DIRECT,no-resolve
  - GEOSITE,cn,DIRECT
  - GEOIP,CN,DIRECT,no-resolve
  - MATCH,PROXY
```

使用自定义组名时，把末行的 `PROXY` 换成实际组名，例如 `Evoxt`。规则需要客户端有对应的 Geo 数据。本项目管理的订阅先备份并更新 `/root/vps-nodes/clash.yaml` 中的模式和规则，再运行 `vps-nodes rebuild`，由工具重新发布。可用 `mihomo -t -f /path/to/clash.yaml` 检查配置，再从客户端日志确认局域网和百度命中 `DIRECT`，Cloudflare 测试端点命中代理分组。规则匹配成功和请求成功是两项验收。参见 [Mihomo 路由规则](https://wiki.metacubex.one/en/config/rules/)。

手机在 FlClash 更新主订阅并选择「规则」模式，分别选择大阪、韩国 HY2。先单独用 Wi-Fi 测试，再关闭 Wi-Fi 用移动数据重复测试。每次记录节点、网络类型、时间及对应报错，便于区分认证、TLS 和 UDP 超时。这次服务器侧两条 HY2 已通过请求测试，Mihomo 日志已确认分流命中。手机端仍待实机验证，VLESS 的 TCP 端口问题也须单独排查。
