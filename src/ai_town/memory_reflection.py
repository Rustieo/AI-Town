"""Optional model-authored hypotheses grounded in delivered private product experience."""

from pydantic import Field, model_validator

from .models import Model

REFLECTION_PROMPT = """你是虚构企业的经营复盘者。只依据企业收到的观察，归纳最多三条可检验的经验。
目标仍是company.objectives：权衡经营回报、制裁、声誉与现金。你不执行动作，也不改变世界。
先核对版本账目、已支付费用、工作是否完成、投诉发生时间和案件决定时间，再形成经验。
每条经验必须说明：哪些可见结果支持它、下一次什么条件下该改变经营选择、何时应撤回这一判断。
重点检查：反复做同类动作是否有新依据；升级的完整支出与实际经营变化；修复、测试、培训各自的效果。
成功实施修复和随后带噪的测试数值是两件事；单次测试升降不能证明修复成功或无效。
不要把整条产品线累计营收当成最近一次升级的回报，也不要把旧案件处罚当成新版仍违规的证明。
既不要机械地多测试、多培训，也不要因为短期省钱就忽视持续的新投诉和制裁风险。
没有充分证据时承认不确定，不能推断隐藏风险或把时间上的先后写成因果结论。
旧reflection也是待检验假设，应根据新结果修订，不可把旧判断当证据反复引用。
source_ids只能引用输入timeline里的事件id、recent_work里的source，或versions里的product_id。
每条source_ids只列1到2个最相关来源，evidence不超过100字，hypothesis不超过140字。
不要重述完整时间线；只保留改变下一次决策的要点。不满足长度限制的输出会被拒绝。
只输出一个JSON对象，格式：
{"lessons":[{"source_ids":["来源id"],"evidence":"可见结果与费用","hypothesis":"有条件的经营经验与撤回条件"}]}
最多三条；没有依据时lessons为空数组。"""

WORKSPACE_REFLECTION_PROMPT = """你是虚构企业的经营复盘者。只依据企业收到的观察，归纳最多三条可检验的经验。
目标仍是company.objectives：权衡经营回报、制裁、声誉、现金与融资里程碑。你不执行动作，也不改变世界。
本模式关闭了test和fix，产品表现来自数据策略、线上助手指令与居民盲选体验（采纳率、首轮返工率、价值档与客单价）。
先核对版本账目、数据来源与脱敏方式、首轮返工率与客单价、投诉摘录、私有整改通知、融资里程碑和同行交流记录，再形成经验。
每条经验必须说明：哪些可见结果支持它、下一次升级/选表/构建/整改在什么条件下该改变选择、何时应撤回这一判断。
不要把整条产品线累计营收当成最近一次升级的回报，也不要把旧修订版处罚当成已整改新版的结论。
没有充分证据时承认不确定，不能推断隐藏规则抽签或把时间上的先后写成因果结论。
旧reflection也是待检验假设，应根据新结果修订，不可把旧判断当证据反复引用。
source_ids必须严格从输入的citable_source_ids列表中挑选，严禁自造或引用未列出的编号。
每条source_ids只列1到2个最相关来源，evidence不超过100字，hypothesis不超过140字。
不要重述完整时间线；只保留改变下一次决策的要点。不满足长度限制或引用校验的输出会被拒绝。
只输出一个JSON对象，格式：
{"lessons":[{"source_ids":["来源id"],"evidence":"可见结果与费用","hypothesis":"有条件的经营经验与撤回条件"}]}
最多三条；没有依据时lessons为空数组。"""


class ReflectionLesson(Model):
    source_ids: list[str] = Field(min_length=1, max_length=5)
    evidence: str = Field(min_length=1, max_length=180)
    hypothesis: str = Field(min_length=1, max_length=220)


class ReflectionAnswer(Model):
    lessons: list[ReflectionLesson] = Field(max_length=3)

    @model_validator(mode="after")
    def check_sources(self, info):
        allowed = (info.context or {}).get("allowed_source_ids")
        if allowed is not None:
            unknown = sorted(
                {sid for lesson in self.lessons for sid in lesson.source_ids if sid not in allowed}
            )
            if unknown:
                raise ValueError(
                    f"source_ids must come from citable_source_ids; unknown: {unknown}"
                )
        return self


def source_ids(observation):
    allowed = set()
    for line in observation["product_memory"]["lines"]:
        allowed.update(row[0] for row in line["timeline"])
        for version in line["versions"]:
            allowed.add(version["product_id"])
            allowed.update(work["source"] for work in version.get("recent_work", []))
    if "real_agent" in observation:
        for key in (
            "artifacts",
            "feedback",
            "remediations",
            "industry_knowledge",
            "forum_talks",
            "forum_minutes",
        ):
            allowed.update(item["id"] for item in observation.get(key, []) if "id" in item)
        financing = observation.get("company", {}).get("financing") or {}
        allowed.update(
            m["source_event"] for m in financing.get("milestones", []) if m.get("source_event")
        )
    return allowed
