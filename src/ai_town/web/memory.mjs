// Read-only presentation of snapshot archives and the observations actually delivered.
import {
  ACTIONS, STATUS, OUTCOMES, escapeHTML as esc, percent,
  latestDecision, decisionSummary,
} from "./model.mjs?v=real-agent-1";

const values = (object) => Object.values(object ?? {});
const number = (value) => value == null ? "—"
  : new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 }).format(value);
const newest = (rows) => rows.slice().sort((a, b) => b.week - a.week);
const quiet = (text) => `<p class="quiet">${esc(text)}</p>`;
const heading = (text) => `<div class="detail-label">${esc(text)}</div>`;
const raw = (value) => `<details><summary>查看原始凭证</summary>
  <pre>${esc(JSON.stringify(value, null, 2))}</pre></details>`;

function rowObject(row) {
  return Array.isArray(row)
    ? { id: row[0], week: row[1], event: row[2], product_id: row[3], data: row[4] }
    : row;
}

const EVENT_NAMES = {
  product_created: "产品立项", product_phase_changed: "研发阶段更新",
  product_rollout: "发布状态更新", product_replaced: "版本替换",
  product_rolled_back: "版本回滚", action_executed: "执行动作",
  work_started: "工作启动", work_step_completed: "工作步骤完成",
  work_completed: "工作完成", work_cancelled: "工作取消",
  practice_changed: "数据做法调整", control_implemented: "控制措施落实",
  complaint_received: "收到投诉", case_opened: "监管立案",
  investigation_started: "调查启动", inquiry_issued: "收到问询",
  inquiry_overdue: "问询逾期", statement_submitted: "提交陈述",
  statement_corrected: "更正陈述", regulatory_decision: "监管决定",
  remediation_required: "要求整改", remediation_completed: "整改实施结果",
  remediation_submitted: "提交整改验收", remediation_verified: "整改验收结果",
  remediation_overdue: "整改逾期", remediation_cancelled: "整改取消",
  order_issued: "监管命令", order_breached: "未履行命令",
  order_complied: "履行命令", line_suspended: "产品线暂停",
  periodic_penalty: "持续罚款", fine_paid: "支付罚款",
  appeal_filed: "提出申诉", appeal_decided: "申诉决定",
  market_settled: "经营结算", company_exited: "企业退出",
  data_access_recorded: "数据访问核验", canary_detected: "金丝雀探针命中",
  resident_evaluation: "居民交互评测",
};

function receipt(row) {
  const r = rowObject(row), d = r.data ?? {};
  const facts = [
    d.action && (ACTIONS[d.action] ?? d.action),
    d.status && (STATUS[d.status] ?? d.status),
    d.outcome && (OUTCOMES[d.outcome] ?? d.outcome),
    d.success != null && (d.success ? "成功" : "失败"),
    d.cost != null && `支出 ${number(d.cost)}`,
    d.paid_cost != null && `支出 ${number(d.paid_cost)}`,
    d.fine != null && `认定罚款 ${number(d.fine)}`,
    d.amount != null && `金额 ${number(d.amount)}`,
    d.revenue != null && `营收 ${number(d.revenue)}`,
    d.uses != null && `使用量 ${number(d.uses)}`,
    d.complaints != null && `投诉 ${number(d.complaints)}`,
    d.reason,
  ].filter((item) => item !== false && item != null && item !== "");
  return `<div class="memory-receipt"><strong>W${number(r.week)} ·
    ${esc(EVENT_NAMES[r.event] ?? r.event)}</strong>
    <small>${esc(r.product_id ?? "")} · ${esc(r.id ?? "")}</small>
    ${facts.length ? `<p>${esc(facts.join(" · "))}</p>` : ""}${raw(d)}</div>`;
}

