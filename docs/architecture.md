# 架构与设计说明（redaili · 熱代理）

## 1. 分层

```
订阅层   sources.txt 里的 Clash YAML 源（多源，无信任）
   ↓    build_pool.py（redaili/pool.py）：并发抓取、重试、过滤信息伪节点/不支持协议、指纹去重（除 name 外 sha256）、同名加后缀
池层     generated/pool.yaml：4070 量级候选节点（含凭据，本地私有）
   ↓    rank_pool.py（redaili/mihomo.py + ranking.py）：临时 mihomo 实例 + 探针
排名层   分数 = 吞吐 KB/s × 出口质量权重
         clean（非 proxy 非 hosting）= 1.0
         hosting = 0.75
         proxy = 0.55
         候选选择：上次排名前 1/3 + 延迟最快一半 + 固定种子随机采样
         AUTO 名单：按分数降序，每个出口 IP 最多 --per-ip（默认 2）个
配置层   generated/smart-profile.yaml（redaili/profile.py）：节点 + 4 组 + 52 条规则
   ↓    apply_profile.py：备份旧 profile → 原子替换 → 命名管道 PUT /configs?force=true 重载
控制层   Clash Verge Rev：profile 切换、系统代理、开机自启、UI
内核层   verge-mihomo：mixed 127.0.0.1:7897、规则、fallback 健康检查
   ↓
应用层   浏览器/桌面应用（WinINET 系统代理）；CLI 需显式 --proxy / HTTP_PROXY
刷新层   scripts/refresh.py：build_pool → rank_pool → apply_profile → verify.ps1 一条命令
```

## 2. 为什么是 fallback 而不是 url-test

mihomo 的 `fallback` 语义（官方文档）：当前节点超时，才按 `proxies` 顺序选第一个可用节点。`url-test` 则是按延迟最低节点自动切换，带 `tolerance`（ms，切换容忍）。

本机 2026-12-20 的实测决定了选 fallback：

- 用 `chatgpt.com/robots.txt` 做 `url-test` 选出的节点，小 GET 200，但 Codex 的 2.2MB 请求体在 40–90 万字节处被掐断（`stream disconnected`）。延迟探针只证明 TCP/TLS 短请求能通，不证明持续上传能通。
- 改 `fallback` + 按「1MB 吞吐 × 出口质量」排好序后，6 个 Codex 实例 150 秒内错误 0。吞吐探针地址用 speed.cloudflare.com（1MB），失败再试 cachefly；proof.ovh.net 在 2026-12-23 经代理 TLS 握手失败，已弃用。
- 免费节点的延迟每秒都抖，`url-test` 换节点的代价是出口 IP 变化 → ChatGPT/Cloudflare 风控、会话断流。fallback 只在当前节点不健康时换。

`AUTO` 与 `AUTO-GPT` 同顺序、同节点，是有意的：减少多出口 IP 带来的风控；OpenAI 规则仍单独分到 `AUTO-GPT`，便于以后把某个组换成别的候选池而不影响 X/媒体。

## 3. 参数表

| 参数 | 值 | 来源 / 原因 |
|---|---|---|
| 组类型 | `fallback` | 稳定出口优先；见上 |
| `url` | `https://chatgpt.com/robots.txt` | 能拿到 200 = 出口可访问 OpenAI（这同时也覆盖 X/Google 等大站） |
| `expected-status` | `200` | mihomo 默认 `*`，403 也算健康 → Cloudflare 拦截出口会被选中 |
| `interval` | `120` s | 免费节点波动快 |
| `timeout` | `3000` ms | 免费节点常规上限；超过 3s 的节点宁可不用 |
| `lazy` | `false` | 组没被选中时也持续检查；当前组默认在 PROXY 第一项，保持常测 |
| `tcp-concurrent` | `true` | 并行 TCP 握手，健康检查和首字节更快 |
| `unified-delay` | `true` | 统一各协议延迟统计口径 |
| `mixed-port` | `7897` | 本机 Clash Verge 默认，见 `verge.yaml` 的 `verge_mixed_port` |
| `allow-lan` | `false` | 只接受本机流量 |

`rank_pool.py` 的默认探针参数：`--latency-ms 2500`、`--delay-workers 48`、`--max-probes 80`、`--min-kbps 20`、`--auto-count 43`、`--per-ip 2`、`--speed-repeats 1`、`--seed 42`。延迟阶段对全池每个节点并发调用 mihomo 单节点 delay API（不依赖 group delay，后者对大批量组会 504）；候选选择 = 上次 report 里排名靠前的 1/3（增量复测）+ 延迟最快的一半 + 固定种子随机采样补满 `--max-probes`；`--speed-repeats N` 对每个节点测 N 次取最差样本；AUTO 名单按出口 IP 去重（每 IP 最多 `--per-ip` 个，不足按分数补）。

