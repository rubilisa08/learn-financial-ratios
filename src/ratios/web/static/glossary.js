// 용어 사전과 본문 용어 설명 (C-61). 정의는 서버의 /api/glossary에서만 가져온다. 화면에서 정의를 새로 쓰지 않는다.
"use strict";

const glossary = { data: null, loading: null, byName: new Map(), pattern: null };
const CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ";
// 용어 표시를 하지 않는 곳: 누를 수 있는 것, 차트, 이미 용어 단추가 있는 카드 제목, 큰 숫자
const SKIP = "a, button, input, textarea, select, svg, script, style, .gterm, .terms, .term-wrap, .metric > h3, .detail-value, .kpi strong, .hero h1, .rpt-title, .gpop, .gdrawer";
const SCOPE = ".rpt-head, .analysis-section, .table-wrap";
const BLOCK = "p, li, td, th, dd, dt, figcaption, h2, h3, h4, .kpi-label, .step-items, .tl-title, .tl-point";

function choseongOf(text) {
  return [...(text || "")].map((ch) => {
    const code = ch.charCodeAt(0);
    return code >= 0xac00 && code <= 0xd7a3 ? CHO[Math.floor((code - 0xac00) / 588)] : ch;
  }).join("");
}

async function loadGlossary() {
  if (glossary.data) return glossary.data;
  if (!glossary.loading) {
    glossary.loading = api("/api/glossary").then((data) => {
      glossary.data = data;
      const names = [];
      for (const t of data.terms) {
        for (const n of [t.term, ...t.aliases]) { glossary.byName.set(n, t); names.push(n); }
      }
      // 긴 이름부터 찾는다: "영업이익률"이 "영업이익"보다 먼저 맞아야 한다
      names.sort((a, b) => b.length - a.length);
      glossary.pattern = new RegExp(names.map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"), "g");
      return data;
    }).catch((error) => { glossary.loading = null; throw error; });
  }
  return glossary.loading;
}

// --- 본문 용어 표시 ------------------------------------------------------------------

/** root 안의 문장에서 용어를 찾아 누를 수 있게 한다. 같은 문단에서는 처음 한 번만 표시한다. */
async function linkTerms(root) {
  if (!root) return;
  try { await loadGlossary(); } catch { return; }
  const seen = new WeakMap();
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (node) => (node.nodeValue.trim() && !node.parentElement.closest(SKIP) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT),
  });
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  for (const node of nodes) {
    // 같은 용어는 구역(보고서 머리, 분석 구역)마다 처음 한 번만 표시한다(C-71). 밑줄이 많으면 글이 어수선해진다
    const block = node.parentElement.closest(SCOPE) || node.parentElement.closest(BLOCK) || node.parentElement;
    const used = seen.get(block) || new Set();
    seen.set(block, used);
    const text = node.nodeValue;
    glossary.pattern.lastIndex = 0;
    let match, last = 0;
    const parts = [];
    while ((match = glossary.pattern.exec(text))) {
      const term = glossary.byName.get(match[0]);
      if (used.has(term.term)) continue;
      used.add(term.term);
      parts.push(document.createTextNode(text.slice(last, match.index)));
      const mark = el("button", { type: "button", class: "gterm", "data-term": term.term, "aria-expanded": "false",
        "aria-label": `${match[0]} 뜻 보기`, text: match[0] });
      parts.push(mark);
      last = match.index + match[0].length;
    }
    if (!parts.length) continue;
    parts.push(document.createTextNode(text.slice(last)));
    node.replaceWith(...parts);
  }
}

// --- 설명 창 ------------------------------------------------------------------------

function level() {
  return (typeof view !== "undefined" && view.data && view.data.header.level) || "basic";
}

function companyValue(term) {
  if (!term.metric || typeof view === "undefined" || !view.data || $("analysis-body").hidden) return null;
  const card = findCard(view.data, term.metric);
  if (!card || !card.value) return null;
  return { card, text: `${view.data.header.corp_name} ${card.year}년: ${card.value.readable ?? card.value.display}` };
}

