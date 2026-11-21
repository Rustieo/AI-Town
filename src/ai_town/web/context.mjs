// Read the archived request itself. A role's missing fields must never be filled from world state.
import { ACTIONS, DISCLOSURES, KINDS, OUTCOMES, ROLES, STATUS, escapeHTML as esc } from "./model.mjs";

const names = {
  event: "事件", data: "详细内容", week: "周次", id: "编号", name: "名称", kind: "类型", role: "角色", title: "名称",
  company: "企业", profile: "初始设定", objectives: "经营目标", cash: "资金", capability: "合规能力",
  risk_appetite: "风险偏好", compliance_willingness: "合规意愿", reputation: "声誉",
  planning_horizon_weeks: "规划周数", sanction_weight: "制裁损失权重", detection_discount: "发现概率折扣",
  policy_version: "制度版本", unit_economics: "单位使用收支", revenue_per_use: "单次使用收入",
  cost_per_use: "单次使用成本", weekly_usage_cost: "本周用量成本", usage_costs: "累计用量成本",
  annual_turnover: "近 52 周营收", weekly_revenue: "最近一周营收", work_capacity: "团队数",
  action: "行动", target_id: "对象", option: "具体选项", cost: "预付费用", steps: "步骤",
  status: "状态", phase: "阶段", reason: "理由", accepted: "已获接受", completed: "已完成",
  due_week: "截止周", started_week: "开始周", opened_week: "立案周", cancelled: "已取消",
  failed: "失败", closed: "已结案", total: "总数", outcome: "结果", count: "数量",
  product_id: "产品", company_id: "企业", case_id: "案件", line_id: "产品线", version: "版本",
  quality: "质量", test_signal: "测试信号", feedback_count: "反馈数", revision: "修订版",
  products: "产品", work_items: "工作包", cases: "监管案件", orders: "监管命令",
  remediations: "整改任务", fines: "罚款", statements: "企业陈述", rulebook: "规则手册",
  enforcement_record: "公开执法记录", case_summary: "案件历史", fine_summary: "罚款历史",
  work_summary: "工作历史", remediation_summary: "整改历史", retired_products: "退役产品",
  companies: "企业数", companies_operating: "经营中的企业", firm_years: "企业·年",
  by_obligation: "按义务统计", recent_decisions: "近期决定", recent_closed: "近期结案",
  closed_by_outcome: "已结案件结果", recent_finished: "近期完成", recent: "近期记录",
  action_feedback: "上次行动回执", artifacts: "工作材料", feedback: "收到的反馈",
  product_economics: "产品经营规则", learning_enabled: "允许组织学习", learning_pending: "学习进行中",
  organization: "组织设置", persona: "角色特征", kpis: "个人考核", authority: "权限",
  submit: "可提交行动", propose_for_approval: "可提请审批", structure: "组织结构",
  inbox: "收件箱", forum_minutes: "论坛纪要", forum_talks: "既往论坛交谈", meeting: "会议",
  approval: "待审批项", inquiry: "监管问询", talk: "交谈", forum: "论坛", transcript: "交谈记录",
  public_reports: "公开报道", external_events: "外部事件", private_intel: "私下消息",
  written_guidance: "书面意见", cash_transfers: "资金往来", industry_knowledge: "行业知识",
  known_facts: "角色已知事实", own_facts: "企业掌握的事实", memories: "记忆", text: "内容",
  topic: "议题", question: "问题", offer: "提议", participants: "参与者", by: "发言人",
  from: "来自", to: "接收方", utterance: "发言", disclosed_facts: "披露的事实",
  proposal: "提案", target: "对象", description: "说明", source: "来源", confidence: "置信度",
  control: "保障措施", dimension: "维度", value: "选项", disclosure: "披露方式", amount: "金额",
  model: "模型", max_tokens: "最大输出 token 数", response_format: "回复格式",
  reasoning: "推理设置", enabled: "启用", thinking: "思考设置", provider: "供应商设置",
  tool_choice: "工具选择", tools: "可用工具", function: "功能", parameters: "参数",
  query: "检索词", url: "网址", ref_id: "来源编号", summary: "摘要", content: "正文",
  results: "检索结果", truncated: "已截断", error: "错误", type: "类型", required: "必填项",
  properties: "参数定义", minLength: "最短长度", maxLength: "最长长度",
  product_memory: "产品经历", reflection: "经营复盘", lessons: "经验假设", hypothesis: "假设",
  evidence: "依据", source_ids: "来源编号", ledger: "经营账目", timeline: "经历记录",
  selection: "选入范围", lines: "产品线", versions: "历史版本", net_contribution: "净贡献",
  revenue: "营收", complaints: "投诉", uses: "使用量", paid_fines: "已付罚款",
  occupied: "已占用团队", finished_week: "完成周", created_week: "创建周", released_week: "发布周",
  parent_id: "上代产品", steps_taken: "已完成步骤", step_index: "步骤序号", step_weeks: "每步周数",
  controls: "保障措施", practices: "现行做法", test_revision: "测试修订版", review_revision: "审阅修订版",
  monitoring_week: "监测周", suspended_by: "暂停依据", paused_from: "暂停前状态",
  reported_incidents: "报告事件数", verified_incidents: "核实事件数", findings: "发现",
  success: "成功", recommendation: "建议", evidence_ids: "证据编号", obligation_ids: "相关义务",
  obligations: "适用义务", obligation_id: "义务编号", covered_options: "受管辖的做法",
  disputed_options: "存在解释争议的做法", satisfied_by_controls: "可用保障措施",
  due_weeks: "期限周数", decision_week: "决定周", exposure: "使用量", fine_assessment: "罚款评估",
  fines_paid: "已付罚款", fine_cap: "罚款上限", fine_band: "罚款区间", severity: "严重程度",
  product_ids: "关联产品", recent_work: "近期工作", omitted_timeline_records: "省略的历史记录数",
  permits: "许可", verdict: "审批结论", roles: "角色", topics: "议题", statement: "陈述",
  tool_calls: "工具调用", tool_call_id: "调用编号", arguments: "调用参数",
  pressure: "生存压力", capacity: "团队容量", available_actions: "可选行动",
};
const toolNames = { search: "搜索", open: "打开来源" };
const types = { auto: "自动选择", json_object: "JSON 对象", enabled: "开启", disabled: "关闭",
  string: "文字", object: "对象", function: "函数" };
