# AI 合规小镇后端 MVP

根据 [overall.md](overall.md) 实现的 Python 模块化单体后端。三类企业经营一个简化的 AI 内容助手产品场景，跑通“开发/测试/发布 → 使用与投诉 → 调查与决定 → 整改 → 组织学习”。企业可以并行拥有多个产品和案件；投诉不等于违法，整改与学习均可能失败。

**HopSpec 仅占位。** `off / observe / advise / gate` 可以记录配置，但有效模式始终为 `off`，不拦截、不建议、不增加治理成本。当前结果不能用来比较 HopSpec 的效果。

## 启动

需要 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync --extra dev --locked
# 仅在没有 .env 时执行；已有配置无需覆盖
cp -n .env.example .env
# 在 .env 中填写 DEEPSEEK_API_KEY
uv run ai-town serve
```

Swagger 文档：<http://127.0.0.1:8000/docs>，健康检查：<http://127.0.0.1:8000/health>。
服务默认仅监听 `127.0.0.1`。这是单用户本地研究后台，暂未实现鉴权；全量状态、事件和导出是研究者视角，企业 Agent 只使用受限观察接口。

`.env` 和 `data/` 已加入 Git 忽略规则；密钥只从本地环境读取，不写入场景、模型审计或导出数据。

## 运行一次 MVP

快速验证全部机制，不调用模型：

```bash
uv run ai-town run --strategy rules --weeks 16 --decision-interval 1 --output data/mvp-rules.json
```

使用 DeepSeek 真实决策：

```bash
uv run ai-town run --strategy deepseek --weeks 8 --decision-interval 2 --output data/mvp-deepseek.json
```

默认模型为 `deepseek-chat`，可在 `.env` 配置 `DEEPSEEK_MODEL`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_TIMEOUT`。接入使用官方 [Chat Completions API](https://api-docs.deepseek.com/api/create-chat-completion/) 和 [JSON Output](https://api-docs.deepseek.com/guides/json_mode/)，模型输出再经 Pydantic 校验。每次最多尝试两次；鉴权、余额等不可恢复的 HTTP 错误不重试。失败会保存审计记录，并作为“技术性跳过”执行 `wait`，不会悄悄换成规则决策。CLI 检测到模型失败会在保存结果后以非零状态退出。

默认每 4 周决策一次，待处理整改触发额外决策；市场和监管每周推进。`--weeks 260` 可以运行五年窗口，规则策略适合先检查长期状态与参数。

自定义实验使用 JSON 场景，`--config` 优先于其他场景参数：

```json
{
  "name": "低投诉率场景",
  "strategy": "rules",
  "weeks": 16,
  "seed": 42,
  "decision_interval": 1,
  "learning_enabled": true,
  "governance": "off",
  "complaint_rate": 0.2,
  "regulation": {
    "investigation_capacity": 1,
    "investigation_delay": 2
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
  models.py        场景配置、企业、产品、证据、案件、整改及事件契约
  kernel.py        唯一世界写入入口、周推进与延迟事件队列、资源结算
  agents.py        规则策略、DeepSeek 适配、结构化行动及调用审计
  observations.py 企业观察白名单
  market.py        竞争需求分配、使用/损害/投诉数值模型
  regulator.py     根据已获取证据作出简化监管决定
  workflows.py     所属权限、资源条件和行动状态校验
  governance.py    HopSpec 前/后/持续检查占位适配器
  memory.py        来源可追踪的经历、教训、制度记录及近期检索
  evaluation.py    损害、投诉、监管、整改、经营和能力指标
  storage.py       SQLite、追加事件日志、逐周快照与原子提交
  service.py       实验创建、推进、恢复与导出
  api.py / cli.py  FastAPI / 无界面命令行入口
tests/             闭环、异常路径、观察隔离、持久化、API、模型契约测试
```

内核先基于同一周快照收集所有提案，再统一执行。测试不是发布的硬性前提，避免基础工作流暗中承担治理。现金允许因运营费用或处罚变负，随后触发退出；账目始终满足“初始现金 + 收入 − 支出 − 罚款”。退出主体及历史记录保留。

随机数按种子、周、机制和对象分流；规则策略在相同代码与配置下可重复。保存的运行可从最近周继续，也可以读取历史快照回放，均不需要重新生成既有决策。当前不是仅凭领域事件重建状态的完整事件溯源系统。DeepSeek 重新运行不保证输出一致。

## 验证与范围

```bash
uv run pytest -q
uv run ruff check src tests
uv run ruff format --check src tests
```

测试覆盖：正常闭环、无真实损害的噪声投诉、证据不足结案、调查容量、整改失败/逾期、学习延迟/失败、非法产品操作、退出记账、HopSpec 无效果占位、数据库恢复/冲突、事件不可修改、API 生命周期和模型错误记录。

MVP 保留的简化：仅周粒度；只以投诉生成案件；统一监管入口与固定合成规则；媒体仅公开事件报道；记忆使用近期记录；学习通过付费、延迟和成功概率落实为能力变化。独立研究者、司法复审、主动抽查、完整岗位协作、前端和 HopSpec 留待后续。参数与罚款是合成场景假设，尚未用现实数据校准，也不是欧盟 AI Act 的法律实现。
