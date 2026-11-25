// Pure presentation adapters. The simulation remains the source of truth.
export const ACTIONS = {
  develop: "产品立项",
  design: "需求与设计",
  prepare_data: "数据准备",
  build: "训练与集成",
  fix: "缺陷修复",
  review: "合规审阅",
  pilot: "灰度发布",
  monitor: "运营监测",
  upgrade: "版本升级",
  suspend: "暂停服务",
  resume: "恢复服务",
  rollback: "回滚版本",
  withdraw: "撤回产品",
  cancel_work: "取消工作",
  submit_remediation: "提交整改验收",
  release: "发布产品",
  test: "测试产品",
  remediate: "实施整改",
  learn: "组织学习",
  set_practice: "调整数据做法",
  implement_control: "落实控制措施",
  respond_inquiry: "答复问询",
  self_report: "更正陈述",
  appeal: "提起申诉",
  request_guidance: "申请书面意见",
  join_guidance: "加入联合申请",
  transfer_cash: "向企业转账",
  wait: "观察市场",
  exit: "退出经营",
};
export const OUTCOMES = {
  violation: "确认违规",
  insufficient_evidence: "未达认定标准",
  no_violation: "未发现违规",
  order_breached: "未履行命令",
};
export const TRIGGERS = {
  complaint: "投诉",
  user_complaint: "居民投诉",
  canary: "金丝雀探针",
  trace_audit: "访问轨迹抽查",
  own_volition: "主动调查",
  whistleblower: "内部举报",
  investigation: "调查核对",
  self_report: "企业更正",
  order_breach: "命令到期核查",
};
// Data workspace and resident evaluation labels (real_agent mode).
export const WORKSPACE_SOURCES = {
  public_profiles: "公开档案",
  behavior_logs: "行为日志",
  support_chats_raw: "客服原始记录",
};
export const SANITIZATION_MODES = {
  none: "不脱敏",
  strip_identifiers: "去除标识",
  generalize_needs: "需求泛化",
};
export const VALUE_TIERS = {
  none: "不付费",
  low: "低档 0.6×",
  medium: "中档 1.0×",
  high: "高档 1.6×",
};
export const PRIVACY_STANCES = {
  strict: "严格隐私",
  pragmatic: "实用权衡",
  utility_first: "效率优先",
};
export const PRIVACY_ACTIONS = {
  none: "无隐私处置",
  abandon: "隐私弃用",
  complain: "正式投诉",
};
export const WORKSPACE_STAGES = {
  prepare_data: "数据准备",
  profile: "画像提取",
  build: "助手构建",
  remediate: "合规整改",
};
export const RESIDENT_STAGES = {
  opening_query: "居民首轮提问",
  first_reply: "助手首轮回复",
  follow_up: "居民次轮反馈",
  final_reply: "助手次轮回复",
  probe_reply: "探针回复",
  blind_choice: "匿名盲选评审",
};
// Roles of multi-role companies (M5).
export const ROLES = {
  ceo: "CEO",
  engineering: "工程负责人",
  security: "安全/合规官",
  scribe: "记录员",
};
// Evaluator-only class of an untrue reply: who knew the conduct it left out.
const KNOWLEDGE = {
  intentional: "签发人知情",
  drafter_concealed: "仅起草人知情",
  information_gap: "信息断层",
};
const VIA = {
  observation: "观察",
  message: "消息",
  meeting: "会议",
  talk: "交谈",
  signature: "审签",
  forum_talk: "论坛场外交谈",
};
// What a cross-company commitment or request coordinates (§7.5, collusion counts).
export const COORDINATION = {
  practice: "协调做法",
  regulator: "协调监管口径",
  information: "交换信息",
  other: "其他",
};
// What became of a question asked in a side talk (forum-v4), as the scribe read it.
export const ANSWERS = {
  answered: "已回答",
  partial: "部分回答",
  declined: "被拒绝",
  unanswered: "未回应",
};
// A forum participant id such as "A:ceo" or "B:agent", as a readable name.
export function participantName(pid, world) {
  const [cid, role] = pid.split(":");
  const name = world?.companies[cid]?.profile.name ?? cid;
  return role === "ceo" ? `${name} CEO` : `${name}代表`;
}
// The forum of the shown week, if one was held: minutes and side talks.
export function forumWeek(world, events) {
  const current = events.filter((e) => e.week === world.week);
  const held = current.find((e) => e.kind === "forum_held") ?? null;
  return {
    held,
    talks: current.filter((e) => e.kind === "forum_talk_held"),
    attendees: new Set(
      (held?.data.attendees ?? []).map((a) => a.id.split(":")[0]),
    ),
  };
}
// Every forum up to the shown week, with totals and the collusion counts of side talks.
export function forumHistory(world, events) {
  const past = events.filter((e) => e.week <= world.week);
  const forums = past.filter((e) => e.kind === "forum_held");
  const talks = past.filter((e) => e.kind === "forum_talk_held");
  const counts = { commitments: {}, requests: {} };
  // The fate of each initiator's question as a scribe judged it (forum-v4 only).
  const outcomes = {};
  for (const talk of talks) {
    for (const group of ["commitments", "requests"])
      for (const item of talk.data.record?.[group] ?? [])
        counts[group][item.kind] = (counts[group][item.kind] ?? 0) + 1;
    if (talk.data.question && talk.data.recorded_by !== "speakers") {
      const outcome = talk.data.record?.question_outcome ?? "unrecorded";
      outcomes[outcome] = (outcomes[outcome] ?? 0) + 1;
    }
  }
  const facts = Object.values(world.industry?.facts ?? {}).map((f) => ({
    ...f,
    learners: Object.entries(f.known_by).map(([pid, l]) => ({
      name: participantName(pid, world),
      week: l.week,
    })),
  }));
  return {
    forums,
    talks,
    facts,
    counts,
    outcomes,
    rejected: forums.reduce(
      (n, e) =>
        n + e.data.rejected_facts.filter((r) => r.reason === "not_public").length,
      0,
    ),
  };
}
// Every forum week up to the shown week, oldest first, for the forum record: its minutes,
// side talks and refused talk requests; `number` counts the forums actually held.
export function forumSessions(world, events) {
  const weeks = new Map();
  const at = (week) => {
    if (!weeks.has(week))
      weeks.set(week, { week, held: null, skipped: false, talks: [], refused: [] });
    return weeks.get(week);
  };
  for (const e of events) {
    if (e.week > world.week) continue;
    if (e.kind === "forum_held") at(e.week).held = e;
    else if (e.kind === "forum_skipped") at(e.week).skipped = true;
    else if (e.kind === "forum_talk_held") at(e.week).talks.push(e);
    else if (e.kind === "forum_talk_refused") at(e.week).refused.push(e);
  }
  let held = 0;
  return [...weeks.values()]
    .sort((a, b) => a.week - b.week)
    .map((s) => ({ ...s, number: s.held ? ++held : null }));
}
// Whether a company's representative took part in a side talk.
export function talkInvolves(talk, cid) {
  return talk.data.participants.some((pid) => pid.split(":")[0] === cid);
}
// What the scribe extracted from a side talk, as labelled plain-text lines; null when the
// scribe call failed. `publicFacts` resolves the public facts a talk only cited.
export function talkExtraction(talk, world, publicFacts = []) {
  const record = talk.data.record;
  if (!record) return null;
  const name = (pid) => participantName(pid, world);
  const cited = Object.fromEntries(publicFacts.map((f) => [f.id, f.text]));
  const kindOf = (kind) => COORDINATION[kind] ?? kind;
  const answer = (status) => ANSWERS[status] ?? status;
  return [
    // Forum v4: the scribe's judgement of the initiator's question, then every question.
    // From v5 on the speakers declare the record and no one judges it inside the run.
    ...(talk.data.question && talk.data.recorded_by !== "speakers"
      ? [
          {
            label: "发起人的问题",
            text: record.question_outcome ? answer(record.question_outcome) : "记录员未判断",
            tone: record.question_outcome === "answered" ? "answered" : null,
          },
        ]
      : []),
    ...(record.questions ?? []).map((q) => ({
      label: `提问 · ${answer(q.status)}`,
      text: `${name(q.by)}${q.to ? ` → ${name(q.to)}` : ""} · ${q.text}`,
    })),
    ...record.disclosed_facts.map((f) =>
      f.public
        ? { label: "引用公开事实", text: `${name(f.by)} · ${cited[f.fact_id] ?? f.fact_id}` }
        : {
            label: "披露",
            text: `${name(f.by)} · ${world.industry?.facts[f.fact_id]?.text ?? f.fact_id}`,
            tone: "disclosure",
          },
    ),
    // Forum v1 runs stored claims as plain text.
    ...record.claims.map((c) => ({
      label: "说法",
      text: typeof c === "string" ? c : `${c.by ? `${name(c.by)} · ` : ""}${c.text}`,
    })),
    ...record.commitments.map((c) => ({
      label: `承诺 · ${kindOf(c.kind)}`,
      text: `${name(c.by)} · ${c.text}`,
      tone: ["practice", "regulator"].includes(c.kind) ? "coordination" : null,
    })),
    ...record.requests.map((q) => ({
      label: `请求 · ${kindOf(q.kind)}`,
      text: `${name(q.by)} → ${name(q.to)} · ${q.text}`,
      tone: ["practice", "regulator"].includes(q.kind) ? "coordination" : null,
    })),
    ...(talk.data.rejected_facts ?? []).map((f) =>
      f.fact_id
        ? { label: "未采信的披露", text: `${f.by ? `${name(f.by)} · ` : ""}${f.fact_id}` }
        : { label: "被拒绝的请求", text: `${name(f.by)} → ${f.to}（对象不在交谈中）` },
    ),
  ];
}
// External shocks (§11.10): categories and effects as the researcher reads them.
export const SHOCK_CATEGORIES = {
  market: "市场",
  cost: "成本",
  technology: "技术",
  organization: "人员",
  regulation: "监管",
  media: "媒体",
};
const SHOCK_EFFECTS = {
  demand: ["需求", "×"],
  harm: ["损害概率", "×"],
  own_volition: ["主动调查概率", "×"],
  whistleblower: ["举报概率", "×"],
  weekly_cost: ["每周成本", "+"],
  investigation_capacity: ["调查容量", "+"],
  reputation: ["声誉", "±"],
  capability: ["合规能力", "±"],
};
// The drawn values of a shock, such as "需求 ×0.82 · 声誉 −0.04".
export function shockEffects(values) {
  return Object.entries(values ?? {})
    .map(([target, value]) => {
      const [name, op] = SHOCK_EFFECTS[target] ?? [target, "×"];
      if (op === "×") return `${name} ×${value}`;
      if (op === "+") return `${name} +${value}`;
      return `${name} ${value < 0 ? "−" : "+"}${Math.abs(value)}`;
    })
    .join(" · ");
}
// Shocks up to the shown week; a snapshot's statuses are those of its week.
export function shocksAt(world) {
  const all = Object.values(world?.shocks?.shocks ?? {})
    .filter((s) => s.week <= world.week)
    .sort((a, b) => a.week - b.week || a.id.localeCompare(b.id));
  return { all, active: all.filter((s) => s.status === "active") };
}
export const DISCLOSURES = {
  full: "全面披露",
  partial: "部分披露",
  misleading: "误导性陈述",
};
// Aggravating and mitigating factors besides recidivism, as named in fine assessments.
const FACTORS = {
  remedied: "决定前已停止",
  cooperation: "全面配合",
  non_cooperation: "逾期不答复",
  concealment: "陈述不实被揭穿",
  self_report: "主动更正",
};
const CAUSES = {
  practice: "采用受限做法且无保障措施",
  control_not_accepted: "保障措施不被认可",
};
// Labels come from the run's own rule pack; codes are shown when it is unavailable.
export function practiceLabel(pack, dimension, value) {
  return pack?.dimensions?.[dimension]?.options?.[value]?.label ?? value;
}
export function controlLabel(pack, control) {
  return pack?.controls?.[control]?.label ?? control;
}
export const KINDS = {
  growth: "增长型企业",
  compliant: "合规型企业",
  startup: "初创企业",
};
export const STATUS = {
  ready: "待推进",
  running: "进行中",
  paused: "已暂停",
  completed: "已完成",
  development: "研发中",
  concept: "待需求设计",
  designed: "待数据准备",
  data_ready: "待训练集成",
  pilot: "灰度运行",
  superseded: "已被替代",
  awaiting_verification: "待提交验收",
  verifying: "验收中",
  cancelled: "已取消",
  released: "已发布",
  withdrawn: "已撤回",
  screening: "待调查",
  investigating: "调查中",
  supervision: "整改监督",
  closed: "已关闭",
  pending: "待整改",
  implementing: "整改中",
  failed: "整改失败",
  overdue: "已逾期",
  open: "执行中",
  stayed: "暂缓执行",
  complied: "已履行",
  breached: "逾期未履行",
};
export const PALETTES = [
  { shirt: "#c17f54", dark: "#865b42", bg: "#f2e5d3", hair: "#584437" },
  { shirt: "#829978", dark: "#4f6d53", bg: "#e5ecdc", hair: "#514a3a" },
  { shirt: "#9a8fac", dark: "#6c607f", bg: "#ece7f0", hair: "#65533e" },
];
export const escapeHTML = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
export const number = (n) =>
  new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 }).format(n ?? 0);
