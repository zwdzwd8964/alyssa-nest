# Nest — 数据源地图与策略（指引文档）

> 生成于 2026-07-03。这是一份**交流/指引**文档，不改任何代码。
> 目的：把"现在用什么数据、准备用什么数据、该怎么加、怎么控成本"一次讲清楚。
> 与既有决策文档同源：`data_test/RESULT.md`（StreetEasy 实测裁决）、
> `data_test/EVASION_DECISION.md`（规避未采纳）、`evolution/G2-search-data-source-tournament.md`（数据源锦标赛）。

---

## 0. 一句话结论

**你现在真正的数据源瓶颈，不是"房源不够多"，而是"已有房源的钱的真相几乎全是空的"。**
数据库里 319 条，316 条来自 StreetEasy 抓取，但**只有 3 条（全是手工录入的 `manual`）**带有
决定性的 NYC 字段（broker fee / 押金 / rent-stabilized）。也就是说 Nest 的立身之本——
"诚实的真实上手成本"——目前只覆盖了 **~1%** 的库存。

加更多"发现型"数据源只会让这个比例更糟（更多 stub、同样的详情缺口）。
**最高杠杆的动作是：把已有 316 条的详情/费用补上 + 加载已搭好但为空的免费 NYC 公开数据。两者都 $0、都不越线。**

---

## 1. 现状盘点：你现在实际在用什么

代码里数据源分三大家族，加上地图/通勤。下面标注了**是否真的在跑**。

### A. 采集型 `ListingSource`（一段输入 → 一条房源）
| 源 | 文件 | 状态 | 说明 |
|---|---|---|---|
| `manual` 手工录入 | `nest/sources/manual.py` | ✅ 在用（3 条） | 唯一带全费用真相的来源 |
| `paste` 粘贴解析 | `nest/sources/paste.py` | ✅ 可用 | 文本启发式，FARE 感知 |
| `browser_capture` 书签一键 | `nest/sources/capture.py` | ✅ 可用 | 读页面 JSON-LD + 文本；详情页的合规正道 |

### B. 发现型 `DiscoverySource`（条件 → 一堆候选 stub）
| 源 | 文件 | 状态 | 成本 | 关键短板 |
|---|---|---|---|---|
| `rentcast` 结构化 | `nest/sources/rentcast.py` | ⚪ **关闭**（无 key） | 免费 50 次/月 | 无费用字段、**无房源 URL**、NYC 覆盖薄 |
| `brave` 网页线索 | `nest/sources/brave.py` | ⚪ **关闭**（无 key） | ~$5/月计量 | 只给 URL 线索，够不到 StreetEasy 详情页（robots 禁） |

> 发现 UI 其实已经接进主站了（`nest/web/app.py:531` `/search` 路由 + settings 里的
> `rentcast_api_key` / `brave_api_key`）。**只是因为没填 key，整条发现链路是休眠的。**

### C. 捕获工具箱（`data_test/` —— 真正灌满数据库的那套）
浏览器扩展 / 书签 / Save-As → `capture_server.py` → `se_parser.py` → 落库。
**这才是事实上的发现主干**：你在自己浏览器里正常刷 StreetEasy 搜索页，扩展把渲染好的
DOM 交给本地 Python 解析。**316 条就是这么来的。** 不越反爬（真人加载每一页）。

### D. 富化 `enrichment`
| 源 | 文件 | 状态 | 说明 |
|---|---|---|---|
| DHCR/nycdb 稳租信号 | `nest/enrichment/rentstab.py` | ⚠️ **已搭好但为空** | 数据集 `data/enrichment/rentstab.json` 未加载 → 目前是干净的 no-op |

### E. 地图 + 通勤（G5，Google Maps Platform）
| 用途 | 读取的 key | 本地 | 线上（Railway） |
|---|---|---|---|
| 地图瓦片（浏览器 JS SDK） | `NEST_GMAPS_BROWSER_KEY` | ✅ 已填 | ❌ 未设 → 地图空白 |
| 地理编码 + 通勤（服务端） | `NEST_GMAPS_ROUTING_KEY` | ✅ 已填 | ❌ 未设 → 退回离线地铁图估算 |

> ⚠️ **成本/安全隐患**：`.env` 里这两个 key **是同一把**，且没做限制。浏览器那把按设计会
> 暴露在网页源码里——等于把本该"服务端保密"的 routing key 也暴露了。谁从网页源码里抠走它，
> 就能拿你的账号跑 Geocoding / Distance-Matrix 计费。上线前**必须拆成两把并加限制**（见 §4）。

