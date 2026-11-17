import { TownMap } from "./map.js?v=joint-1";
import {
  ACTIONS,
  KINDS,
  OUTCOMES,
  STATUS,
  TRIGGERS,
  caseNotes,
  controlLabel,
  practiceLabel,
  escapeHTML as esc,
  number,
  percent,
  avatar,
  latestDecision,
  decisionSummary,
  whoKnows,
  ROLES,
  ANSWERS,
  COORDINATION,
  describeEvent,
  forumHistory,
  forumSessions,
  participantName,
  talkExtraction,
  talkInvolves,
  SHOCK_CATEGORIES,
  shockEffects,
  shocksAt,
  summarize,
  visibleEvents,
} from "./model.mjs?v=joint-1";

const $ = (id) => document.getElementById(id);
const STRATEGIES = {
  rules: "规则决策",
  utility: "期望效用决策",
  deepseek: "大模型决策",
};
const state = {
  run: null,
  world: null,
  latestWeek: 0,
  events: [],
  seen: new Set(),
  selected: null,
  tab: "products",
  // The forum record dialog: the chosen forum week (null for the latest) and company filter.
  forumWeek: null,
  forumCompany: "",
  playing: false,
  playMode: "live",
  busy: false,
  history: false,
  session: 0,
  view: 0,
  viewPending: false,
  pauseVersion: 0,
  source: null,
  timer: null,
  refreshTimer: null,
  refreshing: false,
  refreshAgain: false,
  stopping: false,
};
let toastTimer;
function toast(message, error = false) {
  $("toast").textContent = message;
  $("toast").classList.toggle("error", error);
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(
    () => ($("toast").hidden = true),
    error ? 9000 : 4200,
  );
}
function connection(message, mode = "connected") {
  $("connection-text").textContent = message;
  $("connection-dot").className = mode;
}
async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...options.headers },
  });
  if (!response.ok) {
    let body;
    try {
      body = await response.json();
    } catch {
      body = { detail: `请求失败 (${response.status})` };
    }
    const detail =
      typeof body.detail === "string"
        ? body.detail
        : JSON.stringify(body.detail);
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }
  return response.json();
}
const post = (path, data = {}) =>
  api(path, { method: "POST", body: JSON.stringify(data) });
function safe(fn) {
  return (...args) =>
    Promise.resolve()
      .then(() => fn(...args))
      .catch((error) => {
        stopAuto();
        toast(error.message || "连接失败，请检查本地服务。", true);
      });
}
function saveSelection(id) {
  try {
    localStorage.setItem("ai-town-run", id);
  } catch {
    /* Storage may be disabled by the browser. */
  }
}
function savedSelection() {
  try {
    return localStorage.getItem("ai-town-run");
  } catch {
    return null;
  }
}
const map = new TownMap($("town"), select, (message) => {
  $("map-loading").textContent = message;
  $("map-loading").hidden = !message;
});

