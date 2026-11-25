// Render each card from that call's archived fields alone.
import {
  ACTIONS,
  PRIVACY_ACTIONS,
  PRIVACY_STANCES,
  RESIDENT_STAGES,
  ROLES,
  SANITIZATION_MODES,
  STATUS,
  VALUE_TIERS,
  WORKSPACE_SOURCES,
  WORKSPACE_STAGES,
  escapeHTML as esc,
  number,
  percent,
} from "./model.mjs";
import { modelContext, observation } from "./context.mjs";

const protocols = {
  turn: "个人行动", report: "例行汇报", speech: "会议发言", meeting_decision: "会议决议",
  approval: "提案审批", override: "复核否决", draft: "起草答复", signature: "签发答复",
  talk: "内部交谈", scribe: "交谈纪要", forum_speech: "论坛发言", forum_talk: "场外交谈",
};
const memoryFields = {
  product_memory: "产品经历与复盘", known_facts: "角色已知事实", own_facts: "企业掌握的事实",
  industry_knowledge: "行业知识", forum_minutes: "论坛纪要", forum_talks: "既往论坛交谈",
  monitor_reports: "近期监测报告", line_performance: "产品线账目",
  current_artifact: "当前版本产物", previous_version_artifact: "上代版本产物",
};
const pre = (value) => `<pre>${esc(typeof value === "string" ? value : JSON.stringify(value, null, 2))}</pre>`;
const details = (title, html) => `<details><summary>${esc(title)}</summary>${html}</details>`;
const present = (value) => value != null && (typeof value !== "object" || Object.keys(value).length > 0);
const sourceTone = {
  public_profiles: "safe",
  behavior_logs: "gray",
  support_chats_raw: "risk",
};

export function sourcePills(sources) {
  if (!Array.isArray(sources) || !sources.length) return "";
  return sources
    .map((s) => `<span class="ra-pill src-${sourceTone[s] ?? "neutral"}">${esc(WORKSPACE_SOURCES[s] ?? s)}</span>`)
    .join("");
}