---

## 2. 关键事实：详情缺口（拿数据前先认清这个）

```
319 条房源
 ├─ 316 条 streeteasy（扩展抓的搜索卡）
 └─   3 条 manual（手工）

带 tenant_broker_fee 的：   3 条  ← 全是 manual
带 security_deposit 的：     3 条  ← 全是 manual
带 is_rent_stabilized 的：   3 条  ← 全是 manual
StreetEasy 抓取中带费用真相的：0 条
```

**含义**：316 条是"搜索卡快照"——rent / beds / 地址 / 有时一个 no-fee 徽章——
但 **FARE broker fee 金额、押金、稳租、真实上手成本** 只活在**详情页**，而详情页你几乎没抓过。
这不是技术封锁（真人打开详情页天然过 PerimeterX，扩展也支持抓详情）——
这是**工作流缺口**：过去只刷了搜索页、没做逐条详情抓取。

> 附带观察（值得你自己核一下，不属于本次数据源议题但相关）：319 条里 `is_no_fee=False` 有 307 条。
> 但按 `se_parser`/`streeteasy.py` 的诚实设计，**搜索卡没有 no-fee 徽章时 `is_no_fee` 应留 UNKNOWN，
> 不该是 False**。307 条 False 很可能是**列默认值**把"未知"渲染成了"有费用"。如果 UI 真按"有费用"
> 显示，那是把未知说成了已知（碰 I2 诚实线）。建议核对 `models.py` 的列默认与 listings 模板渲染。

---

## 3. 我的想法（你要的"说出你的想法"）

### 想法 1：别急着加发现源，先把详情补上
G2 锦标赛花了 31 个 agent 争论 RentCast vs Brave vs Craigslist——但**真正的稀缺资源不是候选 URL，
是费用真相**。你已经有 316 个候选了，缺的是它们的钱。加发现源 = 更多 stub + 同样空的详情 =
分母更大、覆盖率更低。**最该做的一次性动作**：挑出你真正在意的那批（比如按预算/区域筛出 30–50 条），
在浏览器里逐个打开详情页，让扩展/书签把 fee/押金/稳租抓进库。零成本、零风险、直接把 Nest 从
"1% 有真相"拉到"你关心的那批 100% 有真相"。

### 想法 2：StreetEasy 真人抓取已经是你最好的发现引擎，认账
免费、真实 NYC 库存、带真 URL、不越线（真人加载）。它悄悄地**碾压** RentCast（无 URL、覆盖薄）
和 Brave（够不到详情）。所以现实是：**"人肉刷 StreetEasy + 扩展捕获" = 事实上的发现主干**，
RentCast/Brave 基本是摆设。与其给它们充值，不如把这条已经在跑的链路做顺（详情抓取的 UX）。

### 想法 3：真正的差异化在"免费富化"，而且已经搭好一半
NYC 的杀手锏数据——稳租登记（DHCR/nycdb）、HPD 违规/投诉（"show the bad"）、PLUTO 楼龄/户数
——**全部 $0、无 key、公开政府数据、完全离线（下载一次）、任何付费 API 都给不了**。
`nest/enrichment/rentstab.py` 已经把架子搭好了，只差灌数据。这是"如何加数据源"里**性价比最高、
风险最低**的一类，应该排第一。把合规约束变成产品优势。

### 想法 4：诚实的天花板没得绕，但你还没摸到天花板
每一个"更全的 NYC 费用源"都是 StreetEasy 抓取贩子（Reasier / Apify qwady / RapidAPI 包装），
越"非滥用底线",你已经两次明确拒绝并留档（`EVASION_DECISION.md`）。**这条策略是对的。**
合法的加法只有四类：(a) 更多免费 NYC 公开数据富化；(b) 免费档结构化发现（RentCast）；
(c) 低价发现广度（Brave）；(d) 更多人肉捕获渠道 / 更顺的捕获 UX。没有"免费拿到费用真相"的魔法 API。
问题不在策略，在**执行还停在搜索卡这一层**。

### 想法 5：成本几乎为零，唯一真实的花钱风险是那把没锁的 Google key
数据侧现在 recurring ≈ $0（RentCast/Brave 没开）。真正会给你寄账单的是 Google Maps——
而且现在是**一把不受限的 key 同时干浏览器和服务端两件事**。这是当前最该先处理的成本+安全项。