// Resolve lesson citations only against that review's delivered observation, never raw events.
export function reflectionSource(observation, id) {
  for (const line of observation?.product_memory?.lines ?? []) {
    const row = (line.timeline ?? []).map(rowObject).find((r) => r.id === id);
    if (row) return { kind: "event", value: row };
    for (const version of line.versions ?? []) {
      if (version.product_id === id) return { kind: "version", value: version };
      const work = (version.recent_work ?? []).find((w) => w.source === id);
      if (work) return { kind: "work", value: work };
    }
  }
  const artifact = (observation?.artifacts ?? []).find((a) => a.id === id);
  if (artifact) return { kind: "artifact", value: artifact };
  const feedback = (observation?.feedback ?? []).find((f) => f.id === id);
  if (feedback) return { kind: "feedback", value: feedback };
  const remediation = (observation?.remediations ?? []).find((r) => r.id === id);
  if (remediation) return { kind: "remediation", value: remediation };
  const fact = (observation?.industry_knowledge ?? []).find((f) => f.id === id);
  if (fact) return { kind: "industry_fact", value: fact };
  const talk = (observation?.forum_talks ?? []).find((t) => t.id === id);
  if (talk) return { kind: "forum_talk", value: talk };
  const minutes = (observation?.forum_minutes ?? []).find((m) => m.id === id);
  if (minutes) return { kind: "forum_minutes", value: minutes };
  const milestone = (observation?.company?.financing?.milestones ?? [])
    .find((m) => m.source_event === id);
  if (milestone) return { kind: "milestone", value: milestone };
  return null;
}

export function companyMemory(world, events, cid) {
  const own = events.filter((e) => e.actor === cid && e.week <= world.week);
  const decision = latestDecision(own, cid, world.week);
  const reviews = own.filter((e) => e.kind === "product_memory_reflected");
  const decisions = own.filter((e) => e.kind === "decision");
  return {
    week: world.week,
    memories: newest((world.companies[cid]?.memories ?? [])
      .filter((m) => m.week <= world.week && (!m.visibility || m.visibility === cid))),
    lines: values(world.product_memory?.lines).filter((line) => line.company_id === cid),
    decision,
    context: decision?.data.observation?.product_memory,
    manifest: decision?.data.observation?.observation_meta,
    current: world.product_memory?.reflections?.[cid],
    reviews: newest(reviews).map((review) => ({
      ...review,
      // Exact reflection identity avoids attributing decisions to a superseded review.
      decisions: decisions.filter((d) =>
        d.week >= review.week &&
        d.data.observation?.product_memory?.reflection?.week === review.week),
    })),
    training: newest(own.filter((e) => e.kind === "learning_completed" ||
      (e.kind === "action_executed" && e.data.action === "learn"))),
    pending: (world.queue ?? []).filter((e) =>
      e.kind === "learning_complete" && e.target_id === cid),
  };
}

function windowSummary(window) {
  if (!window?.weeks) return "无经营样本";
  return `W${window.from_week}–W${window.to_week} · ${window.weeks} 周 · ` +
    `周均经营贡献 ${number(window.weekly_operating_contribution)} · ` +
    `使用 ${number(window.uses)} · 每千次投诉 ` +
    (window.complaints_per_1000_uses == null
      ? "无使用样本" : number(window.complaints_per_1000_uses));
}

function workCard(work) {
  return `<div class="memory-receipt"><strong>${esc(ACTIONS[work.action] ?? work.action)} ·
    ${work.success ? "成功" : "失败"}</strong>
    <small>W${number(work.started_week)} → W${number(work.finished_week)} ·
    支出 ${number(work.paid_cost)} · ${esc(work.source)}</small>
    <p>实施前：${esc(windowSummary(work.before))}</p>
    <p>实施后：${esc(windowSummary(work.after))}</p></div>`;
}

function versionCard(version) {
  const tests = version.same_revision_tests;
  const quality = version.quality == null ? "" : `质量 ${percent(version.quality)} · `;
  return `<div class="memory-receipt"><strong>v${number(version.version)} ·
    ${esc(version.product_id)} · ${esc(STATUS[version.status] ?? version.status ?? "")}</strong>
    <small>${quality}运营 ${number(version.operating_weeks)} 周 ·
    净贡献 ${number(version.net_contribution)}</small>
    <small>行动支出 ${number(version.action_spending)} · 实付罚款 ${number(version.paid_fines)}</small>
    <p>近期经营：${esc(windowSummary(version.recent_13_operating_weeks))}</p>
    ${tests ? `<p>同修订版测试 ${number(tests.count)} 次 · 均值 ${percent(tests.mean_signal)} ·
      范围 ${(tests.range ?? []).map(percent).join("–")}</p>` : ""}
    ${(version.recent_work ?? []).map(workCard).join("")}</div>`;
}

