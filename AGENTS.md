# AGENTS.md

AI 合规小镇：按周推进的企业合规仿真，研究 AI 企业在经营收益与合规义务之间如何选择——是否采用受限做法、是否如实答复监管、是否在行业论坛上交换信息或私下协调。用户向的概览、运行方式和各机制的说明见 [README](README.md)。

## 项目概要

- **技术栈**：Python ≥ 3.11（uv 管理），FastAPI，Pydantic 2，httpx，SQLite（逐周快照 + 只追加的事件表）。前端是原生 JS 像素小镇（`src/ai_town/web/`），用 node 测试。
- **世界**：三家企业（A 增长型、B 合规型、C 初创）经营 AI 内容助手产品，按周推进"立项 → 研发 → 测试 → 发布 → 运营 → 调查与整改 → 组织学习"；需求按质量 × 声誉分配，有外部选项。监管依据投诉（内容安全）或场景包义务立案、调查、认定、罚款、下达命令、处理申诉；监管是规则，不由模型驱动。
- **场景包**：`src/ai_town/rules/cross-border-v1.json`（场景包 T，原始切片）、`src/ai_town/rules/cross-border-v2.json`（场景包 T2，经参数扫描校准的均衡版，默认即落入刀锋区）与 `src/ai_town/rules/training-data-v1.json`（场景包 D，训练语料来源与授权合规，义务 R-TD，默认即落入刀锋区）。支持多包共存：通过逗号分隔名、列表或重复 `--rule-pack`（以及界面多选框）组合维度/控制/义务互不冲突的场景包（`rulepack.compose_packs`），共享监管调查容量与问询规则。各包内争议做法是否受管辖、不确定控制措施是否被认可，每次运行各抽一次（`rule_draws`，评估方数据）；确定性重资产措施必定被认可。
- **决策者**：策略 `rules`（规则替身）、`utility`（期望效用基线，`utility-v3`）、`deepseek`（大模型策略，名称沿用；供应商由 `AI_TOWN_PROVIDER` 选 DeepSeek 或 OpenRouter，OpenRouter 默认 `google/gemma-4-31b-it`）。也可以把某家企业设为多角色组织（CEO、工程负责人、安全/合规官），角色由规则替身或模型驱动。

## 可开关的机制（默认都关闭）

| 机制 | 配置 | 版本 | 要点 |
| --- | --- | --- | --- |
| 多角色组织 | `organizations` | `org-protocols-v2`、`role-rules-v2` | 信息按角色分隔，内核追踪"谁何时得知哪条事实" |
| 行业论坛 | `forum` | `forum-v5` | 每 13 周公开发言 + 场外交谈；交谈从发起人的问题开始，每句由说话人声明告诉对方的事实、说法、承诺、请求，内核核对后交付原文；没有记录员 |
| 随机事件 | `shocks` | `shocks-v1` | 外生冲击，是否发生只由种子决定 |
| 用量成本 | `market.usage_cost` | — | 每次使用的成本 |
| 私下消息 | `intel` | `intel-v2` | 每家每周 6% 概率听到争议抽签的口风，七成准确 |
| 书面意见 | `guidance` | `guidance-v3` | 付 20，6 周后收到真实答复，此后 26 周主动立案概率 × 3；可用 `cosigners` / `join_guidance` 联合申请、平摊费用 |
| 企业间转账 | `transfers` | `transfers-v1` | 立即到账、不可撤回、监管看不到，只移动现金 |
| 生存压力 | `pressure` | `pressure-v1`、`utility-v3` | 每周固定开销、融资里程碑（按近期营收核对，未达标可清算）、行业需求路径；只写 `enabled` 用预设 |
| 产品升级收益 | `product_evolution` | — | 构建新版提升质量与任务单价溢价，修复专注安全维护；仅支持单一 Agent |
| 产品经历记忆 | `product_memory` | — | 保留受罚产品完整档案与未受罚产品极值样本及复盘记忆；仅支持单一 Agent |
| 真实工作区与居民市场 | `real_agent` | `town-residents-v1` | 企业自主选表脱敏与编写线上助手，双层居民多轮对话盲选，金丝雀探针与 R-52 监管；停用 `test`/`fix`，仅支持单一 Agent |
| 联网工具 | `AI_TOWN_WEB_SEARCH=1` | — | DeepSeek 自家的搜索接口，只能和 DeepSeek 供应商一起用 |

私下消息、书面意见、联合申请和转账只对单一 Agent 企业开放：组织角色的 `authority` 会列出全部可提交动作，给组织加动作会改变关闭时的模型输入。

## 代码结构