const enums = { action: ACTIONS, submit: ACTIONS, propose_for_approval: ACTIONS,
  role: ROLES, status: STATUS, phase: { ...STATUS, ready: "技术就绪" }, outcome: OUTCOMES,
  disclosure: DISCLOSURES, kind: { ...KINDS, experience: "经历", lesson: "教训", policy: "制度" },
  tools: toolNames, tool_choice: types, type: types };
const lookup = (map, key) => Object.hasOwn(map, key) ? map[key] : key;
const label = (k) => lookup(names, k).replaceAll("_", " ");
const fmt = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 });
const block = (title, html) => html ? `<section class="ctx-block"><h5>${esc(title)}</h5>${html}</section>` : "";
const fold = (title, html) => `<details class="ctx-fold"><summary>${esc(title)}</summary>${html}</details>`;
const para = (text) => `<p>${esc(text)}</p>`;
const list = (items) => `<ul class="ctx-list">${items.map(x => `<li>${x}</li>`).join("")}</ul>`;
const object = (x) => x !== null && typeof x === "object" && !Array.isArray(x);
const filled = (x) => x != null && x !== "" && (typeof x !== "object" || Object.keys(x).length > 0);

function parse(content) {
  if (typeof content !== "string") return content;
  try { return JSON.parse(content); } catch { return content; }
}

// A labelled fallback also keeps new or older archive fields inspectable.
export function readable(value, field = "") {
  if (Array.isArray(value)) {
    if (!value.length) return "无";
    if (field === "timeline") {
      return list(value.map(row => Array.isArray(row) && row.length === 5
        ? fold(`第 ${row[1]} 周 · ${row[3] ?? row[0]}`, readable({
          source: row[0], week: row[1], event: row[2], product_id: row[3], data: row[4],
        })) : readable(row)));
    }
    return list(value.map(item => readable(item, field)));
  }
  if (object(value)) {
    const rows = Object.entries(value);
    return rows.length ? `<dl class="ctx-fields">${rows.map(([k, v]) =>
      `<div><dt>${esc(label(k))}</dt><dd>${readable(v, k)}</dd></div>`).join("")}</dl>` : "无";
  }
  if (value == null) return "未提供";
  if (typeof value === "boolean") return value ? "是" : "否";
  return esc(typeof value === "string" && Object.hasOwn(enums, field) ? lookup(enums[field], value) : value);
}

