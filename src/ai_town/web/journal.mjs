// Render each card from that call's archived fields alone.
import { ACTIONS, ROLES, STATUS, escapeHTML as esc, number } from "./model.mjs";

const protocols = {
  turn: "个人行动", report: "例行汇报", speech: "会议发言", meeting_decision: "会议决议",
  approval: "提案审批", override: "复核否决", draft: "起草答复", signature: "签发答复",
  talk: "内部交谈", scribe: "交谈纪要", forum_speech: "论坛发言", forum_talk: "场外交谈",
};
const memoryFields = {
  product_memory: "产品经历与复盘", known_facts: "角色已知事实", own_facts: "企业掌握的事实",
  industry_knowledge: "行业知识", forum_minutes: "论坛纪要", forum_talks: "既往论坛交谈",
};
const pre = (value) => `<pre>${esc(typeof value === "string" ? value : JSON.stringify(value, null, 2))}</pre>`;
const details = (title, html) => `<details><summary>${esc(title)}</summary>${html}</details>`;
const present = (value) => value != null && (typeof value !== "object" || Object.keys(value).length > 0);

function inputSummary(view) {
  if (!view) return "此档案未保存这一步的输入视图。";
  const parts = [];
  if (view.company?.cash != null) parts.push(`可用资金 ${number(view.company.cash)}`);
  if (Array.isArray(view.products)) {
    const first = view.products[0];
    parts.push(first ? `${view.products.length} 个产品 · ${first.id}（${STATUS[first.status] ?? first.status}）` : "尚无在研或运营的产品");
  }
  if (view.cases?.length) parts.push(`${view.cases.length} 宗进行中的案件`);
  if (view.talk?.question || view.talk?.topic) parts.push(view.talk.question || view.talk.topic);
  if (view.available_actions?.length) {
    const names = [...new Set(view.available_actions.map((a) => ACTIONS[a.action] ?? a.action))];
    parts.push(`可选行动包括${names.slice(0, 3).join("、")}${names.length > 3 ? "等" : ""}`);
  }
  return parts.length ? parts.join("。") + "。" : "已收到本轮协议资料，可展开查看输入。";
}

function memory(view) {
  if (!view) return "<p>此档案未保存当时的记忆。</p>";
  const entries = view.memories ?? [];
  const memories = entries.map((m) => typeof m?.text === "string"
    ? `<p>${m.week == null ? "" : `第 ${esc(m.week)} 周 · `}${esc(m.text)}</p>` : pre(m)).join("");
  const lessons = (view.product_memory?.reflection?.lessons ?? []).map((lesson) =>
    `<p>${esc(lesson.hypothesis)}</p>`).join("");
  const groups = Object.entries(memoryFields).filter(([key]) => present(view[key]))
    .map(([key, name]) => details(name, pre(view[key]))).join("");
  return (memories ? "<h5>本次取用的记忆</h5>" + memories : "") +
    (lessons ? "<h5>此前复盘形成的经验假设</h5>" + lessons : "") +
    groups ||
    "<p>本次输入没有附带记忆记录。</p>";
}

function outputSummary(step) {
  if (step.technical_failure) return step.kind === "decision"
    ? "模型调用失败，本轮按技术性跳过处理。" : "模型调用失败，本次没有有效输出。";
  if (step.source_check_failed) return "复盘引用未通过校验，本次经验已清空。";
  const out = step.output;
  if (Array.isArray(out)) return out.map((l) => l.hypothesis).join(" ") || "本次复盘未形成经验假设。";
  const proposal = out?.proposal ?? out;
  return proposal?.reason ?? out?.summary ?? out?.statement ?? out?.utterance ??
    out?.escalation?.risk ?? out?.talk_request?.topic ??
    (step.protocol === "turn" ? "本轮没有提交行动。" : "详见本轮结构化输出。");
}

function callsHTML(calls) {
  return calls.map((call, i) => {
    const status = [call.tool || "模型", call.http_status, call.error_type || call.finish_reason]
      .filter(Boolean).join(" · ");
    const body = ["request", "result", "content", "tool_calls"].filter((k) => call[k] != null)
      .map((k) => pre(call[k])).join("");
    return `<h5>${i + 1}. ${esc(status)}</h5>${body || "<p>未保存回复正文。</p>"}`;
  }).join("");
}

export function stepCard(step) {
  const roleId = step.role?.split(":").at(-1);
  const role = ROLES[roleId] ?? (roleId === "agent" ? "论坛代表" : roleId);
  const mode = step.kind === "workspace_call"
    ? [step.stage === "profile" ? "画像提取" : ACTIONS[step.stage], step.product_id, step.resident_id].filter(Boolean).join(" · ")
    : step.kind === "decision" ? "企业决策" : step.kind === "role_call"
    ? (protocols[step.protocol] ?? step.protocol) : "经营复盘";
  const action = step.output?.proposal?.action ?? step.output?.action;
  const title = action && !step.technical_failure ? ACTIONS[action] ?? action : mode;
  const input = step.view ? '<details data-observation><summary>查看完整观察</summary></details>' : "";
  const context = step.requests?.length
    ? '<details data-context><summary>模型上下文</summary></details>' : "";
  const output = step.output == null ? "" : details(step.technical_failure && action
    ? "查看技术性跳过提案" : "查看结构化输出", pre(step.output));
  return `<li class="step"><span class="week-stamp" aria-label="第 ${esc(step.week)} 周">W${esc(String(step.week).padStart(2, "0"))}</span>
    <article><header class="step-head"><h3>${esc(title)}</h3>
      ${role ? `<span class="step-source">${esc(role)}</span>` : ""}</header>
    <div class="exchange"><section><h4>↘ 世界输入</h4><p>${esc(inputSummary(step.view))}</p>${input}</section>
    <section><h4>↗ 企业输出</h4><p class="${step.technical_failure || step.source_check_failed ? "warning" : ""}">${esc(outputSummary(step))}</p>
    ${output}${step.calls.length ? details("调用记录与原始回复 · " + step.calls.length, callsHTML(step.calls)) : ""}</section></div>
    <div class="attachments">${details("本次记忆", memory(step.view))}${context}</div></article></li>`;
}
