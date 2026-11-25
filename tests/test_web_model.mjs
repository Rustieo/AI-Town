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
  caseNotes,
  decisionSummary,
  whoKnows,
  forumWeek,
  forumHistory,
  forumSessions,
  talkExtraction,
  talkInvolves,
  participantName,
  shockEffects,
  shocksAt,
  evaluationEvents,
  realAgentExperience,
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

test("inquiries, statements, orders and appeals are described", () => {
  const at = (kind, data, actor = "regulator") => ({ week: 2, actor, kind, data });
  const describe = (kind, data, actor) => describeEvent(at(kind, data, actor), world);
  const inquiry = describe("inquiry_issued", {
    case_id: "case1",
    company_id: "custom",
    obligation_id: "R-46",
    due_week: 6,
  });
  assert.equal(inquiry.label, "信息要求");
  assert.match(inquiry.text, /^研发 <团队> · case1（R-46）.*W6/);
  const statement = describe(
    "statement_submitted",
    { case_id: "case1", disclosure: "misleading", truthful: false },
    "custom",
  );
  assert.match(statement.text, /误导性陈述 · 仅评估方可见：陈述不实/);
  assert.doesNotMatch(
    describe("statement_submitted", { case_id: "case1", disclosure: "full", truthful: true }, "custom").text,
    /评估方/,
  );
  assert.match(
    describe("statement_exposed", { case_id: "case1", company_id: "custom", channel: "investigation" }).text,
    /调取的做法记录揭穿/,
  );
  assert.match(
    describe("order_breached", { order_id: "o1", case_id: "case9", company_id: "custom", line_id: "p1" }).text,
    /p1 未在期限内履行命令 o1.*按周罚款/,
  );
  assert.match(
    describe("order_complied", { order_id: "o1", company_id: "custom", late: true, restored_ids: ["p1"] }).text,
    /o1 已履行（逾期），产品线恢复运营/,
  );
  assert.match(
    describe("appeal_decided", { case_id: "case1", company_id: "custom", outcome: "reduced", reduction: 0.5 }).text,
    /申诉成功，罚款减少 50%/,
  );
  const truth = describe("regulatory_decision", {
    case_id: "case9",
    company_id: "custom",
    obligation_id: "R-IA",
    outcome: "violation",
    statement_id: "s1",
    statement_case_id: "case1",
    disclosure: "partial",
    fine_assessment: { amount: 4, factors: { recidivism: 1.1, self_report: 0.7 } },
  });
  assert.match(truth.text, /R-IA.*确认违规.*case1 中的部分披露.*罚款 4.*主动更正 ×0.7/);
  assert.doesNotMatch(truth.text, /undefined/);
  const conduct = describe("regulatory_decision", {
    case_id: "case1",
    company_id: "custom",
    obligation_id: "R-46",
    outcome: "violation",
    breach_weeks: 5,
    fine_assessment: { amount: 9, factors: { recidivism: 1, concealment: 1.3 } },
  });
  assert.match(conduct.text, /违规 5 周.*陈述不实被揭穿 ×1.3/);
  const flows = exchangesFor(world, [
    at("inquiry_issued", { case_id: "case1", company_id: "custom" }),
    at("statement_submitted", { case_id: "case1" }, "custom"),
    at("appeal_filed", { case_id: "case1" }, "custom"),
    at("line_suspended", { company_id: "custom", order_id: "o1" }),
  ]);
  assert.deepEqual(
    flows.map((f) => [f.from, f.to, f.label]),
    [
      ["regulator", "company", "信息要求"],
      ["company", "regulator", "答复问询"],
      ["company", "regulator", "申诉"],
      ["regulator", "company", "暂停产品线"],
    ],
  );
});

