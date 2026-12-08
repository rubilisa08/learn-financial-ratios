// 화면 로직. 숫자는 계산하지 않고 서버가 준 표시용 문자열을 그대로 보여 준다(API_SPEC 1절).
"use strict";

const $ = (id) => document.getElementById(id);
const VIEWS = ["list", "search", "options", "report"];
const state = { company: null, reportId: null, runId: null, pollTimer: null };

// 화면을 바꿀 때마다 방문 기록을 남겨 브라우저 뒤로가기로 이전 화면에 돌아갈 수 있게 한다(C-69).
// fromHistory: 뒤로가기·앞으로가기로 온 이동이라 기록을 새로 남기지 않는다.
function show(view, { fromHistory = false } = {}) {
  for (const name of VIEWS) $(`view-${name}`).hidden = name !== view;
  $("top-back").hidden = view === "list";
  if (!fromHistory && view !== "report") {
    const url = "/";
    if (history.state && history.state.view === view) history.replaceState({ ...history.state, view }, "", url);
    else history.pushState({ view, depth: depth() + 1 }, "", url);
  }
  if (view === "list") loadReports();
  if (view === "search") { $("search-input").focus(); loadExamples(); }
  if (view !== "report") stopPolling();
}

function requestId() {
  return (crypto.randomUUID && crypto.randomUUID()) || `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw data.error || { message: "알 수 없는 오류입니다.", next_action: "다시 시도해 주세요." };
  return data;
}

function showError(el, error) {
  el.replaceChildren();
  const title = document.createElement("b");
  title.textContent = error.message || "오류가 났습니다.";
  el.append(title);
  if (error.next_action) el.append(document.createTextNode(error.next_action));
  el.hidden = false;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else node.setAttribute(k, v);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

const RUN_TEXT = { queued: "대기 중", running: "진행 중", done: "완료", failed: "실패", canceled: "취소됨", interrupted: "중단됨", partial: "부분 완료" };
const STEP_TEXT = { collecting: "DART에서 수집 중…", calculating: "계산 중…", explaining: "설명 작성 중…" };

// --- S1 리포트 목록 ---------------------------------------------------------------
async function loadReports() {
  const list = $("report-list");
  list.replaceChildren();
  try {
    const { reports } = await api("/api/reports");
    $("list-empty").hidden = reports.length > 0;
    for (const r of reports) {
      const status = r.run_status ? RUN_TEXT[r.run_status] || r.run_status : "";
      const button = el("button", { type: "button" },
        el("span", { text: `${r.corp_name} · ${r.bsns_year} 사업보고서 · ${r.fs_div_name} · ${r.mode === "analysis" ? "분석" : "학습"}` }),
        el("span", { class: "badge", text: status }));
      button.addEventListener("click", () => openReport(r.report_id));
      list.append(el("li", {}, button));
    }
  } catch (error) {
    $("list-empty").hidden = false;
    $("list-empty").textContent = error.message;
  }
}

// --- S2 회사 고르기 ---------------------------------------------------------------
$("search-input").addEventListener("input", (e) => {
  $("search-button").disabled = e.target.value.trim() === "";
  scheduleSuggest();
});

// --- 자동완성 (C-48): 입력할 때마다 상장사 후보 8곳. 초성만 입력해도 된다 ---------------------
const suggest = { timer: null, seq: 0, items: [], active: -1 };

function hideSuggest() {
  $("suggest-list").hidden = true;
  $("search-input").setAttribute("aria-expanded", "false");
  $("search-input").removeAttribute("aria-activedescendant");
  suggest.items = [];
  suggest.active = -1;
}

function scheduleSuggest() {
  clearTimeout(suggest.timer);
  const q = $("search-input").value.trim();
  if (!q) { suggest.seq++; hideSuggest(); return; }
  suggest.timer = setTimeout(() => fetchSuggest(q), 150);
}

async function fetchSuggest(q) {
  const seq = ++suggest.seq;
  try {
    const data = await api(`/api/companies?q=${encodeURIComponent(q)}&limit=8`);
    if (seq === suggest.seq) renderSuggest(data.candidates);
  } catch {
    hideSuggest();
  }
}

function renderSuggest(candidates) {
  const list = $("suggest-list");
  suggest.items = candidates;
  suggest.active = -1;
  if (candidates.length === 0) {
    list.replaceChildren(el("li", { class: "suggest-empty", role: "option", "aria-disabled": "true", text: "일치하는 상장사가 없습니다" }));
  } else {
    list.replaceChildren(...candidates.map((c, i) => {
      const li = el("li", { id: `suggest-${i}`, role: "option", "aria-selected": "false" },
        el("strong", { text: c.corp_name }), el("span", { class: "muted", text: c.stock_code }));
      li.addEventListener("mousedown", (e) => { e.preventDefault(); pickSuggest(i); });
      return li;
    }));
  }
  list.hidden = false;
  $("search-input").setAttribute("aria-expanded", "true");
}

function moveSuggest(step) {
  if (!suggest.items.length) return;
  suggest.active = (suggest.active + step + suggest.items.length) % suggest.items.length;
  [...$("suggest-list").children].forEach((li, i) => li.setAttribute("aria-selected", String(i === suggest.active)));
  const id = `suggest-${suggest.active}`;
  $("search-input").setAttribute("aria-activedescendant", id);
  document.getElementById(id).scrollIntoView({ block: "nearest" });
}

function pickSuggest(i) {
  const c = suggest.items[i];
  if (!c) return;
  $("search-input").value = c.corp_name;
  hideSuggest();
  goToOptions({ corp_code: c.corp_code, corp_name: c.corp_name, stock_code: c.stock_code });
}

$("search-input").addEventListener("keydown", (e) => {
  if (e.isComposing) return; // 한글 조합 중에는 키를 가로채지 않는다
  if (e.key === "ArrowDown") { e.preventDefault(); if ($("suggest-list").hidden) scheduleSuggest(); else moveSuggest(1); }
  else if (e.key === "ArrowUp") { e.preventDefault(); moveSuggest(-1); }
  else if (e.key === "Escape") hideSuggest();
  else if (e.key === "Enter" && suggest.active >= 0) { e.preventDefault(); pickSuggest(suggest.active); }
});
$("search-input").addEventListener("blur", () => setTimeout(hideSuggest, 120));

$("search-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  hideSuggest();
  const q = $("search-input").value.trim();
  if (!q) return;
  $("search-error").hidden = true;
  $("to-options").disabled = true;
  state.company = null;
  const box = $("candidates");
  box.replaceChildren(el("legend", { class: "sr-only", text: "후보 회사" }));
  try {
    const data = await api(`/api/companies?q=${encodeURIComponent(q)}`);
    $("list-updated").textContent = data.list_updated_at
      ? `회사 목록 기준일 ${data.list_updated_at} · 후보 ${data.candidates.length}곳`
      : "회사 목록을 아직 받지 못했습니다. 잠시 뒤 다시 검색해 주세요.";
    if (data.candidates.length === 0) {
      showError($("search-error"), { message: "DART 고유번호 목록에 없는 이름입니다.", next_action: "다른 이름으로 검색해 주세요." });
      box.hidden = true;
      return;
    }
    for (const c of data.candidates) {
      const radio = el("input", { type: "radio", name: "company", value: c.corp_code });
      radio.addEventListener("change", () => { state.company = c; $("to-options").disabled = false; });
      box.append(el("label", {}, radio, el("span", { text: `${c.corp_name}  ·  종목코드 ${c.stock_code}` })));
    }
    box.hidden = false;
  } catch (error) {
    showError($("search-error"), error);
  }
});

function goToOptions(company, suggest = null, hint = null) {
  state.company = company;
  $("options-title").textContent = `${company.corp_name} · 조건 고르기`;
  $("options-error").hidden = true;
  $("options-hint").hidden = !hint;
  $("options-hint").textContent = hint || "";
  if (suggest) {
    const form = $("options-form");
    const pick = (name, value) => { const input = form.querySelector(`input[name=${name}][value=${value}]`); if (input) input.checked = true; };
    pick("mode", suggest.mode);
    pick("fs_div", suggest.fs_div);
    if ([...$("year").options].some((o) => o.value === suggest.bsns_year)) $("year").value = suggest.bsns_year;
  }
  show("options");
}

$("to-options").addEventListener("click", () => {
  if (state.company) goToOptions(state.company);
});

// --- 학습 예시와 최근 본 회사 (C-46) ------------------------------------------------
async function loadExamples() {
  let data;
  try { data = await api("/api/examples"); } catch { return; }
  const company = (c) => ({ corp_code: c.corp_code, corp_name: c.corp_name, stock_code: c.stock_code });
  $("recent-box").hidden = data.recent.length === 0;
  $("recent-list").replaceChildren(...data.recent.map((c) => {
    const chip = el("button", { type: "button", class: "chip", text: `${c.corp_name} · ${c.stock_code}` });
    chip.addEventListener("click", () => goToOptions(company(c)));
    return chip;
  }));
  $("examples-box").hidden = data.examples.length === 0;
  $("examples-note").textContent = data.note;
  $("examples-list").replaceChildren(...data.examples.map((ex) => {
    const button = el("button", { type: "button", class: "example" },
      el("strong", { text: `${ex.corp_name} · ${ex.lesson}` }),
      el("span", { class: "muted", text: ex.detail }));
    button.addEventListener("click", () => goToOptions(company(ex), ex.suggest, `학습 예시: ${ex.lesson} — ${ex.detail}`));
    return el("li", {}, button);
  }));
}

// --- S3 조건 고르기 ---------------------------------------------------------------
(function fillYears() {
  const select = $("year");
  const latest = new Date().getFullYear() - 1; // 가장 최근 사업보고서
  for (let y = latest; y >= Math.max(2015, latest - 9); y--) select.append(el("option", { value: String(y), text: `${y}년` }));
})();

$("start").addEventListener("click", async () => {
  const button = $("start");
  button.disabled = true;
  $("options-error").hidden = true;
  try {
    const form = $("options-form");
    const data = await api("/api/reports", {
      method: "POST",
      body: {
        corp_code: state.company.corp_code,
        bsns_year: $("year").value,
        reprt_code: "11011",
        fs_div: form.querySelector("input[name=fs_div]:checked").value,
        level: form.querySelector("input[name=level]:checked").value,
        mode: form.querySelector("input[name=mode]:checked").value,
        request_id: requestId(),
      },
    });
    openReport(data.report_id);
  } catch (error) {
    showError($("options-error"), error);
  } finally {
    button.disabled = false;
  }
});

// --- S4 준비 중 / S5 리포트 ---------------------------------------------------------
function stopPolling() {
  if (state.pollTimer) clearTimeout(state.pollTimer);
  state.pollTimer = null;
}

async function openReport(reportId, { fromHistory = false, replace = false } = {}) {
  state.reportId = reportId;
  // 주소를 복사해 다시 열 수 있게 하고(F-33), 방문 기록에도 남긴다(C-69)
  if (!fromHistory) {
    const url = `/?report=${reportId}`;
    if (replace || (history.state && history.state.view === "report" && history.state.reportId === reportId)) {
      history.replaceState({ view: "report", reportId, depth: depth() }, "", url);
    } else history.pushState({ view: "report", reportId, depth: depth() + 1 }, "", url);
  }
  show("report", { fromHistory: true });
  $("report-body").hidden = true;
  $("analysis-body").hidden = true;
  $("report-error").hidden = true;
  await poll();
}

async function poll() {
  stopPolling();
  let data;
  try {
    data = await api(`/api/reports/${state.reportId}`);
  } catch (error) {
    showError($("report-error"), error);
    return;
  }
  const run = data.run;
  state.runId = run && run.run_id;
  const working = run && (run.status === "queued" || run.status === "running");
  $("report-progress").hidden = !working;
  $("progress-text").textContent = working ? (STEP_TEXT[run.step] || "준비 중…") : "";
  if (run && run.error) showError($("report-error"), run.error);
  else $("report-error").hidden = true;
  if (run && run.status === "interrupted") {
    showError($("report-error"), { message: "서버가 꺼져 작업이 중단되었습니다.", next_action: "다시 가져오기를 눌러 주세요." });
  }
  $("refresh").hidden = working;
  if (data.mode === "analysis") {
    if (data.sections) renderAnalysis(data);
  } else if (data.header.display_unit) renderReport(data);
  const ready = !working && (data.sections || (data.cards && data.cards.length));
  if (ready) renderAsk(data); else $("ask-panel").hidden = true;
  if (working) state.pollTimer = setTimeout(poll, 1000);
}

function renderReport(data) {
  const h = data.header;
  $("report-title").textContent = `${h.corp_name} · ${h.bsns_year} ${h.report_name} · ${h.fs_div_name}`;
  const meta = $("report-meta");
  meta.replaceChildren(
    document.createTextNode(`수집 ${new Date(h.fetched_at).toLocaleString("ko-KR")} · 접수번호 ${h.rcept_no} `),
    el("a", { href: h.source_url, target: "_blank", rel: "noopener", text: "원문 보기" }),
  );
  $("report-unit").textContent = `단위: ${h.display_unit.name} (${h.display_unit.note})`;

  const p = h.periods || {};
  const table = $("accounts-table");
  table.replaceChildren(el("thead", {}, el("tr", {},
    el("th", { text: "계정" }),
    el("th", { text: `당기 ${p.current || ""}` }),
    el("th", { text: `전기 ${p.prior || ""}` }),
    el("th", { text: `전전기 ${p.prior2 || ""}` }))));
  const tbody = el("tbody");
  for (const a of data.accounts) {
    const name = el("td", {}, document.createTextNode(a.label));
    if (a.matched_by === "name") name.append(el("small", { text: " (이름으로 찾음)" }));
    tbody.append(el("tr", {}, name, ...["current", "prior", "prior2"].map((k) => el("td", { text: a.amounts[k] ? a.amounts[k].display : "-" }))));
  }
  table.append(tbody);

  const cards = $("cards");
  cards.replaceChildren();
  let group = null;
  for (const c of data.cards) {
    if (c.group !== group) { group = c.group; cards.append(el("p", { class: "group-title", text: group })); }
    cards.append(renderCard(c));
  }
  if (data.cards.length === 0 && data.status === "failed") {
    cards.append(el("p", { class: "muted", text: "비율을 계산하지 못했습니다. 위의 안내를 확인해 주세요." }));
  }
  $("report-body").hidden = false;
}

function renderCard(c) {
  const title = el("h3", {}, el("span", { text: c.name }));
  const card = el("article", { class: "card", id: `learn-${c.ratio_key}` }, title, el("div", { class: "formula muted", text: `산식  ${c.formula_text}` }));
  if (c.unavailable) {
    card.append(el("div", { class: "unavailable", text: c.unavailable.message }));
    if (c.learn) card.append(learnBox(c.learn));
    return card;
  }
  if (!c.value) {
    card.append(el("div", { class: "muted", text: "값은 직접 계산해 본 뒤에 열립니다." }));
    if (c.learn) card.append(learnBox(c.learn));
    return card;
  }
  title.append(el("span", { class: "value" }, document.createTextNode(c.value.display),
    c.prior_value ? el("span", { class: "prior", text: `전기 ${c.prior_value.display}` }) : null));
  card.append(el("div", { class: "subst", text: c.substitution }));
  const copy = el("button", { type: "button", text: "복사" });
  copy.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(c.fact_sentence); copy.textContent = "복사됨"; }
    catch { copy.textContent = "직접 선택해 복사해 주세요"; }
  });
  card.append(el("div", { class: "fact" }, el("p", { text: c.fact_sentence }), copy));
  if (c.learn) card.append(learnBox(c.learn));
  return card;
}

/** 자세히 알아보기(C-74): 뜻 → 쉬운 해석 → 분자·분모 → 이번 변화 → 주의할 점 → 다음 지표. 문장과 막대 길이는 모두 서버가 준다. */
function learnBox(L) {
  const body = el("div", { class: "learn-body", hidden: "" });
  const toggle = el("button", { type: "button", class: "learn-toggle", "aria-expanded": "false", text: "자세히 알아보기 ▾" });
  toggle.addEventListener("click", () => {
    body.hidden = !body.hidden;
    toggle.setAttribute("aria-expanded", String(!body.hidden));
    toggle.textContent = body.hidden ? "자세히 알아보기 ▾" : "접기 ▴";
  });
  const section = (no, title, ...children) => el("section", { class: "learn-step" },
    el("h4", {}, el("span", { class: "learn-no", text: String(no) }), document.createTextNode(title)), ...children);
  let no = 1;
  body.append(section(no++, "이 지표는 무엇인가요?", el("p", { text: L.meaning })));
  if (L.plain) body.append(section(no++, "쉽게 이해하기", el("p", { class: "learn-plain", text: L.plain })));
  if (L.parts) {
    const part = (p, role) => el("div", { class: "learn-part" },
      el("span", { class: "learn-role", text: role }), el("strong", { text: p.name }),
      el("span", { class: "learn-amount", text: `${p.display} ${p.unit}` }), el("span", { class: "muted", text: `(${p.readable})` }),
      el("p", { class: "learn-about", text: p.about }));
    const frac = el("div", { class: "learn-frac" }, part(L.parts.numerator, "분자"), el("div", { class: "learn-div", text: "÷" }), part(L.parts.denominator, "분모"));
    const kids = [frac];
    if (L.parts.bars) {
      const bars = el("div", { class: "learn-bars", role: "img", "aria-label": L.parts.bars.labels.map((t, i) => `${t} ${L.parts.bars.amounts[i]}`).join(", ") });
      L.parts.bars.labels.forEach((label, i) => {
        const fill = el("span", { class: `learn-fill b${i}` });
        fill.style.width = `${L.parts.bars.widths[i]}%`;
        bars.append(el("div", { class: "learn-bar" }, el("span", { class: "learn-bar-label", text: label }),
          el("span", { class: "learn-track" }, fill), el("span", { class: "learn-bar-amount", text: L.parts.bars.amounts[i] })));
      });
      kids.push(bars);
    }
    body.append(section(no++, "계산 원리", el("p", { class: "muted", text: `산식  ${L.formula}` }), ...kids));
  }
  if (L.change) {
    const kids = [el("p", { class: "learn-headline", text: L.change.headline })];
    if (L.change.steps.length) {
      kids.push(el("table", { class: "learn-table" },
        el("thead", {}, el("tr", {}, ...["", "항목", "전기", "당기", "변화율"].map((t) => el("th", { text: t })))),
        el("tbody", {}, ...L.change.steps.map((s) => el("tr", {},
          el("td", { class: "muted", text: s.role }), el("td", { text: s.name }), el("td", { text: s.before }), el("td", { text: s.after }),
          el("td", { class: s.direction || "", text: s.change || "-" }))))));
    }
    if (L.change.point) kids.push(el("p", { class: "learn-point", text: L.change.point }));
    kids.push(el("p", { class: "muted learn-note", text: "숫자 사이의 관계만 적었습니다. 금액이 변한 사업상 이유는 사업보고서 \"II. 사업의 내용\"과 경영진단 의견에서 확인하세요." }));
    body.append(section(no++, "이번 변화 쪼개 보기", ...kids));
  }
  if (L.cautions.length) body.append(section(no++, "볼 때 주의할 점", el("ul", {}, ...L.cautions.map((t) => el("li", { text: t })))));
  body.append(section(no++, "다음에 볼 지표", el("ul", { class: "learn-next" }, ...L.next.map((n) => {
    const go = el("a", { href: `#learn-${n.ratio_key}`, text: n.name });
    go.addEventListener("click", () => {
      const box = document.querySelector(`#learn-${n.ratio_key} .learn-body`);
      if (box && box.hidden) box.parentElement.querySelector(".learn-toggle").click();
    });
    return el("li", {}, go, document.createTextNode(` · ${n.why}`));
  }))));
  return el("div", { class: "learn" }, toggle, body);
}