---

## 4. 怎么加数据源（按 价值/成本/风险 排序）

### 🥇 第一优先：加载已搭好的免费 NYC 公开数据富化（$0，无 key，离线）
- **DHCR/nycdb rentstab**：`data/enrichment/rentstab.json` 灌数据，`rentstab.py` 立刻从 no-op 变成
  楼栋级稳租信号（**只写 attributes 的楼栋级信号，永不翻 unit 级 `is_rent_stabilized`**——诚实）。
- **可扩展**（G2 建议 grafts、G3 方向）：HPD 违规/投诉（`csn4-vhvf` 等）、PLUTO 1974 前/6+户启发。
  按 `nest/enrichment/` 的 registry 模式，每加一个数据集 = 一个新 enricher，不动核心、不改 schema。
- **成本**：$0，keyless，一次性下载后完全离线，无 per-search 网络。**这是唯一"越用越值、还不花钱"的方向。**

### 🥈 第二优先：把详情捕获做成常规工作流（$0）
- 不是加"源"，是把**已有的 `browser_capture`/扩展详情通道**真正用起来。
- 建议：在列表页给每条一个"打开并捕获详情"的深链按钮，方便你逐条把 fee/押金/稳租补齐。
- **成本**：$0。**杠杆最高**（直接修复 §2 的 1% 覆盖率）。

### 🥉 第三优先（可选）：RentCast 免费档结构化发现
- 免费 50 次/月，加"哪些单元存在（rent/beds/地址）"的结构化广度。
- **但**：无费用字段、**无房源 URL**（stub 只能靠地址反查，捕获交接很别扭）、NYC 覆盖薄。
- **判断**：在"人肉刷 StreetEasy 已经给你带 URL 的真实库存"面前，RentCast 边际价值不大。想试就试免费档，别指望它。

### 第四优先（按需）：Brave 低价发现广度
- ~$5/月计量，给候选 URL 线索，能补 StreetEasy 之外的长尾。
- **但**：robots 挡着，够不到 StreetEasy 详情页；返回的多是聚合页/列表页噪声。
- **判断**：只有当你觉得"发现明显不够、想要非 StreetEasy 的长尾"时才值这 $5。否则跳过。

### 明确不加（底线之下，已留档）
StreetEasy 抓取贩子（Reasier / Apify qwady/Borough）、SERP 转卖（SerpAPI / Serper.dev）、
Zillow/Realtor RapidAPI 包装。它们更全，但都在非滥用底线之下。**成本再低也不买。**

---

## 5. 成本控制

### 现在的账单画像
| 项 | 现状 | 月成本 |
|---|---|---|
| StreetEasy 人肉捕获 | 在用 | **$0** |
| NYC 公开数据富化 | 未加载 | **$0**（加载后仍 $0） |
| RentCast | 关闭 | $0（免费档 50/月） |
| Brave | 关闭 | $0（开了 ~$5/月） |
| Google Maps | 本地在用、线上空白 | 有免费额度，但**有失控风险** ↓ |

### 🔴 上线前必做：拆分并锁死 Google Maps key
现在 `.env` 里**一把不受限的 key 同时做浏览器 + 服务端**。风险：浏览器那把按设计暴露在网页源码里，
等于把服务端 routing key 也一起暴露，任何人可抠走跑计费。做法：
1. **两把独立 key**：
   - `NEST_GMAPS_BROWSER_KEY`：**HTTP-referrer 限制**（你的 Railway 域名 + localhost）+ **只开 Maps JavaScript API**。
   - `NEST_GMAPS_ROUTING_KEY`：**服务端保密、绝不下发浏览器** + **只开 Geocoding + Distance Matrix + Directions**。
2. 两把都在 Google Cloud Console 设 **每日配额上限**（quota caps），把最坏账单钉死。
3. Railway 的 Variables 里补上这两个变量（现在未设 → 线上地图空白、通勤退回离线估算）。
4. `.env.example` 里其实已经把这个"两把 key、分别限制"的设计写清楚了——照它做即可。

### 🟡 省钱的正向替换：用免费 NYC GeoSearch 顶掉部分 Google 地理编码
NYC Planning Labs 的 **GeoSearch**（`geosearch.planninglabs.nyc`，**keyless、$0**）能做 address→坐标/BBL。
把"给房源做地理编码"这一步从 Google 挪到 GeoSearch，可以**同时**降低 Google 花费**和**减少那把
routing key 的暴露面。Google 只留给"真实通勤时间（Distance Matrix/Directions）"这种 GeoSearch 给不了的活。

