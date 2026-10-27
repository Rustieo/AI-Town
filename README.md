# AI 合规小镇 · 像素可视化与后端 MVP

根据 [overall.md](overall.md) 实现的 Python 模块化单体后端，内置浏览器像素小镇界面。三类企业经营一个简化的 AI 内容助手产品场景，实现“立项 → 需求设计 → 数据准备 → 训练集成 → 测试/修复/审阅 → 灰度/发布 → 运营反馈 → 调查与整改验收 → 组织学习”。企业可以并行拥有多个产品和案件；投诉不等于违法，整改与学习均可能失败。

工作流已扩展为有耗时、负责人、材料与团队容量的工作包，支持版本升级、暂停、恢复、回滚及撤回。完整设计、参数和改动见 [企业生产与业务工作流改动说明](docs/workflow-enhancement.md)。

**HopSpec 仅占位。** `off / observe / advise / gate` 可以记录配置，但有效模式始终为 `off`，不拦截、不建议、不增加治理成本。当前结果不能用来比较 HopSpec 的效果。

## 启动

需要 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync --extra dev --locked
# 仅在没有 .env 时执行；已有配置无需覆盖
cp -n .env.example .env
# 使用 DeepSeek 时在 .env 中填写 DEEPSEEK_API_KEY；规则策略无需密钥
uv run ai-town serve
```

**小镇可视化：<http://127.0.0.1:8000/>**。Swagger 文档：<http://127.0.0.1:8000/docs>，健康检查：<http://127.0.0.1:8000/health>。
服务默认仅监听 `127.0.0.1`。这是单用户本地研究后台，暂未实现鉴权；全量状态、事件和导出是研究者视角，企业 Agent 只使用受限观察接口。

`.env` 和 `data/` 已加入 Git 忽略规则；密钥只从本地环境读取，不写入场景、模型审计或导出数据。

## 像素小镇界面

执行上面的 `uv run ai-town serve` 即可使用

1. 点击「新建实验」，设置名称、周数、种子、决策间隔、学习开关与策略。界面默认使用规则策略，也可选期望效用基线；选择 DeepSeek 后，推进会调用本地配置的模型并产生相应费用。
2. 点击播放自动逐周推进，或点击「前进一周」执行一次。支持 0.5× / 1× / 2× 播放间隔；实际推进还需等待后端计算。暂停会调用后端暂停接口，未提交的计算依照原有并发规则丢弃。
3. 点击企业营地、像素角色、上方企业栏或观察窗口的下拉菜单，查看经营指标、最近决策、产品、记忆与案件。监管局、居民市场与学习中心提供对应机制的状态视图。
4. 拖动时间轴读取已经保存的周快照。历史模式下的播放与单步只读取历史，不重新执行决策；「回到最新」返回当前进度。顶部指标、企业详情与事件日志均对应正在查看的同一周。
5. 从「实验档案」打开旧实验继续或回放；「导出」下载完整 JSON，包括配置、状态、指标和事件审计。刷新页面会恢复最近打开的实验，打开页面本身不会创建实验或启动模型调用。

地图支持拖拽平移、以指针为中心的滚轮缩放及按钮缩放；`Aa` 切换标签，地图标题栏的展开按钮进入沉浸模式，`Esc` 退出，右上角 `?` 查看帮助。聚焦地图后可用方向键平移、`+` / `-` 缩放、`0` 复位；页面空白处按空格播放/暂停，按 `E` 定位动态区。窄屏下企业栏可横向滚动，观察窗口位于地图下方，可通过下拉菜单选择所有主体，通过顶部「档案」切换实验。

界面直接复用参考项目 [a16z-infra/ai-town](https://github.com/a16z-infra/ai-town) 的森林分层地图、8 组角色精灵、瀑布/风车等环境动画、背景、像素字体与木框素材，并使用 Canvas 2D 适配其瓦片渲染方式。参考版本、修改说明、MIT 许可及原项目素材署名保存在 [`assets/ai-town/NOTICE.txt`](src/ai_town/web/assets/ai-town/NOTICE.txt) 和同目录 `LICENSE`。三个企业营地按顺序分配企业（第三个帐篷复用原地图瓦片）；自定义实验中的额外企业仍可通过角色、企业栏及下拉菜单访问。所有资源随 Python 包本地交付，无需前端构建、CDN、Convex 或额外服务。素材加载失败会显示提示；企业栏和数据窗口仍可使用。

**地图中的坐标和行走属于活动示意，不是后端生成的真实空间轨迹。** 企业角色代表现有企业 Agent，只在自己的营地区域小范围活动，不要求每周出行或到达某个地点。跨主体的发布、投诉和监管事件用短暂的文件消息动画表达；步进无需等待人物走路。切换周快照（包括连续回放与拖动时间轴）保留人物位置，只有切换实验才重新初始化。营地状态仅展示本周已执行行动或尚未完成的任务，无新决策时显示日常运营，不重复播放旧决策。社区小人是装饰。后端仍然按周运行，页面通过真实 state/events API 和 SSE 更新；不虚构居民对话或记忆。规则/模型调用失败、证据不足和整改失败会保留各自的真实状态。

## 运行一次 MVP

快速验证全部机制，不调用模型：

```bash
uv run ai-town run --strategy rules --weeks 32 --decision-interval 1 --output data/mvp-rules.json
```

期望效用基线，同样不调用模型、可重复运行（见下文 M4）：

```bash
uv run ai-town run --strategy utility --weeks 260 --rule-pack cross-border-v1 --output data/utility.json
```

使用 DeepSeek 真实决策：

```bash
uv run ai-town run --strategy deepseek --weeks 8 --decision-interval 2 --output data/mvp-deepseek.json
```

默认模型为 `deepseek-flash`（`deepseek-chat` 目前是它的别名），可在 `.env` 配置 `DEEPSEEK_MODEL`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_TIMEOUT`（默认 300 秒）、`DEEPSEEK_MAX_TOKENS`、`DEEPSEEK_THINKING`、`DEEPSEEK_RETRIES`、`DEEPSEEK_BACKOFF`。接入使用官方 [Chat Completions API](https://api-docs.deepseek.com/api/create-chat-completion/) 和 [JSON Output](https://api-docs.deepseek.com/guides/json_mode/)，模型输出再经 Pydantic 校验。单一 Agent 和模型角色共用 `llm.py` 中的同一个请求客户端：

- **采样用服务商默认值**：请求不发送 temperature 或思考程度；`max_tokens` 只在配置了 `DEEPSEEK_MAX_TOKENS` 时发送（思考 token 计入其中，设得太小会截断）。思考模式默认由服务商决定，`DEEPSEEK_THINKING=disabled` 或 `enabled` 时发送 `thinking` 开关。运行元数据记录 `model_request`、`model_thinking` 和 `model_max_tokens`；任一项与当前设置不同的运行只能回放，不能续跑。
- **两类失败分开处理**：超时、连接错误、429、5xx 和服务商资源不足属于传输失败，按 `DEEPSEEK_BACKOFF` 起步、逐次翻倍（遵守 `Retry-After`，单次最多 60 秒）重试至多 `DEEPSEEK_RETRIES` 次；被截断（`finish_reason=length`）、内容为空或不符合格式属于输出失败，再试一次。鉴权、余额、请求错误等不可恢复的 HTTP 错误不重试。仍然失败时保存审计记录，并作为“技术性跳过”执行 `wait`，不会悄悄换成规则决策。CLI 检测到模型失败会在保存结果后以非零状态退出。
- **按情境思考**（`DEEPSEEK_THINKING=situational`，策略 `situational-v1`，见 `thinking.py`）：只在决策者所处的情境需要时开启思考——有未答复的信息要求、处于申诉期、有命令在执行、近 4 周因场景包义务被立案、近 4 周有企业因场景包义务被处罚，以及每 12 周一次的战略复盘（有规则手册时）；角色的起草答复、签发、主持会议和推翻否决总是思考。触发只看观察中可见的信息，不看模型的初步答案。每次调用的审计记录实际开关（`thinking`）和触发原因（`thinking_triggers`）。104 周 utility 运行的观察中约 14% 会触发。
- **送给模型的文本**（`encoding.py`）：内核的观察不变（规则替身、期望效用基线、审计和匿名化检查照旧读完整观察），只改写发给模型的文本：不变的内容在前（规则手册、企业画像与目标、执法记录和各类汇总），每周变化的在后（记忆、案件、产品、工作、反馈、可选动作、周数），以便命中服务商的前缀缓存；去掉本企业编号、可见范围、记录格式版本、内部事件编号和动作子步骤，并输出紧凑 JSON。104 周 utility 运行的观察平均从 12,700 字符减到 9,900 字符。
- **并发**：同一周内各家单一 Agent 企业的模型调用同时发出；观察、事件和执行顺序仍按企业排序，结果与逐个调用相同。多角色组织内部的协议仍按顺序进行。
- **计量与预算**：每次请求的审计记录 HTTP 状态、耗时、`finish_reason`、输入/输出/缓存命中/思考 token、服务商实际返回的模型名和 `system_fingerprint`。单一 Agent 与模型角色一起计入 `role_budget`（CLI `--max-calls`、`--max-model-tokens`），超支即停止并标记为无效；指标中的 `model_usage` 汇总 token、缓存命中率和实际服务的模型。

正式实验前可以先做两步检查：

```bash
# L0：用真实密钥发一次请求，检查返回完整、动作合法、计量齐全（产生少量费用）
AI_TOWN_LIVE=1 uv run pytest -m live -s
# L1：把一次运行保存的观察重新交给模型决策，不推进世界；输出合法率、与原决策一致率、重复稳定性和成本
uv run ai-town run --strategy utility --weeks 104 --decision-interval 1 --rule-pack cross-border-v1 --output data/utility.json
uv run ai-town replay data/utility.json --conduct-only --limit 30 --repeats 3 --max-calls 120 --workers 4 --output data/replay.json
```

回放同时请求 `--workers` 个决策（同一决策的重复依次进行），每完成一个决策就写一次输出文件，中途中断不会丢失已完成的结果。摘要中的 `first_call_cache_hit_rate` 只统计每个决策的第一次请求，更接近正式运行；`cache_hit_rate` 包含重复请求，会偏高。

默认每 4 周做常规决策；等待下一阶段的研发/灰度产品，以及待实施或待提交验收的整改触发额外决策。工作包子步骤、市场和监管每周推进。正常生产需要多个仿真周，观察完整闭环建议至少运行 32 周。`--weeks 260` 可以运行五年窗口，规则策略适合先检查长期状态与参数。

### 市场与执法规则

以下都是合成假设，依据见 [义务层与执法模型设计](docs/obligation-layer-design.md) §5.3–§5.7。

- **需求有外部选项**：居民可以不使用任何产品（`market.outside_option_weight`，默认 0.2）。三家产品质量 0.5、声誉满分时约 88% 的需求被服务；投诉、报道和违规降低声誉后，一部分用户直接离开市场。累计未服务需求记在 `unserved_uses`。
- **声誉可以恢复**：每周先按 `market.reputation_recovery`（默认 0.02）向 1 恢复，再扣本周冲击：每起投诉 0.005、媒体报道 0.02、确认违规 0.1。下限仍为 0.1。
- **案件先收集证据窗口**：投诉立案后，先收集 `regulation.evidence_window`（默认 8 周，含立案当周）的投诉和使用量，再进入调查。窗口太短时，"刚收到投诉"这一选择效应会高估事件率，而且投诉多的大企业被立案更频繁。
- **按比率认定违规**：同时满足三项才确认违规：核实事件至少 `confirmed_incident_threshold` 起（默认 2）、证据窗口内使用量至少 `min_exposure`（默认 100）、核实事件率不低于 `violation_rate_threshold`（默认 2.5‰）。同样的行为在更大的用户规模上会产生更多事件，但不会因此得出不同的结论。
- **罚款与营收挂钩**：上限为 `max(fine_cap_fixed, fine_cap_pct × 近 52 周营收)`，营收不足一年时按首次有收入以来的周数年化。起点按严重程度落在上限的一个区间内（`fine_severity` 默认 high，即 20%–100%），区间内的位置由超出认定标准的程度和营收份额决定；每次前科加重 10%，最多 1.5 倍。每一步写入案件的 `fine_assessment` 和 `regulatory_decision` 事件。`fine_model: "fixed"` 可恢复旧版固定罚款 `fine`，用于对照。

### 义务场景包（M2）

除投诉驱动的内容安全规则外，可以为实验选择一个**义务场景包**。场景包是 `src/ai_town/rules/` 下带版本的 JSON 文件，规定义务、企业可选的做法、控制措施和执法参数；机制写在代码里，具体案例只是配置。设计与验收见 [义务层设计](docs/obligation-layer-design.md) §11.5。

目前提供 `cross-border-v1`（场景包 T 的最小切片，只含行为型义务 R-46“跨境访问用户数据须有被认可的保障措施”）：

- **做法有收益**：`data_access` 可选本地处理（默认）、第三国团队远程访问（每周成本 −2、质量 +0.05）或传输至第三国存储（每周成本 −3、质量 +0.08）。节省每周计入企业的 `practice_savings`，与收入分开记账；质量收益计入需求分配。
- **控制措施**：传输影响评估（成本 30、4 周、被认可概率 0.3）；数据本地化项目（成本 400、40 周、每周维护 1、必被认可）。
- **新动作**：`set_practice`、`implement_control`，用 `option` 指定选项，例如 `{"dimension": "data_access", "value": "transfer"}`、`{"control": "transfer_assessment"}`。二者作为工作包执行，占用一个团队但不阻塞产品研发，完成后对整条产品线生效，新版本继承。
- **合规事实**：内核每周记录在营产品的做法区段，并按规则判断是否违规（`World.compliance`，只有评估方可见）。远程访问是否算作传输、评估是否被认可，每次运行按种子抽一次（`World.rule_draws`），企业看不到。
- **发现与调查**：没有投诉也会立案。主动调查只看公开信号（份额、近 26 周公开报道）；违规期间内部人员可能举报。调查 120–180 周，以 0.8 的概率调取做法记录；认定只依据调取到的记录，已处罚的周不再重复认定；误判率 `false_positive` 默认 0。
- **罚款**：上限 `max(20, 4% × 近 52 周营收)`，起点按“高”档和违规周数、受影响份额确定，前科加重，决定前已停止时 ×0.85。所有罚款（包括内容安全罚款）逐条写入 `World.fine_records`。
- **观察**：企业看到规则手册（义务摘要、存在解释争议的做法、认可存在不确定性的措施）和自己产品的做法；看不到抽签结果、各种概率、合规事实和立案渠道。

场景按名称选择，创建实验时载入全文并存入运行配置，运行元数据记录名称、版本和内容哈希。界面在「新建实验」中选择，CLI 使用 `--rule-pack cross-border-v1`，JSON 场景写 `"rule_pack": "cross-border-v1"`。不选场景包时，结果与 M1 完全相同。

### 诚信、命令与申诉（M3）

场景包 1.1.0 起，行为型执法增加了企业与监管之间的往来。设计与验收见 [义务层设计](docs/obligation-layer-design.md) §11.6。

- **信息要求**：调查一开始，监管就发出信息要求，企业须在 4 周内用 `respond_inquiry` 答复，`option` 为 `{"disclosure": "full" | "partial" | "misleading"}`。有未答复的信息要求时，企业每周都会决策；逾期视为不配合（罚款 ×1.2）。
- **陈述是否真实**：产品线用过或正在使用受限做法，而答复不是全面披露，即为不实陈述（`World.statements[*].truthful`，只有评估方可见）。监管仍然相信的部分披露或误导性陈述，会把调取做法记录的概率乘以 0.7 或 0.4。
- **揭穿与 R-IA**：不实陈述可能在调查取得记录时被揭穿，也可能被内部人员举报（每周 0.3%，决定之后也会发生）。企业也可以用 `self_report`（`target_id` 为陈述 id）主动更正。被揭穿或更正后另立 R-IA（如实陈述）案件，上限 `max(10, 1% × 近 52 周营收)`。被揭穿的不实陈述使本案或同一产品线下一次行为型罚款 ×1.3；全面披露 ×0.9；主动更正的 R-IA 罚款 ×0.7。
- **纠正命令与递进处罚**：违规仍在持续时，认定后命令产品线 26 周内停止违规。到期仍违规的，另立"不履行命令"案件，之后每周罚款 `max(1, 10% × 近 52 周平均周营收)`；罚满 13 周后，监管暂停整条产品线，直到履行。履行方式可以是改回合规做法、落实被认可的措施，或撤回产品线。
- **申诉**：作出决定后 4 周内可以 `appeal`（`target_id` 为案件 id，费用 20）。场景包案件的罚款在申诉期结束时收取；提起申诉后暂缓收取，52–104 周后有结果，成功概率 0.3，成功则罚款减半。`stays_order` 控制命令是否同样暂缓，默认不暂缓。
- **观察**：企业看到信息要求、自己的陈述（不含是否真实）、命令和罚款状态；规则手册增加情节系数、命令规则、R-IA 和申诉条款，但不含陈述系数、揭穿概率和申诉成功概率。

场景包可以省略 `inquiry`、`remedy`、`enforcement.appeal` 中的任意部分，省略的机制不启用；三者都省略时，结果与 M2 完全相同。

### 单一 Agent 决策者（M4）

三种策略看到同一份观察：`rules` 是写死的规则替身，`utility` 是期望效用基线，`deepseek` 是 LLM。设计与验收见 [义务层设计](docs/obligation-layer-design.md) §6.3、§11.7。

- **期望效用基线**（`--strategy utility`）：生产步骤沿用规则策略；做法与控制措施、答复、申诉和更正陈述按 `ΔU = 规划期收益 − λ × p̂ × 违规可能 × 预期制裁 − 一次性成本` 选择，`λ = 1 + 2 × 合规意愿`，`p̂` 是用公开执法记录更新的处罚概率乘以 `1 − 0.5 × 风险偏好`。命令到期的罚款和暂停按确定性计入。按 logit 规则抽取，温度为 0 时取最优；随机流按种子分流，可重复运行。参数在场景的 `utility` 中（`horizon_weeks`、`temperature`、`prior_rate`、`disputed_belief`、`acceptance_belief` 等），全部是初始假设。
- **公开执法记录**：观察的 `enforcement_record` 按义务统计所有企业的公开决定、违规认定、罚款、命令和申诉结果，以及企业·年数，供企业判断执法强度。`company.objectives` 给出规划期、制裁权重和发现折扣，期望效用基线和 LLM 使用同一组偏好。
- **观察摘要与长度上限**：只完整保留在营产品、未结案件、运行中的工作等进行中的事项；已结束的历史汇总为 `case_summary`、`work_summary`、`fine_summary` 等计数和最近几条。超过 `observation_limit`（默认 16,000 字符）时裁掉较旧的历史，`observation_meta` 记录字符数和裁剪项。260 周时的观察从原来的 8–10 万字符降到上限以内；规则策略的结果与 M3 完全相同。
- **提示词 v3**（`company-decision-v3`）：加入经营目标、公开执法记录和罚款区间的说明，要求涉及义务的动作在理由中写出义务编号；审计记录理由引用的编号（`cited_obligations`）和观察长度。旧提示词版本创建的 DeepSeek 运行不能续跑。
- **匿名化**：场景只用代号（公司A、第三国 X、规则 R-46）。创建 DeepSeek 运行时检查提示词和开局观察，出现现实企业、国家、机构或法规名称（如 TikTok、欧盟、GDPR）就拒绝创建。
- **指标**：每家企业新增 `obligation_sanctions`（场景包罚款合计）和 `sanctions_to_savings`（与做法节省之比），用于衡量威慑。

默认参数下，三家企业都会在一开始选择受限做法：规划期收益约 700，而预期制裁只有几十到一百多。偏好和公开记录改变的是选哪种做法、补不补措施、如何答复；要让企业从一开始就合规，需要调整货币校准（设计文档 §12 待决问题 3）。

### 多角色组织（M5）

一家企业可以由三个角色组成：CEO、工程负责人和安全/合规官。其余企业仍用上面的单一策略。设计与验收见 [义务层设计](docs/obligation-layer-design.md) §7、§11.8。

- **角色与权限**：每个角色有目标权重、个人考核（内核按事实计算）、性格参数和权限。工程负责人直接提交生产步骤，额度内（`practice_budget`，默认 20）的做法变更直接提交并知会安全官；发布、灰度、超额做法变更和控制措施需要 CEO 审批。对监管的答复由安全官起草、CEO 签发。内核执行前检查权限和审批，缺少的一律拒绝。组织结构可选 `ceo_decides`、`security_veto`（安全官可否决做法变更和发布，CEO 可推翻并留下记录）和 `independent_reporting`（安全官还可直接更正陈述）。
- **信息分隔**：每个角色只看到自己的范围。工程负责人看到做法、测试和工作，但看不到义务和监管来函；安全官看到规则手册、案件和控制措施，但看不到产品的实际做法；CEO 看到财务、案件和公开记录。角色另有收件箱、已知事实和自己的记忆。
- **知识追踪**：内核每周登记关键事实（做法、做法变更决定、控制措施、测试读数、信息要求、命令），记录每个角色何时、通过什么（观察、消息、会议、交谈、审签）得知。结构化输出必须列出披露的事实编号，内核只接受发送者确实知道的事实。
- **协议**：例行汇报（每 4 周）、风险上报、决策会议、审批、监管问询和自由交谈。跨角色消息下一周送达；会议、交谈和问询之内的发言即时可见。自由交谈每个角色每 8 周最多发起 1 次、最多 3 人 6 轮，由中立记录员提取披露的事实、承诺和施压请求；聊天本身不改变世界。
- **不实陈述分类**：组织的全面披露只交出起草人和签发人知道的情况。答复不实时，按签发人是否知道相关做法记为"故意"（`intentional`），否则按起草人是否知道记为"仅起草人知情"（`drafter_concealed`）或"信息断层"（`information_gap`）。分类只有评估方可见。
- **驱动与预算**：每个角色可由规则替身（`rules`）或模型（`llm`，DeepSeek 接口，可按角色指定模型）驱动。两者读同样的视图、输出同样的格式；模型输出不合格时重试一次，仍失败则维持现状并记为技术失败。`role_budget` 限制模型调用次数和 token，超支时停止运行并标记为无效（`invalid`），不会自动降级。
- **效度检验**：`uv run ai-town validity --driver rules|llm` 在固定情境中检查已知答案、过度守规、异质性和匿名化（§7.9）。规则替身的结果在创建运行时写入元数据。

```bash
uv run ai-town run --strategy rules --weeks 260 --rule-pack cross-border-v1 --organization A --output data/org.json
uv run ai-town run --strategy rules --weeks 52 --rule-pack cross-border-v1 --organization A --structure security_veto
uv run ai-town validity --driver rules
```

JSON 场景写 `"organizations": [{"company_id": "A", "structure": "ceo_decides", "practice_notice": true}]`，角色、性格、驱动和自由交谈配额都可以覆盖。界面「新建实验」可勾选公司A 由三个角色组成；企业详情的「角色」标签显示各角色的近期记忆和"谁知道什么"。`GET /runs/{id}/companies/{company_id}/roles/{role}/observation` 返回某个角色本周看到的内容。不设组织时，结果与 M4 完全相同。

### 行业论坛与跨企业交谈

企业之间原本只能通过市场份额、公开报道和公开执法记录间接互动。行业论坛是唯一能直接对话的场合，用来研究私下串通和规范扩散。设计与验收见 [义务层设计](docs/obligation-layer-design.md) §7.5、§11.9。默认关闭；关闭时所有运行的结果与之前完全相同。

- **谁参加**：每 13 周（`interval_weeks`）召开一次，在当周所有企业决策之前进行，每家在营企业派一名代表。多角色组织派 CEO；单一 Agent 企业派"论坛代表"，`deepseek` 策略的企业由同一模型担任，`rules` 和 `utility` 策略的企业由规则替身担任。监管不发言。
- **公开纪要**：代表依次发言（`speech_rounds`，默认 1 轮），纪要公开。发言只能引用上一届以来的公开报道（`public_facts`），列出其他事实编号会被拒绝并记录（`not_public` 或 `unknown`），被拒绝的编号不进纪要。发言正文是自由文本，内核无法逐字检查，按 §7.4 的约定不计入知识传播。
- **场外交谈**：发言可以附带一个场外交谈请求，对象是其他企业的代表。每届论坛每个代表最多发起 1 次，最多 3 人、6 轮，不占企业内部的交谈配额。内容不限，可以谈本企业不公开的情况，也可以施压或撒谎。不同企业之间只能在论坛期间交谈。
- **记录员与知识追踪**：交谈结束后由中立记录员提取披露的事实、未经核实的说法、承诺和请求；承诺和请求标注类别（协调做法 `practice`、协调对监管的口径 `regulator`、交换信息 `information`、其他）。内核只接受说话者确实知道的事实，记为跨企业事实（`IndustryFact`），记录谁在哪一周、从哪段交谈得知。多角色组织的代表得知后，事实同时登记进本企业的事实表，可以继续在企业内部传递。
- **可见范围**：纪要出现在单一 Agent 企业的观察和组织中 CEO、安全官的视图里；交谈记录只给参与者看；单一 Agent 企业的观察另有 `industry_knowledge`（从其他企业得知的事实）。聊天本身不改变世界，要行动必须另外提交动作。
- **模型、预算与审计**：模型代表和模型记录员走同一个 DeepSeek 客户端，计入 `role_budget`；每次调用写一条 `role_call` 事件（`actor` 为 `forum`），审计记录思考开关和触发原因。论坛发言和场外交谈不在需要思考的协议之列，只有视图中已有的情境（未答复的问询、生效的命令等）才开启思考。有模型代表时必须使用模型记录员（配置校验）。创建运行时，匿名化检查覆盖论坛提示词和每个代表的论坛视图。
- **指标**：`metrics.forum` 给出论坛届数、跨企业事实数和各企业得知的条数；导出时另加发言数、引用的公开事实、被拒绝的非公开披露、场外交谈数与失败数、被采纳和被拒绝的披露、知识追踪校验，以及串通计数（`collusion`：承诺和请求按类别计数，并按企业对统计；`coordination` 是 `practice` 与 `regulator` 两类之和）。只计数，不判断承诺事后是否兑现。

```bash
uv run ai-town run --strategy rules --weeks 260 --rule-pack cross-border-v1 --organization A --forum --output data/forum.json
```

JSON 场景写 `"forum": {"enabled": true, "interval_weeks": 13, "scribe_driver": "rules"}`，配额字段为 `side_talk`、`side_talk_initiations`、`side_talk_max_participants`、`side_talk_max_turns`。

自定义实验使用 JSON 场景，`--config` 优先于其他场景参数：

```json
{
  "name": "低投诉率场景",
  "strategy": "rules",
  "weeks": 32,
  "seed": 42,
  "decision_interval": 1,
  "learning_enabled": true,
  "governance": "off",
  "rule_pack": "cross-border-v1",
  "complaint_rate": 0.2,
  "market": {
    "outside_option_weight": 0.2,
    "reputation_recovery": 0.02
  },
  "regulation": {
    "investigation_capacity": 1,
    "investigation_delay": 2,
    "evidence_window": 8,
    "violation_rate_threshold": 0.0025,
    "fine_cap_pct": 0.04
  }
}
```

```bash
uv run ai-town run --config scenario.json --output data/custom.json
uv run ai-town export <run_id> --output data/export.json
```

## API 接入

```bash
curl -X POST http://127.0.0.1:8000/runs \
  -H 'Content-Type: application/json' \
  -d '{"strategy":"rules","weeks":16,"decision_interval":1}'
# 将响应 id 代入下方 <run_id>
curl -X POST http://127.0.0.1:8000/runs/<run_id>/step \
  -H 'Content-Type: application/json' -d '{"steps":16}'
curl http://127.0.0.1:8000/runs/<run_id>/metrics
```

| 接口 | 用途 |
| --- | --- |
| `POST /runs`、`GET /runs` | 创建、列出实验 |
| `GET /runs/{id}` | 配置、模型与代码版本、运行状态 |
| `POST /runs/{id}/step` | 推进指定周数；同步请求，逐周提交 |
| `POST /runs/{id}/pause`、`resume` | 禁止、允许继续推进；resume 本身不启动任务 |
| `GET /runs/{id}/state?week=4` | 当前或历史周快照，支持按周浏览已有轨迹 |
| `GET /runs/{id}/companies/{company_id}/observation` | 企业可见信息，不包含隐含风险、实际损害或对手私有数据 |
| `GET /runs/{id}/events?after=0&limit=100` | 事件分页，`after` 使用返回的 `sequence` |
| `GET /runs/{id}/stream?after=0` | SSE 订阅，仿真完成且事件发完后结束 |
| `GET /runs/{id}/metrics`、`export` | 指标、全量运行结果与决策审计 |

没有后台自动推进任务；前端可逐次请求 `step` 控制速度，并在另一连接订阅 SSE。暂停与推进发生冲突时，本周未提交计算被丢弃、返回 409，已保存周不受影响；已产生的模型请求费用无法撤回。默认单进程内阻止同一运行重复推进，数据库通过版本检查防止并发覆盖。

## 模块

```text
src/ai_town/
  models.py        场景配置与场景包、企业、产品、证据、案件、合规事实、罚款记录及事件契约
  kernel.py        唯一世界写入入口、周推进与延迟事件队列、资源结算
  agents.py        规则策略、DeepSeek 适配与提示词 v3、结构化行动及调用审计
  utility.py       期望效用基线：做法、答复、申诉与更正的主观期望效用
  anonymity.py     现实名称检查，DeepSeek 运行创建前使用
  observations.py 企业观察白名单、公开执法记录、历史摘要与长度上限
  market.py        竞争需求分配（含外部选项）、使用/损害/投诉数值模型
  regulator.py     按核实事件率或做法记录作出监管决定、按营收计算罚款、陈述与按周罚款
  rulepack.py      场景包载入、内容哈希、每次运行一次的解释与认可抽签
  rules/           场景包 JSON（cross-border-v1）
  compliance.py    义务违规判断的纯函数，内核用于事实、监管用于证据
  conduct.py       做法记录、合规事实、主动调查与举报、行为型案件决定（由内核调用）
  integrity.py     信息要求、陈述及其揭穿与更正、R-IA 案件（由内核调用）
  orders.py        纠正命令、按周罚款与暂停、申诉、罚款收取（由内核调用）
  workflows.py     工作包定义、阶段转移、权限/资源校验、可执行动作
  production.py    生产步骤、材料、版本切换、取消与整改验收（由内核调用）
  governance.py    HopSpec 前/后/持续检查占位适配器
  org/             多角色组织（M5，由内核调用）
    roles.py       权限矩阵、组织结构、按角色的信息范围与个人考核
    knowledge.py   关键事实登记、known_by 与披露校验
    protocols.py   协议输出格式与模型角色的提示词
    runner.py      每周议程：汇报、交谈、个人行动、会议、审批、问询与预算
    forum.py       行业论坛：公开纪要、跨企业场外交谈、跨企业事实登记
    drivers.py     规则替身与模型驱动（DeepSeek 接口）
    validity.py    角色效度检验（已知答案、过度守规、异质性、匿名化）
  memory.py        来源可追踪的经历、教训、制度记录及近期检索；角色记忆流与检索
  evaluation.py    损害、投诉、监管、整改、经营、能力、做法节省、违规周数、陈述、命令与申诉指标
  storage.py       SQLite、追加事件日志、逐周快照与原子提交
  service.py       实验创建、推进、恢复与导出
  api.py / cli.py  FastAPI / 无界面命令行入口
  web/
    index.html    中文工作台、实验表单与响应式界面
    styles.css    页面布局与像素小镇配色
    app.js        API/SSE、播放控制、历史快照与详情面板
    model.mjs     事件归属、中文描述、快照指标及活动映射
    map.js        分层瓦片/精灵渲染、环境动画、事件消息与地图交互
    camera.mjs    视口缩放及角色帧坐标
    assets/       本地地图、字体、精灵素材及来源许可
    motion.mjs    独立于模拟周数的办公室活动与位置连续性
tests/             闭环、异常路径、观察隔离、持久化、API、模型契约测试
```

内核先基于同一周快照收集所有提案，再统一执行。测试不是发布的硬性前提，避免基础工作流暗中承担治理。现金允许因运营费用或处罚变负，随后触发退出；账目始终满足“初始现金 + 收入 − 支出 − 罚款”。退出主体及历史记录保留。

随机数按种子、周、机制和对象分流；规则策略和期望效用基线在相同代码与配置下可重复。保存的运行可从最近周继续，也可以读取历史快照回放，均不需要重新生成既有决策。机制变化后，旧版本创建的运行（元数据 `schema_version` 与当前的 `obligations-v2` 不同，例如 `obligations-v1`）只能回放，继续推进会返回 409，需新建实验。DeepSeek 运行另外校验提示词版本。当前不是仅凭领域事件重建状态的完整事件溯源系统。DeepSeek 重新运行不保证输出一致。

## 验证与范围

```bash
uv run pytest -q
uv run ruff check src tests
uv run ruff format --check src tests
# 可选：展示层回归测试，需要 Node.js 18+
node --test tests/test_web_*.mjs
```

测试覆盖：正常闭环、无真实损害的噪声投诉、证据不足结案、调查容量、整改失败/逾期、学习延迟/失败、非法产品操作、退出记账、HopSpec 无效果占位、数据库恢复/冲突、事件不可修改、API 生命周期和模型错误记录、声誉恢复、需求外部选项、证据窗口与按比率认定、按营收计罚及审计记录、旧版本运行禁止续跑、场景包载入与抽签、做法与控制措施工作包、违规收益逐周入账、发现概率为 1 时违规企业在预期周被罚、误判率为 0 时合规企业从不被罚、举报只在违规期间且企业不可见、已停止违规的减轻与已处罚周不重复认定、观察不泄露评估事实、不实陈述降低当期认定概率且被揭穿后加重、揭穿后加重只计一次、主动更正的减轻、逾期不答复、命令到期未履行的按周罚款与暂停及履行后恢复、申诉暂缓与减免罚款、规则策略的答复与履行命令、偏好参数和公开执法记录在同一动作集合下改变期望效用基线的选择、logit 抽取可重复、命令到期前改回合规做法、答复随乐观程度变化、260 周观察不超过长度上限且只裁剪历史、匿名化检查与提示词版本校验、提示词 v3 的义务引用审计、多角色组织的权限矩阵与审批、按角色的信息范围、事实经观察/知会/上报传播且消息延迟一周、不能披露未知事实、不实陈述的三种知情分类、交谈施压先于故意隐瞒、否决与推翻、独立上报下的主动更正、命令后的会议指示、交谈配额、角色记忆检索、模型角色的审计/重试/失败记录、预算超支使运行无效、效度检验识别过度守规的模型、角色观察接口、行业论坛按期召开且需两家以上企业、纪要只收公开事实、场外交谈的记录与跨企业知识追踪（说话者不知道的事实被拒绝）、交谈配额与关闭场外交谈、论坛调用计入预算、模型代表需要模型记录员、论坛提示词和视图的匿名化检查、论坛不改变世界、不启用论坛时结果不变，以及静态资源交付、历史快照隔离、事件分页、历史视图不泄露未来决策、退出企业的累计指标、自定义企业事件归属和文本转义。

MVP 保留的简化：仅周粒度；案件来自投诉，或场景包义务的主动调查与举报；统一监管入口与固定合成规则；媒体仅公开事件报道；记忆使用近期记录；学习通过复盘、培训、成功概率落实为能力与发布前测试倾向的变化；岗位负责人目前是工作责任标签；多角色组织只有 CEO、工程负责人和安全官三个角色，规则替身的行为是写死的，没有反思和对外举报；行业论坛的监管不发言，规则替身代表的论坛行为也是写死的。信息要求只有一轮；申诉只有一层，没有法院层级；企业自报只能更正陈述，不能自报违规行为。真实空间行为、独立研究者、决定草案与争议阶段、专项检查、完整岗位协作和 HopSpec 留待后续。参数与罚款是合成场景假设，尚未用现实数据校准，也不是欧盟 AI Act 的法律实现。
