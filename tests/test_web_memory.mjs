import test from "node:test";
import assert from "node:assert/strict";
import {
  companyMemory, reflectionSource, renderMemories, renderLearning,
} from "../src/ai_town/web/memory.mjs";

const config = { strategy: "deepseek", product_memory: { enabled: true } };
const lesson = {
  source_ids: ["event-1", "product-1", "work-source"],
  evidence: "修复完成，支出 20",
  hypothesis: "<img src=x onerror=alert(1)> 继续观察投诉变化",
};
const work = {
  source: "work-source", action: "fix", started_week: 20, finished_week: 22,
  success: true, paid_cost: 20, before: { weeks: 0 },
  after: { weeks: 2, from_week: 22, to_week: 23, uses: 100, complaints_per_1000_uses: 0 },
};
const version = {
  product_id: "product-1", version: 1, status: "released", quality: 0.8,
  net_contribution: 70, recent_work: [work],
};
const row = ["event-1", 22, "work_completed", "product-1", { action: "fix", success: true }];
const block = {
  lines: [{ line_id: "product-1", timeline: [row], versions: [version],
    ledger: { net_contribution: 70 }, archived_events: 5 }],
  reflection: { week: 26, lessons: [lesson] }, omitted_timeline_records: 4,
};
const observation = { product_memory: block };
const review = {
  id: "review-1", kind: "product_memory_reflected", week: 26, actor: "A",
  data: { lessons: [lesson], observation, audit: {} },
};
const decision = {
  id: "decision-1", kind: "decision", week: 26, actor: "A",
  data: { observation, proposal: { action: "monitor", reason: "等待更多经营结果" } },
};
const training = {
  id: "training-1", kind: "learning_completed", week: 25, actor: "A",
  data: { success: true, policy_version: 2 },
};
const world = {
  week: 30,
  companies: {
    A: { memories: [{ week: 24, text: "本企业经历", visibility: "A",
      source_event: "e", kind: "experience" }] },
    B: { memories: [{ week: 24, text: "另一企业的记忆", visibility: "B" }] },
  },
  product_memory: {
    lines: {
      "product-1": { company_id: "A", line_id: "product-1", product_ids: ["product-1"],
        revenue: 100, savings: 10, costs: 20, released: true, adverse: true,
        timeline: [{ id: "event-1", week: 22, event: "work_completed",
          product_id: "product-1", data: row[4] }],
        settlements: [] },
      "product-2": { company_id: "B", line_id: "另一企业产品", product_ids: [] },
      "product-3": { company_id: "A", line_id: "未入选产品", product_ids: ["product-3"],
        revenue: 0, savings: 0, costs: 5, released: false, timeline: [], settlements: [] },
    },
    reflections: { A: { week: 26, lessons: [lesson] } },
  },
  cases: { c: { id: "c", product_id: "product-1" } },
  fine_records: {
    paid: { case_id: "c", status: "paid", amount: 15 },
    due: { case_id: "c", status: "due", amount: 999 },
    other: { case_id: "other", status: "paid", amount: 999 },
  },
  queue: [{ kind: "learning_complete", target_id: "A", due_week: 31 }],
};

test("memory views isolate companies and cut off future reviews and decisions", () => {
  const future = { ...review, week: 52, data: { lessons: [{ hypothesis: "未来判断" }] } };
  const other = { ...review, actor: "B", data: { lessons: [{ hypothesis: "别家判断" }] } };
  const events = [training, review, decision, other, future,
    { ...decision, week: 53,
      data: { ...decision.data, proposal: { action: "exit", reason: "未来动作" } } }];
  const frozen = JSON.stringify({ world, events });
  const data = companyMemory(world, events, "A");
  assert.equal(data.reviews.length, 1);
  assert.equal(data.reviews[0].decisions.length, 1);
  assert.equal(data.lines.length, 2);
  assert.equal(data.memories.length, 1);
  const html = renderMemories(data, world, config) + renderLearning(data, config);
  assert.doesNotMatch(html, /另一企业|别家判断|未来判断|未来动作/);
  assert.match(html, /预计 W31 完成/);
  assert.equal(JSON.stringify({ world, events }), frozen);
});