function termBody(term, { inDrawer = false } = {}) {
  const box = el("div", { class: "gbody" });
  const easyFirst = level() !== "intermediate";
  box.append(el("p", { class: "g-main", text: easyFirst ? term.basic : term.intermediate }));
  const other = el("p", { class: "g-other", hidden: "", text: easyFirst ? term.intermediate : term.basic });
  const toggle = el("button", { type: "button", class: "g-link", text: easyFirst ? "회계 정의 보기" : "쉬운 뜻 보기" });
  toggle.addEventListener("click", (e) => { e.stopPropagation(); other.hidden = !other.hidden; toggle.textContent = other.hidden ? (easyFirst ? "회계 정의 보기" : "쉬운 뜻 보기") : "접기"; });
  if (term.basic !== term.intermediate) box.append(toggle, other);
  if (term.formula && term.formula.includes("÷")) box.append(el("p", { class: "g-formula" }, el("span", { text: "산식 " }), document.createTextNode(term.formula)));
  const value = companyValue(term);
  if (value) {
    const go = el("button", { type: "button", class: "g-link", text: "카드로 가기 →" });
    go.addEventListener("click", (e) => {
      e.stopPropagation();
      closeGlossaryPop();
      closeDrawer();
      const target = document.getElementById(`metric-${term.metric}`);
      const more = target && target.parentElement.hidden ? target.parentElement.previousElementSibling : null;
      if (more && more.classList.contains("more")) more.click(); // 접혀 있는 "지표 더 보기" 안이면 먼저 연다
      target?.scrollIntoView({ behavior: "smooth", block: "center" });
    });
    box.append(el("p", { class: "g-value" }, el("strong", { text: value.text }), document.createTextNode(" "), go));
  }
  if (term.caution) box.append(el("p", { class: "g-caution", text: `읽을 때 주의: ${term.caution}` }));
  if (term.source) {
    box.append(el("p", { class: "g-source" }, document.createTextNode("뜻을 대조한 출처: "),
      el("a", { href: term.source.url, target: "_blank", rel: "noopener", text: `${term.source.name} '${term.source.entry}'` })));
  }
  if (!term.reviewed) box.append(el("p", { class: "g-draft", text: "초안 · 검토 전 정의" }));
  if (!inDrawer) {
    const open = el("button", { type: "button", class: "g-link", text: "용어 사전에서 보기" });
    open.addEventListener("click", (e) => { e.stopPropagation(); closeGlossaryPop(); openDrawer(term.term); });
    box.append(open);
  }
  return box;
}

let popFor = null;

function closeGlossaryPop() {
  document.querySelector(".gpop")?.remove();
  if (popFor) popFor.setAttribute("aria-expanded", "false");
  popFor = null;
}

function openGlossaryPop(button) {
  const term = glossary.byName.get(button.dataset.term);
  if (!term) return;
  const same = popFor === button;
  closeGlossaryPop();
  if (same) return; // 다시 누르면 닫는다
  const pop = el("div", { class: "gpop", role: "dialog", "aria-label": `${term.term} 설명` });
  pop.append(el("div", { class: "g-head" }, el("strong", { text: term.term }), el("span", { class: "g-cat", text: term.category })));
  pop.append(termBody(term));
  pop.addEventListener("click", (e) => e.stopPropagation());
  document.body.append(pop);
  const r = button.getBoundingClientRect();
  const width = Math.min(340, window.innerWidth - 24);
  pop.style.width = `${width}px`;
  pop.style.left = `${Math.max(12, Math.min(r.left + window.scrollX, window.scrollX + window.innerWidth - width - 12))}px`;
  const below = r.bottom + 8 + pop.offsetHeight < window.innerHeight;
  pop.style.top = `${(below ? r.bottom + 8 : Math.max(8, r.top - pop.offsetHeight - 8)) + window.scrollY}px`;
  button.setAttribute("aria-expanded", "true");
  popFor = button;
}

document.addEventListener("click", (e) => {
  const button = e.target.closest(".gterm");
  if (button) { e.preventDefault(); e.stopPropagation(); openGlossaryPop(button); return; }
  if (!e.target.closest(".gpop")) closeGlossaryPop();
});

