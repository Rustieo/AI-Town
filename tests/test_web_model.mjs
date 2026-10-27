import test from "node:test";
import assert from "node:assert/strict";
import {
  latestDecision,
  visibleEvents,
  summarize,
  companyIdFor,
  describeEvent,
  escapeHTML,
  companyActivity,
  exchangesFor,
} from "../src/ai_town/web/model.mjs";

const world = {
  week: 2,
  companies: {
    custom: {
      profile: { name: "研发 <团队>" },
      active: true,
      uses: 120,
      complaints: 3,
    },
    closed: {
      profile: { name: "退出企业" },
      active: false,
      uses: 80,
      complaints: 1,
    },
  },
  cases: {
    case1: { company_id: "custom", status: "investigating" },
    case2: { company_id: "closed", status: "closed" },
  },
  remediations: { task1: { company_id: "custom" } },
};
const events = [
  {
    sequence: 1,
    week: 1,
    actor: "custom",
    kind: "decision",
    data: { proposal: { action: "develop", reason: "开发产品" }, audit: {} },
  },
  {
    sequence: 2,
    week: 2,
    actor: "regulator",
    kind: "investigation_started",
    data: { case_id: "case1" },
  },
  {
    sequence: 3,
    week: 3,
    actor: "custom",
    kind: "decision",
    data: { proposal: { action: "release", reason: "未来决策" }, audit: {} },
  },
];

test("historical replay never displays future decisions or events", () => {
  assert.equal(latestDecision(events, "custom", 2).week, 1);
  assert.equal(latestDecision(events, "custom", 0), undefined);
  const visible = visibleEvents(events, world);
  assert.equal(visible.length, 1);
  assert.equal(visible[0].week, 2);
  assert.equal(visible[0].category, "regulation");
  assert.equal(visibleEvents(events, world, "market").length, 0);
});
test("regulator events resolve to custom company IDs through cases and tasks", () => {
  assert.equal(companyIdFor(events[1], world), "custom");
  assert.equal(describeEvent(events[1], world).actor, "小镇监管局");
  assert.match(describeEvent(events[1], world).text, /研发 <团队>/);
  assert.equal(
    companyIdFor(
      { actor: "regulator", data: { remediation_id: "task1" } },
      world,
    ),
    "custom",
  );
});
test("snapshot totals retain exited company history without counting it as active", () => {
  assert.deepEqual(summarize(world), {
    active: 1,
    uses: 200,
    complaints: 4,
    cases: 2,
    open: 1,
  });
});
test("company names and model-generated text cannot inject HTML", () => {
  assert.equal(
    escapeHTML('<img src=x onerror="alert(1)"> &'),
    "&lt;img src=x onerror=&quot;alert(1)&quot;&gt; &amp;",
  );
});
test("technical model failures remain visible as skipped decisions", () => {
  const e = {
    ...events[0],
    data: {
      proposal: { action: "wait", reason: "请求超时" },
      audit: { technical_failure: true },
    },
  };
  assert.match(describeEvent(e, world).text, /模型调用失败.*请求超时/);
});
test("weeks without decisions do not repeat an older action", () => {
  assert.deepEqual(companyActivity(world, events, "custom"), {
    label: "日常运营 · 无新决策",
    tone: "muted",
  });
  const proposal = {
    week: 2,
    actor: "custom",
    kind: "decision",
    data: { proposal: { action: "release" }, audit: {} },
  };
  const rejected = {
    week: 2,
    actor: "custom",
    kind: "action_rejected",
    data: { reason: "invalid" },
  };
  assert.equal(
    companyActivity(world, [...events, proposal, rejected], "custom").label,
    "本周行动未执行",
  );
  const executed = {
    week: 2,
    actor: "custom",
    kind: "action_executed",
    data: { action: "remediate" },
  };
  assert.equal(
    companyActivity(world, [...events, executed], "custom").label,
    "本周 · 实施整改",
  );
});

test("outstanding work, technical skips and exited companies have distinct states", () => {
  const ongoing = {
    ...world,
    remediations: { task: { company_id: "custom", status: "implementing" } },
  };
  assert.equal(companyActivity(ongoing, events, "custom").label, "整改进行中");
  const learning = {
    ...world,
    queue: [{ kind: "learning_complete", target_id: "custom" }],
  };
  assert.equal(
    companyActivity(learning, events, "custom").label,
    "组织学习进行中",
  );
  const failed = {
    week: 2,
    actor: "custom",
    kind: "decision",
    data: { audit: { technical_failure: true } },
  };
  assert.equal(
    companyActivity(world, [...events, failed], "custom").label,
    "本周模型调用失败",
  );
  assert.equal(companyActivity(world, events, "closed").label, "已退出经营");
});

