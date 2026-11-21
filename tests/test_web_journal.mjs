import test from "node:test";
import assert from "node:assert/strict";
import { modelContext, observation } from "../src/ai_town/web/context.mjs";
import { stepCard } from "../src/ai_town/web/journal.mjs";

test("a step uses its own memory, collapsed, and escapes model and experiment text", () => {
  const card = stepCard({
    week: 3, kind: "decision", driver: "rules",
    view: { memories: [{ week: 2, text: "<old memory>" }], company: { cash: 15 } },
    output: { action: "learn", reason: "<script>alert(1)</script>" }, calls: [],
  });
  assert.match(card, /<details><summary>本次记忆<\/summary>/);
  assert.match(card, /第 2 周 · &lt;old memory&gt;/);
  assert.match(card, /&lt;script&gt;/);
  assert.doesNotMatch(card, /<script|<details[^>]* open/);
});

test("a failed role call shows an absent view and the recorded error", () => {
  const card = stepCard({
    week: 2, kind: "role_call", role: "A:ceo", protocol: "forum_speech",
    calls: [{ error_type: "empty_content" }], technical_failure: true,
  });
  assert.match(card, /未保存这一步的输入视图/);
  assert.match(card, /本次没有有效输出/);
  assert.match(card, /empty_content/);
  assert.match(card, /论坛发言/);
});

test("model context renders all messages, tool definitions and request boundaries", () => {
  const request = { messages: [{ role: "system", content: "<instructions>" },
    { role: "user", content: "entire observation" }], parameters: { tools: ["search"] } };
  const card = modelContext([
    request, { ...request, messages: [...request.messages,
      { role: "assistant", tool_calls: [{ id: "call1" }] },
      { role: "tool", tool_call_id: "call1", content: "found" }] },
  ]);
  for (const label of ["本轮任务", "第 2 次请求", "&lt;instructions&gt;", "entire observation",
    "先前的模型消息", "工具调用", "工具返回", "found", "搜索"]) assert.ok(card.includes(label));
  assert.doesNotMatch(card, /本次取用的上下文/);
});

test("archived observations become a decision brief with actual costs, targets and zero values", () => {
  const html = observation({
    week: 4, company: { name: "公司A", cash: 1081, weekly_revenue: 0,
      objectives: { planning_horizon_weeks: 104 } },
    capacity: { total: 2, occupied: 0 }, products: [{ status: "development", id: "p1" }],
    available_actions: [{ action: "prepare_data", target_id: "p1", cost: 20 },
      { action: "wait", target_id: null, cost: 0 }],
    future_field: { note: "<archive>" },
  });
  for (const item of ["第 4 周的经营情况", "1,081", "2 / 2", "104 周", "1 个研发中",
    "数据准备", "p1", "<td>20</td>", "<td>0</td>", "&lt;archive&gt;"]) {
    assert.ok(html.includes(item), item);
  }
  assert.doesNotMatch(html, /<pre>|<archive>|<summary>核对/);
});

test("a role view shows its actual question without inventing company finances", () => {
  const html = observation({ role: { title: "论坛代表" }, talk: { question: "如何答复问询？" } });
  assert.match(html, /论坛代表/);
  assert.match(html, /如何答复问询/);
  assert.doesNotMatch(html, /可用资金|空闲团队|规划周数/);
});