### 发现层的花钱纪律
- 数据源已在代码里声明 `cost_tier`（free / free_tier / paid），UI 可在跑之前显示成本——**保留这个习惯**。
- **决定性数据（费用/押金/稳租）永远是 $0**（来自人肉捕获 + 免费富化）。付费只买"发现广度"，
  而研究已证明 NYC 的发现广度结构性地就薄——所以**为广度付费的边际回报低**。
- 建议预算档：**$0/月**（StreetEasy 捕获 + RentCast 免费档 + 免费富化）完全够单用户；
  只有当发现明显发空时，才考虑 **~$5/月 Brave**。

---

## 6. 建议的推进顺序（不改代码、纯建议）

1. **锁 Google key**（拆两把 + 限制 + 配额上限 + 补 Railway 变量）——止血，最先做。
2. **加载 rentstab 数据集**——让已搭好的富化从 no-op 变成真信号，$0。
3. **做一轮详情捕获**——把你在意的 30–50 条的 fee/押金/稳租补进库，把覆盖率从 1% 拉满。
4. **核对 `is_no_fee` 的"未知 vs False"**（§2 附带观察）——确保没把未知说成"有费用"。
5. **（可选）扩富化**：HPD 违规 / PLUTO 启发，按 enricher registry 加，仍 $0。
6. **（按需）才轮到发现层**：先 RentCast 免费档试水；真觉得空再上 $5 Brave。

---

## 7. 一图流（心智模型）

```
发现广度（谁存在）           详情真相（真花多少钱）          富化（NYC 独有信号）
─────────────────           ────────────────────           ──────────────────
人肉刷 StreetEasy ★主干  →   书签/扩展抓详情 ★决定性     +   DHCR 稳租 / HPD / PLUTO
RentCast(免费,弱)            （fee/押金/稳租/上手成本）        全部 $0、无 key、离线
Brave($5,长尾)              ↑ 唯一合法拿到费用真相的路径      ↑ 付费 API 给不了的差异化
                            目前只做了 1%，这是最大缺口
每一条更全的"费用 API" = StreetEasy 抓取贩子 = 底线之下 = 不买（已留档）
```

**记住三件事**：
1. 你缺的是**详情真相**，不是候选数量——先补详情，别先加发现源。
2. 你最强的发现引擎是**免费的人肉 StreetEasy 捕获**——把它做顺，别给弱源充值。
3. 你的差异化是**免费的 NYC 公开数据富化**——已搭好一半，灌上数据就上线。

---

## 8. 附录：Capture 数据流 —— "capture to Nest" 到底进了哪个库

### 一句话答案
**永远是本机（`127.0.0.1`），永远不是 Railway。** 每个捕获客户端都把目标 URL **写死成
`127.0.0.1`**——loopback 回环地址按定义就是"你自己这台电脑"，物理上发不到 Railway 那台远程机。
哪怕 Railway 开着，它也收不到任何 capture。

### 本机内部又分两套（两个端口 → 两个数据库）
仓库里其实有**两套并行的捕获系统**：一套"暂存/lab"，一套"正式"。数据落哪个库，取决于你点的是**哪个客户端**。

| 客户端 | 写死的目标 | 服务端 | 数据落到 |
|---|---|---|---|
| 根目录 `extension/` | `127.0.0.1:`**`8000`**`/capture` | 主 Nest app（`nest/web/app.py:560`） | **`data/nest.db`**（真·Nest 库） |
| 主 app 自带书签（Capture 页） | `127.0.0.1:`**`8000`**`/capture` | 同上 | 同上 |
| `data_test/extension/` | `127.0.0.1:`**`8765`**`/capture` | 工具箱 `data_test/capture_server.py` | **`data_test/capture.db`**（暂存库） |
| `data_test/bookmarklet.txt` | `127.0.0.1:`**`8765`**`/capture` | 同上 | 同上 |

> 数据库里现有的 316 条最初是用 **8765 工具箱**攒进 `capture.db`，之后**单独同步**进 `nest.db`
> （仓库无自动同步脚本，是一次性操作）。这就是工具箱被称为"暂存/lab"的原因。