test("full archives include unselected lines and use net paid fines only", () => {
  const data = companyMemory(world, [review, decision], "A");
  const html = renderMemories(data, world, config);
  assert.match(html, /未入选产品/);
  assert.match(html, /最近决策未选入/);
  assert.match(html, /累计净贡献 <b>75<\/b>/);
  assert.match(html, /省略 4 条/);
  assert.match(html, /无经营样本/);
  assert.match(html, /W22–W23 · 2 周/);
});

test("citations resolve from delivered events, versions and work summaries only", () => {
  assert.equal(reflectionSource(observation, "event-1").kind, "event");
  assert.equal(reflectionSource(observation, "product-1").kind, "version");
  assert.equal(reflectionSource(observation, "work-source").kind, "work");
  assert.equal(reflectionSource(observation, "hidden-event"), null);
  const bad = structuredClone(review);
  bad.data.lessons[0].source_ids.push("hidden-event");
  const hidden = { id: "hidden-event", actor: "A", week: 20,
    kind: "private", data: { latent_risk: "不应显示的评估信息" } };
  const html = renderLearning(companyMemory(world, [hidden, bad, decision], "A"), config);
  assert.match(html, /这份历史观察未保存该来源/);
  assert.doesNotMatch(html, /latent_risk|不应显示的评估信息|<img/);
  assert.match(html, /&lt;img/);
});

test("failed reviews clear current advice without removing the earlier learning history", () => {
  const w = structuredClone(world);
  w.week = 54;
  w.product_memory.reflections.A = { week: 52, lessons: [] };
  const failed = { ...review, id: "review-2", week: 52,
    data: { observation, lessons: [], audit: { technical_failure: true } } };
  const next = { ...decision, week: 52,
    data: { ...decision.data, observation: { product_memory: {
      ...block, reflection: { week: 52, lessons: [] },
    } } } };
  const data = companyMemory(w, [review, decision, failed, next], "A");
  assert.equal(data.reviews[0].decisions.length, 1);
  assert.equal(data.reviews[1].decisions.length, 1);
  const html = renderLearning(data, config);
  assert.match(html, /最近一次复盘失败，旧建议已清空/);
  assert.match(html, /经营复盘记录 · 2/);
  assert.match(html, /W26 · 形成 1 条/);
});

test("empty reviews, disabled reflection and non-model strategies have explicit states", () => {
  const w = structuredClone(world);
  w.product_memory.reflections.A.lessons = [];
  const empty = { ...review, data: { ...review.data, lessons: [] } };
  const data = companyMemory(w, [empty], "A");
  assert.match(renderLearning(data, config), /最近一次复盘未形成有依据/);
  assert.match(renderLearning(data, { ...config, strategy: "rules" }), /不调用模型/);
  assert.match(renderLearning(data, { ...config, strategy: "utility" }), /不调用模型/);
  assert.match(renderLearning(data, {
    ...config, product_memory: { enabled: true, reflection: false },
  }), /关闭了经营复盘/);
});

test("legacy snapshots and week zero need no product-memory fields", () => {
  const w = { week: 0, companies: { A: {} } };
  const data = companyMemory(w, [review, decision, training], "A");
  assert.match(renderMemories(data, w, {}), /未开启产品经历记忆/);
  assert.match(renderLearning(data, {}), /暂无经营复盘记录/);
  assert.match(renderLearning(data, config), /至少间隔 26 周/);
  assert.match(renderLearning(data, {}), /暂无组织学习记录/);
});