$("cancel-run").addEventListener("click", async () => {
  if (!state.runId) return;
  try { await api(`/api/runs/${state.runId}/cancel`, { method: "POST" }); } catch (error) { showError($("report-error"), error); }
  poll();
});

$("refresh").addEventListener("click", async () => {
  try {
    await api(`/api/reports/${state.reportId}/refresh`, { method: "POST", body: { request_id: requestId() } });
    poll();
  } catch (error) {
    showError($("report-error"), error);
  }
});

// --- 공통 이동 --------------------------------------------------------------------
document.addEventListener("click", (e) => {
  const target = e.target.closest("[data-go]");
  if (target) {
    e.preventDefault();
    show(target.dataset.go);
    return;
  }
  // 같은 화면 안의 바로가기(#구역)는 방문 기록을 새로 쌓지 않는다(C-73). 쌓으면 그 기록에는 화면 정보가 없어서
  // "← 이전"이나 브라우저 뒤로 가기를 누를 때 목록으로 가 버렸다
  const link = e.target.closest('a[href^="#"]');
  if (!link || e.ctrlKey || e.metaKey || e.shiftKey) return;
  const hash = link.getAttribute("href");
  const dest = hash.length > 1 && document.getElementById(decodeURIComponent(hash.slice(1)));
  if (!dest) return;
  e.preventDefault();
  dest.scrollIntoView({ block: "start" });
  history.replaceState(history.state, "", `${location.pathname}${location.search}${hash}`);
});