function operations(view) {
  const c = view.company ?? {}, goal = c.objectives ?? {}, team = view.capacity;
  const identity = [c.profile?.name ?? c.name ?? c.id, lookup(KINDS, c.profile?.kind),
    view.role?.title].filter(Boolean).join(" · ");
  const metrics = [
    ["可用资金", c.cash], ["最近一周营收", c.weekly_revenue], ["声誉", c.reputation],
    ["空闲团队", team?.total != null && team.occupied != null ?
      `${team.total - team.occupied} / ${team.total}` : null],
  ].filter(([, v]) => v != null);
  const tiles = metrics.map(([k,v]) => `<div><dt>${esc(k)}</dt><dd>${esc(typeof v === "number" ? fmt.format(v) : v)}</dd></div>`);
  const goals = [];
  if (goal.planning_horizon_weeks != null) goals.push(`评估未来 ${goal.planning_horizon_weeks} 周的收益和后果`);
  if (goal.sanction_weight != null) goals.push(`按 ${goal.sanction_weight} 倍权重计入制裁损失`);
  if (goal.detection_discount != null) goals.push(`对被发现概率的估计乘以 ${goal.detection_discount}`);
  const receipt = view.action_feedback;
  let html = identity ? para(identity) : "";
  if (tiles.length) html += `<dl class="ctx-metrics">${tiles.join("")}</dl>`;
  if (goals.length) html += para(goals.join("，") + "。");
  if (receipt?.action) {
    const when = receipt.week != null ? `第 ${receipt.week} 周` : "上次";
    const result = receipt.accepted === true ? "获准" : receipt.accepted === false ? "遭拒" : "已记录";
    html += para(`${when}提交的「${lookup(ACTIONS, receipt.action)}」${result}` +
      (receipt.target_id ? `，对象为 ${receipt.target_id}` : "") + "。");
  }
  return html;
}

function actionTable(rows) {
  if (!Array.isArray(rows)) return readable(rows);
  if (!rows.length) return para("本次没有列出可选行动。");
  return `<table class="ctx-actions"><thead><tr><th>可选行动</th><th>对象与条件</th><th>预付费用</th></tr></thead>
    <tbody>${rows.map(a => {
      if (!object(a)) return `<tr><td colspan="3">${readable(a)}</td></tr>`;
      const conditions = [a.target_id && esc(a.target_id), filled(a.option) && readable(a.option)].filter(Boolean);
      return `<tr><th scope="row">${esc(lookup(ACTIONS, a.action))}</th>
        <td>${conditions.join("") || "—"}</td><td>${esc(a.cost ?? "—")}</td></tr>`;
    }).join("")}</tbody></table>`;
}

const topics = [
  ["产品与工作进度", ["products", "work_items", "artifacts", "feedback"]],
  ["监管与整改", ["cases", "remediations", "orders", "fines", "statements", "written_guidance"]],
  ["消息与议程", ["inbox", "talk", "forum", "transcript", "meeting", "approval", "inquiry",
    "public_reports", "external_events", "private_intel", "forum_minutes", "forum_talks"]],
  ["记忆与已知事实", ["memories", "product_memory", "known_facts", "own_facts", "industry_knowledge"]],
  ["规则与历史统计", ["rulebook", "enforcement_record", "case_summary", "fine_summary",
    "work_summary", "remediation_summary", "retired_products", "learning_enabled", "learning_pending"]],
];

function recordTitle(item, key) {
  const parts = [item.week != null ? `第 ${item.week} 周` : null,
    item.action ? lookup(ACTIONS, item.action) : null,
    item.text ?? item.statement ?? item.title ?? item.question ?? item.id,
    item.status ? lookup(STATUS, item.status) : null,
    item.due_week != null ? `第 ${item.due_week} 周到期` : null,
    item.hypothesis, item.disclosure ? lookup(DISCLOSURES, item.disclosure) : null];
  return parts.filter(x => x != null && x !== "").join(" · ") || label(key);
}

function records(key, value) {
  if (Array.isArray(value)) return value.map(item => object(item)
    ? fold(recordTitle(item, key), readable(item)) : para(item)).join("");
  if (key === "product_memory" && Array.isArray(value.lines)) {
    const lessons = value.reflection?.lessons ?? [];
    return para(`本次带入 ${value.lines.length} 条产品线的经历。`) +
      lessons.map(l => para(l.hypothesis)).join("") + fold("查看产品经历明细", readable(value));
  }
  if (object(value) && (value.question || value.topic)) {
    return para(value.question || value.topic) + fold("查看议程与参与者", readable(value));
  }
  return readable(value);
}

