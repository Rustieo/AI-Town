import { avatar, KINDS, escapeHTML as esc } from "./model.mjs";
import { modelContext, observation } from "./context.mjs";
import { stepCard } from "./journal.mjs";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
let run, company, week = params.get("week") ?? "";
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

async function loadSteps(append = false) {
  const ticket = ++epoch;
  const page = new URLSearchParams({ company });
  if (week !== "") page.set("week", week);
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
    $("record-meta").textContent = `实验已推进 ${batch.latest_week} 周 · 已显示 ${count} 次交互`;
    $("more").hidden = cursor == null;
    $("notice").textContent = !count ? (batch.latest_week === 0 ? "实验尚未推进，第一步决策将在这里出现。"
      : "所选范围内没有这家企业的交互记录。") : cursor == null ? "已读到所选范围的最后一条记录" : "";
  } catch (error) {
    if (ticket === epoch) showError(error);
  }
}

function chooseCompany(id) {
  company = id;
  const companies = run.config.companies;
  for (const button of $("roster").children) {
    button.setAttribute("aria-pressed", String(button.dataset.id === id));
  }
  $("record-title").textContent = companies.find((c) => c.id === id).name + " · 时间线";
  $("record-meta").textContent = "";
  const query = new URLSearchParams({ run: run.id, company });
  if (week !== "") query.set("week", week);
  history.replaceState(null, "", `/journal?${query}`);
  return loadSteps();
}

async function loadRun(id, preferred) {
  const ticket = ++epoch;
  run = null;
  $("roster").replaceChildren();
  $("timeline").replaceChildren();
  $("record-title").textContent = "决策时间线";
  $("record-meta").textContent = "";
  $("weeks").disabled = true;
  $("more").hidden = $("retry").hidden = true;
  $("notice").textContent = "正在读取实验…";
  try {
    const result = await get("/runs/" + encodeURIComponent(id));
    if (ticket !== epoch) return;
    run = result;
    $("back").href = "/?" + new URLSearchParams({ run: id });
    const companies = run.config.companies;
    $("roster").innerHTML = companies.map((c, i) =>
      `<button class="roster-firm" data-id="${esc(c.id)}">
        ${avatar(i)}<span><strong>${esc(c.name)}</strong><small>${esc(KINDS[c.kind] ?? c.kind)}</small></span></button>`
    ).join("");
    await chooseCompany(companies.find((c) => c.id === preferred)?.id ?? companies[0].id);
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
    await loadRun(id, params.get("company"));
  } catch (error) { showError(error); }
}
$("runs").addEventListener("change", (e) => { week = ""; loadRun(e.target.value); });
$("weeks").addEventListener("change", (e) => { week = e.target.value; chooseCompany(company); });
$("roster").addEventListener("click", (e) => {
  const button = e.target.closest("[data-id]");
  if (button && button.dataset.id !== company) chooseCompany(button.dataset.id);
});
$("more").addEventListener("click", () => loadSteps(true));
$("retry").addEventListener("click", () => location.reload());
init();