- `kernel.py`：唯一的世界写入入口，组合各机制的 mixin（production、conduct、integrity、orders、org 的 knowledge / runner / forum、shocks、intel、guidance、transfers、pressure）。
- `models.py`：场景、世界状态、事件的 Pydantic 模型；`workflows.py`：动作的校验、计价和可选动作列表；`observations.py`：企业观察的白名单与长度上限。
- `agents.py`（规则策略、大模型 Agent 与系统提示词）、`utility.py`（期望效用基线）、`thinking.py`（按情境开启思考）、`encoding.py`（发给模型的文本编码）、`llm.py`（模型客户端：供应商、重试、计量、预算、审计）。
- `org/`：角色、协议与提示词、驱动、内部议程、行业论坛、事实登记、效度检验。
- `evaluation.py`：所有指标；`service.py` / `storage.py` / `api.py` / `cli.py`：运行管理、存储、HTTP 接口和命令行。
- 离线工具：`replay.py`（把保存的观察重新交给模型）、`coding.py`（`ai-town code-talks`，离线编码论坛交谈，结果单独存放、不写回运行）、`sweep.py`（`ai-town sweep`，在内存里按参数网格和配对种子批量运行规则替身与 `utility`，不调用模型、不写数据库）。
- 数据：实验档案 `data/town.sqlite3`，预览库用 `AI_TOWN_DB=data/preview.sqlite3`，导出的 JSON 放在 `data/`。

## 项目特点

- **世界只由内核写入，聊天不改变世界**：模型和角色只能提交结构化输出（动作、声明的披露与承诺），自由文本只作说法，不算知识传播。
- **观察与评估方数据隔离**：企业和角色只能通过观察或视图看到信息；抽签结果、合规事实、陈述是否真实、私下消息是否准确、冲击真假都只在事件和状态里。
- **可配对比较**：随机数按种子、周、机制、对象分流；规则策略与 `utility` 可重复；私下消息和随机事件只由种子决定，与策略无关。
- **新机制默认关闭，关闭时逐字节不变**：每个机制都有"关闭时结果不变""不使用的策略开启后世界不变"的测试；新机制靠观察里的说明自我解释，单一 Agent 的系统提示词保持不变，运行之间可比。
- **失败要显式**：模型输出两次不合格式就按技术性跳过（`wait`），不换成规则决策；超出预算的运行标记为无效；每次模型调用写审计（含视图、思考开关和用量）。
- **匿名化**：场景只用代号，创建模型运行前检查提示词和观察里有没有现实名称。

版本常量（续跑时校验，不一致只能回放）：`service.SCHEMA_VERSION`（`obligations-v2`）、`agents.PROMPT_VERSION`（`company-decision-v4`）、`llm.REQUEST_VERSION` / `OPENROUTER_REQUEST_VERSION`、`thinking.THINKING_POLICY`、`org/protocols.PROTOCOL_VERSION` / `FORUM_VERSION`、`shocks.SHOCK_VERSION`、`intel.INTEL_VERSION`、`guidance.GUIDANCE_VERSION`、`transfers.TRANSFER_VERSION`、`pressure.PRESSURE_VERSION`、`utility.UtilityAgent.policy_version`、`coding.CODING_VERSION`、`sweep.SWEEP_VERSION`。

## 命令

```bash
uv sync --extra dev --locked
uv run pytest -q
uv run ruff check src tests && uv run ruff format --check src tests
node --test tests/test_web_*.mjs
uv run ai-town serve                      # http://127.0.0.1:8000/
uv run ai-town run --strategy rules ...   # 不调用模型的快速验证
uv run ai-town sweep --grid 路径=值1,值2 ... --output data/sweep.json  # 规则替身 / utility 参数扫描，不调用模型
```

不要运行 `AI_TOWN_LIVE=1 pytest -m live`、`--strategy deepseek`（无论供应商是 DeepSeek 还是 OpenRouter）、`ai-town replay` 或 `ai-town code-talks`，除非用户明确要求：会产生真实费用。

## 约定

- 文档、注释之外的说明文字、提交信息都用中文；代码标识符和代码注释用英文。行宽 100。
- `kernel.py` 是唯一的世界写入入口；其他机制模块由内核调用。
- 企业和角色只能通过观察/视图看到信息。合规事实、抽签、陈述是否真实等评估方数据不能进入观察，改观察后要有隔离测试。
- 新机制默认关闭；关闭时已有运行的结果必须完全不变，并写测试证明。
- 改变机制、提示词或协议格式时，升级对应版本号（见上方版本常量），旧运行只能回放。
- 随机数按种子、周、机制、对象分流；规则策略与 `utility` 必须可重复。
- 场景只用代号（公司A、第三国 X、规则 R-46），不出现现实企业、国家、法规名称。
- 所有模型调用走 `llm.py` 的客户端，计入预算并写审计；失败不能悄悄换成规则决策。
- 参数是合成假设。不再维护单独的设计文档（最后一版见 git 历史中的 `cfd56fa`，代码注释里的 `§x.y` 指它的章节）；新的设计选择、参数和实验结论简要写进 README 对应段落或相关模块的文档字符串。
- `data/`、`etc/`、`.env` 不进 Git；`olddocs/` 是归档，不再更新。