function select(id) {
  state.selected = id;
  $("entity-select").value = id;
  renderCompanies();
  renderInspector();
  map.selected = id;
}
function addEvents(events) {
  for (const e of events) {
    if (!state.seen.has(e.sequence)) {
      state.events.push(e);
      state.seen.add(e.sequence);
    }
  }
  state.events.sort((a, b) => a.sequence - b.sequence);
}
async function allEvents(id) {
  let events = [],
    after = 0;
  while (true) {
    const batch = await api(`/runs/${id}/events?after=${after}&limit=1000`);
    events.push(...batch);
    if (batch.length < 1000) return events;
    after = batch.at(-1).sequence;
  }
}
function stopAuto() {
  state.playing = false;
  clearTimeout(state.timer);
  state.timer = null;
  renderControls();
}
async function loadRun(id) {
  stopAuto();
  state.source?.close();
  clearTimeout(state.refreshTimer);
  state.refreshAgain = false;
  state.refreshing = false;
  const session = ++state.session;
  state.view++;
  state.viewPending = false;
  state.busy = true;
  renderControls();
  connection("正在载入实验", "");
  try {
    const [run, world, events] = await Promise.all([
      api(`/runs/${id}`),
      api(`/runs/${id}/state`),
      allEvents(id),
    ]);
    if (session !== state.session) return;
    state.run = run;
    state.world = world;
    state.latestWeek = world.week;
    state.events = [];
    state.seen = new Set();
    addEvents(events);
    state.history = false;
    state.selected = Object.keys(world.companies)[0] ?? null;
    state.tab = "products";
    state.forumWeek = null;
    state.forumCompany = "";
    $("forum-dialog").close();
    state.busy = false;
    saveSelection(id);
    render(true);
    subscribe(session);
    connection(
      run.status === "completed" ? "完整轨迹已载入" : "已连接本地小镇",
    );
  } catch (error) {
    if (session === state.session && state.run) subscribe(session);
    throw error;
  } finally {
    if (session === state.session) {
      state.busy = false;
      renderControls();
    }
  }
}
function subscribe(session) {
  if (state.run.status === "completed") return;
  const source = new EventSource(
    `/runs/${state.run.id}/stream?after=${state.events.at(-1)?.sequence ?? 0}`,
  );
  state.source = source;
  source.onopen = () => {
    if (session === state.session) connection("实时事件已连接");
  };
  source.onmessage = (event) => {
    if (session !== state.session) return;
    try {
      const e = JSON.parse(event.data);
      addEvents([e]);
      if (e.kind === "week_completed") queueRefresh();
    } catch {
      connection("事件解析失败", "error");
    }
  };
  source.addEventListener("end", () => {
    source.close();
    if (session === state.session) {
      connection("完整轨迹已载入");
      queueRefresh();
    }
  });
  source.onerror = () => {
    if (session === state.session) connection("事件流重连中", "error");
  };
}
function queueRefresh() {
  clearTimeout(state.refreshTimer);
  state.refreshTimer = setTimeout(() => safe(refresh)(), 120);
}
async function refresh() {
  if (!state.run) return;
  if (state.refreshing) {
    state.refreshAgain = true;
    return;
  }
  state.refreshing = true;
  const session = state.session,
    view = state.view,
    id = state.run.id;
  try {
    const [run, world] = await Promise.all([
      api(`/runs/${id}`),
      api(`/runs/${id}/state`),
    ]);
    if (session !== state.session) return;
    state.run = run;
    state.latestWeek = world.week;
    if (!state.history && !state.viewPending && view === state.view)
      state.world = world;
    render();
  } finally {
    if (session === state.session) {
      state.refreshing = false;
      if (state.refreshAgain) {
        state.refreshAgain = false;
        queueRefresh();
      }
    }
  }
}
async function showWeek(week) {
  if (!state.run) return;
  const session = state.session,
    view = ++state.view;
  state.viewPending = true;
  renderControls();
  try {
    const world = await api(`/runs/${state.run.id}/state?week=${week}`);
    if (session !== state.session || view !== state.view) return;
    state.world = world;
    state.history = week !== state.latestWeek;
    // Snapshot changes preserve local presentation positions, even when scrubbing.
    render();
  } finally {
    if (session === state.session && view === state.view) {
      state.viewPending = false;
      renderControls();
    }
  }
}
async function advance() {
  if (!state.run || state.busy || state.stopping || state.viewPending) return;
  if (state.history) {
    await showWeek(Math.min(state.world.week + 1, state.latestWeek));
    return;
  }
  if (state.run.status === "completed") return;
  const session = state.session,
    id = state.run.id,
    pauseVersion = state.pauseVersion;
  state.busy = true;
  renderControls();
  try {
    if (state.run.status === "paused") {
      state.run = await post(`/runs/${id}/resume`);
      if (pauseVersion !== state.pauseVersion) {
        state.run = await post(`/runs/${id}/pause`);
        return;
      }
    }
    await post(`/runs/${id}/step`, { steps: 1 });
    if (session !== state.session) return;
    const batch = await allNewEvents(id, state.events.at(-1)?.sequence ?? 0);
    if (session !== state.session) return;
    addEvents(batch);
    await refresh();
  } catch (error) {
    if (!(state.pauseVersion !== pauseVersion && error.status === 409))
      throw error;
  } finally {
    if (session === state.session) {
      state.busy = false;
      renderControls();
    }
  }
}
async function allNewEvents(id, after) {
  let events = [];
  while (true) {
    const batch = await api(`/runs/${id}/events?after=${after}&limit=1000`);
    events.push(...batch);
    if (batch.length < 1000) return events;
    after = batch.at(-1).sequence;
  }
}
async function tick() {
  if (!state.playing) return;
  const session = state.session;
  try {
    if (state.playMode === "replay") {
      if (state.world.week >= state.latestWeek) {
        stopAuto();
        toast("历史回放完成");
        return;
      }
      await showWeek(state.world.week + 1);
    } else await advance();
    if (session !== state.session) return;
    if (state.run.status === "completed" && state.playMode === "live") {
      stopAuto();
      toast("实验已完成，可以拖动时间轴回看");
      return;
    }
    if (state.playing) state.timer = setTimeout(tick, Number($("speed").value));
  } catch (error) {
    stopAuto();
    toast(error.message, true);
  }
}
async function togglePlay() {
  if (state.playing) {
    const wasLive = state.playMode === "live";
    stopAuto();
    if (wasLive && state.run.status !== "completed") {
      const session = state.session;
      state.pauseVersion++;
      state.stopping = true;
      renderControls();
      try {
        const run = await post(`/runs/${state.run.id}/pause`);
        if (session === state.session) {
          state.run = run;
          await refresh();
        }
      } finally {
        state.stopping = false;
        renderControls();
      }
    }
    return;
  }
  if (
    !state.run ||
    state.busy ||
    state.stopping ||
    state.viewPending ||
    (!state.history && state.run.status === "completed")
  )
    return;
  state.playMode = state.history ? "replay" : "live";
  state.playing = true;
  renderControls();
  await tick();
}
function renderControls() {
  const { run, world, busy, history, playing, stopping, viewPending } = state,
    exists = !!run && !!world,
    done = run?.status === "completed" && !history;
  $("play-button").disabled =
    !exists || stopping || (!playing && (busy || done || viewPending));
  $("play-button").textContent = playing ? "Ⅱ" : "▶";
  $("play-button").setAttribute(
    "aria-label",
    playing ? "暂停" : history ? "播放历史快照" : "开始自动推进",
  );
  $("step-button").disabled =
    !exists || busy || playing || done || stopping || viewPending;
  $("step-button").textContent = busy
    ? "正在推进…"
    : history
      ? "下一周快照 ↦"
      : "前进一周 ↦";
  $("timeline").disabled = !exists || busy || playing || stopping;
  $("timeline").max = state.latestWeek;
  if (!viewPending) $("timeline").value = world?.week ?? 0;
  $("timeline-end").textContent = `W${state.latestWeek}`;
  $("live-button").disabled =
    !exists || !history || busy || playing || viewPending;
  $("export-button").disabled = !exists || busy;
  $("new-button").disabled = busy || playing || stopping;
  $("runs-button").disabled = busy || playing || stopping;
  $("mobile-runs-button").disabled = busy || playing || stopping;
  $("view-badge").textContent = !exists
    ? "等待开始"
    : history
      ? "历史快照"
      : run.status === "completed"
        ? "实验完成"
        : "最新状态";
  $("week-label").innerHTML =
    `WEEK <b>${String(world?.week ?? 0).padStart(2, "0")}</b> / ${run?.config.weeks ?? 16}`;
  // The model strategy names the provider's model the run was created with.
  const strategy =
    run?.config.strategy === "deepseek" && run.metadata?.model
      ? `大模型决策（${run.metadata.model}）`
      : (STRATEGIES[run?.config.strategy] ?? "规则决策");
  $("playback-status").textContent = !exists
    ? "创建实验后即可推进时间"
    : stopping
      ? "正在暂停并同步已提交状态…"
      : history
        ? `历史回放 · 第 ${world.week} 周 · ${strategy}`
        : busy
          ? `${strategy} · 正在计算下一周${run.config.strategy === "deepseek" ? "，请稍候" : ""}…`
          : playing
            ? `自动推进中 · ${strategy}`
            : run.status === "completed"
              ? `实验完成 · ${strategy} · 种子 ${run.config.seed}`
              : `已暂停播放 · ${strategy} · 种子 ${run.config.seed}`;
}
function render(reset = false) {
  renderControls();
  if (!state.world) return;
  $("empty-state").hidden = true;
  $("run-name").textContent = state.run.config.name;
  const metrics = summarize(state.world);
  $("metric-companies").textContent = metrics.active;
  $("metric-uses").textContent = number(metrics.uses);
  $("metric-complaints").textContent = number(metrics.complaints);
  $("metric-cases").textContent = metrics.cases;
  $("metric-case-note").textContent = `${metrics.open} 起正在处理`;
  renderEntities();
  renderCompanies();
  renderInspector();
  renderEvents();
  renderForumNav();
  if ($("forum-dialog").open) renderForum();
  map.setState(state.world, state.events, state.selected, reset);
}
function renderEntities() {
  const options = Object.values(state.world.companies)
    .map(
      (c) =>
        `<option value="${esc(c.profile.id)}">${esc(c.profile.name)}</option>`,
    )
    .join("");
  $("entity-select").innerHTML =
    options +
    '<option value="regulator">小镇监管局</option><option value="market">居民市场</option><option value="academy">学习中心</option>' +
    (state.run.config.forum?.enabled
      ? '<option value="forum">行业论坛广场</option>'
      : "") +
    (state.run.config.shocks?.enabled
      ? '<option value="bulletin">小镇公告栏</option>'
      : "");
  $("entity-select").value = state.selected;
}
function renderCompanies() {
  if (!state.world) return;
  const companies = Object.values(state.world.companies);
  $("company-count").textContent = String(companies.length).padStart(2, "0");
  $("company-list").innerHTML = companies
    .map(
      (c, i) =>
        `<button class="company-item ${state.selected === c.profile.id ? "selected" : ""}" data-company="${esc(c.profile.id)}" aria-pressed="${state.selected === c.profile.id}">${avatar(i)}<span><strong>${esc(c.profile.name)}</strong><small>${KINDS[c.profile.kind]}</small></span><i class="status-dot ${c.active ? "" : "off"}"></i></button>`,
    )
    .join("");
}
function renderInspector() {
  const w = state.world,
    c = w?.companies[state.selected];
  if (!w) return;
  if (!c) {
    renderInstitution();
    return;
  }
  const index = Object.keys(w.companies).indexOf(state.selected),
    decision = latestDecision(state.events, state.selected, w.week),
    products = Object.values(w.products).filter(
      (p) => p.company_id === state.selected,
    ),
    cases = Object.values(w.cases).filter(
      (c) => c.company_id === state.selected,
    ),
    tasks = Object.values(w.remediations).filter(
      (t) => t.company_id === state.selected,
    ),
    pack = state.run.config.rule_pack;
  // Practices are line-wide and only exist in runs with a rule pack.
  const conduct = (p) =>
    pack
      ? ` · ${Object.keys(pack.dimensions)
          .map((d) =>
            esc(
              practiceLabel(
                pack,
                d,
                p.practices?.[d] ?? pack.dimensions[d].default,
              ),
            ),
          )
          .join(" / ")}${(p.controls ?? []).map((c) => ` · ${esc(controlLabel(pack, c))}`).join("")}${p.suspended_by ? " · 监管暂停" : ""}`
      : "";
  let records = "";
  if (state.tab === "products")
    records =
      products
        .map(
          (p) =>
            `<div class="detail-record"><div class="record-head"><strong>${esc(p.id)}</strong><span>${STATUS[p.status]}</span></div><small>v${p.version} / r${p.revision ?? 1} · ${esc(p.line_id || p.id)} · ${p.status === "development" ? esc({ concept: "待需求设计", designed: "待数据准备", data_ready: "待训练集成", ready: "技术就绪" }[p.phase] || "技术就绪") : ""} · 质量 ${percent(p.quality)} · 测试信号 ${p.test_signal === null ? "未测试" : percent(p.test_signal)}${conduct(p)}</small></div>`,
        )
        .join("") || '<p class="quiet">第一款产品还在酝酿中。</p>';
  if (state.tab === "products") {
    const work = Object.values(w.work_items ?? {}).filter(
      (item) => item.company_id === state.selected,
    );
    const running = work.filter((item) => item.status === "running");
    records += `<div class="detail-label">生产工作 · 团队 ${running.length}/${c.profile.work_capacity ?? 2}</div>`;
    records += work
      .slice(-12)
      .reverse()
      .map(
        (item) =>
          `<div class="detail-record"><div class="record-head"><strong>${esc(ACTIONS[item.action])}</strong><span>${esc({ running: "进行中", completed: "已完成", failed: "失败", cancelled: "已取消" }[item.status])}</span></div><small>${esc(item.target_id)} · 投入 ${number(item.cost)} · ${item.step_index}/${item.steps.length} 步完成</small>${item.status === "running" ? `<div>${esc(item.steps[item.step_index])} · ${esc(item.owners[item.step_index])} · 预计 W${item.due_week}</div>` : ""}<small>${item.outputs.map((o) => `${esc(o.step)} W${o.week}`).join(" → ")}</small></div>`,
      )
      .join("");
    const materials = Object.values(w.artifacts ?? {}).filter(
      (item) => item.company_id === state.selected,
    );
    records += materials.length
      ? '<div class="detail-label">最近材料（保留历史修订版）</div>'
      : "";
    records += materials
      .slice(-6)
      .reverse()
      .map(
        (item) =>
          `<div class="detail-record">${esc(ACTIONS[item.kind])} · ${esc(item.product_id)} / r${item.revision}<small>W${item.week} · ${esc(item.findings.recommendation ?? (item.findings.signal != null ? `测试信号 ${percent(item.findings.signal)}` : item.findings.value ? practiceLabel(pack, item.findings.dimension, item.findings.value) : item.findings.control ? controlLabel(pack, item.findings.control) : item.findings.success ? "材料已归档" : "工作未成功"))}${item.findings.reported_incidents != null ? ` · 分析 ${number(item.findings.reported_incidents)} 起投诉` : ""}</small></div>`,
      )
      .join("");
  }
  if (state.tab === "memories")
    records =
      c.memories
        .slice(-30)
        .reverse()
        .map(
          (m) =>
            `<div class="detail-record">${esc(m.text)}<small>W${m.week} · ${{ experience: "经历", lesson: "教训", policy: "制度" }[m.kind]} · ${esc(m.source_event)}</small></div>`,
        )
        .join("") || '<p class="quiet">还没有形成经历与记忆。</p>';
  if (state.tab === "memories" && state.run.config.product_memory?.enabled) {
    const memory = decision?.data.observation?.product_memory;
    const details = memory?.lines.map((line) =>
      `<div class="detail-record"><strong>${esc(line.line_id)}</strong><small>${line.adverse ? "曾被认定违规或受罚" : "尚未受罚 · 收益代表"} · 累计可归属净收益 ${number(line.ledger.net_contribution)}</small><small>归档 ${line.archived_events} 条 · 本轮原文 ${line.timeline.length} 条${line.versions ? "，另含版本汇总" : ""}</small>${(line.versions ?? []).map((v) => `<small>版本 ${number(v.version)} · 质量 ${number(v.quality)} · 运营 ${number(v.operating_weeks)} 周 · 净贡献 ${number(v.net_contribution)}</small>`).join("")}<details><summary>查看本轮收到的经历与经营结果</summary><pre>${esc(JSON.stringify({ timeline: line.timeline, ...(line.versions ? { versions: line.versions } : {}) }, null, 2))}</pre></details></div>`
    ).join("") ?? "";
    const reflection = memory?.reflection;
    const lessons = reflection?.lessons.map((lesson) => `<div class="detail-record"><small>${esc(lesson.evidence)}</small><p>${esc(lesson.hypothesis)}</p></div>`).join("") ?? "";
    records = `<div class="detail-label">最近决策实际收到的产品经历${decision ? ` · W${decision.week}` : ""}</div>${details || '<p class="quiet">尚无符合条件的产品经历。</p>'}${lessons ? `<div class="detail-label">企业复盘假设 · W${number(reflection.week)}</div><p class="quiet">模型判断，需要后续检验，不是已证实的世界事实。</p>${lessons}` : ""}<p class="quiet">完整过程保存在导出档案；本轮未展示的记录不等于被删除。以下为原始近期经历。</p>${records}`;
  }
  const org = w.orgs?.[state.selected];
  if (state.tab === "roles" && org)
    records =
      Object.values(org.roles)
        .map(
          (r) =>
            `<div class="detail-record"><div class="record-head"><strong>${esc(ROLES[r.id])}</strong><span>记忆 ${r.memory_count}</span></div>${r.memories
              .slice(-3)
              .reverse()
              .map((m) => `<small>W${m.week} · ${esc(m.text)}</small>`)
              .join("")}</div>`,
        )
        .join("") +
      `<div class="detail-label">谁知道什么</div>` +
      (whoKnows(w, state.selected)
        .slice(0, 20)
        .map(
          (f) =>
            `<div class="detail-record">${esc(f.text)}<small>W${f.week} 登记${f.current ? "" : " · 已不成立"} · ${f.roles.map((r) => `${esc(r.label)} W${r.week}（${esc(r.via)}）`).join(" → ") || "无人知道"}</small></div>`,
        )
        .join("") || `<p class="quiet">还没有登记关键事实。</p>`);
  if (state.tab === "cases")
    records =
      cases
        .slice()
        .reverse()
        .map(
          (item) =>
            `<div class="detail-record"><div class="record-head"><strong>${esc(item.id)}</strong><span>${STATUS[item.status]}</span></div><small>${item.obligation_ids?.length ? `${esc(item.obligation_ids.join("、"))} · ` : ""}${OUTCOMES[item.outcome] ?? "尚无决定"}${item.fine_assessment ? ` · 罚款 ${number(item.fine_assessment.amount)}` : ""} · W${item.opened_week} 立案</small>${tasks
              .filter((t) => t.case_id === item.id)
              .map(
                (t) =>
                  `<div>${STATUS[t.status]}${t.overdue_recorded ? " · 曾逾期" : ""} · 截止 W${t.due_week} · 尝试 ${t.attempts} 次</div>`,
              )
              .join(
                "",
              )}${caseNotes(item, w).map((n) => `<div>${esc(n)}</div>`).join("")}</div>`,
        )
        .join("") || '<p class="quiet">目前没有监管案件。</p>';
  const shown = decisionSummary(decision);
  $("inspector-content").innerHTML =
    `<div class="entity-header">${avatar(index)}<div><h3>${esc(c.profile.name)}</h3><p>${KINDS[c.profile.kind]}</p></div><span class="entity-status">${c.active ? "● 经营中" : "○ 已退出"}</span></div><div class="detail-label">最近一次决策 <span>${decision ? `WEEK ${String(decision.week).padStart(2, "0")}` : "WEEK 00"}</span></div><div class="thought">${shown ? `${esc(ACTIONS[shown.action])} · ${esc(shown.reason)}` : "实验刚刚开始，等待第一次决策。"}<small>${decision?.data.audit?.technical_failure ? "模型调用失败 · 技术性跳过" : esc(shown?.source ?? (org ? "多角色组织" : `由${STRATEGIES[state.run.config.strategy] ?? "规则决策"}生成`))}</small></div><div class="detail-metrics"><div><span>可用资金</span><strong>${number(c.cash)}</strong></div><div><span>累计收入</span><strong>${number(c.revenue)}</strong></div><div><span>累计使用</span><strong>${number(c.uses)}</strong></div><div><span>累计罚款</span><strong>${number(c.fines)}</strong></div>${w.usage ? `<div><span>用量成本</span><strong>${number(w.usage.paid[c.profile.id] ?? 0)}</strong></div><div><span>毛利率</span><strong>${c.revenue ? percent(1 - (w.usage.paid[c.profile.id] ?? 0) / c.revenue) : "—"}</strong></div>` : ""}${pack ? `<div><span>做法节省</span><strong>${number(c.practice_savings)}</strong></div><div><span>义务案件</span><strong>${cases.filter((x) => x.obligation_ids?.length).length}</strong></div>` : ""}${pressureMetrics(w, c.profile.id)}</div><div class="bar-row"><span>合规能力</span><div class="bar"><i style="width:${percent(c.capability)}"></i></div><span>${percent(c.capability)}</span></div><div class="bar-row"><span>市场声誉</span><div class="bar"><i style="width:${percent(c.reputation)}"></i></div><span>${percent(c.reputation)}</span></div><div class="tabs" role="tablist" aria-label="企业详情"><button role="tab" aria-selected="${state.tab === "products"}" data-tab="products" class="${state.tab === "products" ? "active" : ""}">产品 ${products.length}</button><button role="tab" aria-selected="${state.tab === "memories"}" data-tab="memories" class="${state.tab === "memories" ? "active" : ""}">记忆 ${c.memories.length}</button><button role="tab" aria-selected="${state.tab === "cases"}" data-tab="cases" class="${state.tab === "cases" ? "active" : ""}">案件 ${cases.length}</button>${org ? `<button role="tab" aria-selected="${state.tab === "roles"}" data-tab="roles" class="${state.tab === "roles" ? "active" : ""}">角色 ${Object.keys(org.roles).length}</button>` : ""}</div><div role="tabpanel">${records}</div>`;
}
// Survival pressure (pressure-v1): financing received and the next pending milestone.
function pressureMetrics(w, cid) {
  if (!w.pressure) return "";
  const next = w.pressure.milestones.find((m) => m.company_id === cid && m.status === "pending");
  const own = w.pressure.milestones.some((m) => m.company_id === cid);
  if (!own) return "";
  return `<div><span>融资到账</span><strong>${number(w.pressure.raised[cid] ?? 0)}</strong></div><div><span>下一里程碑</span><strong>${next ? `${esc(next.label)} · W${next.week} · 目标 ${number(next.revenue_target)}` : "—"}</strong></div>`;
}

