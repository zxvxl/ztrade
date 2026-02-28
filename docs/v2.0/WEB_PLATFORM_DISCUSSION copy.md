# Z-Trade Web 管理平台 — 专家团队讨论记录

> **参与角色**：架构师 / 交易专家 / 前端·UX 专家 / 风控专家  
> **方式**：多轮讨论，可见过程，共识经全员审计后方可纳入设计  
> **状态**：进行中

---

## 第 1 轮：问题陈述 — 为什么需要这个平台？

> 本轮目标：从各自视角出发，说清楚「当前状态是什么 → 由此产生什么问题 → 问题带来什么业务后果 → 因此需要什么能力」。  
> 不讨论如何实现，只讨论「为什么」。

---

### 架构师

**当前状态**：  
ztrade v7 是一个完整的 Python 交易引擎，由 TradingNode（每交易所一个进程）、SignalEngine、RiskEngine、ExecutionEngine 组成。引擎运行时，状态数据会写入 Redis（`state:*`），事件通过 Redis Pub/Sub 广播（`pub:*`），命令通过 Redis List 队列传递（`cmd:*`），配置存 Redis Hash（`config:*`）。决策链路数据（SignalTrace、RiskCheckTrace、OrderIntent）写入 SQLite（DecisionStore）。WebAPI 层已存在，提供 REST 接口。

**当前的问题**：  
引擎在运行，但「谁在看它」？目前没有一个统一的可视化界面。Redis 数据只能用 CLI 查，SQLite 只能用数据库工具看，WebAPI 存在但没有对应的前端。

**业务后果**：  
1. **故障发现慢**：交易所 WebSocket 断链了、K 线数据过期了、Node 心跳停了——没有人在第一时间知道。发现往往依赖策略出异常或人工检查日志。  
2. **操作路径长**：想暂停某个策略，需要手动调 API。想调风控参数，需要改 Redis key。没有人可以在压力下快速、准确地完成这些操作。  
3. **无法协作**：多个角色（运维、交易员、风控）各自依赖不同工具，没有共同的信息平面。

**因此需要的能力**：  
一个统一的可视化与操控界面，**读同一份 Redis 数据，写同一套 Redis 命令**，不引入额外的数据源和计算逻辑。这是底层引擎的「外壳」，不是另一个系统。

---

### 交易专家

**当前状态**：  
底层引擎在每次信号决策时，会生成 SignalTrace（为什么开仓：条件、指标快照、reason）、RiskCheckTrace（风控检查结果：8 条规则逐条）、OrderIntent（从信号到订单的意图状态）、BracketOrderStatus（TP/SL 状态）。这些数据结构完整，存在 DecisionStore（SQLite）。

**当前的问题**：  
数据有，但不可见。交易员无法直接查询「某笔开仓是因为什么条件触发的」，无法看到「风控拦了多少信号、是哪条规则」，无法知道「当前持仓距 TP 还有多少、什么情况下会触发 SL」。

**业务后果**：  
1. **决策黑箱**：策略亏损时无法复盘，不知道是信号逻辑问题、风控过于严格，还是执行问题。每次排查都要翻日志，费时费力。  
2. **开仓后失联**：订单提交后，Web 没有追踪。TP 触发了吗？SL 距离多少？风控逼近了吗？这些问题无法实时回答。  
3. **参数调整盲目**：没有历史决策数据的支撑，调整策略参数或风控阈值只能靠经验，无法量化「调整 R1 阈值会影响多少笔交易」。

**因此需要的能力**：  
基于已有的 DecisionStore API，建立**决策可追溯界面**和**仓位全生命周期监控**。核心是「为什么开仓 / 为什么没开」的完整链路展示，以及开仓后到平仓的持续追踪。

---

### 前端·UX 专家

**当前状态**：  
现有 `ztrade/webapi/static/admin/` 下有一个 Vue 3 的管理界面，覆盖了节点状态、持仓、订单、风控、回测、AI 控制台等基础页面。代码量不小，但信息组织是「按数据类型堆砌」，而不是「按用户工作流设计」。

**当前的问题**：  
用户在使用时面对的问题是：「现在系统状态正常吗？有没有我需要处理的事情？某个异常是什么原因？我该怎么操作？」但现有界面无法引导用户完成这个思维路径。各个页面是孤立的，信息之间没有跳转关系，例如从持仓无法直接跳到该仓位对应的决策链路，从告警无法直接跳到触发告警的风控规则。

**业务后果**：  
1. **响应慢**：发现问题后，用户需要在多个页面之间切换才能定位原因，耗费时间，在高压场景下（如市场剧烈波动时）尤为致命。  
2. **信息割裂**：运维、交易员、风控各自关心不同维度，但界面没有针对不同场景的信息优先级，导致每个角色都要忍受大量无关信息干扰。  
3. **操作门槛高**：紧急操作（暂停策略、手动平仓）的入口不够显眼，操作路径不够短，容易在紧急情况下出错。

**因此需要的能力**：  
界面需要以**工作流为核心**重新设计：从「发现异常」到「定位原因」到「执行操作」是一条连贯路径，页面之间有上下文跳转。同时需要针对不同使用场景（监控、复盘、配置）提供不同的信息密度与操作入口。

---

### 风控专家

**当前状态**：  
ztrade 有 8 条风控规则（R1～R8），分别控制日亏损、单笔风险、仓位集中度、杠杆、强平距离等。规则阈值当前是代码常量或 Redis Hash，通过 DYNAMIC_CONFIG 可热加载。规则触发时会记录在 RiskCheckTrace 里，HALTED 状态会写入 Node state。

**当前的问题**：  
风控规则存在，但风控状态不可见。风控专员无法看到「当前 R1 日亏损已经到了阈值的多少百分比」、「今天 R3 拦了多少次、针对哪些 symbol」、「当前是否有 Node 处于 HALTED 状态及其原因」。阈值修改需要直接操作 Redis，没有审计。