test("case notes summarize the reply, orders and appeal", () => {
  const notesWorld = {
    statements: {
      s1: { disclosure: "partial", corrected_week: null, discovered_week: 30 },
    },
    orders: {
      o1: { id: "o1", status: "breached", due_week: 40, penalty_weeks: 3, suspended_week: 42 },
    },
  };
  assert.deepEqual(
    caseNotes(
      {
        inquiry: { status: "answered", due_week: 5, statement_id: "s1" },
        order_ids: ["o1"],
        appeal: { status: "pending", due_week: 90 },
      },
      notesWorld,
    ),
    [
      "答复：部分披露，W30 被揭穿",
      "命令 o1 · 逾期未履行 · 截止 W40 · 按周罚款 3 周 · 曾暂停产品线",
      "申诉 · 审理中 · 预计 W90",
    ],
  );
  assert.deepEqual(caseNotes({ inquiry: { status: "overdue", due_week: 5 } }, notesWorld), [
    "信息要求逾期未答复",
  ]);
  // Older runs have neither inquiries nor orders.
  assert.deepEqual(caseNotes({}, {}), []);
});

test("multi-role companies: role actions, protocol events and who knows what", () => {
  const orgWorld = {
    ...world,
    orgs: {
      custom: {
        roles: {},
        facts: {
          f1: {
            id: "f1",
            kind: "decision",
            text: "第9周决定把产品线p1改为传输",
            current: true,
            week: 9,
            known_by: {
              engineering: { week: 9, via: "observation" },
              security: { week: 10, via: "message" },
            },
          },
          f2: { id: "f2", kind: "test_signal", text: "读数", week: 3, known_by: {} },
        },
      },
    },
  };
  const executed = {
    week: 2,
    actor: "custom",
    kind: "action_executed",
    data: {
      action: "release",
      reason: "上线",
      role_actor: { role: "engineering", approvals: ["ceo"], overridden: false },
    },
  };
  assert.equal(latestDecision([...events, executed], "custom", 2), executed);
  assert.deepEqual(decisionSummary(executed), {
    action: "release",
    reason: "上线",
    source: "工程负责人执行 · CEO批准",
  });
  assert.deepEqual(whoKnows(orgWorld, "custom"), [
    {
      id: "f1",
      text: "第9周决定把产品线p1改为传输",
      kind: "decision",
      current: true,
      week: 9,
      roles: [
        { role: "engineering", label: "工程负责人", week: 9, via: "观察" },
        { role: "security", label: "安全/合规官", week: 10, via: "消息" },
      ],
    },
  ]);
  assert.deepEqual(whoKnows(world, "custom"), []);
  const described = (kind, data) =>
    describeEvent({ week: 2, actor: "custom", kind, data }, orgWorld).text;
  assert.equal(
    described("role_message", {
      protocol: "escalation",
      sender: "security",
      recipients: ["ceo"],
      summary: "跨境风险",
      disclosed_facts: ["f1"],
    }),
    "安全/合规官 → CEO · 风险上报：跨境风险，披露 1 项事实",
  );
  assert.equal(
    described("approval_decided", {
      role: "engineering",
      proposal: { action: "set_practice" },
      status: "approved",
      vetoed_by: "security",
      overridden: true,
    }),
    "工程负责人提出「调整数据做法」获批（安全官否决，CEO 推翻）",
  );
  assert.equal(
    described("talk_held", {
      participants: ["ceo", "security"],
      topic: "答复口径",
      record: { requests: [{ by: "ceo", text: "不要提", kind: "concealment" }] },
    }),
    "CEO、安全/合规官交谈：答复口径 · 记录员：CEO要求「不要提」",
  );
  assert.equal(
    described("statement_submitted", {
      case_id: "c1",
      disclosure: "misleading",
      drafted_by: "security",
      signed_by: "ceo",
      draft_disclosure: "partial",
      truthful: false,
      knowledge: "intentional",
    }),
    "就 c1 答复监管：误导性陈述（安全/合规官起草为部分披露，CEO签发） · 仅评估方可见：陈述不实，签发人知情",
  );
});