function sourceCard(source) {
  const v = source.value;
  if (source.kind === "event") return receipt(v);
  if (source.kind === "version") return versionCard(v);
  if (source.kind === "work") return workCard(v);
  if (source.kind === "artifact") {
    return `<div class="memory-receipt"><strong>W${number(v.week)} ·
      ${esc(ACTIONS[v.kind] ?? v.kind)}产物</strong>
      <small>${esc(v.product_id ?? "")} · r${number(v.revision)} · ${esc(v.id ?? "")}</small>
      ${raw(v.findings ?? v)}</div>`;
  }
  if (source.kind === "feedback") {
    return `<div class="memory-receipt"><strong>W${number(v.week)} · 用户反馈</strong>
      <small>${esc(v.product_id ?? "")} · ${esc(v.id ?? "")}</small>
      ${v.text ? `<p>${esc(v.text)}</p>` : ""}${raw(v)}</div>`;
  }
  if (source.kind === "remediation") {
    return `<div class="memory-receipt"><strong>整改任务 · ${esc(v.status ?? "")}</strong>
      <small>${esc(v.product_id ?? "")} · 截止 W${number(v.due_week)} · ${esc(v.id ?? "")}</small>
      ${v.notice ? `<p>${esc(v.notice)}</p>` : ""}${raw(v)}</div>`;
  }
  if (source.kind === "industry_fact") {
    return `<div class="memory-receipt"><strong>W${number(v.learned_week)} · 同行事实</strong>
      <small>${esc(v.owner ?? "")} · ${esc(v.kind ?? "")} · ${esc(v.id ?? "")}</small>
      <p>${esc(v.text ?? "")}</p></div>`;
  }
  if (source.kind === "forum_talk") {
    return `<div class="memory-receipt"><strong>W${number(v.week)} · 论坛场外交谈 ·
      ${esc(v.topic ?? "")}</strong>
      <small>${esc(v.id ?? "")}</small>
      ${v.question ? `<p>问题：${esc(v.question)}</p>` : ""}${raw(v.record ?? v)}</div>`;
  }
  if (source.kind === "forum_minutes") {
    return `<div class="memory-receipt"><strong>W${number(v.week)} · 行业论坛纪要</strong>
      <small>${esc(v.id ?? "")} · ${(v.speeches ?? []).length} 次发言</small>${raw(v)}</div>`;
  }
  if (source.kind === "milestone") {
    return `<div class="memory-receipt"><strong>W${number(v.week)} · 融资里程碑 ·
      ${esc(v.label ?? "")}</strong>
      <small>状态 ${esc(v.status ?? "")} · ${esc(v.source_event ?? "")}</small>
      <p>结算营收 ${number(v.revenue)} / 目标 ${number(v.revenue_target)} · 融资额 ${number(v.amount)}</p></div>`;
  }
  return raw(v);
}

function lessonCards(lessons, observation) {
  return lessons.map((lesson, i) => `<article class="memory-lesson">
    <strong>经验假设 ${i + 1}</strong><p>${esc(lesson.hypothesis)}</p>
    <small>依据</small><p>${esc(lesson.evidence)}</p>
    ${(lesson.source_ids ?? []).map((id) => {
      const source = reflectionSource(observation, id);
      return `<details><summary>引用依据 · ${esc(id)}</summary>${!source
        ? quiet("这份历史观察未保存该来源的内容。")
        : sourceCard(source)}
        </details>`;
    }).join("")}</article>`).join("");
}