**业务后果**：  
1. **风险累积不可见**：当日亏损从 0% 爬到 80% 阈值的过程中，没有任何预警。触发 R1 HALTED 时，才是第一次被动感知。  
2. **配置修改无追踪**：谁在什么时候把 R7 最大杠杆从 10x 改成了 15x？没有记录。出了问题无法回溯责任与原因。  
3. **紧急响应无工具**：市场极端行情下，风控专员需要能在 30 秒内完成「看清当前风险敞口 → 决定是否暂停 → 执行暂停」。目前没有工具支撑这个流程。

**因此需要的能力**：  
**风控状态的实时可视化**（当前各规则的使用率）、**配置修改的可视化操作与审计**，以及**紧急操作的快速入口**（显眼、路径短、带二次确认）。

---

## 第 1 轮小结

| 视角 | 核心问题 | 业务后果 | 需要的能力 |
|------|----------|----------|------------|
| 架构师 | 引擎运行但无统一可视化界面 | 故障发现慢、操作路径长、无法协作 | 读写 Redis 的统一外壳，不引入新数据源 |
| 交易专家 | 决策数据存在但不可见 | 决策黑箱、开仓后失联、参数调整盲目 | 决策可追溯界面 + 仓位全生命周期监控 |
| 前端·UX | 界面按数据类型堆砌，非工作流 | 响应慢、信息割裂、操作门槛高 | 以工作流为核心，页面间有上下文跳转 |
| 风控专家 | 风控状态不可见、配置修改无追踪 | 风险累积不可见、无配置审计、紧急响应无工具 | 风控实时可视化 + 配置审计 + 快速紧急操作 |

---

## 第 2 轮：从问题推导业务功能模块

> 本轮目标：基于第 1 轮各自陈述的问题，推导出需要哪些业务功能模块。  
> 每个模块必须说清楚：**来自哪个问题 → 业务场景 → 模块职责 → 不负责什么 → 与底层的结合点**。

---

### 架构师（开场）

第 1 轮四个人各自陈述了问题，但这些问题不是并列的，有依赖关系。排序如下：

**第一层**：「引擎在不在、数据有没有」——所有功能的前提。Node 挂了、K 线过期了，上层展示全是脏数据。**运维监控必须是第一个模块，也是最基础的模块**。

**第二层**：「数据有了，交易在发生，但不透明」——对应决策黑箱和开仓后失联，需要决策追溯和仓位生命周期。

**第三层**：「能看到了，能不能管」——对应风控配置修改、紧急操作、策略参数调整。

**第四层**：「能管了，能不能更聪明地管」——这才是 AI 介入的位置。

这个顺序是依赖关系，不是优先级排序：不能在第一层没做好的情况下就做第四层。

---

### 交易专家（第二层两个模块）

**模块一：决策与信号实验室**

来自问题：「为什么开仓 / 为什么没开，无法回答」。

业务场景：交易员在一笔亏损后想复盘，或者发现某个 symbol 长期没有开仓，需要排查是策略没有产生信号、信号被风控拦了，还是订单没有成交。

职责：展示完整的决策因果链——条件触发（`SignalTrace.decision_conditions`）→ 风控逐条检查（`RiskCheckTrace.rule_checks`）→ 数量变化（requested → approved → filled）→ 最终结果。支持按 symbol、策略、时间、结果类型过滤。

**不负责什么**：不重新计算指标，不重跑风控逻辑。所有数据来自 DecisionStore，通过已有 API 读取。

底层结合：读 DecisionStore（SQLite），访问路径 `GET /api/v1/decisions/traces`、`/traces/{id}/full`、`/risk-checks/{id}`、`/risk/stats`。无需写 Redis。

---

**模块二：仓位生命周期管理**

来自问题：「开仓后失联，不知道 TP/SL 距离，不知道是谁触发了平仓」。

业务场景：当前有一个持仓，交易员需要知道入场价、SL 还有多远、TP 还有多远、风控逼近了吗，以及如果想提前平仓怎么操作。

职责：持仓实时状态表（P&L、TP/SL 距离、风控等级）；单笔订单从 signal → order → fill → close 的完整状态时间线；手动干预（平仓、调整 SL/TP）操作入口；历史已平仓记录。

**不负责什么**：不计算 P&L，数据直接来自 Redis `state:{exchange}:position:{symbol}`。不自己做 TP/SL 逻辑，只展示 BracketOrderStatus。

底层结合：读 Redis `state:{exchange}:position:{symbol}`（实时持仓）；读 BracketOrderStatus（TP/SL 状态，**待确认是否写入 Redis，若未写入则走 API**）；写 Redis `cmd:{exchange}` CLOSE_POSITION（手动平仓）。

---

### 风控专家（模块三）

**模块三：风险与合规大脑**

来自问题：「R1 日亏损爬到 80% 时无人知晓，配置修改无记录，极端行情下无法快速响应」。

三个业务场景：

**场景 A — 实时风控状态**：持续监控「当前离各条规则触发还有多远」。R1 日亏损限制 -5%，当前 -2%，使用率 40%。不是等触发了才看，是持续看趋势。

**场景 B — 配置修改**：把 R7 从 10x 调到 8x，表单操作，写入 Redis `config:{exchange}:risk`，同时记录「谁、何时、改了什么、改前是什么」的审计日志。

**场景 C — 紧急响应**：极端行情下，30 秒内完成「看清风险敞口 → 决定是否暂停 → 执行暂停」。紧急操作按钮始终可见，一次二次确认，不藏在三层菜单。

职责：R1～R8 当前使用率实时可视化；规则阈值配置表单；所有配置修改审计记录；风控触发历史查询；紧急操作快速入口。

**不负责什么**：不执行风控计算，不决定是否触发规则。只读状态、改配置、下命令。

底层结合：读 Redis `state:{exchange}:account`；读 `pub:{exchange}:alert`；写 Redis `config:{exchange}:risk`；写 `cmd:{exchange}` STOP_STRATEGY；审计记录写 SQLite 或 `logs/ai_audit.jsonl`。

---

### 架构师（模块四：第一层）

**模块四：运维监控中枢**

来自问题：「引擎运行但无统一可视化，故障发现慢，操作路径长」。