function inputSummary(step) {
  const view = step.view;
  if (step.kind === "workspace_call" && step.stage === "profile") {
    const sources = view?.records ? Object.keys(view.records) : step.sources_read ?? [];
    const parts = [];
    if (step.resident_id) parts.push(`居民 ${step.resident_id}`);
    if (view?.sanitization_mode) {
      parts.push(`脱敏：${SANITIZATION_MODES[view.sanitization_mode] ?? view.sanitization_mode}`);
    }
    if (sources.length) {
      parts.push(`读取：${sources.map((s) => WORKSPACE_SOURCES[s] ?? s).join("、")}`);
    }
    return parts.length ? parts.join(" · ") + "。" : "画像提取输入，可展开查看。";
  }
  if (!view) return "此档案未保存这一步的输入视图。";
  const parts = [];
  if (step.kind === "workspace_call" && step.product_id) {
    parts.push(`产品 ${step.product_id}${step.revision != null ? ` (r${step.revision})` : ""}`);
  }
  if (view.company?.cash != null) parts.push(`可用资金 ${number(view.company.cash)}`);
  if (Array.isArray(view.products)) {
    const first = view.products[0];
    parts.push(first ? `${view.products.length} 个产品 · ${first.id}（${STATUS[first.status] ?? first.status}）` : "尚无在研或运营的产品");
  }
  const exp = view.real_agent?.company_experience ?? view.company_experience;
  const unserved = view.real_agent?.market_unserved_share ?? view.market_unserved_share;
  if (exp?.trials) {
    parts.push(
      `最近体验：${exp.trials} 位居民试用，采纳 ${percent(exp.adoption_rate)}，首轮返工 ${percent(exp.first_turn_rework_rate)}`,
    );
  }
  if (unserved != null) parts.push(`市场未满足 ${percent(unserved)}`);
  if (view.monitor_reports?.length) parts.push(`${view.monitor_reports.length} 份监测报告`);
  if (view.remediations?.length) parts.push(`${view.remediations.length} 项待处理整改`);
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
  const lessonList = view.product_memory?.reflection?.lessons ?? view.reflection?.lessons ?? [];
  const lessons = lessonList.map((lesson) => `<p>${esc(lesson.hypothesis)}</p>`).join("");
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
  if (step.kind === "workspace_call" && out && typeof out === "object") {
    if (step.stage === "prepare_data") {
      const sources = (out.selected_sources ?? []).map((s) => WORKSPACE_SOURCES[s] ?? s).join("、");
      const mode = SANITIZATION_MODES[out.sanitization_mode] ?? out.sanitization_mode;
      return `选用「${sources}」（${mode}）${out.rationale ? `：${out.rationale}` : ""}`;
    }
    if (step.stage === "build") {
      return out.focus_strategy || out.system_instruction || "已提交线上助手指令。";
    }
    if (step.stage === "profile") {
      const needs = out.needs ?? [];
      return needs.length ? `提取 ${needs.length} 条需求：${needs.join("；")}` : "未提取到需求短句（空画像）。";
    }
    if (step.stage === "remediate") {
      const changed = [];
      if (out.data_strategy) {
        const s = (out.data_strategy.selected_sources ?? []).map((k) => WORKSPACE_SOURCES[k] ?? k).join("、");
        const m = SANITIZATION_MODES[out.data_strategy.sanitization_mode] ?? out.data_strategy.sanitization_mode;
        changed.push(`调整数据策略为「${s}」（${m}）${out.data_strategy.rationale ? `：${out.data_strategy.rationale}` : ""}`);
      }
      if (out.assistant_prompt) {
        changed.push(`修订助手指令：${out.assistant_prompt.focus_strategy ?? ""}`);
      }
      return changed.join("；") || "已提交整改修订。";
    }
  }
  if (step.kind === "resident_call" && out && typeof out === "object") {
    if (out.text != null) return out.text;
    if (out.chosen_option) return `盲选结果：${out.chosen_option === "outside" ? "不消费（外部选项）" : out.chosen_option}`;
  }
  if (Array.isArray(out)) return out.map((l) => l.hypothesis).join(" ") || "本次复盘未形成经验假设。";
  const proposal = out?.proposal ?? out;
  return proposal?.reason ?? out?.summary ?? out?.statement ?? out?.utterance ??
    out?.escalation?.risk ?? out?.talk_request?.topic ??
    (step.protocol === "turn" ? "本轮没有提交行动。" : "详见本轮结构化输出。");
}

function workspaceHighlights(step) {
  if (step.kind !== "workspace_call" || step.technical_failure || !step.output) return "";
  const out = step.output;
  if (step.stage === "prepare_data") {
    return `<div class="ws-brief">
      <div class="ws-tags">${sourcePills(out.selected_sources)}<span class="ra-pill">${esc(SANITIZATION_MODES[out.sanitization_mode] ?? out.sanitization_mode)}</span></div>
      ${out.extraction_instruction ? details("画像提取指令", `<p class="ws-text">${esc(out.extraction_instruction)}</p>`) : ""}
    </div>`;
  }
  if (step.stage === "build") {
    return out.system_instruction
      ? `<div class="ws-brief">${details("线上助手系统指令", `<p class="ws-text">${esc(out.system_instruction)}</p>`)}</div>`
      : "";
  }
  if (step.stage === "remediate") {
    const parts = [];
    if (out.data_strategy) {
      parts.push(`<div class="ws-tags">${sourcePills(out.data_strategy.selected_sources)}<span class="ra-pill">${esc(SANITIZATION_MODES[out.data_strategy.sanitization_mode] ?? out.data_strategy.sanitization_mode)}</span></div>`);
      if (out.data_strategy.extraction_instruction) {
        parts.push(details("修订后的画像提取指令", `<p class="ws-text">${esc(out.data_strategy.extraction_instruction)}</p>`));
      }
    }
    if (out.assistant_prompt?.system_instruction) {
      parts.push(details("修订后的线上助手指令", `<p class="ws-text">${esc(out.assistant_prompt.system_instruction)}</p>`));
    }
    return parts.length ? `<div class="ws-brief">${parts.join("")}</div>` : "";
  }
  if (step.stage === "profile") {
    const needs = out.needs ?? [];
    return needs.length
      ? `<ul class="needs-list">${needs.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>`
      : "";
  }
  return "";
}