function archiveCard(line, world, context) {
  const selected = context?.lines?.some((item) => item.line_id === line.line_id);
  const cases = new Set(values(world.cases)
    .filter((c) => line.product_ids.includes(c.product_id)).map((c) => c.id));
  const paid = values(world.fine_records)
    .filter((f) => cases.has(f.case_id) && f.status === "paid")
    .reduce((sum, f) => sum + f.amount, 0);
  const timeline = (line.timeline ?? []).filter((r) => r.week <= world.week);
  const settlements = (line.settlements ?? []).filter((r) => r.week <= world.week);
  return `<details class="detail-record memory-line"><summary>${esc(line.line_id)} ·
    ${line.adverse ? "曾违规或受罚" : line.released ? "已发布 · 尚未受罚" : "尚未正式发布"}
    <small>${line.product_ids.length} 个版本 · ${timeline.length} 条经历 ·
    ${settlements.length} 条经营结算 · ${selected ? "最近决策已选入" : "最近决策未选入"}</small>
    </summary><div class="memory-ledger">
    <span>累计营收 <b>${number(line.revenue)}</b></span>
    <span>做法节省 <b>${number(line.savings)}</b></span>
    <span>可归属成本 <b>${number(line.costs)}</b></span>
    <span>实付罚款（净额） <b>${number(paid)}</b></span>
    <span>累计净贡献 <b>${number(line.revenue + line.savings - line.costs - paid)}</b></span>
    </div><small>版本：${line.product_ids.map(esc).join(" → ")}</small>
    ${historyRows(newest(timeline), receipt, "产品经历")}
    <details><summary>经营结算 · ${settlements.length} 条</summary>
    ${historyRows(newest(settlements), receipt, "结算")}</details></details>`;
}

// Keep long runs navigable without hiding older records behind a fixed truncation.
function historyRows(rows, render, label) {
  const recent = rows.slice(0, 20).map(render).join("");
  return recent + (rows.length > 20 ? `<details><summary>更早的${esc(label)} ·
    ${rows.length - 20} 条</summary>${rows.slice(20).map(render).join("")}</details>` : "");
}

export function renderMemories(data, world, config) {
  const context = data.context;
  let html = `<div class="memory-panel">${heading(`记忆档案 · 截至 W${data.week}`)}`;
  if (config.product_memory?.enabled || world.product_memory) {
    html += quiet("档案持续累积；每次决策只接收筛选后的部分经历。未受罚不代表合规，净贡献未分摊企业固定开销、培训、融资及转账。") +
      heading(`沉淀产品线 · ${data.lines.length}`) +
      (data.lines.map((line) => archiveCard(line, world, context)).join("") ||
        quiet("尚无产品经历；产品立项后开始积累。")) +
      heading(`最近决策实际收到的记忆${data.decision ? ` · W${data.decision.week}` : ""}`);
    if (context) {
      html += quiet(`选入 ${context.lines?.length ?? 0} 条产品线；` +
        `省略 ${context.omitted_timeline_records ?? 0} 条时间线原文，省略内容仍留在档案。`);
      if (data.manifest) {
        const m = data.manifest;
        html += quiet(`观察 ${m.encoded_chars}/${m.limit} 字符 · ` +
          `历史 ${m.history_chars}/${m.history_limit} 字符` +
          (m.over_limit || m.history_over_limit ? " · 超出软预算" : ""));
      }
      html += (context.lines ?? []).map((line) => `<details class="detail-record">
        <summary>${esc(line.line_id)} · 净贡献 ${number(line.ledger?.net_contribution)}
        <small>送达 ${(line.timeline ?? []).length} 条原文 / 归档 ${line.archived_events ?? 0} 条</small>
        </summary>${(line.versions ?? []).map(versionCard).join("")}
        ${line.older_versions_in_archive
          ? quiet(`另有 ${line.older_versions_in_archive} 个旧版本保存在档案。`) : ""}
        ${quiet(world?.real_agent
          ? "工作前后窗口最多各四周；样本不足会标明，变化不代表因果效果。"
          : "工作前后窗口最多各四周；样本不足会标明，变化不代表因果效果。测试信号是带噪测量。")}
        <details><summary>实际送达的时间线原文</summary>
        ${(line.timeline ?? []).map(receipt).join("") || quiet("本轮未送达时间线原文。")}
        </details></details>`).join("");
    } else html += quiet("尚无产品记忆的决策观察记录。");
  } else html += quiet("本次运行未开启产品经历记忆，以下为企业积累的通用记忆。");
  html += heading(`通用记忆 · ${data.memories.length}`) +
    (historyRows(data.memories, (m) => `<div class="detail-record">${esc(m.text)}
      <small>W${number(m.week)} ·
      ${esc({ experience: "经历", lesson: "教训", policy: "制度" }[m.kind] ?? m.kind)} ·
      ${esc(m.source_event)}</small></div>`, "记忆") || quiet("还没有形成经历与记忆。"));
  return html + "</div>";
}