test("long memory and training histories remain accessible with escaped text", () => {
  const w = structuredClone(world);
  w.companies.A.memories = Array.from({ length: 45 }, (_, i) => ({
    week: 1, text: `经历 ${i} <script>`, kind: "experience", source_event: `e${i}`,
  }));
  const start = { ...training, kind: "action_executed", week: 23,
    data: { action: "learn", cost: 20, reason: "复查流程 <script>" } };
  const failed = { ...training, week: 29, data: { success: false, policy_version: 2 } };
  const data = companyMemory(w, [start, training, failed], "A");
  const html = renderMemories(data, w, config) + renderLearning(data, config);
  assert.match(html, /更早的记忆/);
  assert.match(html, /经历 44/);
  assert.match(html, /启动组织学习/);
  assert.match(html, /组织学习成功/);
  assert.match(html, /组织学习失败/);
  assert.doesNotMatch(html, /<script>/);
});

test("real_agent reflection citations resolve extended delivered sources and hide absent quality", () => {
  const extObservation = {
    company: {
      financing: {
        milestones: [
          {
            label: "种子轮", week: 52, revenue: 320, revenue_target: 410, amount: 500,
            status: "missed", source_event: "event-milestone-1",
          },
        ],
      },
    },
    artifacts: [
      { id: "artifact-1", week: 8, kind: "review", product_id: "product-1", revision: 1,
        findings: { recommendation: "仅使用已明确授权的数据源" } },
    ],
    feedback: [
      { id: "evidence-1", week: 10, product_id: "product-1", text: "投诉助手越界 <script>" },
    ],
    remediations: [
      { id: "remediation-1", product_id: "product-1", status: "pending", due_week: 14,
        notice: "未经认可将客服资料用于画像" },
    ],
    industry_knowledge: [
      { id: "industry_fact-1", owner: "B", kind: "experience_summary", learned_week: 13,
        text: "公司B：产品product-2居民盲选体验：首轮返工率50%" },
    ],
    forum_talks: [
      { id: "forum_talk-1", week: 13, topic: "体验与授权", question: "返工率如何？",
        record: { claims: [] } },
    ],
    forum_minutes: [
      { id: "forum-1", week: 13, speeches: [{ by: "A:agent", statement: "发言" }] },
    ],
    product_memory: {
      lines: [{
        line_id: "product-1",
        timeline: [],
        versions: [{ product_id: "product-1", version: 1, status: "released",
          operating_weeks: 4, net_contribution: 10, action_spending: 5, paid_fines: 0 }],
      }],
    },
  };
  const ids = [
    ["artifact-1", "artifact"],
    ["evidence-1", "feedback"],
    ["remediation-1", "remediation"],
    ["industry_fact-1", "industry_fact"],
    ["forum_talk-1", "forum_talk"],
    ["forum-1", "forum_minutes"],
    ["event-milestone-1", "milestone"],
  ];
  for (const [id, kind] of ids) {
    assert.equal(reflectionSource(extObservation, id)?.kind, kind);
  }
  const extLesson = {
    source_ids: ids.map(([id]) => id),
    evidence: "核对审阅、投诉、整改、同行体验与里程碑",
    hypothesis: "在下一版升级中调整策略",
  };
  const extReview = {
    id: "review-ext", kind: "product_memory_reflected", week: 26, actor: "A",
    data: { lessons: [extLesson], observation: extObservation, audit: {} },
  };
  const w = structuredClone(world);
  w.product_memory.reflections.A = { week: 26, lessons: [extLesson] };
  const data = companyMemory(w, [extReview], "A");
  const html = renderLearning(data, config);
  assert.doesNotMatch(html, /这份历史观察未保存该来源/);
  assert.doesNotMatch(html, /<script>/);
  assert.match(html, /投诉助手越界 &lt;script&gt;/);
  assert.match(html, /未经认可将客服资料用于画像/);
  assert.match(html, /公司B：产品product-2/);
  assert.match(html, /种子轮/);
  assert.match(html, /论坛场外交谈/);
  assert.match(html, /行业论坛纪要/);
  const memHtml = renderMemories({ ...data, context: extObservation.product_memory }, { ...w, real_agent: {} }, config);
  assert.doesNotMatch(memHtml, /质量|测试信号是带噪测量/);
});