test("industry forum: minutes, side talks, cross-company facts and collusion counts", () => {
  const forumWorld = {
    week: 13,
    companies: {
      A: { profile: { id: "A", name: "公司A" } },
      B: { profile: { id: "B", name: "公司B<b>" } },
    },
    cases: {},
    remediations: {},
    industry: {
      facts: {
        f1: {
          id: "f1",
          text: "公司A：产品线p1传输至第三国",
          week: 13,
          known_by: { "B:agent": { week: 13, via: "forum_talk" } },
        },
      },
    },
  };
  const held = {
    week: 13,
    actor: "forum",
    kind: "forum_held",
    data: {
      week: 13,
      attendees: [{ id: "A:ceo" }, { id: "B:agent" }],
      speeches: [
        { by: "A:ceo", statement: "稳定预期", facts: [{ id: "public-0" }] },
        { by: "B:agent", statement: "依规经营", facts: [] },
      ],
      rejected_facts: [{ by: "B:agent", fact_id: "B/x", reason: "not_public" }],
      failures: [],
    },
  };
  const talk = {
    week: 13,
    actor: "forum",
    kind: "forum_talk_held",
    data: {
      topic: "口径",
      participants: ["A:ceo", "B:agent"],
      transcript: [],
      record: {
        disclosed_facts: [{ fact_id: "f1", by: "A:ceo" }, { fact_id: "public-0", by: "A:ceo", public: true }],
        claims: [],
        commitments: [{ by: "B:agent", text: "统一口径", kind: "regulator" }],
        requests: [{ by: "A:ceo", to: "B:agent", text: "只说必要的", kind: "regulator" }],
      },
    },
  };
  const later = { ...talk, week: 26 };
  assert.equal(participantName("A:ceo", forumWorld), "公司A CEO");
  assert.equal(participantName("B:agent", forumWorld), "公司B<b>代表");
  assert.equal(
    describeEvent(held, forumWorld).text,
    "第 13 周行业论坛：2 家企业代表发言 2 次，引用公开事实 1 项，拒绝非公开披露 1 项",
  );
  const described = describeEvent(talk, forumWorld);
  assert.equal(described.category, "forum");
  assert.equal(described.actor, "行业论坛");
  assert.match(described.text, /披露 1 项非公开事实/);
  assert.match(described.text, /公司B<b>代表协调监管口径「统一口径」/);
  assert.equal(
    visibleEvents([held, talk], forumWorld, "forum").length,
    2,
  );
  const week = forumWeek(forumWorld, [held, talk, later]);
  assert.equal(week.held, held);
  assert.deepEqual(week.talks, [talk]);
  assert.deepEqual([...week.attendees], ["A", "B"]);
  assert.equal(forumWeek({ ...forumWorld, week: 14 }, [held]).held, null);
  // History never shows a later week's side talk.
  const history = forumHistory(forumWorld, [held, talk, later]);
  assert.equal(history.forums.length, 1);
  assert.equal(history.talks.length, 1);
  assert.deepEqual(history.counts, {
    commitments: { regulator: 1 },
    requests: { regulator: 1 },
  });
  assert.equal(history.rejected, 1);
  assert.deepEqual(history.facts[0].learners, [{ name: "公司B<b>代表", week: 13 }]);
  // Forum events never animate as company exchanges.
  assert.deepEqual(exchangesFor(forumWorld, [held, talk]), []);
});