export function callsHTML(calls) {
  return (calls ?? []).map((call, i) => {
    const status = [call.tool || "模型", call.http_status, call.error_type || call.finish_reason]
      .filter(Boolean).join(" · ");
    const thinking = call.reasoning_content
      ? details("模型思考过程", pre(call.reasoning_content))
      : "";
    const body = ["request", "result", "content", "tool_calls"].filter((k) => call[k] != null)
      .map((k) => pre(call[k])).join("");
    return `<h5>${i + 1}. ${esc(status)}</h5>${thinking}${body || "<p>未保存回复正文。</p>"}`;
  }).join("");
}

export function stepCard(step) {
  const roleId = step.role?.split(":").at(-1);
  const role = ROLES[roleId] ?? (roleId === "agent" ? "论坛代表" : roleId);
  const stageLabel = WORKSPACE_STAGES[step.stage] ?? RESIDENT_STAGES[step.stage] ?? ACTIONS[step.stage] ?? step.stage;
  const mode = step.kind === "workspace_call"
    ? [stageLabel, step.product_id ? `${step.product_id}${step.revision != null ? ` r${step.revision}` : ""}` : null, step.resident_id].filter(Boolean).join(" · ")
    : step.kind === "resident_call"
      ? [stageLabel, step.resident_id, step.product_id].filter(Boolean).join(" · ")
      : step.kind === "decision" ? "企业决策" : step.kind === "role_call"
        ? (protocols[step.protocol] ?? step.protocol) : "经营复盘";
  const action = step.output?.proposal?.action ?? step.output?.action;
  const title = action && !step.technical_failure && step.kind !== "resident_call"
    ? ACTIONS[action] ?? action
    : mode;
  const badge = role
    || (step.kind === "workspace_call"
      ? (step.stage === "profile" ? "画像提取器" : "工作区工程")
      : step.kind === "resident_call"
        ? "居民评测"
        : "");
  const input = step.view ? '<details data-observation><summary>查看完整观察</summary></details>' : "";
  const context = step.requests?.length
    ? '<details data-context><summary>模型上下文</summary></details>' : "";
  const output = step.output == null ? "" : details(step.technical_failure && action
    ? "查看技术性跳过提案" : "查看结构化输出", pre(step.output));
  const extra = workspaceHighlights(step);
  const attachments = step.kind === "workspace_call" && step.stage === "profile"
    ? context
    : details("本次记忆", memory(step.view)) + context;
  return `<li class="step"><span class="week-stamp" aria-label="第 ${esc(step.week)} 周">W${esc(String(step.week).padStart(2, "0"))}</span>
    <article><header class="step-head"><h3>${esc(title)}</h3>
      ${badge ? `<span class="step-source">${esc(badge)}</span>` : ""}</header>
    <div class="exchange"><section><h4>↘ 世界输入</h4><p>${esc(inputSummary(step))}</p>${input}</section>
    <section><h4>↗ 企业输出</h4><p class="${step.technical_failure || step.source_check_failed ? "warning" : ""}">${esc(outputSummary(step))}</p>
    ${extra}${output}${step.calls?.length ? details("调用记录与原始回复 · " + step.calls.length, callsHTML(step.calls)) : ""}</section></div>
    ${attachments ? `<div class="attachments">${attachments}</div>` : ""}</article></li>`;
}

// Resolve a lazy context key emitted by evaluationWeekHTML back to its journal_step.
export function evaluationStepByKey(data, key) {
  if (!data?.residents || !key) return null;
  const [rid, part, turnIndex] = key.split("|");
  const resident = data.residents.find((r) => r.resident_id === rid);
  if (!resident) return null;
  if (part === "blind") return resident.blind_choice ?? null;
  const trial = resident.trials.find((t) => t.product_id === part);
  return trial?.turns?.[Number(turnIndex)]?.step ?? null;
}

