# redaili · 熱代理

> 中文名：**熱代理** · GitHub 仓名：**redaili**（原 github-up-good，旧链接自动跳转）

**Clash Verge Rev 的免费节点智能路由框架**：多源订阅去重 → 实测吞吐与出口质量排名 → 有序 fallback 组 → 按域名/GEOSITE 自动分流。

跑在本机 Windows 上，壳是 [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev) v2.6.0，内核是 [mihomo](https://github.com/MetaCubeX/mihomo)（verge-mihomo v1.19.35）。仓库只放**框架、脚本、脱敏模板和说明**，不含任何真实节点、订阅链接或密码。

---

## 一、整体结构

```
 多个 Clash YAML 订阅源
        │  scripts/build_pool.py   (并发抓取 · 重试 · 过滤信息节点/不支持协议 · 指纹去重 · 同名加后缀)
        ▼
 generated/pool.yaml   ── 全部候选节点（含凭据，git 忽略）
        │  scripts/rank_pool.py   (临时 mihomo 实例，独立端口，不碰生产)
        │    ① 逐节点并发 gstatic 204 延迟预筛（全池，48 worker）
        │    ② 候选选择：上次排名靠前的 1/3 + 最快的一半 + 固定种子随机采样补满
        │    ③ chatgpt.com/robots.txt 必须 HTTP 200
        │    ④ speed.cloudflare.com 1MB 吞吐（备用 cachefly），--speed-repeats 取最差
        │    ⑤ api.ipify.org + ip-api.com 出口质量 clean/hosting/proxy
        │    ⑥ 分数 = KB/s × 权重 (1.0 / 0.75 / 0.55)
        │    ⑦ AUTO 取前 N，每个出口 IP 最多 2 个（--per-ip），不足按分数补
        ▼
 generated/smart-profile.yaml  ── AUTO / AUTO-GPT 有序候选 + TEST 全池 + 规则
        │  scripts/apply_profile.py（备份旧 RxSmart.yaml → 原子替换 → 命名管道重载 → verify.ps1）
        │  或 scripts/refresh.py 一条命令串起 build → rank → apply → verify
        ▼
 Clash Verge Rev（壳：系统代理、开机自启、UI）
        │
        ▼
 verge-mihomo（内核：mixed 127.0.0.1:7897，规则匹配、fallback 健康检查）
        │
        ├─ AUTO     fallback，按实测吞吐×质量顺序取首个可用（X / 媒体 / GitHub / 兜底）
        ├─ AUTO-GPT fallback，同一有序候选（OpenAI / ChatGPT 专用出口）
        ├─ PROXY    select [AUTO, AUTO-GPT, TEST, DIRECT] —— 默认 AUTO，可手动切
        └─ TEST     select 全部节点 —— 手动挑选或测速用
```

`config/Script.js` 是 Clash Verge 的**全局扩展脚本**：它保留 profile 里排名好的 AUTO/AUTO-GPT 顺序，补齐 fallback 参数，把局域网规则提到最前，给 PROXY 加上应急 `DIRECT`，并开启 `tcp-concurrent`。

---

## 二、文件与职责

| 路径 | 管什么 |
|---|---|
| `config/Script.js` | Clash Verge 全局扩展脚本（ES5，放进 `profiles/Script.js`）。保证组类型、规则顺序、内网直连、去重。 |
| `config/smart-profile.template.yaml` | 无真实节点的完整模板：4 个组 + 52 条规则 + 一个 `127.0.0.1:1080` 的示例节点，用于照抄或校验语法。 |
| `config/merge.optional.yaml` | 可选的顶层优化：`tcp-concurrent`、`unified-delay`、保守 DNS（默认不启用）。 |
| `config/profiles.example.yaml` | Clash Verge `profiles.yaml` 本地 profile 条目样例（不含订阅）。 |
| `scripts/redaili/` | 核心包：`pool.py`（抓取/校验/去重）、`mihomo.py`（临时实例与探针）、`ranking.py`（候选选择/评分/出口 IP 去重，纯函数）、`profile.py`（组与规则生成）。入口脚本只做参数与编排。 |
| `scripts/build_pool.py` | 多源并发抓取（`--workers`）、重试、过滤信息伪节点与不支持协议、解析、去重、统计。指纹 = 除 `name` 外整个节点的 sha256，所以同节点换名字也能去重。 |
| `scripts/rank_pool.py` | 起一个临时 mihomo（默认混合端口 17897 / 控制口 17898）逐节点并发测延迟，候选选择 = 上次排名靠前 1/3 + 最快一半 + 随机采样，再测 ChatGPT/吞吐/出口质量并排序，生成 `smart-profile.yaml` + `*-report.json`。 |
| `scripts/apply_profile.py` | 备份旧 `RxSmart.yaml` → 原子替换 → 调 `mihomo_api.mjs` 走命名管道 `PUT /configs?force=true` 重载；`--no-reload` 只落盘。 |
| `scripts/mihomo_api.mjs` | 最小 mihomo API 客户端（读 Clash Verge `config.yaml` 的命名管道/secret，支持 `MIHOMO_PIPE`）。 |
| `scripts/refresh.py` | 一条命令刷新：`build_pool.py` → `rank_pool.py` → `apply_profile.py` → `verify.ps1`。 |
| `scripts/verify.ps1` | 通过 `127.0.0.1:7897` 实测 baidu / github / chatgpt / x，输出 HTTP 码与耗时。 |
| `tests/` | `unittest` 测试：去重/过滤/评分/候选选择/出口 IP 去重/组结构（`python -m unittest discover -s tests -v`）。 |
| `sources.example.txt` | 订阅源清单样例（复制成被忽略的 `sources.txt` 再填自己的）。 |
| `docs/architecture.md` | 路由设计理由、失效模式、实测快照与调参说明。 |

---

## 三、路由设计（为什么这样做）

| 组 | 类型 | 成员 | 说明 |
|---|---|---|---|
| `AUTO` | `fallback` | 按分数排序的前 N 个节点（默认 43） | 当前节点超时/不健康，才按顺序切下一个 |
| `AUTO-GPT` | `fallback` | 同上 | 与 AUTO 共享同一排序，避免多出口触发风控 |
| `PROXY` | `select` | `AUTO`, `AUTO-GPT`, `TEST`, `DIRECT` | 默认 AUTO；全挂了可手动切 DIRECT |
| `TEST` | `select` | 全部节点 | 测速/手动选节点 |

**为什么不用 `url-test` 自动选最快延迟**（这是本框架和常见配置最大的不同）：

1. **延迟 ≠ 吞吐**。2026-12-20 实测：`url-test` 用 `chatgpt.com/robots.txt` 筛出的节点能过小 GET，但 Codex 2.2MB 上传在 40–90 万字节处被掐断（`stream disconnected`）；改 fallback + 按实测吞吐×质量排序后，6 个 Codex 实例 150s 内零断流。
2. **免费节点抖动大**。`url-test` 每次重测都可能在几个节点间跳，出口 IP 变化会触发 ChatGPT/Cloudflare 风控。fallback 只在当前节点不健康时才换。
3. **健康检查必须写 `expected-status: 200`**。mihomo 的默认值是 `*`，HTTP 403（Cloudflare 拦截页）也算"通"——不写等于没筛（官方文档：[proxy-groups](https://wiki.metacubex.one/en/config/proxy-groups/)）。
4. `lazy: false` + `interval: 120` + `timeout: 3000`：免费池要严格盯住，宁可多花点健康检查流量，也不让坏节点服务几十秒。

**规则顺序**（52 条，由 `Script.js` 与模板保持一致）：

1. 私有网段 `127/8 10/8 172.16/12 192.168/16 100.64/10` + `local` + `localhost` → `DIRECT`（**放在最前，不耗代理/解析**）
2. `proof.ovh.net`、`ipify.org` → `TEST`（测速专用）
3. OpenAI 六域名（`chatgpt.com openai.com oaistatic.com oaiusercontent.com chat.com sora.com`）→ `AUTO-GPT`
4. X / 媒体（YouTube、Google、Google APIs、gstatic 等）/ GitHub 系列域名 → `AUTO`
5. `GEOSITE` 分类：OPENAI→AUTO-GPT，GOOGLE/YOUTUBE/GITHUB/TWITTER/TELEGRAM/DISCORD/REDDIT/CLOUDFLARE/CATEGORY-DEV→AUTO，`cn`→DIRECT
6. `GEOIP,CN,DIRECT` → `MATCH,PROXY`

---

## 四、2026-12-25 这轮做的优化

- **结构**：单文件脚本拆成 `scripts/redaili/` 包（`pool` / `mihomo` / `ranking` / `profile`），入口只留参数与编排；纯逻辑可单测（18 个 `unittest` 用例）。
- **抓取**：多源并发（`--workers`）+ 失败重试一次；过滤「剩余流量/到期时间/官网/公告」类信息伪节点和不在白名单的协议类型；错误信息不带订阅 URL 凭据。
- **选节点**：延迟预筛从「全组一次」改成逐节点并发（`--delay-workers` 默认 48），全池都测；候选从「延迟最低 80 个」改成「上次排名靠前 1/3 + 最快一半 + 随机采样」，慢但吞吐好的节点不再被漏掉。
- **评分**：`--speed-repeats` 可测多次取最差；AUTO 名单按出口 IP 去重（`--per-ip` 默认 2），避免一挂挂一片同 IP 节点。
- **刷新**：`scripts/refresh.py` 一条命令 build → rank → apply → verify；`scripts/apply_profile.py` 备份旧 profile → 原子替换 → 命名管道 `PUT /configs?force=true` 重载。
- **实测**：新池 4070 节点；排名结果与验证见下节。

---

## 四·补、2026-12-22 这轮做的优化

| 项目 | 原状（2026-12-20 配置） | 优化后 |
|---|---|---|
| 内网直连规则 | 在 51 条规则靠后（CN 直连之后、GEOIP 前） | 7 条提到最前，任何域名规则之前 |
| PROXY 应急出口 | `[AUTO, AUTO-GPT, TEST]` | 追加 `DIRECT`，节点全挂时能一键直连恢复 |
| 多连接握手 | 未设置 | `tcp-concurrent: true` |
| 规则去重 | 只过滤与 top 完全相同的字符串 | 统一 `seen` 去重，保留原顺序，`MATCH` 仍在最后 |
| 池构建 / 排名 | 一次性手工完成，构建脚本已丢失，只剩 1.37MB 静态 profile | `build_pool.py` + `rank_pool.py` 可复现；临时内核独立端口（17897/17898），不碰生产 7897 |
| 配置模板 | 无（真实节点混在 profile 里） | 独立无节点模板 + dummy 节点，可先 `mihomo -t` 验语法 |
| DNS | 运行时无 dns 段 | 提供可选 `config/merge.optional.yaml`（保守 DNS + DoT fallback），默认不动线上配置 |

### 本机实测基线（2026-12-20 快照，数字会随订阅源变化）

- 合并去重后 **4278** 个节点：vless 1534、vmess 1058、ss 956、trojan 365、http 197、socks5 77、hysteria2 52、hysteria 20、anytls 15、wireguard 2、ssr 2
- 延迟通：gstatic 147 个、chatgpt robots 382 个；双通且 <3s：48 个
- 实际吞吐 + 出口质量合格：**43 个**（约 1%）
- 第一名：`[zhuhaiuk] JP - zhuhai.uk 02`，229.8 KB/s，Japan，tier2 clean
- 改后经 7897：baidu 0.16s、x 1.1s、youtube 3.4s、github 4.0s、chatgpt 3.0s
- 结论：**免费池的主要瓶颈是节点质量（1% 可用、约 230 KB/s 上限）**，路由框架只能把好节点排到前面并保持稳定，变不出带宽。

---

### 本轮应用后的本机实测（2026-12-25 08:18 快照）

- 抓取 5 个公开源（passionsu-su/free-nodes、Au1rxx/free-vpn-subscriptions、anaer/Sub、zhuhaiuk/free-nodes；clashfree 只有占位节点），并发去重后 **4070** 个唯一节点
- 全池逐节点延迟预筛（48 worker，约 4 分钟）：存活 **163** 个；候选 100 个（最快一半 + 随机采样）→ ChatGPT robots 200 且吞吐 ≥20 KB/s 的 **74** 个
- 吞吐测 2 次取最差；第一名 TW clean 节点 **1300.3 KB/s**（376 ms），第二 1193.3 KB/s，第三 TH 684.3 KB/s
- `AUTO` / `AUTO-GPT` 60 个候选（每个出口 IP 最多 2 个），`TEST` 4070；规则 52 条
- 应用：备份旧 `RxSmart.yaml` → 原子替换 → 命名管道 `PUT /configs?force=true` 返回 204 → 经 `127.0.0.1:7897` 实测：baidu 200/0.25s · github 200/2.20s · chatgpt robots 200/0.39s · x.com 200/0.56s
- 注意：mihomo 的整组 delay API 对 4070 节点（甚至 50 节点一批）会 504，延迟阶段必须逐节点并发

---

### 上一轮应用后的本机实测（2026-12-23 02:42 快照）

- `AUTO` / `AUTO-GPT`：fallback，43 个候选，`expected-status: 200`、`lazy: false`、`interval: 120`、`timeout: 3000`
- `PROXY`：`[AUTO, AUTO-GPT, TEST, DIRECT]`
- 规则 52 条，首条 `IP-CIDR,127.0.0.0/8,DIRECT,no-resolve`，末两条 `GEOIP,CN,DIRECT` / `MATCH,PROXY`
- `tcp-concurrent: true`、`unified-delay: true`
- 经 `127.0.0.1:7897`：baidu 200/0.13s · github 200/2.54s · chatgpt robots 200/0.50s · x.com 200/0.81s
- 可选 DNS（`config/merge.optional.yaml`）本轮**没有**应用到线上，保持默认

---

## 五、快速开始

### 前置

- Windows 10/11（Linux/macOS 也适用：只改路径，代理端口一致）
- [Clash Verge Rev v2.6.0](https://github.com/clash-verge-rev/clash-verge-rev/releases/tag/v2.6.0)（内置 verge-mihomo）
- Python 3.9+，`python -m pip install pyyaml`
- `curl`（Windows 自带 `curl.exe`）

### A. 从订阅源重新生成（推荐）

```powershell
git clone https://github.com/xiangpiaopiaoreye-coder/redaili.git
cd redaili
python -m pip install pyyaml

# 1) 把公开源或你的订阅写进 sources.txt（每行一个，支持 # 注释；此文件被 git 忽略）
Copy-Item sources.example.txt sources.txt

# 2) 一条命令刷新：抓取 → 去重 → 实测排名 → 应用 → 验证
python scripts/refresh.py
# 只要重新建池（不测速、不应用）
python scripts/build_pool.py --sources sources.txt --proxy http://127.0.0.1:7897 --out generated/pool.yaml
# 只排名（默认最多探 80 个候选；先用 --dry-run 试一下）
python scripts/rank_pool.py --pool generated/pool.yaml --out generated/smart-profile.yaml --dry-run
python scripts/rank_pool.py --pool generated/pool.yaml --out generated/smart-profile.yaml --max-probes 100 --per-ip 2 --speed-repeats 2
```

`rank_pool.py` 的流程：起临时 mihomo → 逐节点并发延迟预筛（全池）→ 候选选择（上次排名靠前 1/3 + 最快一半 + 固定种子随机采样）→ ChatGPT robots 必须 200 → 1MB 下载测速（speed.cloudflare.com，失败换 cachefly；`--speed-repeats` 取最差样本）→ 出口 IP 质量 → 排序 → 按出口 IP 去重（`--per-ip`，默认 2）取 AUTO 名单 → 写 `generated/smart-profile.yaml` + `*-report.json`。**它不会动正在运行的 Clash Verge**（独立端口 17897/17898 + 临时目录）。

### B. 导入 Clash Verge Rev

1. 打开 Clash Verge → 订阅 → 新建/导入本地文件 → 选 `generated/smart-profile.yaml`；或把它复制为  
   `%APPDATA%\io.github.clash-verge-rev.clash-verge-rev\profiles\RxSmart.yaml` 并在 `profiles.yaml` 里加本地条目（见 `config/profiles.example.yaml`）。
2. 把 `config/Script.js` 复制到  
   `%APPDATA%\io.github.clash-verge-rev.clash-verge-rev\profiles\Script.js`  
   （先备份原文件；这是 Clash Verge 的全局扩展脚本）。
3. 重启 Clash Verge（或切换一次 profile 触发重新生成 `clash-verge.yaml`）。
4. 设置：系统代理开、TUN 关（系统代理模式足够浏览器/多数桌面应用；TUN 会装服务并接管全机流量，需要时再开）。开机自启、静默启动随意。
5. 验证：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/verify.ps1 -Port 7897
curl.exe -sS -m 20 -o NUL -w "%{http_code} %{time_total}`n" -x http://127.0.0.1:7897 https://chatgpt.com/robots.txt
```

> 只需要给现有配置套上本轮的脚本优化：用本仓库的 `config/Script.js` 覆盖现有 `profiles/Script.js` 后重启 Clash Verge 即可；内网规则前置、PROXY 加 DIRECT、`tcp-concurrent` 都由脚本完成。

### C. 只验证模板语法（不联网）

```powershell
& 'C:\Program Files\Clash Verge\verge-mihomo.exe' -t -f config\smart-profile.template.yaml
```

---

## 六、日常在哪管

| 想干什么 | 去哪 |
|---|---|
| 看/切节点、看组状态 | Clash Verge 左栏「代理」；`AUTO` 自动，`PROXY` 可手动切 `AUTO-GPT` / `TEST` / `DIRECT` |
| 更新订阅节点 | `python scripts/refresh.py`（或分开跑 `build_pool.py` → `rank_pool.py` → `apply_profile.py` → `verify.ps1`） |
| 改分流规则 | 改 `config/Script.js` 的规则数组（或直接改 profile 的 `rules`）；重启 Clash Verge 后生效 |
| 系统代理 / TUN / 开机自启 | Clash Verge 左栏「设置」 |
| 看运行合并配置 | `%APPDATA%\io.github.clash-verge-rev.clash-verge-rev\clash-verge.yaml`（自动生成，勿手改） |
| 调 DNS / 顶层参数 | 参考 `config/merge.optional.yaml`，合并进 profile 或 Clash Verge 的 Merge 配置 |

---

## 七、常见问题

- **ChatGPT 403 `unsupported_country_region_territory` / Cloudflare 403**：出口节点不被 OpenAI 接受。`AUTO-GPT` 必须用 `chatgpt.com/robots.txt` + `expected-status: 200` 健康检查；不写 `expected-status` 时默认 `*`，403 也会被当健康。重跑 `rank_pool.py` 换一批节点。
- **Codex / 大上传 `stream disconnected`**：小 GET 通的节点大上传也可能被掐。保留 fallback（不要 url-test 频繁切节点），并用吞吐排名；`rank_pool.py` 的 1MB 吞吐探针就是为此。
- **规则重复**：`Script.js` 用 `seen` 去重；如果 profile 模板已经带了前置的内网规则，重复项会被去掉，不会重复插入。
- **命令行不走系统代理**：`curl` 要加 `-x http://127.0.0.1:7897`；Codex CLI / 多数 CLI 不读 WinINET，要 `HTTP_PROXY/HTTPS_PROXY` 或 `--proxy-server`；Codex app-server 子进程只认 `.env` 环境变量。
- **GEOSITE 规则报错 / 找不到 geosite.dat**：确认 Clash Verge 数据目录存在 `geosite.dat` / `geoip.dat`，或让 Clash Verge 重新下载 GeoIP/GeoSite 数据库。
- **免费节点隐私**：公开免费节点不要登录网银、重要账号；节点本身可能记录流量。本项目只是路由框架，不提供也不保证节点质量。
- **只看到 `expected-status` 不生效**：检查 `clash-verge.yaml` 里对应组是否有 `expected-status: "200"`（脚本或 profile 没加载时会缺失）。

---

## 八、安全与许可

- `.gitignore` 排除 `generated/`、`sources.txt`、`RxSmart.yaml`、`clash-verge.yaml`、`profiles.yaml`、`*-report.json`，这些文件包含节点凭据或订阅 token，**不要提交**。
- 模板只有一个 `127.0.0.1:1080` 的 dummy 节点，没有任何真实节点。
- 本仓库自己的脚本与配置：MIT（`LICENSE`）。Clash Verge Rev、mihomo 分别为其各自的开源许可（GPL-3.0），本仓库不包含它们的源码。

## 参考

- mihomo proxy-groups 官方文档：https://wiki.metacubex.one/en/config/proxy-groups/ （[fallback](https://wiki.metacubex.one/en/config/proxy-groups/fallback/) · [url-test](https://wiki.metacubex.one/en/config/proxy-groups/url-test/) · [dns](https://wiki.metacubex.one/en/config/dns/)）
- Clash Verge Rev：https://github.com/clash-verge-rev/clash-verge-rev
- mihomo：https://github.com/MetaCubeX/mihomo
- 公开免费节点源示例：https://github.com/passionsu-su/free-nodes