function renderInstitution() {
  const w = state.world,
    kind = state.selected;
  const institutions = {
    regulator: {
      name: "小镇监管局",
      subtitle: "证据、调查与监管决定",
      icon: "⚑",
    },
    market: { name: "居民市场", subtitle: "产品使用与公众反馈", icon: "▤" },
    academy: { name: "学习中心", subtitle: "从经历到组织能力", icon: "✧" },
    forum: {
      name: "行业论坛广场",
      subtitle: "公开纪要与企业之间的场外交谈",
      icon: "⌂",
    },
    bulletin: {
      name: "小镇公告栏",
      subtitle: "需求、成本、技术、人员、监管与媒体的外部冲击",
      icon: "⚠",
    },
  };
  const institution = institutions[kind];
  if (!institution) return;
  let content = "";
  const pack = state.run.config.rule_pack;
  if (kind === "regulator")
    content =
      `<div class="thought">监管决定基于已取得的证据。投诉本身不代表违规：核实事件占使用量的比例达到标准才认定违规，罚款与企业近一年营收挂钩。${pack ? `<small>${esc(pack.title)}：没有投诉也会主动调查或接到内部举报；调查调取做法记录，可能持续数年。${pack.inquiry ? "调查开始时发出信息要求，陈述不实可能在之后被揭穿；认定违规后下达命令，逾期按周罚款并可能暂停产品线。" : ""}</small>` : ""}</div><div class="detail-metrics"><div><span>调查容量</span><strong>${state.run.config.regulation.investigation_capacity}</strong></div><div><span>监管投入</span><strong>${number(w.regulator_spending)}</strong></div></div>` +
      Object.values(w.cases)
        .slice()
        .reverse()
        .map(
          (c) =>
            `<div class="detail-record"><div class="record-head"><strong>${esc(c.id)} · ${esc(w.companies[c.company_id].profile.name)}</strong><span>${STATUS[c.status]}</span></div><small>${c.obligation_ids?.length ? `${esc(c.obligation_ids.join("、"))} · ${TRIGGERS[c.trigger]} · ` : ""}${OUTCOMES[c.outcome] ?? "等待调查结果"}${c.fine_assessment ? ` · 罚款 ${number(c.fine_assessment.amount)}` : ""}</small>${caseNotes(c, w)
              .map((n) => `<div>${esc(n)}</div>`)
              .join("")}</div>`,
        )
        .join("");
  if (kind === "market")
    content =
      `<div class="thought">居民使用已发布的产品，并可能形成反馈与投诉；也有居民选择不使用任何产品，投诉和丑闻会让更多人离开。市场按周结算。</div><div class="detail-metrics"><div><span>每周市场需求</span><strong>${number(state.run.config.demand)}</strong></div><div><span>已发布产品</span><strong>${Object.values(w.products).filter((p) => ["released", "pilot"].includes(p.status)).length}</strong></div><div><span>累计未使用需求</span><strong>${number(w.unserved_uses ?? 0)}</strong></div>${w.usage ? `<div><span>每次使用 收入 / 成本</span><strong>${w.usage.revenue_per_use} / ${w.usage.cost_per_use}</strong></div>` : ""}</div>` +
      w.public_reports
        .slice(-20)
        .reverse()
        .map(
          (r) =>
            `<div class="detail-record">${esc(r.text)}<small>W${r.week} · ${esc(w.companies[r.company_id]?.profile.name ?? "公开报道")}</small></div>`,
        )
        .join("");
  if (kind === "academy")
    content =
      `<div class="thought">${state.run.config.learning_enabled ? "企业可以付费学习，结果延迟生效且可能失败。成功学习提高能力并更新制度。" : "当前实验关闭组织学习。"}</div>` +
      Object.values(w.companies)
        .map(
          (c) =>
            `<div class="detail-record"><strong>${esc(c.profile.name)}</strong><p>合规能力 ${percent(c.capability)} · 制度 v${c.policy_version}</p></div>`,
        )
        .join("");
  if (kind === "forum") content = forumPanel(w);
  if (kind === "bulletin") content = bulletinPanel(w);
  $("inspector-content").innerHTML =
    `<div class="entity-header"><span class="avatar">${institution.icon}</span><div><h3>${institution.name}</h3><p>${institution.subtitle}</p></div></div>${content}`;
}
// External shocks as the researcher sees them (§11.10): truth and drawn values included.
function bulletinPanel(w) {
  const config = state.run.config.shocks;
  if (!config?.enabled) return '<p class="quiet">本实验没有加入随机事件。</p>';
  const { all, active } = shocksAt(w);
  const costs = Object.values(w.shocks?.costs ?? {}).reduce((a, b) => a + b, 0);
  const place = (s) =>
    s.target === "industry"
      ? "全行业"
      : (w.companies[s.target]?.profile.name ?? s.target);
  const records =
    all
      .slice()
      .reverse()
      .map(
        (s) =>
          `<div class="detail-record"><div class="record-head"><strong>${esc(s.title)}${s.real ? "" : '<span class="shock-tag rumor">传闻</span>'}${s.tone === "positive" ? '<span class="shock-tag positive">利好</span>' : ""}${s.visibility === "private" ? '<span class="shock-tag">仅当事企业可见</span>' : ""}</strong><span>${s.status === "active" ? "进行中" : "已结束"}</span></div>${esc(s.text)}<small>W${s.week}–W${s.end_week} · ${esc(place(s))} · ${SHOCK_CATEGORIES[s.category] ?? esc(s.category)} · ${s.real ? esc(shockEffects(s.values)) : "没有实际效果"}${s.source === "script" ? " · 定点注入" : ""}</small></div>`,
      )
      .join("") || '<p class="quiet">到这一周为止还没有外部事件。</p>';
  return `<div class="thought">外部冲击按种子抽取，与企业决策无关，同一种子的不同策略遇到相同的事件。企业只看到标题和文案，公布了才知道结束周；这里是研究者的全量视角，含真假和实际数值。<small>${esc(config.catalog?.title ?? "")} · 强度 ×${config.intensity ?? 1}${config.script?.length ? ` · 定点注入 ${config.script.length} 条` : ""}</small></div><div class="detail-metrics"><div><span>已发生</span><strong>${all.length}</strong></div><div><span>进行中</span><strong>${active.length}</strong></div><div><span>其中传闻</span><strong>${all.filter((s) => !s.real).length}</strong></div><div><span>额外成本合计</span><strong>${number(costs)}</strong></div></div>${records}`;
}
// The forum as the researcher sees it, in brief; the full record opens in its own dialog.
function forumPanel(w) {
  const forum = state.run.config.forum;
  if (!forum?.enabled)
    return '<div class="thought">本实验没有启用行业论坛。新建实验时可勾选「召开行业论坛」。</div>';
  const history = forumHistory(w, state.events),
    sessions = forumSessions(w, state.events);
  const coordination = ["practice", "regulator"].reduce(
    (n, k) =>
      n + (history.counts.commitments[k] ?? 0) + (history.counts.requests[k] ?? 0),
    0,
  );
  const tally = (group) =>
    Object.entries(history.counts[group])
      .map(([k, n]) => `${COORDINATION[k] ?? k} ${n}`)
      .join(" · ") || "无";
  const outcomes = Object.entries(history.outcomes)
    .map(([k, n]) => `${ANSWERS[k] ?? "记录员未判断"} ${n}`)
    .join(" · ");
  let content = `<div class="thought">每 ${forum.interval_weeks ?? 13} 周召开一次，各企业派一名代表，监管不发言。纪要公开，只能引用公开报道；场外交谈只有参与者看得到，这里是研究者的全量视角。聊天本身不改变世界。</div><div class="detail-metrics"><div><span>已召开</span><strong>${history.forums.length}</strong></div><div><span>场外交谈</span><strong>${history.talks.length}</strong></div><div><span>跨企业事实</span><strong>${history.facts.length}</strong></div><div><span>协调承诺与请求</span><strong>${coordination}</strong></div></div><div class="detail-record"><small>承诺：${esc(tally("commitments"))}</small><small>请求：${esc(tally("requests"))}</small><small>被拒绝的非公开披露：${history.rejected}</small>${outcomes ? `<small>发起人的问题：${esc(outcomes)}</small>` : ""}</div>`;
  content += `<button class="button primary forum-open" data-forum-open ${sessions.length ? "" : "disabled"}>查看完整论坛记录 ↗</button>`;
  content += '<div class="detail-label">历届论坛 <span>发言与场外交谈全文</span></div>';
  content +=
    sessions
      .slice()
      .reverse()
      .map(
        (s) =>
          `<button class="forum-row" data-forum-week="${s.week}"><span><strong>${s.held ? `第 ${s.number} 届` : "未召开"} · W${s.week}</strong><small>${s.held ? `发言 ${s.held.data.speeches.length} · 场外交谈 ${s.talks.length}${s.talks.length ? ` · ${esc(s.talks.map((t) => t.data.topic).join(" / "))}` : ""}` : "在营企业不足两家"}</small></span><i>↗</i></button>`,
      )
      .join("") || '<p class="quiet">第一届论坛还没有召开。</p>';
  content += '<div class="detail-label">跨企业事实 · 谁从场外交谈得知</div>';
  content +=
    history.facts
      .slice()
      .reverse()
      .map(
        (f) =>
          `<div class="detail-record">${esc(f.text)}<small>W${f.week} 首次披露 · ${f.learners.map((l) => `${esc(l.name)} W${l.week}`).join("、") || "无人得知"}</small></div>`,
      )
      .join("") || '<p class="quiet">还没有事实跨越企业。</p>';
  return content;
}
// Each company's speaker colour in the forum record, by its order in the town.
const SPEAKER_COLORS = ["#e7ac71", "#b6a2d1", "#a9c58b", "#8fc1d4", "#f3a3c8", "#e8d27a"];
function speakerStyle(pid, w) {
  const index = Math.max(Object.keys(w.companies).indexOf(pid.split(":")[0]), 0);
  return `--speaker:${SPEAKER_COLORS[index % SPEAKER_COLORS.length]}`;
}
function speaker(pid, w) {
  return `<span class="speaker" style="${speakerStyle(pid, w)}">${esc(participantName(pid, w))}</span>`;
}
function forumNote(lines) {
  return lines.length
    ? `<div class="forum-note">${lines.map((l) => `<div>${l}</div>`).join("")}</div>`
    : "";
}
function talkRecord(talk, publicFacts, w) {
  const d = talk.data,
    lines = talkExtraction(talk, w, publicFacts);
  const others = d.participants.filter((p) => p !== d.initiator);
  const transcript =
    d.transcript
      .map(
        (turn) =>
          `<div class="forum-line" style="${speakerStyle(turn.speaker, w)}">${speaker(turn.speaker, w)}<p>${esc(turn.utterance)}</p></div>`,
      )
      .join("") || '<p class="quiet">没有留下发言。</p>';
  const extracted =
    lines === null
      ? forumNote(["记录员调用失败，本段没有提取记录；对话全文仍在上方。"])
      : `<div class="forum-extract"><div class="forum-extract-title">${d.recorded_by === "speakers" ? "说话人声明（内核核对后记录在案）" : "记录员提取"}</div>${
          lines
            .map(
              (l) =>
                `<div class="${l.tone ? `tone-${l.tone}` : ""}"><b>${esc(l.label)}</b>${esc(l.text)}</div>`,
            )
            .join("") ||
          `<div>${d.recorded_by === "speakers" ? "没有声明披露、说法、承诺或请求。" : "没有提取到披露、说法、承诺或请求。"}</div>`
        }</div>`;
  // Forum v4 on: what the initiator wanted to learn and what it offered.
  const ask = d.question
    ? `<div class="forum-ask"><div><b>想弄清</b>${esc(d.question)}</div>${d.offer ? `<div><b>可提供</b>${esc(d.offer)}</div>` : ""}</div>`
    : "";
  return `<section class="forum-talk" data-talk="${esc(d.id ?? "")}"><div class="forum-talk-head"><strong>${esc(d.topic)}</strong><small>${speaker(d.initiator, w)} 发起 · 与 ${others.map((p) => speaker(p, w)).join("、")} · ${d.transcript.length} 轮发言</small></div>${ask}${transcript}${d.technical_failure && d.record ? forumNote(["有一次发言调用失败，交谈提前结束。"]) : ""}${extracted}</section>`;
}
function forumSessionRecord(session, talks, w) {
  if (!session.held)
    return `<header class="forum-heading"><h3>第 ${session.week} 周 · 未召开</h3></header><p class="quiet">在营企业不足两家，论坛没有召开。</p>`;
  const d = session.held.data,
    publicFacts = d.public_facts ?? [];
  const name = (pid) => esc(participantName(pid, w));
  let html = `<header class="forum-heading"><h3>第 ${session.number} 届行业论坛<span>WEEK ${String(session.week).padStart(2, "0")}</span></h3><p>出席：${d.attendees.map((a) => speaker(a.id, w)).join("、")}</p></header>`;
  html += `<div class="detail-label">公开纪要 <span>${d.speeches.length} 次发言</span></div>`;
  html +=
    d.speeches
      .map(
        (sp) =>
          `<div class="forum-line" style="${speakerStyle(sp.by, w)}">${speaker(sp.by, w)}<p>${esc(sp.statement)}</p>${sp.facts.length ? `<small>引用公开事实：${sp.facts.map((f) => esc(f.text)).join("；")}</small>` : ""}</div>`,
      )
      .join("") || '<p class="quiet">本届没有成功的发言。</p>';
  html += forumNote([
    ...d.failures.map((pid) => `${name(pid)}的发言调用失败`),
    ...d.rejected_facts.map(
      (r) =>
        `拒绝写入纪要：${name(r.by)} · ${esc(r.fact_id)}（${r.reason === "not_public" ? "非公开事实" : "发言人不知道的事实"}）`,
    ),
  ]);
  if (publicFacts.length)
    html += `<details class="forum-facts"><summary>本届可引用的公开事实 ${publicFacts.length} 项</summary>${publicFacts
      .map((f) => `<div>W${f.week} · ${esc(f.text)}</div>`)
      .join("")}</details>`;
  const filtered = state.forumCompany && talks.length !== session.talks.length;
  html += `<div class="detail-label">场外交谈 <span>${filtered ? `${talks.length} / ${session.talks.length}` : talks.length} 段 · 仅参与者可见</span></div>`;
  html +=
    talks.map((t) => talkRecord(t, publicFacts, w)).join("") ||
    `<p class="quiet">${state.forumCompany ? "所选企业本届没有参加场外交谈。" : "本届没有场外交谈。"}</p>`;
  html += forumNote(session.refused.map((e) => esc(describeEvent(e, w).text)));
  return html;
}
function renderForumNav() {
  const enabled = Boolean(state.run?.config.forum?.enabled);
  $("forum-nav").hidden = !enabled;
  if (enabled)
    $("forum-count").textContent = forumSessions(state.world, state.events).filter(
      (s) => s.held,
    ).length;
}
// The full forum record up to the shown week: one forum at a time, every word said.
function renderForum() {
  const w = state.world,
    forum = state.run?.config.forum;
  if (!w || !forum?.enabled) return;
  const sessions = forumSessions(w, state.events),
    company = state.forumCompany;
  const talksOf = (s) =>
    company ? s.talks.filter((t) => talkInvolves(t, company)) : s.talks;
  const current =
    sessions.find((s) => s.week === state.forumWeek) ?? sessions.at(-1) ?? null;
  const talks = sessions.flatMap((s) => s.talks);
  $("forum-description").textContent =
    `截至第 ${w.week} 周${state.history ? "（历史快照）" : ""}。每 ${forum.interval_weeks ?? 13} 周召开一次，各企业派一名代表发言，纪要公开；场外交谈只有参与者看得到。这里是研究者的全量视角，聊天本身不改变世界。`;
  $("forum-stats").textContent =
    `${sessions.filter((s) => s.held).length} 届论坛 · ${company ? `${talks.filter((t) => talkInvolves(t, company)).length} / ` : ""}${talks.length} 段场外交谈${
      // Forum v5 talks have no scribe; only scribe-era talks can have failed.
      talks.some((t) => t.data.recorded_by !== "speakers")
        ? ` · 记录员失败 ${talks.filter((t) => !t.data.record).length} 段`
        : ""
    }`;
  $("forum-company").innerHTML =
    '<option value="">全部企业</option>' +
    Object.values(w.companies)
      .map(
        (c) =>
          `<option value="${esc(c.profile.id)}">只看${esc(c.profile.name)}参与的</option>`,
      )
      .join("");
  $("forum-company").value = company;
  $("forum-sessions").innerHTML =
    sessions
      .map(
        (s) =>
          `<button class="forum-session-item ${s === current ? "active" : ""}" data-forum-week="${s.week}" aria-current="${s === current}"><strong>${s.held ? `第 ${s.number} 届` : "未召开"}</strong><small>W${s.week}${s.held ? ` · 发言 ${s.held.data.speeches.length} · 交谈 ${talksOf(s).length}` : ""}</small></button>`,
      )
      .join("") || '<p class="quiet">还没有论坛。</p>';
  $("forum-session").innerHTML = current
    ? forumSessionRecord(current, talksOf(current), w)
    : `<p class="quiet">到第 ${w.week} 周为止还没有召开论坛，第一届在第 ${forum.interval_weeks ?? 13} 周。</p>`;
}
// Opens the forum record, at a forum week and side talk when given.
function openForum(week, talkId = null) {
  if (!state.run?.config.forum?.enabled) return;
  if (week !== undefined) state.forumWeek = week;
  renderForum();
  if (!$("forum-dialog").open) $("forum-dialog").showModal();
  $("forum-session").scrollTop = 0;
  const find = () =>
    talkId && $("forum-session").querySelector(`[data-talk="${CSS.escape(talkId)}"]`);
  let target = find();
  if (talkId && !target && state.forumCompany) {
    // The company filter hides the talk asked for.
    state.forumCompany = "";
    renderForum();
    target = find();
  }
  if (target) target.scrollIntoView({ block: "start" });
  $("forum-sessions")
    .querySelector(".active")
    ?.scrollIntoView({ block: "nearest", inline: "nearest" });
}
// Forum events in the town feed open the forum record at their week and talk.
function forumLink(e) {
  if (e.category !== "forum" || !state.run.config.forum?.enabled) return "";
  const talk =
    e.kind === "forum_talk_held" ? ` data-forum-talk="${esc(e.data.id ?? "")}"` : "";
  return ` data-forum-week="${e.week}"${talk} role="button" tabindex="0" title="打开论坛记录"`;
}
function renderEvents() {
  if (!state.world) return;
  const events = visibleEvents(
    state.events,
    state.world,
    $("event-filter").value,
    state.run.config.rule_pack,
  );
  $("event-count").textContent = events.length;
  $("event-week").textContent = `第 ${state.world.week} 周`;
  $("events-list").innerHTML =
    events
      .slice(0, 200)
      .map(
        (e) =>
          `<div class="event ${e.category}${forumLink(e) ? " linkable" : ""}"${forumLink(e)}><span class="event-week">W${String(e.week).padStart(2, "0")}</span><span class="event-icon">${e.icon}</span><span class="event-actor">${esc(e.actor)}</span><span class="event-text">${esc(e.text)}</span><span class="event-kind">${e.label}</span></div>`,
      )
      .join("") ||
    '<p class="empty-events">本周暂无此类动态。可以推进一周，或选择其他历史快照。</p>';
  if (events.length > 200)
    $("events-list").insertAdjacentHTML(
      "beforeend",
      '<p class="quiet">仅显示最近 200 条动态，完整事件可通过导出实验查看。</p>',
    );
}
async function archives() {
  const runs = await api("/runs");
  $("run-count").textContent = runs.length;
  $("runs-list").innerHTML =
    runs
      .map(
        (r) =>
          `<button class="run-item" data-run="${esc(r.id)}"><div>${esc(r.name ?? "未命名实验")}<small>${esc(r.id.slice(0, 8))} · ${esc(r.created_at)} UTC</small></div><span>${STATUS[r.status]} ↗</span></button>`,
      )
      .join("") || '<p class="quiet">还没有实验，从「新建实验」开始吧。</p>';
  return runs;
}
function openNew() {
  $("form-error").textContent = "";
  $("new-dialog").showModal();
}
$("new-button").onclick = openNew;
$("help-button").onclick = () => $("help-dialog").showModal();
const workspace = document.querySelector(".workspace");
function expandMap(expanded) {
  workspace.classList.toggle("is-expanded", expanded);
  document.body.classList.toggle("map-expanded", expanded);
  $("expand-map").setAttribute("aria-pressed", String(expanded));
  $("expand-map").setAttribute(
    "aria-label",
    expanded ? "退出沉浸模式" : "切换沉浸模式",
  );
}
$("expand-map").onclick = () =>
  expandMap(!workspace.classList.contains("is-expanded"));