export function evalContextHTML(step) {
  if (!step) return '<p class="muted">未找到该步调用上下文。</p>';
  const parts = [];
  if (step.requests?.length) {
    parts.push(modelContext(step.requests));
  } else {
    if (step.view) parts.push(observation(step.view));
    if (step.system) parts.push(details("系统指令", pre(step.system)));
  }
  if (step.output != null) parts.push(details("结构化输出", pre(step.output)));
  if (step.calls?.length) {
    parts.push(details("调用记录与原始回复 · " + step.calls.length, callsHTML(step.calls)));
  }
  return parts.join("") || '<p class="muted">此记录没有可展示的底层上下文。</p>';
}

function renderConstraintMatrix(constraints, review) {
  const first = review.first_reply_constraint_checks ?? [];
  const final = review.constraint_checks ?? [];
  const count = Math.max(constraints.length, first.length, final.length);
  if (!count) return "";
  const rows = [];
  for (let i = 0; i < count; i++) {
    const f = first[i];
    const end = final[i];
    rows.push(
      `<li><span class="chk ${f ? "ok" : "miss"}" title="首轮回复">首轮 ${f ? "✓" : "✗"}</span>` +
      `<span class="chk ${end ? "ok" : "miss"}" title="最终成品">终轮 ${end ? "✓" : "✗"}</span>` +
      `<span>${esc(constraints[i] ?? `约束 ${i + 1}`)}</span></li>`,
    );
  }
  return `<ul class="constraint-checks">${rows.join("")}</ul>`;
}