## 4. 规则顺序

1. **私有/本地直连**（必须最前）：`IP-CIDR,127.0.0.0/8 / 10/8 / 172.16/12 / 192.168/16 / 100.64/10, DIRECT,no-resolve`；`DOMAIN-SUFFIX,local,DIRECT`；`DOMAIN-SUFFIX,localhost,DIRECT`。
   为什么：内网请求不该走代理，也不该为了做 GEOIP 判定去解析代理链；放在后面会被个人域名规则抢先。
2. 测速专用：`proof.ovh.net`、`ipify.org` → `TEST`（只影响这两个测速域）。
3. OpenAI 六域名 → `AUTO-GPT`：`chatgpt.com openai.com oaistatic.com oaiusercontent.com chat.com sora.com`。
4. X 七域名 → `AUTO`：`x.com twitter.com twimg.com t.co twitter.co twttr.com x.ai`。
5. 媒体/Google 11 域名、GitHub 6 域名 → `AUTO`。
6. `GEOSITE`：`OPENAI→AUTO-GPT`；`GOOGLE / YOUTUBE / GITHUB / TWITTER / TELEGRAM / DISCORD / REDDIT / CLOUDFLARE / CATEGORY-DEV → AUTO`。
7. `GEOSITE,cn,DIRECT`。
8. 留给 profile 的尾部：`GEOIP,CN,DIRECT`、`MATCH,PROXY`。

`Script.js` 与 `config/smart-profile.template.yaml` 规则完全同序（52 条），`Script.js` 的 `seen` 去重保证重复跑不会叠规则。

## 5. 测速实例与生产隔离

`rank_pool.py` 在 `tempfile.mkdtemp()` 里写最小配置（只有 `proxies` + 一个 `TEST` select 组 + `MATCH,TEST`），用 `--port 17897`（mixed）和 `--ctrl-port 17898`（controller）启动 mihomo；**不读取、不修改** Clash Verge 的配置，也不调用它的 API。mihomo 的 stdout/stderr 写到临时目录的 `mihomo.log`（不读 PIPE，避免子进程写满阻塞）。结束后 terminate 并删除临时目录（`--keep-temp` 保留以便排查）。

注意：临时 mihomo 直连节点服务器（和 Clash Verge 一样），本地网络可达即可；如果节点需要域名解析，使用系统 DNS。

## 6. 已知局限

- 免费池约 1% 可用、吞吐上限约 230 KB/s（2026-12-20 快照）；视频/大文件仍会卡，路由优化不能变出带宽。
- 分数是 1MB 探针的快照（`--speed-repeats` 取最差可降低偶发高峰）；订阅源节点每天在变，必须定期重跑（建议每周或节点大面积失效时）。
- mihomo 的整组 delay API 对几千节点（甚至 50 节点一批）会 504，所以延迟阶段只能逐节点并发；全池 4070 节点 48 worker 约 4-5 分钟。
- AUTO 名单有出口 IP 上限（默认每 IP 2 个），去重后不足 `--auto-count` 时按分数回填；想看全部可用节点看 `generated/smart-profile-report.json`。
- `AUTO-GPT` 健康检查用 robots.txt 只能说明可访问 OpenAI；不能证明账号不被风控。
- `lazy: false` + 120s 会对 43 个候选做健康检查，免费节点环境里这是有意用流量换及时切换；如想省，把 interval 调到 300 并自行承担切换延迟。
- 可选 DNS 配置在系统代理模式下只影响 mihomo 自身解析；TUN 模式才会接管应用的 DNS。
- `rank_pool.py` 依赖 curl 和 mihomo 可执行文件；不同平台路径不同，用 `--mihomo` 指定。

## 7. 验证清单（每次改动后）

1. `python -m unittest discover -s tests -v` 全绿。
2. `mihomo -t -f config/smart-profile.template.yaml` 语法通过。
3. 导入生成 profile 后看 `clash-verge.yaml`：`AUTO`/`AUTO-GPT` 为 fallback、`expected-status: "200"`、`lazy: false`；规则第一条是 `IP-CIDR,127.0.0.0/8,...`。
4. `powershell -File scripts/verify.ps1` 四个站点 2xx/3xx。
5. 看 `clash-verge.yaml` 顶层有 `tcp-concurrent: true`。
6. 出问题时回滚 `profiles/RxSmart.yaml.bak-*` / `profiles/Script.js.bak-*` 并重启 Clash Verge。