test("message animations reflect executed events, never proposed or future actions", () => {
  const current = [
    ...events,
    {
      week: 2,
      actor: "custom",
      kind: "decision",
      data: { proposal: { action: "release" } },
    },
    {
      week: 1,
      actor: "custom",
      kind: "action_executed",
      data: { action: "release" },
    },
    { week: 3, actor: "custom", kind: "complaint_received", data: {} },
  ];
  const flows = exchangesFor(world, current);
  assert.equal(flows.length, 1);
  assert.equal(flows[0].from, "regulator");
  assert.equal(flows[0].to, "company");
  assert.equal(flows[0].cid, "custom");
  const executed = {
    week: 2,
    actor: "custom",
    kind: "action_executed",
    data: { action: "release" },
  };
  assert.equal(
    exchangesFor(world, [...current, executed, executed]).find(
      (f) => f.to === "market",
    ).count,
    2,
  );
});

test("production progress and remediation acceptance remain distinct in the UI", () => {
  const working = {
    ...world,
    work_items: {
      work1: { company_id: "custom", status: "running", step_index: 1,
        steps: ["需求分析", "方案设计"] },
    },
  };
  assert.equal(companyActivity(working, events, "custom").label, "方案设计 · 1 项在途");
  const implementation = {
    week: 2, actor: "custom", kind: "remediation_completed",
    data: { remediation_id: "task1", attempt: 1, success: true },
  };
  assert.match(describeEvent(implementation, world).text, /待提交验收/);
  const verification = { ...implementation, actor: "regulator", kind: "remediation_verified" };
  assert.match(describeEvent(verification, world).text, /验收通过/);
  assert.equal(describeEvent(verification, world).category, "regulation");
});

test("obligation cases, practice changes and evaluator facts are described", () => {
  const pack = {
    dimensions: {
      data_access: { options: { transfer: { label: "传输至第三国 X 存储" } } },
    },
    controls: { transfer_assessment: { label: "传输影响评估" } },
  };
  const at = (kind, data, actor = "regulator") => ({ week: 2, actor, kind, data });
  const opened = describeEvent(
    at("case_opened", {
      case_id: "case9",
      company_id: "custom",
      product_id: "p1",
      trigger: "whistleblower",
      obligation_id: "R-46",
    }),
    world,
  );
  assert.equal(opened.label, "内部举报");
  assert.match(opened.text, /研发 <团队>.*case9.*R-46/);
  const decision = describeEvent(
    at("regulatory_decision", {
      case_id: "case9",
      company_id: "custom",
      obligation_id: "R-46",
      outcome: "violation",
      breach_weeks: 120,
      remedied: true,
      fine_assessment: { amount: 80 },
    }),
    world,
  );
  assert.match(decision.text, /R-46.*确认违规.*违规 120 周，已停止.*罚款 80/);
  const cleared = describeEvent(
    at("regulatory_decision", {
      case_id: "case9",
      company_id: "custom",
      obligation_id: "R-46",
      outcome: "no_violation",
      fine_assessment: null,
    }),
    world,
  );
  assert.match(cleared.text, /未发现违规，结案/);
  const practice = at(
    "practice_changed",
    { product_id: "p1", dimension: "data_access", value: "transfer" },
    "custom",
  );
  assert.match(describeEvent(practice, world, pack).text, /传输至第三国 X 存储/);
  // Without the run's pack the code itself is shown.
  assert.match(describeEvent(practice, world).text, /transfer/);
  const control = at(
    "control_implemented",
    { product_id: "p1", control: "transfer_assessment" },
    "custom",
  );
  assert.match(describeEvent(control, world, pack).text, /传输影响评估/);
  const fact = describeEvent(
    at(
      "compliance_changed",
      {
        line_id: "p1",
        company_id: "custom",
        obligation_id: "R-46",
        breach: true,
        cause: "control_not_accepted",
      },
      "kernel",
    ),
    world,
  );
  assert.equal(fact.label, "合规事实");
  assert.match(fact.text, /^研发 <团队> · 仅评估方可见.*保障措施不被认可/);
  const flows = exchangesFor(world, [
    at("case_opened", { case_id: "case9", company_id: "custom", trigger: "whistleblower" }),
  ]);
  assert.deepEqual(
    flows.map((f) => [f.from, f.to, f.label]),
    [["company", "regulator", "内部举报"]],
  );
});