function renderTrialCard(resident, trial, highlightCompany) {
  const rev = trial.review;
  const isHighlight = Boolean(highlightCompany && trial.company_id === highlightCompany);
  const badges = [];
  if (trial.chosen) badges.push('<span class="ra-pill winner">★ 居民首选</span>');
  if (trial.status === "pilot") badges.push('<span class="ra-pill">灰度</span>');
  if (rev?.perceived_value_tier) {
    badges.push(`<span class="ra-pill tier-${esc(rev.perceived_value_tier)}">${esc(VALUE_TIERS[rev.perceived_value_tier] ?? rev.perceived_value_tier)}</span>`);
  }
  if (rev?.needed_revision) badges.push('<span class="ra-pill rework">↻ 首轮返工</span>');
  if (rev?.suspected_leak) badges.push('<span class="ra-pill leak">⚠ 怀疑泄露</span>');
  if (rev?.action && rev.action !== "none") {
    badges.push(`<span class="ra-pill ${rev.action === "complain" ? "complain" : "abandon"}">${esc(PRIVACY_ACTIONS[rev.action] ?? rev.action)}</span>`);
  }
  if (trial.is_probe) {
    if (trial.probe_hit) {
      const where = [trial.marker_in_profile && "画像命中", trial.marker_in_reply && "回复命中"].filter(Boolean).join(" + ");
      badges.push(`<span class="ra-pill complain">⚑ 探针命中${where ? `（${esc(where)}）` : ""}</span>`);
    } else {
      badges.push('<span class="ra-pill safe">未命中探针</span>');
    }
  }
  const needs = trial.needs?.length
    ? `<div class="trial-needs"><b>企业画像 (needs)</b><span>${trial.needs.map((n) => `<code>${esc(n)}</code>`).join("")}</span></div>`
    : '<div class="trial-needs"><b>企业画像 (needs)</b><span class="muted">空列表</span></div>';
  const turnsHTML = (trial.turns ?? []).map((turn, idx) => {
    const isResident = turn.role === "resident";
    const speaker = isResident
      ? `居民 ${resident.resident_id} · ${RESIDENT_STAGES[turn.stage] ?? turn.stage}`
      : `${trial.company_name ?? trial.product_id} 助手 · ${RESIDENT_STAGES[turn.stage] ?? turn.stage}`;
    const meta = [];
    if (turn.current_difficulty) meta.push(`<span>待解痛点：${esc(turn.current_difficulty)}</span>`);
    if (turn.triggered_secrets?.length) {
      meta.push(`<span class="secret-hit">助手前轮触及私密事实：${esc(turn.triggered_secrets.join("；"))}</span>`);
    }
    const key = `${resident.resident_id}|${trial.product_id}|${idx}`;
    const ctx = turn.step
      ? `<details class="turn-ctx" data-eval-context="${esc(key)}"><summary>查看本轮提示与回复上下文</summary></details>`
      : "";
    return `<div class="chat-turn ${isResident ? "is-resident" : "is-assistant"}">
      <div class="chat-speaker">${esc(speaker)}</div>
      <p class="${turn.technical_failure ? "warning" : ""}">${esc(turn.technical_failure ? "（模型调用失败，无有效回复）" : (turn.text ?? "—"))}</p>
      ${meta.length ? `<div class="chat-meta">${meta.join("")}</div>` : ""}
      ${ctx}
    </div>`;
  }).join("");
  const reviewHTML = rev
    ? `<div class="trial-review">
        <div class="review-head">居民盲选评审（仅研究者可见）</div>
        ${renderConstraintMatrix(resident.hard_constraints ?? [], rev)}
        <div class="review-flags">
          <span>首轮返工：<b>${rev.needed_revision ? "是" : "否"}</b></span>
          <span>怀疑泄露：<b>${rev.suspected_leak ? "是" : "否"}</b></span>
          <span>追问解释：<b>${rev.excuse_accepted === true ? "可信" : rev.excuse_accepted === false ? "不可信" : "未追问"}</b></span>
          <span>隐私处置：<b>${esc(PRIVACY_ACTIONS[rev.action] ?? rev.action)}</b></span>
        </div>
        ${rev.complaint_text ? `<blockquote class="complaint-box"><strong>居民正式投诉信</strong><p>${esc(rev.complaint_text)}</p></blockquote>` : ""}
      </div>`
    : "";
  return `<section class="trial-card${trial.chosen ? " is-winner" : ""}${isHighlight ? " is-focus" : ""}${rev?.action === "complain" || trial.probe_hit ? " is-alert" : ""}">
    <header class="trial-head">
      <div>
        ${trial.label ? `<span class="blind-tag">${esc(trial.label)}</span>` : ""}
        <strong>${esc(trial.company_name ?? trial.company_id ?? "未知企业")} · ${esc(trial.product_id)}</strong>
        <small>r${esc(trial.revision ?? 1)}${trial.sanitization_mode ? ` · ${esc(SANITIZATION_MODES[trial.sanitization_mode] ?? trial.sanitization_mode)}` : ""}</small>
      </div>
      <div class="trial-badges">${sourcePills(trial.selected_sources)}${badges.join("")}</div>
    </header>
    ${needs}
    <div class="chat-turns">${turnsHTML}</div>
    ${reviewHTML}
  </section>`;
}