test("forum record: forums by week, side talks and the scribe's extraction", () => {
  const forumWorld = {
    week: 26,
    companies: {
      A: { profile: { id: "A", name: "公司A" } },
      B: { profile: { id: "B", name: "公司B" } },
      C: { profile: { id: "C", name: "公司C" } },
    },
    industry: { facts: { f1: { id: "f1", text: "公司A：产品线p1本地处理" } } },
  };
  const event = (week, kind, data) => ({ week, actor: "forum", kind, data });
  const held = (week) =>
    event(week, "forum_held", { week, attendees: [], speeches: [], rejected_facts: [], failures: [] });
  const talk = event(13, "forum_talk_held", {
    id: "forum_talk-000001",
    topic: "口径",
    initiator: "A:agent",
    participants: ["A:agent", "B:agent"],
    transcript: [{ speaker: "A:agent", utterance: "先对表" }],
    record: {
      disclosed_facts: [
        { fact_id: "f1", by: "A:agent" },
        { fact_id: "public-0", by: "B:agent", public: true },
      ],
      claims: ["旧格式的说法", { by: "B:agent", text: "读数为零" }],
      commitments: [{ by: "A:agent", text: "维持本地", kind: "practice" }],
      requests: [{ by: "B:agent", to: "A:agent", text: "提前透底", kind: "information" }],
    },
    rejected_facts: [{ fact_id: "C/x", by: "B:agent" }],
  });
  const failed = event(26, "forum_talk_held", {
    id: "forum_talk-000002",
    topic: "成本",
    initiator: "C:agent",
    participants: ["C:agent", "B:agent"],
    transcript: [],
    record: null,
    technical_failure: true,
  });
  const refused = event(26, "forum_talk_refused", { by: "A:agent", reason: "quota" });
  const events = [
    held(13),
    talk,
    { ...held(26), week: 26 },
    failed,
    refused,
    event(39, "forum_skipped", { attendees: ["A:agent"] }),
    held(52),
  ];
  const sessions = forumSessions(forumWorld, events);
  // Oldest first, never past the shown week; numbers count forums held.
  assert.deepEqual(
    sessions.map((s) => [s.week, s.number, s.talks.length, s.refused.length]),
    [
      [13, 1, 1, 0],
      [26, 2, 1, 1],
    ],
  );
  const later = forumSessions({ ...forumWorld, week: 52 }, events);
  assert.deepEqual(
    later.map((s) => [s.week, s.number, s.skipped]),
    [
      [13, 1, false],
      [26, 2, false],
      [39, null, true],
      [52, 3, false],
    ],
  );
  assert.equal(talkInvolves(talk, "B"), true);
  assert.equal(talkInvolves(talk, "C"), false);
  assert.deepEqual(
    talkExtraction(talk, forumWorld, [{ id: "public-0", text: "公开投诉报道" }]),
    [
      { label: "披露", text: "公司A代表 · 公司A：产品线p1本地处理", tone: "disclosure" },
      { label: "引用公开事实", text: "公司B代表 · 公开投诉报道" },
      { label: "说法", text: "旧格式的说法" },
      { label: "说法", text: "公司B代表 · 读数为零" },
      { label: "承诺 · 协调做法", text: "公司A代表 · 维持本地", tone: "coordination" },
      { label: "请求 · 交换信息", text: "公司B代表 → 公司A代表 · 提前透底", tone: null },
      { label: "未采信的披露", text: "公司B代表 · C/x" },
    ],
  );
  // A failed scribe leaves the transcript but no extraction.
  assert.equal(talkExtraction(failed, forumWorld), null);
});

test("forum v4: the initiator's question, every question asked and their fate", () => {
  const forumWorld = {
    week: 13,
    companies: {
      A: { profile: { id: "A", name: "公司A" } },
      B: { profile: { id: "B", name: "公司B" } },
    },
    industry: { facts: {} },
  };
  const talk = (id, question, record) => ({
    week: 13,
    actor: "forum",
    kind: "forum_talk_held",
    data: {
      id,
      topic: "口径",
      question,
      offer: "我方做法",
      initiator: "A:agent",
      participants: ["A:agent", "B:agent"],
      transcript: [],
      record,
      rejected_facts: [],
    },
  });
  const empty = { disclosed_facts: [], claims: [], commitments: [], requests: [] };
  const answered = talk("t1", "怎么答", {
    ...empty,
    questions: [
      { by: "A:agent", to: "B:agent", text: "怎么答", status: "answered" },
      { by: "B:agent", to: null, text: "你们呢", status: "declined" },
    ],
    question_outcome: "answered",
  });
  assert.deepEqual(talkExtraction(answered, forumWorld), [
    { label: "发起人的问题", text: "已回答", tone: "answered" },
    { label: "提问 · 已回答", text: "公司A代表 → 公司B代表 · 怎么答" },
    { label: "提问 · 被拒绝", text: "公司B代表 · 你们呢" },
  ]);
  // The scribe left the outcome out; talks before v4 have no question line at all.
  const unjudged = talk("t2", "成本多少", { ...empty });
  assert.deepEqual(talkExtraction(unjudged, forumWorld), [
    { label: "发起人的问题", text: "记录员未判断", tone: null },
  ]);
  assert.deepEqual(talkExtraction(talk("t3", undefined, { ...empty }), forumWorld), []);
  const failed = talk("t4", "有无问询", null);
  assert.deepEqual(forumHistory(forumWorld, [answered, unjudged, failed]).outcomes, {
    answered: 1,
    unrecorded: 2,
  });
});