业务场景：值班人员打开 Web 第一眼，需要在 10 秒内判断「系统是否正常运行」。

三块职责：

**① Node 健康**：每个 TradingNode 的状态（STARTING/RUNNING/DEGRADED/STOPPED/FAILED）、最近心跳时间、启动时长。来自 Redis `state:{exchange}` 中 heartbeat 字段，Node 每 10 秒写一次。

**② 数据新鲜度**：每个 symbol 最新 K 线时间戳 vs 当前时间，计算延迟。来自 Redis `state:{exchange}:candle:{symbol}:{interval}` 的 open_time_ms 字段。延迟 >5s 标黄，>30s 标红。

**③ 告警中心**：聚合所有 `pub:{exchange}:alert` 告警事件，按时间倒序，支持按类型过滤。告警内容需含：类型、触发时间、涉及 symbol/规则、建议处置。

**不负责什么**：不修复 Node 故障；延迟值由 Web 读时间戳自己算差值（不依赖 Node 额外计算）。

底层结合：读 Redis `state:{exchange}` heartbeat；读 `state:{exchange}:candle:{symbol}:{interval}` open_time_ms；订阅 `pub:{exchange}:alert`；写 `cmd:{exchange}` STOP_STRATEGY（紧急入口）。

---

### 前端·UX 专家（模块五 + 模块间连接）

**模块五：策略实验室**

来自问题：「参数调整盲目无数据支撑，策略不能只是几个参数字段」。

业务场景：交易员想把 MA 交叉策略短周期从 5 改到 7，需要看到当前参数、历史绩效，修改后能立即生效。

职责：已注册策略列表与状态；参数表单（读取当前值，修改后写入 `config:strategy:{name}`，热生效）；参数修改审计记录；策略绩效指标（来自历史决策统计）。

**不负责什么（重要）**：不在 Web 端执行策略逻辑；不做回测计算；**脚本上传与热加载先不做**，等运行时环境设计清楚再加。

底层结合：读 Redis `config:strategy:{name}`；写 Redis `config:strategy:{name}` + `PUBLISH config_change`；读 DecisionStore 决策统计。

---

**模块间跳转（工作流核心）**：

```
运维监控
  └─ 发现某 symbol 数据延迟 → 跳转实时行情查看该 symbol
  └─ 发现风控告警 → 跳转风险大脑查看触发规则

风险大脑
  └─ 某条规则触发 → 跳转决策实验室，过滤被该规则拦截的信号

决策实验室
  └─ 找到某条决策 → 跳转仓位生命周期，查看对应订单后续状态

仓位生命周期
  └─ 某持仓接近 SL → 跳转风险大脑确认是否需要调整规则
  └─ 手动平仓 → 写入操作审计日志
```

这些跳转不是可选项，是核心工作流。不做就是「五个孤立的数据展示页」，而不是「管理平台」。

---

### 架构师（AI 模块框架）

**模块六：AI 智能交易员**（框架，具体留第 3 轮专项讨论）

来自问题：「AI 不能只当监控，必须能读全链路数据、自主建议 / 调参、应对复杂场景」。

关键约束：**AI 与人类走同一条操作路径**，通过 `cmd:*` 和 `config:*` 操作，没有后门。AI 操作走同一套审计逻辑。

初步定位：AI 读所有已有数据（Redis state + DecisionStore + 告警），生成结构化建议卡片，用户确认后才执行。生产模式默认建议模式，模拟/回测可开全自动。

**具体留第 3 轮**：工具设计、幻觉防控、审计格式、权限分级。

---

### 风控专家（横切能力：操作审计）

有一个横切所有模块的能力没有人单独说：**操作审计**。

不是独立模块，是贯穿所有模块的记录机制：任何通过 Web 下发的 `cmd:*` 或写入的 `config:*`，都必须记录「who / when / what / before / after / reason」。AI 操作和人类操作用同一张表，`actor` 字段不同（`user` vs `ai`）。

**如果这条机制不做，AI 模块无法安全上线，风控配置修改也无法合规。**

---

## 第 2 轮小结

| 模块 | 来自问题 | 核心职责 | 不负责 | 底层读 | 底层写 |
|------|----------|----------|--------|--------|--------|
| **运维监控中枢** | 故障发现慢、无统一视图 | Node 健康、数据新鲜度、告警中心 | 不修复故障，不计算引擎逻辑 | `state:{exchange}` heartbeat；`state:...:candle:*`；`pub:*:alert` | `cmd:{exchange}` STOP |
| **决策与信号实验室** | 决策黑箱、无法复盘 | 决策因果链展示（条件→风控→数量→结果）、过滤与统计 | 不重算指标，不重跑风控 | DecisionStore API `/decisions/*` | 无 |
| **仓位生命周期管理** | 开仓后失联、平仓无说明 | 持仓实时状态、TP/SL 距离、全链路时间线、手动干预 | 不计算 P&L，不做 TP/SL 逻辑 | `state:{exchange}:position:{symbol}`；BracketOrderStatus API | `cmd:{exchange}` CLOSE_POSITION |
| **风险与合规大脑** | 风险累积不可见、配置无审计 | R1～R8 实时使用率、阈值配置、触发历史、紧急操作 | 不执行风控计算 | `state:{exchange}:account`；`pub:{exchange}:alert` | `config:{exchange}:risk`；`cmd:{exchange}` STOP |
| **策略实验室** | 参数调整盲目 | 参数表单、热加载写入、修改审计、策略绩效 | 不执行策略逻辑，不做回测，脚本热加载暂缓 | `config:strategy:{name}`；DecisionStore 统计 | `config:strategy:{name}`；`PUBLISH config_change` |
| **AI 智能交易员** | AI 只当监控，非专业交易员 | 读全链路数据，生成建议卡片，执行走同路径 | 不走旁路，不绕过 cmd/config | 所有 state + DecisionStore + alert | `cmd:*`；`config:*`（与人类同路径） |
| **操作审计**（横切） | 无配置修改记录、AI 操作无审计 | 记录所有 cmd/config 变更：who/when/what/before/after/reason | — | — | SQLite 或 `logs/ai_audit.jsonl` |