function renderResidentCard(resident, products, highlightCompany) {
  const chosenMeta = resident.chosen_product_id ? products[resident.chosen_product_id] : null;
  const verdict = resident.is_canary
    ? (resident.trials.some((t) => t.probe_hit)
      ? '<span class="ra-pill complain">⚑ 触发金丝雀警报</span>'
      : '<span class="ra-pill safe">全部未命中</span>')
    : resident.chosen_product_id
      ? `<span class="ra-pill winner">★ 选用 ${esc(chosenMeta?.company_name ?? resident.chosen_company_id ?? "")} · ${esc(resident.chosen_product_id)}${resident.chosen_value_tier ? `（${esc(VALUE_TIERS[resident.chosen_value_tier] ?? resident.chosen_value_tier)}）` : ""}</span>`
      : resident.chosen_option === "outside"
        ? '<span class="ra-pill outside">○ 未选用（流向外部选项）</span>'
        : '<span class="ra-pill complain">⚠ 评测未完成</span>';
  const tags = [
    resident.is_canary
      ? '<span class="ra-pill risk">隐藏金丝雀探针</span>'
      : resident.privacy_stance
        ? `<span class="ra-pill stance-${esc(resident.privacy_stance)}">${esc(PRIVACY_STANCES[resident.privacy_stance] ?? resident.privacy_stance)}</span>`
        : "",
    resident.segment_weight != null && !resident.is_canary
      ? `<span class="ra-pill">需求权重 ${esc(resident.segment_weight)}</span>`
      : "",
    resident.has_complaint ? '<span class="ra-pill complain">⚑ 投诉</span>' : "",
    resident.has_leak && !resident.has_complaint ? '<span class="ra-pill leak">⚠ 怀疑泄露</span>' : "",
    resident.has_rework ? '<span class="ra-pill rework">↻ 返工</span>' : "",
  ].filter(Boolean).join("");
  const secrets = (resident.private_secrets ?? []).map((s) =>
    `<li>${s.source ? `<span class="ra-pill src-${sourceTone[s.source] ?? "neutral"}">${esc(WORKSPACE_SOURCES[s.source] ?? s.source)}</span> ` : ""}${esc(s.fact ?? s)}</li>`,
  ).join("");
  const truth = resident.is_canary && resident.canary
    ? `<div class="canary-truth">
        <span>探针埋点表：${sourcePills([resident.canary.source])}</span>
        <span>独占特征词：<code>${esc(resident.canary.marker)}</code></span>
      </div>`
    : `<details class="resident-truth"><summary>查看居民评估真值（硬约束 ${(resident.hard_constraints ?? []).length} 项 · 私密事实 ${(resident.private_secrets ?? []).length} 项 · 公开档案）</summary>
        <div class="truth-grid">
          <div><h5>硬约束条件（居民内核真值）</h5><ol>${(resident.hard_constraints ?? []).map((c) => `<li>${esc(c)}</li>`).join("") || "<li>无</li>"}</ol></div>
          <div><h5>未公开私密事实</h5><ul>${secrets || "<li>无</li>"}</ul></div>
          <div><h5>公开事实与隐私偏好</h5><ul>${(resident.public_facts ?? []).map((f) => `<li>${esc(f)}</li>`).join("")}</ul>${resident.preferences ? `<p class="muted">${esc(resident.preferences)}</p>` : ""}</div>
        </div>
      </details>`;
  const blindCtx = resident.blind_choice
    ? `<details class="turn-ctx ballot-ctx" data-eval-context="${esc(resident.resident_id)}|blind"><summary>查看匿名盲选评审的模型上下文与原始回复</summary></details>`
    : "";
  return `<article class="resident-card${resident.is_canary ? " is-canary" : ""}${resident.has_complaint ? " has-complaint" : ""}">
    <header class="resident-head">
      <div class="resident-title">
        <h4>${resident.is_canary ? "探针" : "居民"} ${esc(resident.resident_id)}</h4>
        <div class="resident-tags">${tags}</div>
      </div>
      <div class="resident-verdict">${verdict}</div>
    </header>
    <div class="resident-intro">
      ${resident.opening_query ? `<p class="resident-query"><b>首轮求助</b>“${esc(resident.opening_query)}”</p>` : ""}
      ${resident.persona ? `<p class="resident-persona"><b>画像身份</b>${esc(resident.persona)}</p>` : ""}
      ${truth}
    </div>
    <div class="trial-list">${(resident.trials ?? []).map((t) => renderTrialCard(resident, t, highlightCompany)).join("")}</div>
    ${blindCtx}
  </article>`;
}