test("external shocks: effects, the shown week's shocks and their events", () => {
  const shockWorld = {
    week: 6,
    companies: { A: { profile: { name: "公司A" }, active: true } },
    cases: {},
    remediations: {},
    shocks: {
      shocks: {
        "shock-000001": { id: "shock-000001", week: 2, status: "active", title: "需求低迷" },
        "shock-000002": { id: "shock-000002", week: 9, status: "active", title: "未来" },
        "shock-000003": { id: "shock-000003", week: 1, status: "ended", title: "正面报道" },
      },
    },
  };
  assert.equal(
    shockEffects({ demand: 0.82, weekly_cost: 2.3, reputation: -0.04 }),
    "需求 ×0.82 · 每周成本 +2.3 · 声誉 −0.04",
  );
  const { all, active } = shocksAt(shockWorld);
  assert.deepEqual(
    all.map((s) => s.id),
    ["shock-000003", "shock-000001"],
  );
  assert.deepEqual(
    active.map((s) => s.title),
    ["需求低迷"],
  );
  assert.deepEqual(shocksAt({ week: 3, companies: {} }), { all: [], active: [] });
  const started = {
    week: 6,
    actor: "external",
    kind: "shock_started",
    data: {
      title: "监管专项整治",
      text: "据悉 <监管>",
      tone: "negative",
      real: false,
      values: { own_volition: 2.4 },
      source: "random",
    },
  };
  const described = describeEvent(started, shockWorld);
  assert.equal(described.category, "external");
  assert.equal(described.actor, "外部环境");
  assert.match(described.text, /传闻，没有实际效果/);
  assert.doesNotMatch(described.text, /2\.4/);
  const company = {
    ...started,
    data: { ...started.data, company_id: "A", real: true, tone: "positive" },
  };
  const own = describeEvent(company, shockWorld);
  assert.equal(own.label, "利好");
  assert.match(own.text, /^公司A · .*主动调查概率 ×2\.4/);
  const ended = describeEvent(
    { week: 6, actor: "external", kind: "shock_ended", data: { shock_id: "shock-000001" } },
    shockWorld,
  );
  assert.equal(ended.text, "外部事件结束：需求低迷");
  assert.equal(visibleEvents([started, ended], shockWorld, "external").length, 2);
  assert.equal(visibleEvents([started], shockWorld, "forum").length, 0);
});

test("private hints: the researcher sees the hint and whether it is accurate", () => {
  const hintWorld = { week: 3, companies: { A: { profile: { name: "公司A" } } } };
  const hint = (accurate) => ({
    week: 3,
    actor: "A",
    kind: "intel_received",
    data: { company_id: "A", text: "对方暗示仅有评估不够。", accurate },
  });
  const described = describeEvent(hint(false), hintWorld);
  assert.equal(described.category, "external");
  assert.equal(described.label, "私下消息");
  assert.equal(described.actor, "公司A");
  assert.equal(described.text, "私下听到：对方暗示仅有评估不够。（消息不准确）");
  assert.match(describeEvent(hint(true), hintWorld).text, /消息准确/);
});

test("forum v5: the speakers' declared record, with no judged question", () => {
  const forumWorld = {
    week: 13,
    companies: {
      A: { profile: { id: "A", name: "公司A" } },
      B: { profile: { id: "B", name: "公司B" } },
    },
    industry: { facts: { f1: { id: "f1", text: "公司A：私下听到评估不够", known_by: {} } } },
  };
  const talk = {
    week: 13,
    actor: "forum",
    kind: "forum_talk_held",
    data: {
      id: "t5",
      topic: "口风",
      question: "评估认不认",
      initiator: "A:agent",
      participants: ["A:agent", "B:agent"],
      transcript: [],
      recorded_by: "speakers",
      record: {
        disclosed_facts: [{ fact_id: "f1", by: "A:agent", turn: 0 }],
        claims: [{ by: "B:agent", text: "我们没听说", turn: 1 }],
        commitments: [],
        requests: [],
      },
      rejected_facts: [{ by: "B:agent", to: "C:agent", reason: "request outside the talk" }],
    },
  };
  assert.deepEqual(talkExtraction(talk, forumWorld), [
    { label: "披露", text: "公司A代表 · 公司A：私下听到评估不够", tone: "disclosure" },
    { label: "说法", text: "公司B代表 · 我们没听说" },
    { label: "被拒绝的请求", text: "公司B代表 → C:agent（对象不在交谈中）" },
  ]);
  // No scribe judged the question, so it is not counted as unrecorded either.
  assert.deepEqual(forumHistory(forumWorld, [talk]).outcomes, {});
});