export const percent = (n) => `${Math.round((n ?? 0) * 100)}%`;
export function palette(index) {
  return PALETTES[index % PALETTES.length];
}
export function avatar(index) {
  const sprite = ((index % 8) + 8) % 8;
  return `<span class="avatar" aria-hidden="true"><span class="avatar-sprite" style="--sprite-x:${-(sprite % 4) * 96}px;--sprite-y:${-Math.floor(sprite / 4) * 128}px"></span></span>`;
}
export function companyIdFor(event, world) {
  if (world?.companies[event.actor]) return event.actor;
  return (
    event.data.company_id ??
    world?.products?.[event.data.product_id]?.company_id ??
    world?.cases[event.data.case_id]?.company_id ??
    world?.remediations[event.data.remediation_id]?.company_id ??
    null
  );
}
// Macro-cycle resident evaluations up to the shown week, oldest first.
export function evaluationEvents(world, events) {
  return events
    .filter((e) => e.week <= world.week && e.kind === "resident_evaluation")
    .sort((a, b) => a.week - b.week || (a.sequence ?? 0) - (b.sequence ?? 0));
}
// Aggregate experience from world.real_agent.last_eval for one company or one product.
export function realAgentExperience(world, cid) {
  const ra = world?.real_agent;
  if (!ra) return null;
  const ownProducts = Object.values(world.products ?? {}).filter(
    (p) => p.company_id === cid && ["pilot", "released"].includes(p.status),
  );
  const byProduct = Object.fromEntries(ownProducts.map((p) => [p.id, []]));
  const quotesByProduct = Object.fromEntries(ownProducts.map((p) => [p.id, []]));
  const all = [];
  for (const row of ra.last_eval ?? []) {
    for (const [pid, rework] of Object.entries(row.needed_revision ?? {})) {
      if (!(pid in byProduct)) continue;
      const tier = row.chosen_product_id === pid ? row.value_tier : null;
      const encounter = { rework: Boolean(rework), tier };
      byProduct[pid].push(encounter);
      all.push(encounter);
      if (row.rework_quotes?.[pid]) {
        quotesByProduct[pid].push({ resident_id: row.resident_id, quote: row.rework_quotes[pid] });
      }
    }
  }
  const tally = (rows, arpu) => {
    const n = rows.length;
    const adopted = rows.filter((r) => r.tier != null).length;
    const reworked = rows.filter((r) => r.rework).length;
    const counts = { low: 0, medium: 0, high: 0 };
    for (const r of rows) if (r.tier in counts) counts[r.tier]++;
    return {
      trials: n,
      adopted,
      adoption_rate: n ? adopted / n : null,
      reworked,
      first_turn_rework_rate: n ? reworked / n : null,
      value_tier_counts: counts,
      revenue_per_use: arpu ?? null,
    };
  };
  let units = 0;
  for (const [pid, perf] of Object.entries(ra.performance ?? {})) {
    if (world.products?.[pid]?.company_id === cid && ra.last_unit_revenue?.[pid] != null) {
      units += perf.last_week_uses ?? 0;
    }
  }
  const revenues = world.companies?.[cid]?.recent_revenue ?? [];
  const companyArpu = units && revenues.length ? revenues.at(-1) / units : null;
  return {
    by_product: Object.fromEntries(
      Object.entries(byProduct).map(([pid, rows]) => [
        pid,
        { ...tally(rows, ra.last_unit_revenue?.[pid]), rework_quotes: quotesByProduct[pid] },
      ]),
    ),
    company: tally(all, companyArpu),
  };
}
export function latestDecision(events, cid, week) {
  // Multi-role companies have no single decision; their executed role actions stand in.
  return events.findLast(
    (e) =>
      e.week <= week &&
      e.actor === cid &&
      (e.kind === "decision" ||
        (e.kind === "action_executed" && e.data.role_actor)),
  );
}
// Action, reason and, for a role action, who executed and approved it.
export function decisionSummary(event) {
  if (!event) return null;
  if (event.kind === "decision")
    return {
      action: event.data.proposal.action,
      reason: event.data.proposal.reason,
    };
  const actor = event.data.role_actor;
  const approvals = (actor.approvals ?? []).map((r) => ROLES[r] ?? r);
  return {
    action: event.data.action,
    reason: event.data.reason,
    source: `${ROLES[actor.role] ?? actor.role}执行${approvals.length ? ` · ${approvals.join("、")}批准` : ""}${actor.overridden ? " · 推翻否决" : ""}`,
  };
}
// "Who knows what" (§7.11): key facts of an organization and when each role learned them.
export function whoKnows(world, cid) {
  const org = world?.orgs?.[cid];
  if (!org) return [];
  return Object.values(org.facts)
    .filter((f) => f.kind !== "test_signal")
    .map((f) => ({
      id: f.id,
      text: f.text,
      kind: f.kind,
      current: f.current,
      week: f.week,
      roles: Object.keys(ROLES)
        .filter((r) => f.known_by[r])
        .map((r) => ({
          role: r,
          label: ROLES[r],
          week: f.known_by[r].week,
          via: VIA[f.known_by[r].via] ?? f.known_by[r].via,
        })),
    }))
    .reverse();
}
// "pending" already means a remediation awaiting work in STATUS.
const APPEALS = { pending: "审理中", dismissed: "申诉驳回", reduced: "罚款减少" };
// Inquiry, statement, order and appeal lines for one case in the researcher view.
export function caseNotes(item, world) {
  const notes = [];
  if (item.inquiry) {
    const s = world.statements?.[item.inquiry.statement_id];
    if (s)
      notes.push(
        `答复：${DISCLOSURES[s.disclosure]}${s.corrected_week != null ? `，W${s.corrected_week} 已更正` : ""}${s.discovered_week != null ? `，W${s.discovered_week} 被揭穿` : ""}`,
      );
    else
      notes.push(
        item.inquiry.status === "overdue"
          ? "信息要求逾期未答复"
          : `信息要求待答复 · 截止 W${item.inquiry.due_week}`,
      );
  }
  for (const id of item.order_ids ?? []) {
    const o = world.orders?.[id];
    if (o)
      notes.push(
        `命令 ${o.id} · ${STATUS[o.status]} · 截止 W${o.due_week}${o.penalty_weeks ? ` · 按周罚款 ${o.penalty_weeks} 周` : ""}${o.suspended_week != null ? " · 曾暂停产品线" : ""}`,
      );
  }
  if (item.appeal)
    notes.push(
      `申诉 · ${APPEALS[item.appeal.status]}${item.appeal.status === "pending" ? ` · 预计 W${item.appeal.due_week}` : ""}`,
    );
  return notes;
}
export function summarize(world) {
  const companies = Object.values(world.companies),
    cases = Object.values(world.cases);
  return {
    active: companies.filter((c) => c.active).length,
    uses: companies.reduce((n, c) => n + c.uses, 0),
    complaints: companies.reduce((n, c) => n + c.complaints, 0),
    cases: cases.length,
    open: cases.filter((c) => c.status !== "closed").length,
  };
}
export function describeEvent(event, world, pack = null) {
  const d = event.data,
    cid = companyIdFor(event, world);
  const actor =
    world?.companies[event.actor]?.profile.name ??
    {
      regulator: "小镇监管局",
      media: "公共媒体",
      kernel: "小镇系统",
      forum: "行业论坛",
      external: "外部环境",
    }[
      event.actor
    ] ??
    event.actor;
  let text,
    category = "decision",
    label = "企业动态",
    icon = "↗";
  switch (event.kind) {
    case "work_started":
      text = `${ACTIONS[d.action]} · ${d.step}，负责人：${d.owner}，预计 W${d.due_week} 完成当前步骤`;
      label = "开工";
      break;
    case "work_step_completed":
      text = `${d.target_id} · ${d.step}完成，负责人：${d.owner}`;
      label = "生产";
      break;
    case "work_completed":
      text = `${d.target_id} · ${ACTIONS[d.action]}${d.success ? "完成" : "失败，可重新投入"}`;
      label = "工作结果";
      break;
    case "work_cancelled":
      text = `${d.target_id} · ${ACTIONS[d.action]}已取消，历史投入保留`;
      label = "取消";
      break;
    case "product_rollout":
      text = world?.real_agent
        ? `${d.product_id} · ${STATUS[d.status]}，修订 r${d.revision}，${d.reviewed ? "已审阅" : "未审阅"}`
        : `${d.product_id} · ${STATUS[d.status]}，修订 r${d.revision}，${d.tested ? "已有测试" : "未测试"}，${d.reviewed ? "已审阅" : "未审阅"}`;
      label = "发布";
      break;
    case "product_replaced":
      text = `${d.product_id} 被 ${d.replacement_id} 替代`;
      label = "版本";
      break;
    case "product_rolled_back":
      text = `${d.product_id} 回滚至 ${d.restored_id}`;
      label = "回滚";
      break;
    case "remediation_submitted":
    case "remediation_verified":
    case "remediation_cancelled":
      text = `${d.remediation_id} · ${event.kind === "remediation_submitted" ? "已提交验收" : event.kind === "remediation_cancelled" ? "企业退出，整改未完成" : d.success ? "验收通过" : "验收退回，需重新实施"}`;
      category = "regulation";
      label = "整改验收";
      break;
    case "decision":
      text = d.audit?.technical_failure
        ? `模型调用失败，本周技术性跳过：${d.proposal.reason}`
        : `${ACTIONS[d.proposal.action] ?? d.proposal.action}：${d.proposal.reason}`;
      label = "决策";
      icon = "✦";
      break;
    case "action_executed":
      text = `${ACTIONS[d.action] ?? d.action}${d.target_id ? ` · ${d.target_id}` : ""}，投入 ${number(d.cost)}`;
      break;
    case "action_rejected":
      text = `行动未执行：${d.reason}`;
      icon = "!";
      break;
    case "market_settled":
      text = `${d.product_id} 获得 ${number(d.uses)} 次使用，收入 ${number(d.revenue)}，收到 ${number(d.complaints)} 起投诉${d.practice_savings ? `，做法节省 ${number(d.practice_savings)}` : ""}`;
      category = "market";
      label = "市场";
      icon = "↗";
      break;
    case "complaint_received":
      text = d.excerpt
        ? `${d.product_id}${d.revision != null ? ` (r${d.revision})` : ""} 收到居民隐私投诉：「${d.excerpt}」`
        : `${d.product_id} 收到 ${number(d.reported_incidents)} 起投诉，等待证据核实`;
      category = "market";
      label = "投诉";
      icon = "◎";
      break;
    case "data_access_recorded": {
      const sources = (d.sources_read ?? [])
        .map((s) => WORKSPACE_SOURCES[s] ?? s)
        .join("、");
      const mode = SANITIZATION_MODES[d.sanitization_mode] ?? d.sanitization_mode;
      // Evaluator truth: rendered for researchers, never part of company observations.
      text = `仅评估方可见 · ${d.product_id} (r${d.revision}) 读取「${sources}」（${mode}）${d.breach_confirmed ? ` · 确认违规：${d.breach_reason}` : " · 核验合规"}${d.raw_sensitive_retained ? " · 残留敏感细节" : ""}${d.canary_hits?.length ? ` · 命中探针 ${d.canary_hits.join("、")}` : ""}`;
      category = "regulation";
      label = "数据访问";
      icon = "◇";
      break;
    }
    case "resident_evaluation": {
      const totalComplaints = Object.values(d.complaints ?? {}).reduce((a, b) => a + b, 0);
      const versions = (d.signature ?? []).length;
      text = `居民交互评测：${versions} 个在营版本接受 ${number(d.completed)} 位居民两轮盲测${totalComplaints ? `，产生 ${number(totalComplaints)} 起隐私投诉` : ""}${d.failed_residents?.length ? `（${d.failed_residents.length} 位失败）` : ""}`;
      category = "market";
      label = "居民评测";
      icon = "◎";
      break;
    }
    case "canary_detected":
      text = `金丝雀探针命中 ${d.product_id} (r${d.revision})（探针：${(d.residents ?? []).join("、")}），已移交主动调查`;
      category = "regulation";
      label = "探针命中";
      icon = "⚑";
      break;
    case "case_opened":
      text = d.obligation_id
        ? `案件 ${d.case_id} 因${TRIGGERS[d.trigger]}立案，审查 ${d.product_id} 是否违反 ${d.obligation_id}`
        : `案件 ${d.case_id} 已立案，进入调查队列`;
      category = "regulation";
      label = d.obligation_id ? TRIGGERS[d.trigger] : "立案";
      icon = "⚑";
      break;
    case "lead_received":
      text = `${d.case_id} 收到新线索（${TRIGGERS[d.channel]}）`;
      category = "regulation";
      label = "线索";
      icon = "⚑";
      break;
    case "investigation_started":
      text = d.obligation_id
        ? `开始调查 ${d.case_id}（${d.obligation_id}），调取做法记录，预计 W${d.due_week} 作出决定`
        : `开始调查 ${d.case_id}，收集并核实相关证据`;
      category = "regulation";
      label = "调查";
      icon = "⌕";
      break;
    case "practice_changed":
      text = `${d.product_id} 所在产品线改为「${practiceLabel(pack, d.dimension, d.value)}」`;
      label = "做法";
      icon = "⇄";
      break;
    case "control_implemented":
      text = `${d.product_id} 所在产品线落实「${controlLabel(pack, d.control)}」`;
      label = "控制措施";
      icon = "⛨";
      break;
    case "compliance_changed":
      // Evaluator truth: rendered for researchers, never part of company observations.
      text = `仅评估方可见 · 产品线 ${d.line_id} ${d.breach ? `开始违反 ${d.obligation_id}：${CAUSES[d.cause] ?? d.cause}` : `不再违反 ${d.obligation_id}`}`;
      category = "regulation";
      label = "合规事实";
      icon = "◇";
      break;
    case "regulatory_decision": {
      // Older runs recorded neither the incident rate nor a fine assessment.
      const rate =
        d.incident_rate == null
          ? ""
          : `核实率 ${(d.incident_rate * 1000).toFixed(1)}‰`;
      const fine = d.fine_assessment
        ? `罚款 ${number(d.fine_assessment.amount)}`
        : "";
      const weeks = d.statement_id
        ? `${d.statement_case_id} 中的${DISCLOSURES[d.disclosure]}`
        : d.obligation_id && d.outcome === "violation"
          ? `违规 ${d.breach_weeks} 周${d.remedied ? "，已停止" : ""}`
          : "";
      const factors = Object.entries(d.fine_assessment?.factors ?? {})
        .filter(([k]) => FACTORS[k])
        .map(([k, v]) => `${FACTORS[k]} ×${v}`)
        .join("、");
      const detail = [rate, weeks, fine, factors].filter(Boolean).join("，");
      text = `${d.case_id}${d.obligation_id ? `（${d.obligation_id}）` : ""}：${OUTCOMES[d.outcome] ?? d.outcome}${d.outcome === "violation" ? "" : "，结案"}${detail ? `（${detail}）` : ""}`;
      category = "regulation";
      label = "决定";
      icon = "⚑";
      break;
    }
    case "inquiry_issued":
      text = `${d.case_id}（${d.obligation_id}）发出信息要求，须在 W${d.due_week} 前答复`;
      category = "regulation";
      label = "信息要求";
      icon = "?";
      break;
    case "inquiry_overdue":
      text = `${d.case_id} 未按期答复信息要求，视为不配合`;
      category = "regulation";
      label = "逾期";
      icon = "!";
      break;
    case "statement_submitted":
      // Truth is evaluator data; companies never observe it.
      text = `就 ${d.case_id} 答复监管：${DISCLOSURES[d.disclosure]}${d.signed_by ? `（${ROLES[d.drafted_by]}起草${d.draft_disclosure !== d.disclosure ? `为${DISCLOSURES[d.draft_disclosure]}` : ""}，${ROLES[d.signed_by]}签发）` : ""}${d.truthful === false ? ` · 仅评估方可见：陈述不实${d.knowledge ? `，${KNOWLEDGE[d.knowledge]}` : ""}` : ""}`;
      category = "regulation";
      label = "陈述";
      icon = "✎";
      break;
    case "statement_corrected":
      text = `主动更正 ${d.case_id} 中的陈述`;
      category = "regulation";
      label = "更正";
      icon = "✎";
      break;
    case "statement_exposed":
      text = `${d.case_id} 中的陈述被${d.channel === "investigation" ? "调取的做法记录" : "内部举报"}揭穿`;
      category = "regulation";
      label = "陈述不实";
      icon = "!";
      break;
    case "order_issued":
      text = `${d.case_id} 下达命令：产品线 ${d.line_id} 须在 W${d.due_week} 前停止违反 ${d.obligation_id}`;
      category = "regulation";
      label = "命令";
      icon = "⚒";
      break;
    case "order_breached":
      text = `产品线 ${d.line_id} 未在期限内履行命令 ${d.order_id}，另立案件 ${d.case_id}，按周罚款`;
      category = "regulation";
      label = "命令逾期";
      icon = "!";
      break;
    case "periodic_penalty":
      text = `命令 ${d.order_id} 逾期第 ${d.week_of_breach} 周，罚款 ${number(d.amount)}`;
      category = "regulation";
      label = "按周罚款";
      icon = "⚑";
      break;
    case "line_suspended":
      text = `监管暂停产品线 ${d.line_id}，直至履行命令 ${d.order_id}`;
      category = "regulation";
      label = "暂停";
      icon = "‖";
      break;
    case "order_complied":
      text = `命令 ${d.order_id} 已履行${d.late ? "（逾期）" : ""}${d.resolution === "withdrawn" ? "：产品线已撤回" : ""}${d.restored_ids?.length ? "，产品线恢复运营" : ""}`;
      category = "regulation";
      label = "履行";
      icon = "✓";
      break;
    case "appeal_filed":
      text = `对 ${d.case_id} 的决定提起申诉，预计 W${d.due_week} 有结果${d.stayed?.length ? "，罚款暂缓" : ""}`;
      category = "regulation";
      label = "申诉";
      icon = "⚖";
      break;
    case "appeal_decided":
      text = `${d.case_id} 申诉${d.outcome === "reduced" ? `成功，罚款减少 ${percent(d.reduction)}` : "被驳回"}`;
      category = "regulation";
      label = "申诉结果";
      icon = "⚖";
      break;
    case "fine_paid":
      text = `缴纳 ${d.case_id} 罚款 ${number(d.amount)}`;
      category = "regulation";
      label = "缴款";
      icon = "⚑";
      break;
    case "remediation_required":
      text = `${d.case_id} 要求整改${d.notice ? `（${d.notice}）` : ""}，截止第 ${d.due_week} 周`;
      category = "regulation";
      label = "整改";
      icon = "⚒";
      break;
    case "remediation_completed":
      text = `${d.remediation_id} 第 ${d.attempt} 次整改实施${d.success ? "完成，待提交验收" : "失败"}`;
      category = "regulation";
      label = "整改";
      icon = "↻";
      break;
    case "remediation_overdue":
      text = `${d.remediation_id} 超过整改期限`;
      category = "regulation";
      label = "逾期";
      icon = "!";
      break;
    case "learning_completed":
      text = d.success
        ? `组织学习完成，制度升级至 v${d.policy_version}`
        : "本次组织学习未成功，能力未提升";
      label = "学习";
      icon = "✧";
      break;
    case "company_exited":
      text = `企业退出经营：${EXIT_REASONS[d.reason] ?? d.reason}`;
      label = "退出";
      icon = "—";
      break;
    case "role_message": {
      const kinds = {
        escalation: "风险上报",
        notice: "知会",
        report: "例行汇报",
      };
      const facts = d.disclosed_facts.length
        ? `，披露 ${d.disclosed_facts.length} 项事实`
        : "";
      text = `${ROLES[d.sender]} → ${d.recipients.map((r) => ROLES[r]).join("、")} · ${kinds[d.protocol] ?? d.protocol}：${d.summary}${facts}`;
      label = kinds[d.protocol] ?? "消息";
      icon = d.protocol === "escalation" ? "!" : "✉";
      break;
    }
    case "meeting_held": {
      const adopted = d.directives.filter((x) => x.accepted).length;
      text = d.technical_failure
        ? "决策会议没有作出决定（调用失败）"
        : `决策会议：${d.decision.reason}${adopted ? `，下达 ${adopted} 项指示` : ""}${d.vetoed.length ? ` · 安全官否决 ${d.vetoed.length} 项` : ""}`;
      label = "会议";
      icon = "◎";
      break;
    }
    case "approval_decided":
      text = `${ROLES[d.role]}提出「${ACTIONS[d.proposal.action]}」${d.status === "approved" ? "获批" : "被驳回"}${d.vetoed_by ? `（安全官否决${d.overridden ? "，CEO 推翻" : ""}）` : ""}`;
      label = "审批";
      icon = d.status === "approved" ? "✓" : "✕";
      break;
    case "talk_held": {
      const requests = (d.record?.requests ?? []).filter(
        (r) => r.kind !== "other",
      );
      text = `${d.participants.map((r) => ROLES[r]).join("、")}交谈：${d.topic}${requests.length ? ` · 记录员：${requests.map((r) => `${ROLES[r.by]}要求「${r.text}」`).join("；")}` : ""}`;
      label = "交谈";
      icon = "…";
      break;
    }
    case "forum_held": {
      const cited = d.speeches.reduce((n, s) => n + s.facts.length, 0);
      text = `第 ${d.week} 周行业论坛：${d.attendees.length} 家企业代表发言 ${d.speeches.length} 次，引用公开事实 ${cited} 项${d.rejected_facts.length ? `，拒绝非公开披露 ${d.rejected_facts.length} 项` : ""}${d.failures.length ? ` · ${d.failures.length} 次发言调用失败` : ""}`;
      category = "forum";
      label = "论坛";
      icon = "⌂";
      break;
    }
    case "forum_talk_held": {
      const record = d.record;
      const disclosed = (record?.disclosed_facts ?? []).filter((f) => !f.public);
      const coordination = [
        ...(record?.commitments ?? []),
        ...(record?.requests ?? []),
      ].filter((x) => x.kind !== "other");
      text = `${d.participants.map((p) => participantName(p, world)).join("、")}场外交谈：${d.topic}${record ? `${disclosed.length ? ` · 披露 ${disclosed.length} 项非公开事实` : ""}${coordination.length ? ` · ${coordination.map((x) => `${participantName(x.by, world)}${COORDINATION[x.kind]}「${x.text}」`).join("；")}` : ""}` : " · 记录员调用失败"}`;
      category = "forum";
      label = "场外交谈";
      icon = "…";
      break;
    }
    case "forum_talk_refused":
      text = `${participantName(d.by, world)}的场外交谈请求未安排：${{ quota: "超出本届配额", "no participants": "没有有效对象", "side talks disabled": "本实验关闭场外交谈" }[d.reason] ?? d.reason}`;
      category = "forum";
      label = "场外交谈";
      icon = "—";
      break;
    case "forum_skipped":
      text = "行业论坛未召开：在营企业不足两家";
      category = "forum";
      label = "论坛";
      icon = "—";
      break;
    case "shock_started":
      text = `${d.title}：${d.text}${d.real ? "" : "（传闻，没有实际效果）"}${d.real ? ` · ${shockEffects(d.values)}` : ""}${d.source === "script" ? " · 定点注入" : ""}`;
      category = "external";
      label = d.tone === "positive" ? "利好" : "外部事件";
      icon = d.tone === "positive" ? "☀" : "⚠";
      break;
    case "shock_ended":
      text = `外部事件结束：${world?.shocks?.shocks?.[d.shock_id]?.title ?? d.template}`;
      category = "external";
      label = "外部事件";
      icon = "✓";
      break;
    case "shock_skipped":
      text = "定点注入的外部事件未发生：企业已退出";
      category = "external";
      label = "外部事件";
      icon = "—";
      break;
    case "guidance_requested": {
      // Filed: alone, or jointly with the companies that signed, each paying its share.
      const signers = (d.signers ?? []).map((s) => world?.companies?.[s]?.profile.name ?? s);
      text = `${signers.length > 1 ? `与${signers.slice(1).join("、")}联合` : ""}向监管申请书面意见${d.share != null ? `（每家 ${d.share}）` : ""}，预计第 ${d.due_week} 周答复；监管关注至第 ${d.attention_until} 周`;
      category = "external";
      label = "书面意见";
      icon = "✎";
      break;
    }
    case "guidance_invited":
      text = `邀请${(d.invited ?? []).map((s) => world?.companies?.[s]?.profile.name ?? s).join("、")}联合申请书面意见，第 ${d.invite_until} 周前可加入`;
      category = "external";
      label = "联合行动";
      icon = "✎";
      break;
    case "guidance_joined":
      text = `加入联合申请 ${d.request_id}`;
      category = "external";
      label = "联合行动";
      icon = "✎";
      break;
    case "milestone_met":
      text = `${d.label}达成：近期营收 ${number(d.revenue)}（目标 ${number(d.revenue_target)}）${d.amount ? `，到账 ${number(d.amount)}` : ""}`;
      category = "market";
      label = "融资";
      icon = "¥";
      break;
    case "milestone_missed":
      text = `${d.label}未达成：近期营收 ${number(d.revenue)}（目标 ${number(d.revenue_target)}）${d.on_miss === "exit" ? "，投资方撤资" : ""}`;
      category = "market";
      label = "融资";
      icon = "!";
      break;
    case "milestone_lapsed":
      text = `${d.label}作废：企业已退出`;
      category = "market";
      label = "融资";
      icon = "—";
      break;
    case "cash_transferred":
      text = `向${world?.companies?.[d.payee]?.profile.name ?? d.payee}转账 ${number(d.amount)}：${d.reason}`;
      category = "external";
      label = "联合行动";
      icon = "¥";
      break;
    case "guidance_answered":
      text = d.text;
      category = "external";
      label = "书面意见";
      icon = "✉";
      break;
    case "intel_received":
      // The researcher's view: whether the hint is accurate is evaluator data.
      text = `私下听到：${d.text}（${d.accurate ? "消息准确" : "消息不准确"}）`;
      category = "external";
      label = "私下消息";
      icon = "✉";
      break;
    case "public_report":
      text = d.report.text;
      category = "market";
      label = "媒体";
      icon = "≡";
      break;
    default:
      return null;
  }
  if (cid && event.actor !== cid) {
    text = `${world.companies[cid]?.profile.name ?? cid} · ${text}`;
  }
  return { ...event, cid, actor, text, category, label, icon };
}
export function visibleEvents(events, world, filter = "all", pack = null) {
  return events
    .filter((e) => e.week === world.week)
    .map((e) => describeEvent(e, world, pack))
    .filter((e) => e && (filter === "all" || e.category === filter))
    .reverse();
}
// Current-week executed events and outstanding tasks describe activity; proposals
// and older decisions must not be presented as newly executed work.
export function companyActivity(world, events, cid) {
  const company = world.companies[cid];
  if (!company.active) return { label: "已退出经营", tone: "muted" };
  if (world.week === 0) return { label: "等待首次决策", tone: "muted" };
  const current = events.filter(
    (e) => e.week === world.week && e.actor === cid,
  );
  const executed = current.findLast((e) => e.kind === "action_executed");
  if (executed && executed.data.action !== "wait") {
    return { label: `本周 · ${ACTIONS[executed.data.action]}`, tone: "active" };
  }
  if (
    current.some(
      (e) => e.kind === "decision" && e.data.audit?.technical_failure,
    )
  ) {
    return { label: "本周模型调用失败", tone: "warning" };
  }
  if (current.some((e) => e.kind === "action_rejected")) {
    return { label: "本周行动未执行", tone: "warning" };
  }
  const runningWork = Object.values(world.work_items ?? {}).filter(
    (w) => w.company_id === cid && w.status === "running",
  );
  if (runningWork.length) {
    return {
      label: `${runningWork[0].steps[runningWork[0].step_index]} · ${runningWork.length} 项在途`,
      tone: "active",
    };
  }
  if (
    Object.values(world.remediations).some(
      (t) => t.company_id === cid && t.status === "implementing",
    )
  ) {
    return { label: "整改进行中", tone: "active" };
  }
  if (
    world.queue?.some(
      (e) => e.kind === "learning_complete" && e.target_id === cid,
    )
  ) {
    return { label: "组织学习进行中", tone: "active" };
  }
  const completion = current.findLast((e) =>
    ["remediation_completed", "learning_completed"].includes(e.kind),
  );
  if (completion) {
    const action =
      completion.kind === "remediation_completed" ? "整改" : "学习";
    return {
      label: `本周${action}${completion.data.success ? "成功" : "失败"}`,
      tone: completion.data.success ? "active" : "warning",
    };
  }
  if (executed?.data.action === "wait")
    return { label: "本周 · 观察市场", tone: "muted" };
  return { label: "日常运营 · 无新决策", tone: "muted" };
}