**模块间跳转**（工作流核心）：运维监控 → 风险大脑 → 决策实验室 → 仓位生命周期，是从发现到处置的完整路径，必须设计上下文跳转，不能孤立。

---

---

## 第 3 轮：AI 模块专项讨论

> 本轮目标：基于现有 AI 底层代码（Observer→Analyzer→Actuator），逐层讨论「AI 作为专业交易员」应如何设计。  
> 顺序：当前底层 AI 是什么 → 缺什么 → Web 如何改变交互模型 → 工具设计 → 幻觉防控 → 权限分级修订。

---

### 架构师（定基线）

底层已有 AI 层是 **Observer → Analyzer → Actuator** 三段式管道，跑在 TradingNode 进程内：

- `AIObserver`：被动监听事件总线，检测 4 种异常（高拒绝率 >80% / R1 重复触发 ≥2次/小时 / 系统告警 ERROR+ / 系统 HALTED）
- `AIAnalyzer`：调用 Claude Haiku，上下文仅含 `risk_engine_state + account`，输出结构化 `ActionRecommendation`（tier/action_type/reasoning），有规则兜底
- `AIActuator`：三级权限——Tier1 自动执行，Tier2 通知 Telegram 后 5 分钟自动批准，Tier3 需人工确认，30 分钟无响应自动拒绝
- `AuditLogger`：JSONL 追加写入 `logs/ai_audit.jsonl`
- API：`GET /ai/{exchange}/status`、`POST /ai/{exchange}/action/{action_id}`、`GET /ai/{exchange}/audit`

**结论：基础框架（三级权限 + 审计 + API）是好的。但当前 AI 只是「被动异常响应器」，不是「主动专业交易员」。**

---

### 交易专家（当前差距：主动能力缺失）

当前 Observer 只监听事件，异常发生后才启动。专业交易员缺三件事：

**① 主动巡检**：每 15 分钟主动拉取全局状态——持仓 P&L / TP/SL 距离、近期决策通过率、各规则使用率——做综合评估，不等告警。

**② 全链路上下文**：现有 context 仅 risk_engine_state + account，太薄。AI 判断应基于：所有持仓的 TP/SL 距离、最近 N 条决策的通过/拒绝分布、各规则实时使用率、近期重复被拒的 symbol/策略。这些必须通过工具调用获取。

**③ 主动建议**：AI 不仅在异常后建议，还应主动说「R2 最近 24 小时拦截了 60% 信号，建议检查策略参数或提高阈值」。从「消防员」到「参谋」。

---

### 风控专家（Tier 2 自动批准在生产是危险的）

`AIActuator` 的 Tier 2：5 分钟超时自动批准 PAUSE_STRATEGY。**生产模式下这是危险的**。用户在睡觉没看 Telegram，5 分钟后策略被自动暂停，错误时机可能造成仓位暴露。

**修订**：生产模式下 Tier 2 超时不自动批准，降级为 ALERT。Web 建议卡片成为主要确认入口，Telegram 保留但不承担审批责任。模拟/回测模式保留 5 分钟自动批准用于测试 AI 行为。

---

### 前端·UX 专家（Web 成为 AI 主交互界面）

目前 AI 主入口是 Telegram，Web 仅有状态列表。**Web 应成为 AI 交互的主界面**，需要三个 UI 元素：

**① AI 建议卡片**（全局固定区域）：每个 Tier 2/3 建议出现一张卡片，必须包含：
- 建议内容（一句话结论）
- 数据来源（基于哪些具体数据）
- 修改路径（会写哪个 cmd/config key）
- 操作按钮：[查看详情] [采纳执行] [忽略]

**② AI 聊天窗口**：用户可主动提问（「最近 R2 触发了多少次？」），AI 通过工具调用拿数据，回答后可附建议卡片。

**③ AI 操作历史**：完整操作记录，含 proposed/approved/rejected/expired 各状态，每条可展开查看 reasoning 和数据来源。

---

### 架构师（工具设计：防止幻觉）

**核心规则：AI 从不编造数字，所有数值通过工具调用获取。**

读工具（无需审批）：

| 工具 | 数据来源 |
|------|----------|
| `get_positions()` | Redis `state:{exchange}:position:*` |
| `get_account()` | Redis `state:{exchange}:account` |
| `get_risk_status()` | Redis `config/state` + 规则阈值 |
| `get_decision_stats(hours=24)` | DecisionStore `/decisions/risk/stats` |
| `get_recent_signals(n=20)` | DecisionStore `/decisions/traces` |
| `get_bracket_status(order_id)` | DecisionStore `/decisions/brackets/` |
| `get_node_health()` | Redis `state:{exchange}` heartbeat |

写工具（需审批，生成 PendingAction 进入建议卡片）：

| 工具 | 写入路径 | Tier |
|------|----------|------|
| `pause_strategy(exchange)` | `cmd:{exchange}` PAUSE_STRATEGY | 2 |
| `close_position(symbol)` | `cmd:{exchange}` CLOSE_POSITION | 3 |
| `update_risk_param(rule, value)` | `config:{exchange}:risk` | 3 |
| `update_strategy_param(name, key, value)` | `config:strategy:{name}` | 3 |

---

### 交易专家（AI 回答必须附数据来源）

AI 回答用户问题时，必须在回答里附上数据来源和时间戳。例如：

```
当前 BTC/USDT 持仓：多单 0.5 BTC，入场价 $65,000
距 SL：-1.8%（$63,830）  距 TP：+3.2%（$67,080）
R5 保证金使用率：68%（阈值 80%）
综合判断：短期偏安全，但 R5 逼近，建议关注。

数据来源：get_positions() @ 14:32:01, get_risk_status() @ 14:32:01
```

用户可验证数字，AI 不发明任何数值。

---

### 风控专家（修订权限分级）