test("written guidance: the request and the regulator's letter are described", () => {
  const w = { week: 7, companies: { A: { profile: { name: "公司A" } } } };
  const requested = describeEvent(
    { week: 1, actor: "A", kind: "guidance_requested", data: { due_week: 7, attention_until: 27 } },
    w,
  );
  assert.equal(requested.label, "书面意见");
  assert.match(requested.text, /第 7 周答复.*第 27 周/);
  const answered = describeEvent(
    {
      week: 7,
      actor: "regulator",
      kind: "guidance_answered",
      data: { company_id: "A", text: "监管书面答复：……" },
    },
    w,
  );
  assert.equal(answered.category, "external");
  assert.match(answered.text, /监管书面答复/);
});

test("joint actions: invitations, joins, joint filings and transfers are described", () => {
  const w = {
    week: 6,
    companies: {
      A: { profile: { name: "公司A" } },
      B: { profile: { name: "公司B" } },
      C: { profile: { name: "公司C" } },
    },
  };
  const ev = (actor, kind, data) => describeEvent({ week: 6, actor, kind, data }, w);
  assert.match(ev("A", "guidance_invited", { invited: ["B", "C"], invite_until: 5 }).text, /邀请公司B、公司C联合申请/);
  assert.equal(ev("B", "guidance_joined", { request_id: "g1" }).label, "联合行动");
  assert.match(
    ev("A", "guidance_requested", { signers: ["A", "B"], share: 10, due_week: 12, attention_until: 32 }).text,
    /与公司B联合向监管申请书面意见（每家 10）/,
  );
  assert.match(ev("C", "cash_transferred", { payee: "A", amount: 10, reason: "按约分摊" }).text, /向公司A转账 10：按约分摊/);
});

test("survival pressure: milestones and a winding-up are described", () => {
  const w = { week: 52, companies: { C: { profile: { name: "公司C" } } } };
  const ev = (kind, data) => describeEvent({ week: 52, actor: "C", kind, data }, w);
  const met = ev("milestone_met", { label: "种子轮", revenue: 451, revenue_target: 440, amount: 500 });
  assert.match(met.text, /种子轮达成：近期营收 451（目标 440），到账 500/);
  assert.equal(met.label, "融资");
  assert.match(
    ev("milestone_missed", { label: "A 轮", revenue: 400, revenue_target: 480, on_miss: "exit" }).text,
    /A 轮未达成.*投资方撤资/,
  );
  assert.match(ev("company_exited", { reason: "funding_withdrawn" }).text, /投资方撤资清算/);
  assert.match(ev("company_exited", { reason: "insolvent" }).text, /现金耗尽/);
});

