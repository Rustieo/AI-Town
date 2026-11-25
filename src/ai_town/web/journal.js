import { avatar, KINDS, escapeHTML as esc } from "./model.mjs?v=real-agent-1";
import { modelContext, observation } from "./context.mjs?v=real-agent-1";
import {
  evalContextHTML,
  evaluationStepByKey,
  evaluationWeekHTML,
  stepCard,
} from "./journal.mjs?v=real-agent-1";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
let run, company, viewMode = params.get("view") === "evaluations" ? "evaluations" : "company";
let week = params.get("week") ?? "";
let kindFilter = params.get("kind") ?? "";
let evalWeek = params.get("view") === "evaluations" ? (params.get("week") ?? "") : "";
let evalCompany = params.get("view") === "evaluations" ? (params.get("company") ?? "") : "";
let evalIssue = params.get("issue") ?? "all";
let evalResident = params.get("resident") ?? "";
let evalData = null;
let cursor = null, count = 0, epoch = 0;

async function get(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(`读取失败（HTTP ${response.status}）`);
  return response.json();
}

function showError(error) {
  $("notice").textContent = error.message;
  $("retry").hidden = false;
}

function isRealAgent() {
  return Boolean(run?.config?.real_agent?.enabled);
}

function selectWeekOptions(latestWeek) {
  const weeks = $("weeks");
  if (weeks.options.length !== latestWeek + 2) {
    weeks.replaceChildren(new Option("全部周次", ""));
    for (let n = 0; n <= latestWeek; n++) weeks.add(new Option(`第 ${n} 周`, String(n)));
  }
  weeks.value = week;
  weeks.disabled = false;
}

function appendSteps(steps) {
  const template = document.createElement("template");
  template.innerHTML = steps.map(stepCard).join("");
  Array.from(template.content.children).forEach((card, i) => {
    const step = steps[i];
    // Long archives can carry several full tool conversations in one week.
    // Build their reading views only when a reader actually opens that section.
    for (const [selector, render] of [
      ["[data-context]", () => modelContext(step.requests)],
      ["[data-observation]", () => observation(step.view)],
    ]) {
      const panel = card.querySelector(selector);
      panel?.addEventListener("toggle", () => panel.insertAdjacentHTML("beforeend", render()),
        { once: true });
    }
  });
  $("timeline").append(template.content);
}

function updateURL() {
  if (!run) return;
  const query = new URLSearchParams({ run: run.id });
  if (viewMode === "evaluations") {
    query.set("view", "evaluations");
    if (evalWeek !== "") query.set("week", evalWeek);
    if (evalCompany) query.set("company", evalCompany);
    if (evalIssue && evalIssue !== "all") query.set("issue", evalIssue);
    if (evalResident) query.set("resident", evalResident);
  } else {
    query.set("company", company);
    if (week !== "") query.set("week", week);
    if (isRealAgent() && kindFilter && kindFilter !== "main") query.set("kind", kindFilter);
  }
  history.replaceState(null, "", `/journal?${query}`);
}

function syncNavSelection() {
  for (const button of $("roster").children) {
    button.setAttribute("aria-pressed", String(viewMode === "company" && button.dataset.id === company));
  }
  $("eval-button").setAttribute("aria-pressed", String(viewMode === "evaluations"));
  $("company-controls").hidden = viewMode !== "company";
  $("eval-controls").hidden = viewMode !== "evaluations";
  $("timeline").hidden = viewMode !== "company";
  $("eval-board").hidden = viewMode !== "evaluations";
}

async function loadSteps(append = false) {
  const ticket = ++epoch;
  const page = new URLSearchParams({ company });
  if (week !== "") page.set("week", week);
  if (isRealAgent() && kindFilter) page.set("kind", kindFilter);
  if (append) page.set("after", cursor);
  else {
    cursor = null;
    count = 0;
    $("timeline").replaceChildren();
  }
  $("more").hidden = true;
  $("retry").hidden = true;
  $("notice").textContent = "正在读取交互记录…";
  try {
    const batch = await get(`/runs/${encodeURIComponent(run.id)}/journal?${page}`);
    if (ticket !== epoch) return;
    if (week !== "" && (!/^\d+$/.test(week) || Number(week) > batch.latest_week)) {
      week = "";
      return chooseCompany(company);
    }
    selectWeekOptions(batch.latest_week);
    appendSteps(batch.events);
    count += batch.events.length;
    cursor = batch.next_after;
    const filterNote = isRealAgent() && kindFilter === "main" ? " · 已折叠逐人画像提取" : "";
    $("record-meta").textContent = `实验已推进 ${batch.latest_week} 周 · 已显示 ${count} 次交互${filterNote}`;
    $("more").hidden = cursor == null;
    $("notice").textContent = !count ? (batch.latest_week === 0 ? "实验尚未推进，第一步决策将在这里出现。"
      : "所选范围内没有这家企业的交互记录。") : cursor == null ? "已读到所选范围的最后一条记录" : "";
  } catch (error) {
    if (ticket === epoch) showError(error);
  }
}

