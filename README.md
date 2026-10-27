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

1. 点击「新建实验」，设置名称、周数、种子、决策间隔、学习开关与策略。界面默认使用规则策略；选择 DeepSeek 后，推进会调用本地配置的模型并产生相应费用。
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

使用 DeepSeek 真实决策：

```bash
uv run ai-town run --strategy deepseek --weeks 8 --decision-interval 2 --output data/mvp-deepseek.json
```

默认模型为 `deepseek-chat`，可在 `.env` 配置 `DEEPSEEK_MODEL`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_TIMEOUT`。接入使用官方 [Chat Completions API](https://api-docs.deepseek.com/api/create-chat-completion/) 和 [JSON Output](https://api-docs.deepseek.com/guides/json_mode/)，模型输出再经 Pydantic 校验。每次最多尝试两次；鉴权、余额等不可恢复的 HTTP 错误不重试。失败会保存审计记录，并作为“技术性跳过”执行 `wait`，不会悄悄换成规则决策。CLI 检测到模型失败会在保存结果后以非零状态退出。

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
  agents.py        规则策略、DeepSeek 适配、结构化行动及调用审计
  observations.py 企业观察白名单
  market.py        竞争需求分配（含外部选项）、使用/损害/投诉数值模型
  regulator.py     按核实事件率或做法记录作出监管决定、按营收计算罚款
  rulepack.py      场景包载入、内容哈希、每次运行一次的解释与认可抽签
  rules/           场景包 JSON（cross-border-v1）
  compliance.py    义务违规判断的纯函数，内核用于事实、监管用于证据
  conduct.py       做法记录、合规事实、主动调查与举报、行为型案件决定（由内核调用）
  workflows.py     工作包定义、阶段转移、权限/资源校验、可执行动作
  production.py    生产步骤、材料、版本切换、取消与整改验收（由内核调用）
  governance.py    HopSpec 前/后/持续检查占位适配器
  memory.py        来源可追踪的经历、教训、制度记录及近期检索
  evaluation.py    损害、投诉、监管、整改、经营、能力、做法节省与违规周数指标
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

随机数按种子、周、机制和对象分流；规则策略在相同代码与配置下可重复。保存的运行可从最近周继续，也可以读取历史快照回放，均不需要重新生成既有决策。机制变化后，旧版本创建的运行（元数据 `schema_version` 与当前的 `obligations-v1` 不同，例如 `mvp-v2-market`）只能回放，继续推进会返回 409，需新建实验。当前不是仅凭领域事件重建状态的完整事件溯源系统。DeepSeek 重新运行不保证输出一致。

## 验证与范围

```bash
uv run pytest -q
uv run ruff check src tests
uv run ruff format --check src tests
# 可选：展示层回归测试，需要 Node.js 18+
node --test tests/test_web_*.mjs
```

测试覆盖：正常闭环、无真实损害的噪声投诉、证据不足结案、调查容量、整改失败/逾期、学习延迟/失败、非法产品操作、退出记账、HopSpec 无效果占位、数据库恢复/冲突、事件不可修改、API 生命周期和模型错误记录、声誉恢复、需求外部选项、证据窗口与按比率认定、按营收计罚及审计记录、旧版本运行禁止续跑、场景包载入与抽签、做法与控制措施工作包、违规收益逐周入账、发现概率为 1 时违规企业在预期周被罚、误判率为 0 时合规企业从不被罚、举报只在违规期间且企业不可见、已停止违规的减轻与已处罚周不重复认定、观察不泄露评估事实，以及静态资源交付、历史快照隔离、事件分页、历史视图不泄露未来决策、退出企业的累计指标、自定义企业事件归属和文本转义。

MVP 保留的简化：仅周粒度；案件来自投诉，或场景包义务的主动调查与举报；统一监管入口与固定合成规则；媒体仅公开事件报道；记忆使用近期记录；学习通过复盘、培训、成功概率落实为能力与发布前测试倾向的变化；岗位负责人目前是工作责任标签，并非独立 Agent。行为型义务被认定违规后只罚款、不下纠正命令，违规可能持续。真实空间行为、独立研究者、对监管的陈述、纠正命令、申诉、专项检查、完整岗位协作和 HopSpec 留待后续。参数与罚款是合成场景假设，尚未用现实数据校准，也不是欧盟 AI Act 的法律实现。