// --- 용어 사전 서랍 -------------------------------------------------------------------

let drawer = null;

function closeDrawer() {
  if (!drawer) return;
  drawer.root.hidden = true;
  drawer.opener?.focus();
}

async function openDrawer(focusTerm) {
  let data;
  try { data = await loadGlossary(); } catch (error) { alert(error.message || "용어 사전을 불러오지 못했습니다."); return; }
  if (!drawer) drawer = buildDrawer(data);
  drawer.opener = document.activeElement;
  drawer.root.hidden = false;
  drawer.search.value = "";
  drawer.category = "전체";
  drawer.draw(focusTerm);
  if (!focusTerm) drawer.search.focus();
}

function buildDrawer(data) {
  const search = el("input", { type: "search", class: "g-search", placeholder: "용어 검색 (예: 부채비율, ㅂㅊㅂㅇ)", "aria-label": "용어 검색" });
  const cats = el("div", { class: "g-cats", role: "group", "aria-label": "분류" });
  const list = el("div", { class: "g-list" });
  const count = el("p", { class: "muted g-count" });
  const close = el("button", { type: "button", class: "g-close", "aria-label": "용어 사전 닫기", text: "✕" });
  const panel = el("aside", { class: "gdrawer", role: "dialog", "aria-modal": "true", "aria-label": "용어 사전" },
    el("div", { class: "g-top" }, el("h2", { text: "용어 사전" }), close), search, cats, count, list,
    el("p", { class: "muted g-note", text: `${data.note} 학습용이며 투자 판단 자료가 아님.` }));
  const shade = el("div", { class: "g-shade" });
  const root = el("div", { class: "g-root", hidden: "" }, shade, panel);
  document.body.append(root);
  const state_ = { root, search, category: "전체" };

  const matches = (t, q) => {
    if (!q) return true;
    const isCho = [...q].every((ch) => CHO.includes(ch) || ch === " ");
    const names = [t.term, ...t.aliases];
    if (isCho) return names.some((n) => choseongOf(n).replace(/\s/g, "").includes(q.replace(/\s/g, "")));
    const lower = q.toLowerCase();
    return names.some((n) => n.toLowerCase().includes(lower)) || t.basic.includes(q);
  };

  state_.draw = (focusTerm) => {
    cats.replaceChildren(...["전체", ...data.categories].map((c) => {
      const b = el("button", { type: "button", "aria-pressed": String(state_.category === c), text: c });
      b.addEventListener("click", () => { state_.category = c; state_.draw(); });
      return b;
    }));
    const q = search.value.trim();
    const items = data.terms.filter((t) => (state_.category === "전체" || t.category === state_.category) && matches(t, q));
    count.textContent = `${items.length}개 용어`;
    list.replaceChildren(...items.map((t) => {
      const item = el("details", { class: "g-item", id: `g-${t.term}` });
      item.append(el("summary", {}, el("strong", { text: t.term }), el("span", { class: "g-cat", text: t.category }),
        t.aliases.length ? el("span", { class: "muted g-alias", text: t.aliases.join(", ") }) : null));
      item.addEventListener("toggle", () => { if (item.open && !item.querySelector(".gbody")) item.append(termBody(t, { inDrawer: true })); });
      return item;
    }));
    if (!items.length) list.append(el("p", { class: "muted", text: "찾는 용어가 없습니다. 다른 말로 찾아 보세요." }));
    if (focusTerm) {
      const target = document.getElementById(`g-${focusTerm}`);
      if (target) { target.open = true; target.scrollIntoView({ block: "start" }); target.querySelector("summary").focus(); }
    }
  };
  search.addEventListener("input", () => state_.draw());
  close.addEventListener("click", closeDrawer);
  shade.addEventListener("click", closeDrawer);
  return state_;
}

document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (document.querySelector(".gpop")) { const b = popFor; closeGlossaryPop(); b?.focus(); return; }
  if (drawer && !drawer.root.hidden) closeDrawer();
});
document.getElementById("open-glossary")?.addEventListener("click", () => openDrawer());