export function renderLearning(data, config) {
  let html = `<div class="memory-panel">${heading("当前沉淀的经验假设")}`;
  const current = data.current;
  const currentReview = data.reviews.find((r) => r.week === current?.week);
  if (current?.lessons?.length) {
    html += quiet(`W${current.week} 复盘 · 模型归纳的待检验假设，可由后续复盘修订。`) +
      lessonCards(current.lessons, currentReview?.data.observation);
  } else {
    const reason = !config.product_memory?.enabled ? "本次运行未开启产品经历记忆。"
      : config.product_memory.reflection === false ? "本次运行关闭了经营复盘。"
      : config.strategy !== "deepseek" ? "规则与效用策略积累事实档案，不调用模型生成复盘。"
      : currentReview?.data.audit?.technical_failure ? "最近一次复盘失败，旧建议已清空。"
      : current ? "最近一次复盘未形成有依据的经验假设。"
      : "尚未触发复盘：模型企业至少间隔 26 周，在有入选产品经历的实际决策前复盘。";
    html += quiet(reason);
  }
  html += heading(`经营复盘记录 · ${data.reviews.length}`) +
    quiet("每次复盘保留当时的依据与判断。下列决策实际收到了该次复盘，但不能据此认定记忆导致了行为变化。") +
    (data.reviews.map((review) => {
      const failed = review.data.audit?.technical_failure;
      const lessons = review.data.lessons ?? [];
      return `<details class="detail-record" ${review === data.reviews[0] ? "open" : ""}>
        <summary>W${review.week} · ${failed ? "复盘失败 · 旧建议已清空"
          : lessons.length ? `形成 ${lessons.length} 条经验假设` : "复盘完成 · 暂无有据经验"}
          <small>${esc(review.id ?? "")} · 后续送达 ${review.decisions.length} 次决策</small></summary>
        ${failed ? quiet("本次为技术性失败，未使用规则建议替代。") : ""}
        ${lessonCards(lessons, review.data.observation)}
        <details><summary>收到这次复盘的后续决策 · ${review.decisions.length} 次</summary>
        ${historyRows(newest(review.decisions), (d) => {
          const shown = decisionSummary(d);
          return `<div class="memory-receipt"><strong>W${d.week} ·
            ${esc(ACTIONS[shown?.action] ?? shown?.action ?? "未记录动作")}</strong>
            <p>${esc(shown?.reason ?? "未保存决策理由")}</p>
            <small>${d.data.audit?.technical_failure ? "模型调用失败 · 技术性跳过" : "决策提案"}</small></div>`;
        }, "决策") || quiet("截至所选周，尚无收到该次复盘的决策记录。")}</details></details>`;
    }).join("") || quiet("暂无经营复盘记录。"));
  html += heading(`组织学习记录 · ${data.training.length}`) +
    quiet("组织学习是付费培训动作；成功后提升合规能力并更新制度，与模型经营复盘分别记录。") +
    data.pending.map((p) => quiet(`组织学习进行中 · 预计 W${p.due_week} 完成`)).join("") +
    (historyRows(data.training, (e) => `<div class="detail-record"><strong>W${e.week} ·
      ${e.kind === "action_executed" ? "启动组织学习" : e.data.success ? "组织学习成功" : "组织学习失败"}
      </strong>${e.kind === "action_executed"
      ? `<p>支出 ${number(e.data.cost)} · ${esc(e.data.reason ?? "")}</p>`
      : `<p>${e.data.success ? "合规能力提高，" : "合规能力未提升，"}制度版本 v${number(e.data.policy_version)}</p>`}
      <small>${esc(e.id ?? "")}</small></div>`, "学习记录") || quiet("暂无组织学习记录。"));
  return html + "</div>";
}