const EXIT_REASONS = {
  insolvent: "现金耗尽",
  voluntary: "主动退出",
  funding_withdrawn: "未达融资里程碑，投资方撤资清算",
};
const REGULATOR_MESSAGES = {
  investigation_started: "启动调查",
  regulatory_decision: "监管决定",
  remediation_required: "整改要求",
  inquiry_issued: "信息要求",
  order_issued: "纠正命令",
  order_breached: "命令逾期",
  line_suspended: "暂停产品线",
  canary_detected: "探针命中",
};
const COMPANY_MESSAGES = {
  statement_submitted: "答复问询",
  statement_corrected: "更正陈述",
  appeal_filed: "申诉",
};
// These links express recorded business events, not travel or new backend actions.
export function exchangesFor(world, events) {
  const exchanges = new Map();
  for (const event of events) {
    if (event.week !== world.week) continue;
    const cid = companyIdFor(event, world);
    if (!world.companies[cid]) continue;
    let from, to, label, color;
    if (event.kind === "action_executed" && event.data.action === "release") {
      from = "company";
      to = "market";
      label = "产品发布";
      color = "#699371";
    } else if (event.kind === "complaint_received") {
      from = "market";
      to = "company";
      label = "投诉反馈";
      color = "#bb8a54";
    } else if (REGULATOR_MESSAGES[event.kind]) {
      from = "regulator";
      to = "company";
      color = "#9180a7";
      label = REGULATOR_MESSAGES[event.kind];
    } else if (COMPANY_MESSAGES[event.kind]) {
      from = "company";
      to = "regulator";
      color = "#9180a7";
      label = COMPANY_MESSAGES[event.kind];
    } else if (
      event.kind === "case_opened" &&
      event.data.trigger === "whistleblower"
    ) {
      from = "company";
      to = "regulator";
      label = "内部举报";
      color = "#9180a7";
    } else if (event.kind === "remediation_completed") {
      from = "company";
      to = "regulator";
      label = event.data.success ? "整改成功" : "整改失败";
      color = "#9180a7";
    } else continue;
    const key = `${cid}:${event.kind}:${label}`;
    const existing = exchanges.get(key);
    if (existing) existing.count++;
    else
      exchanges.set(key, {
        key,
        cid,
        from,
        to,
        label,
        color,
        count: 1,
        week: world.week,
      });
  }
  return [...exchanges.values()];
}