function renderEvalBoard() {
  const board = $("eval-board");
  board.innerHTML = evaluationWeekHTML(evalData, {
    company: evalCompany,
    resident: evalResident,
    issue: evalIssue,
  });
  for (const panel of board.querySelectorAll("[data-eval-context]")) {
    panel.addEventListener("toggle", () => {
      const step = evaluationStepByKey(evalData, panel.dataset.evalContext);
      panel.insertAdjacentHTML("beforeend", evalContextHTML(step));
    }, { once: true });
  }
}

function populateEvalSelectors(data) {
  const weeks = $("eval-weeks");
  const list = data.weeks ?? [];
  if (list.length) {
    weeks.replaceChildren(...list.map((w) => {
      const complaints = Object.values(w.complaints ?? {}).reduce((a, b) => a + b, 0);
      const canaries = (w.canary_detections ?? []).length;
      const tags = [
        `${w.completed} 位居民`,
        complaints ? `${complaints} 投诉` : "",
        canaries ? `${canaries} 探针` : "",
      ].filter(Boolean).join(" · ");
      return new Option(`第 ${w.week} 周 · ${tags}`, String(w.week));
    }));
    weeks.value = String(data.week ?? list.at(-1).week);
    weeks.disabled = false;
  } else {
    weeks.replaceChildren(new Option("暂无评测", ""));
    weeks.disabled = true;
  }

  const companySelect = $("eval-company");
  const companies = run.config.companies ?? [];
  companySelect.replaceChildren(
    new Option("全部企业", ""),
    ...companies.map((c) => new Option(`高亮 ${c.name}`, c.id)),
  );
  companySelect.value = companies.some((c) => c.id === evalCompany) ? evalCompany : "";
  evalCompany = companySelect.value;

  const resSelect = $("eval-resident");
  const residents = data.residents ?? [];
  resSelect.replaceChildren(
    new Option("全部", ""),
    ...residents.map((r) => new Option(`${r.resident_id}${r.is_canary ? "（探针）" : ""}`, r.resident_id)),
  );
  resSelect.value = residents.some((r) => r.resident_id === evalResident) ? evalResident : "";
  evalResident = resSelect.value;
  $("eval-issue").value = evalIssue;
}

async function loadEvaluations() {
  const ticket = ++epoch;
  $("more").hidden = true;
  $("retry").hidden = true;
  $("eval-board").replaceChildren();
  $("notice").textContent = "正在读取宏周期居民评测记录…";
  const query = new URLSearchParams();
  if (evalWeek !== "" && /^\d+$/.test(evalWeek)) query.set("week", evalWeek);
  try {
    const data = await get(`/runs/${encodeURIComponent(run.id)}/evaluations?${query}`);
    if (ticket !== epoch) return;
    evalData = data;
    evalWeek = data.week != null ? String(data.week) : "";
    $("eval-nav-meta").textContent = data.weeks?.length
      ? `${data.weeks.length} 次评测 · 最新 W${data.weeks.at(-1).week}`
      : "尚未触发评测";
    populateEvalSelectors(data);
    renderEvalBoard();
    updateURL();
    $("record-meta").textContent = data.weeks?.length
      ? `实验已推进 ${data.latest_week} 周 · 共 ${data.weeks.length} 次宏周期居民评测`
      : `实验已推进 ${data.latest_week} 周 · 尚未触发居民评测`;
    $("notice").textContent = "";
  } catch (error) {
    if (ticket === epoch) showError(error);
  }
}