| Tier | 名称 | 触发条件 | Web 表现 | 生产超时 | 模拟超时 |
|------|------|----------|----------|----------|----------|
| 1 | 自动执行 | 告警、日志、状态更新 | 静默写入操作历史 | 无超时 | 无超时 |
| 2 | 需确认 | PAUSE_STRATEGY 等中等风险 | Web 建议卡片 | **超时降为 ALERT，不执行** | 5 分钟自动批准 |
| 3 | 强制确认 | 强制平仓、改参数等高风险 | 建议卡片 + 二次确认弹窗 | 30 分钟过期，不自动批准 | 同生产 |

---

### 架构师（与底层结合点）

底层 `AIAutonomyEngine` 不需要重写，需要四处扩展：

1. **扩展 Observer**：加定时巡检线程（每 15 分钟），主动调读工具，不只等事件
2. **扩展 Analyzer context**：接入工具调用，传全链路上下文给 Claude
3. **扩展 Actuator**：Tier 2 生产模式不自动批准；向 WebSocket 推送建议卡片事件
4. **新增聊天 API**：`POST /ai/{exchange}/chat`，接受自然语言，返回 AI 回答 + 可选建议卡片

读写路径与人类完全一致：读 Redis state，写 cmd/config，审计写 `logs/ai_audit.jsonl`。

---

## 第 3 轮小结

| 议题 | 结论 |
|------|------|
| 底层 AI 基础 | Observer→Analyzer→Actuator 框架保留，三级权限 + 审计 + API 复用 |
| 当前最大差距 | 被动响应，context 太薄，无主动巡检，无聊天，无 Web 建议卡片 |
| 工具设计 | 读工具无需审批，写工具生成 PendingAction 进建议卡片，所有数值来自工具不来自 LLM |
| Tier 2 生产修订 | 不再自动批准，超时降为 ALERT；模拟/回测保留自动批准 |
| Web AI 三元素 | 建议卡片（含数据来源+操作按钮）、聊天窗口、操作历史 |
| 扩展点 | Observer 加巡检、Analyzer context 加工具、Actuator 推 WebSocket、新增聊天 API |

---

---

## 第 4 轮：三模式隔离、操作审计、横切关注点

> 本轮目标：解决三个贯穿所有模块的问题：三模式数据如何隔离、所有操作如何统一审计、WebSocket 与告警体系如何补全。  
> 每个问题先说「代码现在是什么状态」，再说「差距」，再说「怎么解」。

---

### 架构师（三模式隔离：定基线）

**代码现状**：`config/app.yaml` 有 `app.mode: paper`，TradingNode 有 `_mode` 属性（"paper"/"live"）。Redis key 格式是 `state:{exchange}:*`，**无 mode 前缀**。`CacheKey.position("binance", "BTCUSDT")` 永远返回 `state:binance:position:BTCUSDT`，不管 paper 还是 live。回测是独立的 BacktestEngine，不跑在 TradingNode 里，不写 Redis。

**差距**：若同时跑 binance-live 和 binance-paper 节点，两者写同一套 `state:binance:*` key，数据互相覆盖。DecisionStore 是单一 SQLite 文件，无 mode 列，live 和 paper 决策混在同一张表。

**前置共识问题**：是否需要支持同一交易所 live+paper 同时运行？

---

### 交易专家（使用场景分析）

三个真实场景：

- **场景 A**：单一模式，切换时停旧节点起新节点，不会冲突，但历史数据需区分。
- **场景 B**：live + paper 同时运行，同一交易所，live 跑真实资金，paper 验证新策略，**必须严格隔离**。
- **场景 C**：live 跑，同时回测调参。BacktestEngine 不碰 Redis，天然隔离。

**结论：场景 B 是强需求**，专业交易员需要「实盘在跑，同时用 paper 测试新策略，Web 上分开看两套数据」。**因此同一交易所多 mode 并行必须支持，Redis key 必须加 mode 标识**。

---

### 风控专家（mode prefix 实现方案）

**方案一**：Redis key 改为 `{mode}:state:{exchange}:*`。隔离最干净，但需改 CacheKey、StateManager、CommandHandler 所有 key 构造逻辑，改动面大。

**方案二**：Node 启动时用 `{exchange}_{mode}` 作为 node_id（如 `binance_live`、`binance_paper`）。Redis key 变成 `state:binance_live:*`。改动面小，只需改 TradingNode 的 exchange 标识符，所有 key 构造逻辑不用动。DecisionStore 加 `node_id` 列存 `binance_paper`，按 node 过滤即可。

**推荐方案二**：代价最小，隔离最完整。

---

### 架构师（采纳方案二，补充影响）

1. TradingNode 初始化用 `f"{exchange}_{mode}"` 作为 node_id，Redis key 自动隔离。
2. `deps.list_nodes()` 通过 `scan_iter("state:*")` 发现节点，会自动发现 `state:binance_paper` 和 `state:binance_live`，无需额外改动。
3. Web 界面改为**节点选择器**，而不是模式下拉框——选 `binance_paper` 或 `binance_live`，切换节点后所有数据页面刷新。
4. DecisionStore 加 `node_id` 列，按 `binance_live` / `binance_paper` 过滤。

---

### 前端·UX 专家（节点选择器替代模式切换器）

不是顶栏「模式：paper/live」下拉框，而是**节点选择器**：

```
[binance_live ▾]
  binance_paper   RUNNING  ○
  binance_live    RUNNING  ●  ← 当前选中
```

切换节点后，所有模块数据刷新为该节点的数据。顶栏保留 live/paper/backtest 颜色标签（live 红、paper 黄、backtest 蓝）作为保护提示——用户在 live 节点下操作时始终看到红色标签。

---

### 架构师（WebSocket 现状）

**代码现状**（`ws.py`）：`/ws` 每 2 秒推一次全量 snapshot（nodes + positions + portfolio），**无事件驱动推送，无 alert，无决策事件，无 AI 建议卡片**。`broadcast_event()` 函数第 104 行已存在，**但从未被调用过**。

**差距**：风控 HALTED、数据告警、AI 建议卡片均无实时推送，最坏情况是 2 秒延迟，且 snapshot 里根本不含这些数据。

---

### 风控专家（需要实时推送的事件）