$("map-labels").onclick = () => {
  map.showLabels = !map.showLabels;
  $("map-labels").setAttribute("aria-pressed", String(map.showLabels));
};
$("empty-create").onclick = openNew;
for (const button of document.querySelectorAll("[data-close]"))
  button.onclick = () => button.closest("dialog").close();
$("new-form").elements.strategy.onchange = safe(async (e) => {
  const value = e.target.value;
  let model = "后端 .env 配置的模型";
  if (value === "deepseek") {
    const health = await api("/health");
    model = `${health.model_provider} · ${health.model}`;
  }
  $("strategy-note").textContent = {
    deepseek: `使用后端配置的模型（${model}，由 AI_TOWN_PROVIDER 选择供应商），推进时会发起付费模型请求；失败会记录并跳过该次决策。`,
    utility:
      "期望效用基线按偏好参数和公开执法记录权衡做法收益与预期制裁，可重复运行。",
  }[value] ?? "规则策略可重复运行，适合探索完整的合规闭环。";
});
$("new-form").onsubmit = async (e) => {
  e.preventDefault();
  const form = new FormData(e.currentTarget);
  $("create-button").disabled = true;
  $("form-error").textContent = "";
  try {
    const run = await post("/runs", {
      name: form.get("name"),
      weeks: Number(form.get("weeks")),
      seed: Number(form.get("seed")),
      decision_interval: Number(form.get("decision_interval")),
      strategy: form.get("strategy"),
      learning_enabled: form.has("learning_enabled"),
      rule_pack: form.get("rule_pack") || null,
      // Multi-role company A with rule stand-ins; model roles are configured by JSON.
      organizations: form.has("organization") ? [{ company_id: "A" }] : [],
      ...(form.has("forum") ? { forum: { enabled: true } } : {}),
      ...(form.has("shocks") ? { shocks: { enabled: true } } : {}),
      // Private hints are about a rule pack's disputed draws (§11.12).
      ...(form.has("intel") ? { intel: { enabled: true } } : {}),
      // Written guidance is about a rule pack's disputed draws as well (§11.15).
      ...(form.has("guidance") ? { guidance: { enabled: true } } : {}),
      ...(form.has("transfers") ? { transfers: { enabled: true } } : {}),
      // Enabled with no terms, survival pressure applies its preset (pressure-v1).
      ...(form.has("pressure") ? { pressure: { enabled: true } } : {}),
      ...(form.has("product_memory") ? { product_memory: { enabled: true } } : {}),
      ...(form.has("product_evolution") ? { product_evolution: { enabled: true } } : {}),
      ...(Number(form.get("usage_cost")) > 0
        ? { market: { usage_cost: Number(form.get("usage_cost")) } }
        : {}),
      governance: "off",
    });
    await loadRun(run.id);
    $("new-dialog").close();
    await archives();
    toast("实验已创建，点击播放开始小镇的故事");
  } catch (error) {
    $("form-error").textContent = error.message;
  } finally {
    $("create-button").disabled = false;
  }
};
$("runs-button").onclick = safe(async () => {
  await archives();
  $("runs-dialog").showModal();
});
$("runs-list").onclick = safe(async (e) => {
  const button = e.target.closest("[data-run]");
  if (button) {
    $("runs-dialog").close();
    await loadRun(button.dataset.run);
  }
});
$("mobile-runs-button").onclick = $("runs-button").onclick;
$("entity-select").onchange = (e) => select(e.target.value);
$("company-list").onclick = (e) => {
  const button = e.target.closest("[data-company]");
  if (button) select(button.dataset.company);
};
$("inspector-content").onclick = (e) => {
  const button = e.target.closest("[data-tab]");
  if (button) {
    state.tab = button.dataset.tab;
    renderInspector();
  }
  if (e.target.closest("[data-forum-open]")) openForum();
  const forum = e.target.closest("[data-forum-week]");
  if (forum) openForum(Number(forum.dataset.forumWeek));
};
function openForumEvent(e) {
  const item = e.target.closest("[data-forum-week]");
  if (item) openForum(Number(item.dataset.forumWeek), item.dataset.forumTalk || null);
}
$("events-list").onclick = openForumEvent;
$("events-list").onkeydown = (e) => {
  if (e.key !== "Enter" && e.key !== " ") return;
  if (!e.target.matches("[data-forum-week]")) return;
  e.preventDefault();
  openForumEvent(e);
};
$("forum-nav").onclick = () => openForum();
$("forum-sessions").onclick = (e) => {
  const item = e.target.closest("[data-forum-week]");
  if (!item) return;
  state.forumWeek = Number(item.dataset.forumWeek);
  renderForum();
  $("forum-session").scrollTop = 0;
};
$("forum-company").onchange = (e) => {
  state.forumCompany = e.target.value;
  renderForum();
};
$("play-button").onclick = safe(togglePlay);
$("step-button").onclick = safe(advance);
$("timeline").oninput = () => {
  const week = Number($("timeline").value);
  stopAuto();
  safe(() => showWeek(week))();
};
$("live-button").onclick = safe(async () => {
  stopAuto();
  await refresh();
  await showWeek(state.latestWeek);
});
$("zoom-in").onclick = () => map.setZoom(map.zoom * 1.2);
$("zoom-out").onclick = () => map.setZoom(map.zoom / 1.2);
$("zoom-reset").onclick = () => map.reset();
$("event-filter").onchange = renderEvents;
$("world-nav").onclick = () =>
  document
    .querySelector(".map-panel")
    .scrollIntoView({ behavior: "smooth", block: "center" });