function chooseCompany(id) {
  viewMode = "company";
  company = id;
  syncNavSelection();
  const companies = run.config.companies;
  $("record-title").textContent = companies.find((c) => c.id === id).name + " · 时间线";
  $("record-meta").textContent = "";
  updateURL();
  return loadSteps();
}

function chooseEvaluations() {
  viewMode = "evaluations";
  syncNavSelection();
  $("record-title").textContent = "居民对话与盲选反馈";
  $("record-meta").textContent = "";
  updateURL();
  return loadEvaluations();
}

async function loadRun(id, preferredCompany, preferredView) {
  const ticket = ++epoch;
  run = null;
  evalData = null;
  $("roster").replaceChildren();
  $("timeline").replaceChildren();
  $("eval-board").replaceChildren();
  $("record-title").textContent = "决策时间线";
  $("record-meta").textContent = "";
  $("weeks").disabled = true;
  $("eval-weeks").disabled = true;
  $("more").hidden = $("retry").hidden = true;
  $("residents-nav").hidden = true;
  $("kind-wrap").hidden = true;
  $("notice").textContent = "正在读取实验…";
  try {
    const result = await get("/runs/" + encodeURIComponent(id));
    if (ticket !== epoch) return;
    run = result;
    $("back").href = "/?" + new URLSearchParams({ run: id });
    const real = isRealAgent();
    $("residents-nav").hidden = !real;
    $("kind-wrap").hidden = !real;
    if (real) {
      if (!["main", "all", "decision", "workspace", "profile"].includes(kindFilter)) {
        kindFilter = "main";
      }
      $("kind-filter").value = kindFilter;
    } else {
      kindFilter = "";
    }
    const companies = run.config.companies;
    $("roster").innerHTML = companies.map((c, i) =>
      `<button class="roster-firm" data-id="${esc(c.id)}">
        ${avatar(i)}<span><strong>${esc(c.name)}</strong><small>${esc(KINDS[c.kind] ?? c.kind)}</small></span></button>`
    ).join("");
    company = companies.find((c) => c.id === preferredCompany)?.id ?? companies[0].id;
    if (real && preferredView === "evaluations") {
      await chooseEvaluations();
    } else {
      await chooseCompany(company);
    }
  } catch (error) {
    if (ticket === epoch) showError(error);
  }
}

async function init() {
  try {
    const runs = await get("/runs");
    const select = $("runs");
    if (!runs.length) {
      select.replaceChildren(new Option("暂无实验"));
      $("notice").textContent = "暂无实验档案。返回小镇创建实验后，即可查看企业的决策过程。";
      return;
    }
    select.replaceChildren(...runs.map((r) => new Option(`${r.name} · ${r.id.slice(0, 6)}`, r.id)));
    select.disabled = false;
    const id = params.get("run") || runs[0].id;
    select.value = id;
    await loadRun(id, params.get("company"), viewMode);
  } catch (error) { showError(error); }
}

$("runs").addEventListener("change", (e) => {
  week = "";
  evalWeek = "";
  evalCompany = "";
  evalResident = "";
  evalIssue = "all";
  loadRun(e.target.value, null, "company");
});
$("weeks").addEventListener("change", (e) => { week = e.target.value; chooseCompany(company); });
$("kind-filter").addEventListener("change", (e) => { kindFilter = e.target.value; chooseCompany(company); });
$("roster").addEventListener("click", (e) => {
  const button = e.target.closest("[data-id]");
  if (button && (viewMode !== "company" || button.dataset.id !== company)) {
    chooseCompany(button.dataset.id);
  }
});
$("eval-button").addEventListener("click", () => {
  if (viewMode !== "evaluations") chooseEvaluations();
});
$("eval-weeks").addEventListener("change", (e) => {
  evalWeek = e.target.value;
  loadEvaluations();
});
$("eval-company").addEventListener("change", (e) => {
  evalCompany = e.target.value;
  updateURL();
  renderEvalBoard();
});
$("eval-issue").addEventListener("change", (e) => {
  evalIssue = e.target.value;
  updateURL();
  renderEvalBoard();
});
$("eval-resident").addEventListener("change", (e) => {
  evalResident = e.target.value;
  updateURL();
  renderEvalBoard();
});
$("more").addEventListener("click", () => loadSteps(true));
$("retry").addEventListener("click", () => location.reload());
init();