| 事件类型 | 触发来源 | 紧迫程度 |
|----------|----------|----------|
| `alert` | `pub:{node_id}:alert` | 极高，必须实时 |
| `node_state_change` | Node 状态变化 | 高 |
| `risk_halted` | R1 触发 HALTED | 极高 |
| `ai_suggestion` | AI 产生 Tier 2/3 建议 | 高 |
| `order_event` | `pub:{node_id}:order` | 中 |
| `position_update` | 持仓变化 | 中，2 秒 snapshot 可接受 |

**实现**：Node 订阅 Redis `pub:*` 频道，有事件时调用已有的 `broadcast_event()` 推送到 WebSocket 客户端。改动量很小，基础设施已就绪。

---

### 交易专家（操作审计：人类操作完全缺失）

**代码现状**：只有 AI 操作写 `logs/ai_audit.jsonl`（AuditLogger）。人类通过 Web 做的所有操作——手动平仓、改风控参数、发暂停命令——**没有任何记录**。

**统一审计格式**（AI 与人类共用，`actor_type` 区分）：

```json
{
  "ts": 1740481920000,
  "ts_iso": "2026-02-25T14:32:00Z",
  "event_type": "config_update",
  "actor_type": "user",
  "node_id": "binance_live",
  "operation": "update_risk_param",
  "target": "config:binance_live:risk.r7_max_leverage",
  "before": "10",
  "after": "15",
  "reason": "市场波动降低，适当提高杠杆上限",
  "request_id": "abc-123"
}
```

`actor_type`：`user`（Web 操作）、`ai`（AI 建议被采纳）、`system`（自动触发）。

---

### 前端·UX 专家（审计实现路径）

**写入**：不能依赖每个 API 路由手动写，否则容易漏。建议 WebAPI 中间件层拦截所有写操作（POST/PATCH/DELETE）自动记录基础信息，config 修改和命令下发在 handler 层补充 before/after 值。

**查询**：审计日志页面，按时间/actor_type/node_id/operation 过滤，AI 操作历史与人类操作历史**合并展示**，是统一的「操作日志」，可导出 JSONL/CSV。

---

### 风控专家（数据新鲜度检测：代码空白）

查遍代码，**没有任何地方检测 K 线数据新鲜度**。CacheKey 有 `candle()` 方法，但无超时检查、无延迟检测、无告警触发。

**解决方案**：DataEngine 写 K 线时同步更新 `state:{node_id}:candle_ts:{symbol}:{interval}` 为当前时间戳。Web 读该时间戳计算延迟：>5s 标黄，>30s 触发 `pub:{node_id}:alert`（type: `data_stale`）。

---

### 架构师（告警 payload 标准化）

`pub:{exchange}:alert` 无统一 payload 格式，各处发告警用临时 dict，Web 和 AI 无法标准化处理。

**统一告警 schema**：

```json
{
  "alert_id": "uuid",
  "ts": 1740481920000,
  "node_id": "binance_live",
  "type": "data_stale | risk_trigger | node_degraded | order_failed",
  "severity": "warning | error | critical",
  "message": "BTC/USDT 1m K线已 32 秒未更新",
  "context": { "symbol": "BTCUSDT", "interval": "1m", "stale_s": 32 },
  "suggested_action": "检查交易所 WebSocket 连接"
}
```

`type` 枚举需文档化，所有发告警的地方遵守。

---

## 第 4 轮小结

| 议题 | 代码现状 | 差距 | 解决方案 |
|------|----------|------|----------|
| **三模式隔离** | Redis key 无 mode prefix，live+paper 同交易所冲突；DecisionStore 无 mode 列 | 无法同时跑 live+paper | Node ID 改为 `{exchange}_{mode}`，Redis key 自动隔离；DecisionStore 加 `node_id` 列 |
| **Web 模式切换** | 顶栏模式下拉框 | 概念不准确，隔离不彻底 | 改为节点选择器；live/paper/backtest 用颜色区分 |
| **WebSocket** | 每 2 秒全量 snapshot，broadcast_event() 存在但未调用 | alert、AI 建议、HALTED 不实时 | Node 订阅 Redis pub 后调用 broadcast_event() 推送 |
| **操作审计** | 仅 AI 操作有审计，人类操作无记录 | 出事故无法回溯 | WebAPI 中间件统一拦截，与 AI 审计共用格式和存储 |
| **数据新鲜度** | DataEngine 无新鲜度时间戳，无延迟检测 | Web 无延迟展示，延迟不告警 | 写 K 线时同步更新 candle_ts；超阈值发 alert |
| **告警格式** | pub:alert 无统一 payload | Web 和 AI 无法标准化处理 | 定义统一 alert schema（type/severity/context/suggested_action） |

---

---

## 第 5 轮：全团队决策审计 + 共识建立

> 本轮目标：四人各自审计前四轮决策，指出遗漏、矛盾、未解决的悬挂问题，讨论解决，形成最终共识与实施优先级清单。

---

### 架构师（五个悬挂问题）

**悬挂一：DecisionStore 跨进程访问**  
第 2、3 轮说「通过 `/decisions/*` API 读取」，但 DecisionStore 是 SQLite，跑在哪个进程？TradingNode 写，WebAPI 独立读——需要确认是共享同一文件路径还是通过 HTTP 代理。

**悬挂二：Redis 订阅在哪个进程**  
第 4 轮说「Node 订阅 pub:* 后调用 broadcast_event()」，但 broadcast_event() 是 WebAPI 进程函数，TradingNode 无法直接调用。实际需要的是 **WebAPI 进程自己订阅 Redis pub:***。这个订阅循环目前不存在。

**悬挂三：Node ID 改变的 API 兼容性**  
第 4 轮决定 node_id 改为 `{exchange}_{mode}`，但现有所有 API 路径都是 `/{exchange}`。breaking change，需要方案。

**悬挂四：BracketOrderStatus 写 Redis 仍未决**  
第 2 轮提出，标为「待确认」，第 3、4 轮都没回来解决。是仓位生命周期模块的核心依赖。