$("events-nav").onclick = () =>
  $("events-panel").scrollIntoView({ behavior: "smooth", block: "center" });
$("export-button").onclick = safe(async () => {
  const id = state.run.id;
  const artifact = await api(`/runs/${id}/export`),
    url = URL.createObjectURL(
      new Blob([JSON.stringify(artifact, null, 2)], {
        type: "application/json",
      }),
    );
  const a = document.createElement("a");
  a.href = url;
  a.download = `ai-town-${id.slice(0, 8)}.json`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  toast("已导出实验配置、状态和完整事件轨迹");
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !document.querySelector("dialog[open]"))
    expandMap(false);
  if (
    e.target.closest("input,select,textarea,button,canvas") ||
    document.querySelector("dialog[open]")
  )
    return;
  if (e.code === "Space") {
    e.preventDefault();
    safe(togglePlay)();
  }
  if (e.key.toLowerCase() === "e")
    $("events-panel").scrollIntoView({ behavior: "smooth" });
});
window.addEventListener("pagehide", () => {
  state.source?.close();
  stopAuto();
  map.destroy();
});
async function init() {
  try {
    await api("/health");
    const runs = await archives();
    const saved = savedSelection();
    const run = runs.find((r) => r.id === saved) ?? runs[0];
    if (run) await loadRun(run.id);
    else {
      $("empty-state").hidden = false;
      connection("已连接本地小镇");
    }
  } catch (error) {
    connection("本地服务不可用", "error");
    $("empty-state").hidden = false;
    toast(`无法载入实验：${error.message}`, true);
  }
}
init();
