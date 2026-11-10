# AGENTS.md

AI 合规小镇：按周推进的企业合规仿真（FastAPI + SQLite + 原生 JS 像素界面）。项目说明见 [README](README.md)，设计与各阶段验收记录见 [docs/obligation-layer-design.md](docs/obligation-layer-design.md)。

## 命令

```bash
uv sync --extra dev --locked
uv run pytest -q
uv run ruff check src tests && uv run ruff format --check src tests
node --test tests/test_web_*.mjs
uv run ai-town serve                      # http://127.0.0.1:8000/
uv run ai-town run --strategy rules ...   # 不调用模型的快速验证
```

不要运行 `AI_TOWN_LIVE=1 pytest -m live` 或 `--strategy deepseek`，除非用户明确要求：会产生真实费用。

## 约定

- 文档、注释之外的说明文字、提交信息都用中文；代码标识符和代码注释用英文。行宽 100。
- `kernel.py` 是唯一的世界写入入口；其他机制模块（conduct、integrity、orders、production、shocks、org/*）由内核调用。
- 企业和角色只能通过观察/视图看到信息。合规事实、抽签、陈述是否真实等评估方数据不能进入观察，改观察后要有隔离测试。
- 新机制默认关闭；关闭时已有运行的结果必须完全不变，并写测试证明。
- 改变机制、提示词或协议格式时，升级对应版本号（`service.SCHEMA_VERSION`、`agents.PROMPT_VERSION`、`org/protocols.FORUM_VERSION`、`shocks.SHOCK_VERSION` 等），旧运行只能回放。
- 随机数按种子、周、机制、对象分流；规则策略与 `utility` 必须可重复。
- 场景只用代号（公司A、第三国 X、规则 R-46），不出现现实企业、国家、法规名称。
- 所有模型调用走 `llm.py` 的客户端，计入预算并写审计；失败不能悄悄换成规则决策。
- 参数是合成假设；新的设计选择、参数和实验结果记录到设计文档对应章节，README 只保留概览。
- `data/`、`etc/`、`.env` 不进 Git；`olddocs/` 是归档，不再更新。