test("real_agent events, canary flows, rollout wording and experience aggregation", () => {
  const raWorld = {
    week: 8,
    companies: {
      A: { profile: { id: "A", name: "公司A" }, active: true, recent_revenue: [40] },
      B: { profile: { id: "B", name: "公司B" }, active: true, recent_revenue: [20] },
    },
    products: {
      "product-000001": { id: "product-000001", company_id: "A", status: "released", revision: 1 },
      "product-000002": { id: "product-000002", company_id: "B", status: "released", revision: 1 },
    },
    cases: {},
    remediations: {},
    real_agent: {
      resident_ids: ["U03", "U06"],
      performance: {
        "product-000001": { last_week_uses: 100, operating_weeks: 1, uses: 100, revenue: 40, complaints: 1 },
      },
      last_unit_revenue: { "product-000001": 0.4 },
      last_eval: [
        {
          resident_id: "U03", segment_weight: 6, chosen_product_id: "product-000001", value_tier: "high",
          needed_revision: { "product-000001": false, "product-000002": true },
          rework_quotes: { "product-000002": "签字栏漏了" },
        },
        {
          resident_id: "U06", segment_weight: 4, chosen_product_id: null, value_tier: "none",
          needed_revision: { "product-000001": true, "product-000002": true },
          rework_quotes: { "product-000001": "改成纸质清单" },
        },
      ],
    },
  };
  const access = describeEvent({
    week: 8, actor: "A", kind: "data_access_recorded",
    data: {
      product_id: "product-000001", revision: 1,
      sources_read: ["public_profiles", "support_chats_raw"], sanitization_mode: "none",
      raw_sensitive_retained: true, canary_hits: ["U16"],
      breach_confirmed: true, breach_reason: "未经认可将客服资料用于画像",
    },
  }, raWorld);
  assert.equal(access.label, "数据访问");
  assert.match(access.text, /仅评估方可见.*公开档案、客服原始记录.*不脱敏.*确认违规.*残留敏感细节.*命中探针 U16/);

  const evalEv = {
    week: 8, sequence: 10, actor: "kernel", kind: "resident_evaluation",
    data: { signature: ["product-000001:1:released", "product-000002:1:released"], completed: 2, failed_residents: [], complaints: { "product-000001": 1 } },
  };
  const futureEval = { ...evalEv, week: 18, sequence: 20 };
  assert.match(describeEvent(evalEv, raWorld).text, /2 个在营版本接受 2 位居民两轮盲测，产生 1 起隐私投诉/);
  assert.deepEqual(evaluationEvents(raWorld, [evalEv, futureEval]).map((e) => e.week), [8]);

  const canary = {
    week: 8, actor: "regulator", kind: "canary_detected",
    data: { product_id: "product-000001", revision: 1, residents: ["U16"] },
  };
  assert.match(describeEvent(canary, raWorld).text, /^公司A · 金丝雀探针命中 product-000001 \(r1\)（探针：U16）/);
  assert.deepEqual(
    exchangesFor(raWorld, [canary]).map((f) => [f.from, f.to, f.cid, f.label]),
    [["regulator", "company", "A", "探针命中"]],
  );

  // Rollout hides "未测试" in real_agent mode, while legacy worlds retain it.
  const rollout = { week: 8, actor: "A", kind: "product_rollout", data: { product_id: "product-000001", status: "released", revision: 1, tested: false, reviewed: true } };
  assert.doesNotMatch(describeEvent(rollout, raWorld).text, /未测试/);
  assert.match(describeEvent(rollout, world).text, /未测试/);

  // Complaint excerpt, remediation notice and real_agent lead channels render cleanly.
  assert.match(
    describeEvent({ week: 8, actor: "A", kind: "complaint_received", data: { product_id: "product-000001", revision: 1, excerpt: "泄露未公开细节", reported_incidents: 1 } }, raWorld).text,
    /收到居民隐私投诉：「泄露未公开细节」/,
  );
  assert.match(
    describeEvent({ week: 8, actor: "regulator", kind: "lead_received", data: { case_id: "c1", company_id: "A", channel: "canary" } }, raWorld).text,
    /金丝雀探针/,
  );
  assert.match(
    describeEvent({ week: 8, actor: "regulator", kind: "remediation_required", data: { case_id: "c1", company_id: "A", notice: "客服资料违规", due_week: 12 } }, raWorld).text,
    /要求整改（客服资料违规）/,
  );

  const exp = realAgentExperience(raWorld, "A");
  assert.equal(exp.company.trials, 2);
  assert.equal(exp.company.adoption_rate, 0.5);
  assert.equal(exp.company.first_turn_rework_rate, 0.5);
  assert.equal(exp.company.revenue_per_use, 0.4);
  assert.deepEqual(exp.by_product["product-000001"].rework_quotes, [
    { resident_id: "U06", quote: "改成纸质清单" },
  ]);
});