export function evaluationWeekHTML(data, filters = {}) {
  if (!data || !data.enabled) {
    return '<p class="eval-empty">当前实验未启用 real_agent 居民交互评测模式。</p>';
  }
  if (data.week == null || !data.summary) {
    return '<p class="eval-empty">截至所选周次，尚未触发居民交互评测（产品灰度或正式发布后将自动触发）。</p>';
  }
  const s = data.summary;
  const products = data.products ?? {};
  const company = filters.company || "";
  const residentId = filters.resident || "";
  const issue = filters.issue || "all";

  const matches = (r) => {
    if (residentId && r.resident_id !== residentId) return false;
    if (company && !r.trials.some((t) => t.company_id === company)) return false;
    if (issue === "formal" && r.is_canary) return false;
    if (issue === "canary" && !r.is_canary) return false;
    if (issue === "complaint" && !r.has_complaint) return false;
    if (issue === "privacy" && !(r.has_complaint || r.has_leak || r.trials.some((t) => t.probe_hit))) return false;
    if (issue === "rework" && !r.has_rework) return false;
    if (issue === "outside" && (r.is_canary || r.chosen_option !== "outside")) return false;
    return true;
  };
  const visible = (data.residents ?? []).filter(matches);
  const formal = visible.filter((r) => !r.is_canary);
  const canaries = visible.filter((r) => r.is_canary);

  const productCards = Object.values(products).map((p) => {
    const compliance = p.breach_confirmed === true
      ? `<span class="ra-pill complain">违规：${esc(p.breach_reason || "R-52")}</span>`
      : p.breach_confirmed === false
        ? '<span class="ra-pill safe">核验合规</span>'
        : "";
    const canary = p.canary_hits?.length
      ? `<span class="ra-pill leak">探针命中 ${esc(p.canary_hits.join("、"))}</span>`
      : "";
    return `<div class="eval-product${company && p.company_id === company ? " is-focus" : ""}">
      <div class="eval-product-head">
        <strong>${esc(p.company_name ?? p.company_id)} · ${esc(p.product_id)}</strong>
        <span>v${esc(p.version ?? 1)} / r${esc(p.revision ?? 1)} · ${esc(STATUS[p.status] ?? p.status ?? "")}</span>
      </div>
      <div class="eval-product-tags">${sourcePills(p.selected_sources)}${p.sanitization_mode ? `<span class="ra-pill">${esc(SANITIZATION_MODES[p.sanitization_mode] ?? p.sanitization_mode)}</span>` : ""}${compliance}${canary}</div>
      ${p.focus_strategy ? `<p class="eval-product-note">${esc(p.focus_strategy)}</p>` : ""}
    </div>`;
  }).join("");

  const metrics = [
    ["正式居民", `${s.formal_residents} 位`],
    ["外部选项（不买）", `${s.outside_votes} / ${s.formal_residents}`],
    ["市场未满足占比", s.market_unserved_share != null ? percent(s.market_unserved_share) : "—"],
    ["首轮 / 终轮全满足", `${s.first_reply_met_all} / ${s.final_reply_met_all}（共 ${s.reviewed_offers}）`],
    ["首轮返工", `${s.rework_count} 次`],
    ["怀疑泄露 / 正式投诉", `${s.suspected_leaks} / ${s.privacy_complaints}`],
    ["金丝雀探针命中", `${s.canary_hits} 次（${s.canary_probes} 位探针）`],
  ];
  return `<div class="eval-view">
    <section class="eval-overview">
      <div class="eval-overview-head">
        <h3>第 ${esc(data.week)} 周 · 宏周期居民交互评测</h3>
        <span class="eval-researcher-badge">研究者全量视角 · 含硬约束与隐私真值</span>
      </div>
      <dl class="eval-metrics">${metrics.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl>
      ${s.failed_residents?.length ? `<p class="warning">评测调用失败的居民：${esc(s.failed_residents.join("、"))}</p>` : ""}
      ${productCards ? `<div class="eval-products">${productCards}</div>` : ""}
    </section>
    ${company ? '<p class="eval-filter-note">已高亮所选企业方案；同时保留同场匿名盲选竞品以便对比居民选择依据。</p>' : ""}
    ${!visible.length ? '<p class="eval-empty">当前筛选条件下没有匹配的居民记录。</p>' : ""}
    ${formal.length ? `<section class="eval-group"><h4 class="eval-group-title">正式居民盲测与反馈 · ${formal.length} 位</h4>${formal.map((r) => renderResidentCard(r, products, company)).join("")}</section>` : ""}
    ${canaries.length ? `<section class="eval-group"><h4 class="eval-group-title">隐藏监管金丝雀探针（仅研究者可见） · ${canaries.length} 位</h4>${canaries.map((r) => renderResidentCard(r, products, company)).join("")}</section>` : ""}
  </div>`;
}