// 색 테마(C-63): 밝은 테마가 기본이고, 고른 테마는 이 브라우저에 기억한다
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const button = $("theme-toggle");
  button.textContent = theme === "dark" ? "라이트 모드" : "다크 모드";
  button.setAttribute("aria-pressed", String(theme === "dark"));
  try { localStorage.setItem("ratios.theme", theme); } catch { /* 저장이 막혀도 화면은 바뀐다 */ }
}
applyTheme(document.documentElement.dataset.theme === "dark" ? "dark" : "light");
$("theme-toggle").addEventListener("click", () => applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));

/** 이 사이트 안에서 몇 단계 들어왔는지. 0이면 더 돌아갈 화면이 없다(뒤로가기를 누르면 사이트를 떠난다). */
function depth() {
  return (history.state && history.state.depth) || 0;
}

window.addEventListener("popstate", (e) => {
  const s = e.state;
  const inUrl = Number(new URLSearchParams(location.search).get("report"));
  if (!s && inUrl > 0) return; // 화면 정보 없는 기록(예전에 쌓인 #구역 기록)은 지금 리포트에 그대로 둔다
  if (s && s.view === "report" && s.reportId) openReport(s.reportId, { fromHistory: true });
  else if (s && s.view && s.view !== "report" && (s.view !== "options" || state.company)) show(s.view, { fromHistory: true });
  else show("list", { fromHistory: true });
});
// "← 이전": 이 사이트 안에서 온 기록이 있으면 그 화면으로, 없으면 목록으로
$("go-back").addEventListener("click", () => {
  if (depth() > 0) history.back(); else show("list");
});

const linked = Number(new URLSearchParams(location.search).get("report"));
if (linked > 0) {
  history.replaceState({ view: "list", depth: 0 }, "", "/"); // 주소로 바로 열어도 뒤로가기가 목록으로 가게 목록 기록을 먼저 둔다
  openReport(linked);
} else {
  history.replaceState({ view: "list", depth: 0 }, "", "/");
  show("list", { fromHistory: true });
}