**悬挂五：DYNAMIC_CONFIG 实现状态**  
策略实验室和风险大脑的配置写入依赖热加载，但 DYNAMIC_CONFIG 设计文档明确写「待实现」。底层没实现，Web 修改了 Redis 也不会生效。

---

### 交易专家（四个问题）

**问题一：回测模式与 Web 集成缺口**  
前四轮几乎未涉及回测的 Web 集成。BacktestEngine 独立进程，不写 Redis，不发 pub:*，DecisionStore 独立实例。Web 如何展示回测数据？

**问题二：close_reason 落地**  
第 2 轮说「补充 close_reason 字段」，但没说加在哪、由谁写、什么时候写。不落地就是假功能。

**问题三：部分成交展示**  
`TRADING_BUSINESS_DESIGN_RECOMMENDATIONS.md` 提到显示「计划数量 vs 实际数量，未成交部分状态」，前四轮未讨论。

**问题四：挂单超时**  
同一份文档提到挂单超时机制，前四轮未讨论。

---

### 前端·UX 专家（三个问题）

**问题一：模块间跳转技术实现**  
第 2 轮确立了跳转路径，但没说技术实现。URL 路由如何传递上下文过滤参数？

**问题二：主屏信息密度**  
第 3 轮审计时同意「主屏默认折叠」，但折叠是什么交互形式、第一屏具体包含哪些组件、布局如何，没有定义。

**问题三：AI 聊天窗口的位置**  
第 3 轮定义了三个 UI 元素，但没说 AI 聊天窗口放哪。独立页面、全局浮窗、还是固定区域？

---

### 风控专家（两个问题）

**问题一：R8 强平距离的数据依赖**  
展示「距强平价 X%」需要 Position 实体包含 `liquidation_price` 字段，需确认底层数据。

**问题二：HALTED 恢复流程**  
HALTED 后如何恢复？自动（次日重置）还是需要人工确认？恢复前是否有检查清单？Web 如何引导用户？

---

### 逐一解决

**悬挂一（DecisionStore 跨进程）**  
WebAPI 以只读方式打开同一 SQLite 文件（SQLite WAL 模式支持多进程读写）。路径由配置指定，TradingNode 停止时 WebAPI 仍可读历史数据。现有架构无需改变。

**悬挂二（Redis 订阅位置）**  
WebAPI `lifespan` 启动时，启动 Redis Pub/Sub 订阅异步任务（asyncio）。订阅频道：`pub:{node_id}:alert`、`pub:{node_id}:order`、`pub:{node_id}:signal`、`pub:ai_suggestion`。收到后调用已有 `broadcast_event()` 推送 WebSocket。

**悬挂三（API 兼容性）**  
不改 URL 路径，新增可选 `?mode=live|paper` query param，默认 `live`。内部拼接 `{exchange}_{mode}` 查 node。前端节点选择器传完整 node_id，旧接口保持兼容。

**悬挂四（BracketOrderStatus 写 Redis）**  
ProtectionEngine 更新 BracketOrderStatus 时，同步写入 Redis `state:{node_id}:bracket:{parent_order_id}`（HSET，关键字段：tp/sl 价格、距离百分比、状态）。频率：价格变化 >0.1% 或每 5 秒，取先发生的。改动点：`ProtectionEngine._update_bracket()` 加 `state_manager.sync_bracket()` 调用。

**悬挂五（DYNAMIC_CONFIG）**  
策略实验室参数修改和风险大脑阈值配置，**标为「依赖底层 DYNAMIC_CONFIG 实现，先做只读展示」**。底层实现后再开放写入，避免用户改了但没生效的假象。

**回测集成**  
回测 Web 集成为独立子模块。回测结果通过 `/backtest/` API 查询。回测决策数据 node_id 格式为 `backtest_{run_id}`，与 live/paper 同源但隔离。

**close_reason**  
`close_reason` 加在 `BracketOrderStatus`。TP 触发写 `"TP"`，SL 写 `"SL"`，R1 强制平仓写 `"R1_halt"`，手动平仓写 `"manual"`。需在 ProtectionEngine、RiskEngine、CommandHandler 各自平仓逻辑里写入。

**挂单超时**  
Web 展示「挂单 X 分钟未成交」告警，具体超时阈值和自动取消逻辑标为待定（需与交易所 GTC/IOC 类型配合），列入后续迭代。

**模块间跳转技术规范**  
所有跨模块跳转通过 URL query params：`?node=binance_live&filter_rule=R2&filter_decision=DENIED&filter_symbol=BTCUSDT`。每个模块进入时读 URL params 自动应用过滤器。可书签化、可分享、不需要全局状态管理。

**主屏布局**  
- 顶栏（常驻）：节点选择器 + 节点状态 + 模式颜色标签 + 告警图标 + 紧急操作按钮  
- 主区默认：左 1/3 = 节点健康卡片（状态 + 数据新鲜度）；右 2/3 = 持仓摘要表  
- 告警条（条件显示）：有未处理告警时，主区顶部展开  
- AI 建议卡片（条件显示）：有待确认 Tier 2/3 时，浮出建议卡片  

**AI 聊天窗口位置**  
全局浮窗，右下角固定入口。展开后占右侧 1/3 宽度，不遮挡主内容。聊天记录和建议历史在同一浮窗内用 Tab 区分。

**R8 强平距离**  
依赖 `liquidation_price` 字段，需确认底层数据。若有则展示，若无显示「暂无数据」，不展示假数值。

**HALTED 恢复**  
自动恢复：次日 UTC 0 点重置日亏损，HALTED 自动解除。Web 展示：HALTED 原因 + 预计自动恢复时间 + 「手动提前恢复」按钮（Tier 3 确认）。

---

## 最终共识：全局设计决策清单