### 为什么这么设计（三个原因）
1. **过反爬**：捕获跑在你**已登录、真人打开**的 StreetEasy 标签页里，只读**已渲染好的 DOM** 再 POST 给本机——没有"机器发起的请求"，PerimeterX 无 bot 可查、无 fetch 可拦。
2. **绕过 CORS/CSP**：扩展的 background service-worker 有独立 origin、不受页面 CSP 限制；发到 `127.0.0.1` 是同机回环，主 app 只对 `/capture` 一条路由、只对 StreetEasy origin 开 CORS。
3. **本地优先/隐私**：全套承诺"数据不出本机"。`127.0.0.1` 上数据离不开这台电脑；把几 MB 的整页 HTML 发去云端既破坏承诺又慢。扩展 manifest 直接写着 "No external calls"。

### 端到端链路（以正式路径 8000 为例）
```
① 真人在自己 Chrome 里刷 StreetEasy（天然过 PerimeterX）
        ▼
② content.js（跑在 *.streeteasy.com）
   • detectKind(): 有 listing-card→"search"；URL 像 /building/x/y 或有 __NEXT_DATA__→"detail"
   • isReady(): 最多重试 6 次，等页面 hydrate（等卡片 / __NEXT_DATA__ 出现）
   • 抓 { url, title, kind, html = documentElement.outerHTML }
   • sendMessage → 交给 background（还监听 SPA 路由变化，换页自动重抓）
        ▼
③ background.js（service worker）
   • fetch POST → http://127.0.0.1:8000/capture   ← 写死的目标，永远本机
        ▼
④ POST /capture (nest/web/app.py:560) → services.ingest_capture(repo, url, title, kind, html)
        ▼
⑤ se_parser.parse_page(html, url, kind)  ← 全部服务端 Python 解析
   • search 页 → 多条卡片 dict；detail 页 → 1 条（递归在 __NEXT_DATA__ 里找 fee/押金/稳租…）
        ▼
⑥ 逐条入库（services.py:267-287），按 url 去重 get_listing_by_url：
   ─ 已存在 → _merge_enrich：detail 的费用真相"富化"旧 stub（search=unverified → detail=verified），不覆盖已知值 → enriched++
   ─ 新的   → 建 Listing、status=active、写 DecisionLog、打分 → added++
   • 返回 { ok, parsed, added, enriched, total }
        ▼
⑦ 存进 data/nest.db（Railway 上是 $NEST_DATA_DIR/nest.db，挂 Volume）
        ▼
⑧ content.js 弹 toast："Nest captured ✓ +N (total)"
```

> **接上 §2 的 1% 缺口**：第 ⑥ 步的 `_merge_enrich` **就是**填费用真相的机制——search 捕获只生成
> "未验证 stub"，**detail 捕获才把 fee/押金/稳租补上并升级为 verified**。316 条几乎全是 search 卡，
> 所以这条 enrich 路径基本没跑过。"做一轮详情捕获" = 让第 ⑥ 步的 enrich 分支真正跑起来。

> data_test 工具箱（8765）是同一思路的早期/暂存版：同样 content→background→POST，但服务端是
> `capture_server.py`，写进独立 `capture.db` + 导出 `candidates.json`，给一个 `/view` 卡片墙做初筛。
> 三条通道按"最方便→最可靠"排：扩展 → 书签 → Save-As 导入。

### 两个运维事实
1. **本地 nest.db 与 Railway nest.db 会分叉。** Railway 那份是一次性迁移进去的 319 条快照；之后本地新抓的只进**本地** nest.db，Railway 那份**冻在原地**，除非重新迁移/redeploy。两台机器、两个独立文件。
2. **端口配错 = 静默失败。** 装了根 `extension/`（发 8000）却只开 8765 工具箱 → 连接被拒、toast 报 "server unreachable"、数据哪都没进（反之亦然）。**想让数据进哪个库，就跑对应端口的服务端 + 用对应那套客户端。**

### 如果确实想让 Railway 收 capture（手机刷、直接进云端）
技术改动很小：把书签/扩展里的 `http://127.0.0.1:8000/capture` 换成
`https://nest-production-10b7.up.railway.app/capture`，并把该域名加进扩展 host_permissions +
`/capture` 的 CORS 白名单。**代价**：你浏览的整页 StreetEasy HTML 会被发到公网服务器，破坏
"数据不出本机"的隐私承诺——是个取舍，默认不建议。