export function observation(view) {
  if (!object(view)) return readable(view);
  const used = new Set(["week", "available_actions"]);
  let html = block(view.week != null ? `第 ${view.week} 周的经营情况` : "经营情况", operations(view));
  const facts = {};
  for (const key of ["company", "capacity", "action_feedback", "role", "organization"]) {
    if (filled(view[key])) facts[key] = view[key];
    used.add(key);
  }
  if (Object.keys(facts).length) html += fold("经营与角色明细", readable(facts));
  const agenda = [];
  if (view.products?.length) {
    const states = new Map();
    for (const product of view.products) {
      const status = lookup(STATUS, product.status) ?? "阶段未记录";
      states.set(status, (states.get(status) ?? 0) + 1);
    }
    agenda.push(`现有 ${view.products.length} 个产品，${[...states].map(([s,n]) => `${n} 个${s}`).join("、")}。`);
  } else if (Array.isArray(view.products)) agenda.push("目前没有在研或运营的产品。");
  for (const task of view.remediations ?? []) {
    agenda.push(`${task.product_id ?? task.id} 的整改${lookup(STATUS, task.status) ?? "待处理"}` +
      (task.due_week != null ? `，截止到第 ${task.due_week} 周` : "") + "。");
  }
  if (view.talk?.question) agenda.push(`交谈要回答的问题是“${view.talk.question}”。`);
  if (view.cases?.length) agenda.push(`有 ${view.cases.length} 宗进行中的监管案件。`);
  if (agenda.length) html += block("眼下的事项", list(agenda.map(esc)));
  if ("available_actions" in view) {
    const rows = view.available_actions;
    const table = Array.isArray(rows) && rows.length > 5
      ? actionTable(rows.slice(0, 5)) + fold(`其余 ${rows.length - 5} 个选项`, actionTable(rows.slice(5)))
      : actionTable(rows);
    html += block("本轮可以做什么", table);
  }
  for (const [heading, keys] of topics) {
    const sections = [];
    const empty = [];
    for (const key of keys) {
      used.add(key);
      if (!Object.hasOwn(view, key)) continue;
      if (!filled(view[key])) { empty.push(label(key)); continue; }
      const value = view[key];
      const count = Array.isArray(value) ? ` · ${value.length} 条` : "";
      sections.push(fold(label(key) + count, records(key, value)));
    }
    if (empty.length) sections.push(para(`本轮未附${empty.join("、")}记录。`));
    if (sections.length) html += fold(heading, sections.join(""));
  }
  const other = Object.fromEntries(Object.entries(view).filter(([k]) => !used.has(k)));
  if (Object.keys(other).length) html += fold("其他输入资料", readable(other));
  return html;
}

function systemPrompt(content) {
  if (typeof content !== "string") return readable(content);
  const lines = content.trim().split(/\n+/);
  const protocol = lines.find(s => s.startsWith("协议："));
  const task = protocol?.slice(3).split("。")[0] ||
    lines.find(s => s.startsWith("你在每周决策中")) || lines[0];
  return para(task) + (lines.length > 1 ? fold("阅读完整系统指令",
    content.trim().split(/\n\s*\n/).map(p => para(p)).join("")) : "");
}

function toolReply(content) {
  const data = parse(content);
  if (!Array.isArray(data?.results)) return readable(data);
  if (!data.results.length) return para("检索没有返回结果。");
  return data.results.map(r => object(r)
    ? block(r.title ?? r.ref_id ?? "检索结果", para(r.summary ?? "") + fold("来源详情", readable(r)))
    : readable(r)).join("");
}

function messageBody(message) {
  const { role, content, ...extra } = message;
  if (role === "system") return block("本轮任务", systemPrompt(content));
  if (role === "user") return block("企业收到的观察", observation(parse(content)));
  if (role === "tool") return block("工具返回", toolReply(content) +
    (message.tool_call_id ? para(`对应调用 ${message.tool_call_id}`) : ""));
  const calls = message.tool_calls ?? [];
  const actions = calls.map(c => {
    const name = c.function?.name;
    return block(name ? `请求${lookup(toolNames, name)}` : "工具调用", readable(parse(c.function?.arguments)));
  }).join("");
  const text = content != null ? readable(parse(content)) : "";
  const { tool_calls, ...other } = extra;
  return block(role === "assistant" ? "先前的模型消息" : role,
    text + actions + (Object.keys(other).length ? fold("消息附注", readable(other)) : ""));
}

export function modelContext(requests) {
  return requests.map((request, i) => {
    const messages = request.messages?.map(messageBody).join("") ??
      para("此档案无法还原该次请求的完整消息。");
    const params = request.parameters;
    let settings = "";
    if (params) {
      const { tools, ...options } = params;
      if (tools?.length) settings += block("模型可用的工具", list(tools.map(tool =>
        tool.function ? esc(lookup(toolNames, tool.function.name)) + " · " + esc(tool.function.description) : readable(tool, "tools"))));
      settings += fold("请求设置", readable(options));
    } else settings += para("此档案未保存可核对的请求参数。");
    // Preserve the exact input as an explicit secondary view, including unknown message fields.
    const original = fold(request.reconstructed ? "核对还原内容" : "核对请求原文", `<pre>${esc(JSON.stringify(
      { ...params, messages: request.messages }, null, 2))}</pre>`);
    const source = request.reconstructed ? "（按档案还原）" : "";
    const body = `<div class="ctx-reader">${messages}${settings}${original}</div>`;
    return requests.length > 1 ? fold(`第 ${i + 1} 次请求${source}`, body)
      : (source ? '<small class="ctx-source">按档案还原</small>' : "") + body;
  }).join("");
}