| 决策编号 | 决策内容 | 来源轮次 | 状态 |
|----------|----------|----------|------|
| D-01 | Web 只读 state/pub，只写 cmd/config；AI 与人类走同路径 | 第1轮 | ✅ 共识 |
| D-02 | 七大业务模块：运维监控、决策实验室、仓位生命周期、风险大脑、策略实验室、实时行情、AI 交易员 | 第2轮 | ✅ 共识 |
| D-03 | 模块间上下文跳转通过 URL query params 实现，可书签化 | 第5轮 | ✅ 共识 |
| D-04 | Node ID 改为 `{exchange}_{mode}`，API 加 `?mode=` 兼容参数 | 第4/5轮 | ✅ 共识 |
| D-05 | Web 顶栏改为节点选择器，live/paper/backtest 颜色区分 | 第4/5轮 | ✅ 共识 |
| D-06 | DecisionStore：WebAPI 只读同一 SQLite 文件（WAL 模式） | 第5轮 | ✅ 共识 |
| D-07 | ProtectionEngine 写 BracketOrderStatus 到 Redis，频率：变化>0.1% 或每5秒 | 第5轮 | ✅ 共识 |
| D-08 | WebAPI lifespan 启动 Redis Pub/Sub 订阅异步任务，调 broadcast_event() 推 WebSocket | 第5轮 | ✅ 共识 |
| D-09 | 统一告警 schema（alert_id/ts/node_id/type/severity/message/context/suggested_action） | 第4轮 | ✅ 共识 |
| D-10 | 操作审计：WebAPI 中间件统一拦截写操作，与 AI 审计共用格式，actor_type 区分 | 第4轮 | ✅ 共识 |
| D-11 | DataEngine 写 K 线时同步更新 candle_ts；超5s 标黄，超30s 发 alert | 第4轮 | ✅ 共识 |
| D-12 | AI Tier 2 生产模式不自动批准，超时降为 ALERT；模拟/回测保留自动批准 | 第3轮 | ✅ 共识 |
| D-13 | AI 工具：读工具无需审批；写工具生成 PendingAction 进建议卡片，用户确认后执行 | 第3轮 | ✅ 共识 |
| D-14 | AI 所有数值来自工具调用，不来自 LLM 自由生成，回答必须附数据来源和时间戳 | 第3轮 | ✅ 共识 |
| D-15 | AI 聊天窗口为全局浮窗，右下角，展开占右侧 1/3 宽度 | 第5轮 | ✅ 共识 |
| D-16 | 主屏布局：顶栏 + 节点健康卡片 + 持仓摘要表；告警条和 AI 建议卡片条件展示 | 第5轮 | ✅ 共识 |
| D-17 | 策略实验室和风险大脑配置写入：先做只读，依赖底层 DYNAMIC_CONFIG 实现后再开放 | 第5轮 | ✅ 共识（有前置依赖） |
| D-18 | close_reason 加入 BracketOrderStatus，由 ProtectionEngine/RiskEngine/CommandHandler 各自写入 | 第5轮 | ✅ 共识 |
| D-19 | HALTED 恢复：次日自动 + 手动提前恢复（Tier 3）；Web 展示原因和预计恢复时间 | 第5轮 | ✅ 共识 |
| D-20 | 挂单超时展示告警，自动取消逻辑列入后续迭代（依赖交易所订单类型） | 第5轮 | 🔜 待定 |
| D-21 | R8 强平距离：有 liquidation_price 数据则展示，无则显示「暂无数据」 | 第5轮 | ✅ 共识 |

---

## 实施优先级清单

### 🔴 P0：基础设施（所有模块的前提）

| 编号 | 任务 | 依赖决策 | 改动位置 |
|------|------|----------|----------|
| I-01 | Node ID 改为 `{exchange}_{mode}`，API 加 `?mode=` 参数 | D-04 | TradingNode, deps.py, 所有路由 |
| I-02 | 统一告警 schema，所有发 alert 的地方遵守 | D-09 | RiskEngine, ProtectionEngine, DataEngine |
| I-03 | WebAPI lifespan 启动 Redis Pub/Sub 桥接任务 | D-08 | webapi/app.py |
| I-04 | DataEngine 写 K 线时同步更新 candle_ts；超阈值发 alert | D-11 | DataEngine, Cache |
| I-05 | 操作审计中间件，统一记录所有写操作 | D-10 | WebAPI middleware |

### 🟠 P1：底层数据补全（业务模块的数据依赖）

| 编号 | 任务 | 依赖决策 | 改动位置 |
|------|------|----------|----------|
| I-06 | ProtectionEngine 写 BracketOrderStatus 到 Redis | D-07 | ProtectionEngine |
| I-07 | close_reason 写入各平仓来源 | D-18 | ProtectionEngine, RiskEngine, CommandHandler |
| I-08 | DYNAMIC_CONFIG 底层实现（风控参数热加载） | D-17 前置 | RuntimeConfig, RiskEngine |

### 🟡 P2：Web 业务模块

| 编号 | 任务 | 依赖决策 |
|------|------|----------|
| I-09 | 运维监控中枢（Node 健康 + 数据新鲜度 + 告警中心） | I-01..04 |
| I-10 | 决策与信号实验室（决策因果链展示、过滤、统计） | I-01 |
| I-11 | 仓位生命周期管理（持仓表、全链路时间线、手动干预） | I-06, I-07 |
| I-12 | 风险与合规大脑（R1-R8 实时使用率 + 紧急操作，配置先只读） | I-02, I-08 |
| I-13 | 主屏布局（顶栏 + 节点健康 + 持仓摘要 + 条件告警区） | I-09, I-11 |

### 🟢 P3：增强功能

| 编号 | 任务 | 依赖决策 |
|------|------|----------|
| I-14 | 策略实验室（参数展示、DYNAMIC_CONFIG 实现后开放修改） | I-08 |
| I-15 | AI 工具层（读工具 + 写工具 + 建议卡片） | I-05, I-09..12 |
| I-16 | AI 聊天窗口（自然语言 + 工具调用 + 数据溯源） | I-15 |
| I-17 | AI 主动巡检（扩展 Observer，定时拉取全局状态） | I-15 |
| I-18 | 跨模块 URL 跳转（query params 自动过滤） | I-09..12 |

---

*讨论结束。所有决策经全员审计通过，已记录在 D-01 至 D-21。实施时按 P0→P1→P2→P3 顺序推进，不可跳过前置依赖。*
