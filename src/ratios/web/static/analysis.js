// 분석 모드 화면 (docs/07, D-18, D-19). 숫자와 문장은 서버가 만든 것을 그대로 보여 주고, 차트는 서버가 준 좌표용 수로 그리기만 한다.
"use strict";

const SVG_NS = "http://www.w3.org/2000/svg";
const PALETTE = ["--c1", "--c2", "--c3", "--c4"];
const UNIT_KEY = "ratios.unitMode";
const view = { unitMode: readUnitMode(), data: null };

function readUnitMode() {
  try { return localStorage.getItem(UNIT_KEY) === "exact" ? "exact" : "readable"; } catch { return "readable"; }
}

function saveUnitMode(mode) {
  try { localStorage.setItem(UNIT_KEY, mode); } catch { /* 저장이 막혀 있어도 화면은 동작한다 */ }
}

function svg(tag, attrs = {}, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  node.append(...children.filter(Boolean));
  return node;
}

function svgTitle(text) {
  const t = document.createElementNS(SVG_NS, "title");
  t.textContent = text;
  return t;
}

// --- 차트 ---------------------------------------------------------------------------

function niceTicks(min, max, count = 4) {
  if (min === max) { min -= 1; max += 1; }
  const raw = (max - min) / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
  const ticks = [Number((Math.floor(min / step) * step).toPrecision(12))];
  while (ticks[ticks.length - 1] < max) ticks.push(Number((ticks[ticks.length - 1] + step).toPrecision(12)));
  return ticks; // 마지막 눈금은 항상 최댓값 이상이라 막대가 잘리지 않는다
}

/**
 * series: [{name, kind: "bar" | "line", points: [{year, plot, readable, label}]}]
 * unit: {name: 축 단위(예: "조원", "%"), suffix: 눈금 뒤 글자(예: "조", "%")}
 */
function chart(title, years, series, unit) {
  const W = 640, H = 260, left = 64, right = 16, top = 16, bottom = 36;
  const values = series.flatMap((s) => s.points.map((p) => (p.plot === null ? null : Number(p.plot)))).filter((v) => v !== null);
  const figure = el("figure", { class: "chart" });
  figure.append(el("figcaption", { text: `${title} (단위: ${unit.name})` }));
  if (values.length === 0) {
    figure.append(el("p", { class: "muted", text: "그릴 수 있는 값이 없습니다." }));
    return figure;
  }
  const ticks = niceTicks(Math.min(0, ...values), Math.max(0, ...values));
  const lo = ticks[0], hi = ticks[ticks.length - 1];
  const y = (v) => top + (H - top - bottom) * (1 - (v - lo) / (hi - lo));
  const slot = (W - left - right) / years.length;
  const x = (i) => left + slot * i + slot / 2;
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": title });

  for (const t of ticks) {
    root.append(svg("line", { x1: left, x2: W - right, y1: y(t), y2: y(t), class: t === 0 ? "axis zero" : "axis" }));
    const label = svg("text", { x: left - 8, y: y(t) + 4, class: "tick", "text-anchor": "end" });
    label.textContent = `${t.toLocaleString("ko-KR")}${unit.suffix}`;
    root.append(label);
  }
  years.forEach((yr, i) => {
    const label = svg("text", { x: x(i), y: H - 12, class: "tick", "text-anchor": "middle" });
    label.textContent = `${yr}`;
    root.append(label);
  });

  const bars = series.filter((s) => s.kind === "bar");
  const barWidth = Math.min(36, (slot * 0.7) / Math.max(1, bars.length));
  bars.forEach((s, bi) => {
    const color = `var(${PALETTE[series.indexOf(s) % PALETTE.length]})`;
    s.points.forEach((p) => {
      const i = years.indexOf(p.year);
      if (i < 0) return;
      const cx = x(i) - (barWidth * bars.length) / 2 + barWidth * bi;
      if (p.plot === null) {
        const mark = svg("text", { x: cx + barWidth / 2, y: y(0) - 4, class: "na", "text-anchor": "middle" }, svgTitle(`${s.name} ${p.year}: ${p.label}`));
        mark.append(document.createTextNode("–"));
        root.append(mark);
        return;
      }
      const v = Number(p.plot);
      root.append(svg("rect", {
        x: cx, width: barWidth - 2, y: Math.min(y(v), y(0)), height: Math.max(1, Math.abs(y(v) - y(0))),
        fill: color, rx: 2,
      }, svgTitle(`${s.name} ${p.year}년: ${p.readable}`)));
    });
  });

  series.filter((s) => s.kind === "line").forEach((s) => {
    const color = `var(${PALETTE[series.indexOf(s) % PALETTE.length]})`;
    let path = "";
    let pen = false;
    s.points.forEach((p) => {
      const i = years.indexOf(p.year);
      if (i < 0 || p.plot === null) { pen = false; return; }
      path += `${pen ? "L" : "M"}${x(i)},${y(Number(p.plot))} `;
      pen = true;
    });
    if (path) root.append(svg("path", { d: path, fill: "none", stroke: color, "stroke-width": 2.5 }));
    s.points.forEach((p) => {
      const i = years.indexOf(p.year);
      if (i < 0 || p.plot === null) return;
      root.append(svg("circle", { cx: x(i), cy: y(Number(p.plot)), r: 4, fill: color }, svgTitle(`${s.name} ${p.year}년: ${p.readable}`)));
    });
  });

  const wrap = el("div", { class: "chart-scroll" });
  wrap.append(root);
  figure.append(wrap);
  const legend = el("ul", { class: "legend" });
  series.forEach((s, i) => {
    const item = el("li", {}, el("span", { class: `swatch ${s.kind}` }), document.createTextNode(s.name));
    item.firstChild.style.background = `var(${PALETTE[i % PALETTE.length]})`;
    legend.append(item);
  });
  figure.append(legend);
  return figure;
}

// --- 카드 ---------------------------------------------------------------------------

function termButtons(terms) {
  const box = el("span", { class: "terms" });
  for (const t of terms) {
    const pop = el("span", { class: "term-pop", role: "tooltip", text: t.definition });
    const button = el("button", { type: "button", class: "term", "aria-expanded": "false", text: t.term });
    const wrap = el("span", { class: "term-wrap" }, button, pop);
    button.addEventListener("click", (e) => {
      e.stopPropagation();
      const open = !wrap.classList.contains("open");
      closeTerms();
      if (open) {
        wrap.classList.add("open");
        button.setAttribute("aria-expanded", "true");
      }
    });
    box.append(wrap);
  }
  return box;
}

/** 열린 용어 설명을 모두 닫는다. 다른 용어를 열거나, 바깥을 누르거나, Esc를 누를 때. */
function closeTerms() {
  document.querySelectorAll(".term-wrap.open").forEach((w) => {
    w.classList.remove("open");
    w.querySelector(".term").setAttribute("aria-expanded", "false");
  });
}
document.addEventListener("click", (e) => { if (!e.target.closest(".term-wrap")) closeTerms(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeTerms(); });

const ARROWS = { up: "▲", down: "▼", flat: "→" };

/** 금액 표시: 읽기 쉬운 단위(기본) 또는 원문 단위. 둘 다 서버가 만든 문자열이다. */
function amountText(readable, exact, unitName, isWon) {
  if (!isWon) return readable ?? exact;
  return view.unitMode === "exact" ? `${exact}${unitName}` : readable;
}

function changeText(change, unitName, isWon) {
  if (change.label && !change.absolute && !change.points) return change.label;
  const arrow = change.direction ? `${ARROWS[change.direction]} ` : "";
  if (change.points) return `전년 대비 ${arrow}${change.points}`;
  let text = `전년 대비 ${arrow}${amountText(change.absolute_readable, change.absolute, unitName, isWon)}`;
  text += change.percent ? ` (${change.percent})` : change.label ? ` (${change.label})` : "";
  return text;
}

function metricCard(card, unitName) {
  const isWon = card.unit === "won";
  const article = el("article", { class: "card metric", id: `metric-${card.metric_key}` });
  article.append(el("h3", {}, el("span", { text: card.name }), termButtons(card.terms)));

  const valueLine = el("p", { class: "metric-value" });
  if (card.value) {
    valueLine.append(el("strong", { text: amountText(card.value.readable, card.value.display, unitName, isWon) }));
  } else {
    valueLine.append(el("strong", { class: "na-text", text: card.label }));
  }
  valueLine.append(el("span", { class: "period", text: `${card.year}년` }));
  article.append(valueLine);
  if (card.value && isWon && view.unitMode === "readable") {
    article.append(el("p", { class: "exact muted", text: `= ${card.value.display}${unitName} (원문 단위)` }));
  }
  if (card.value) article.append(el("p", { class: `change ${card.change.direction || ""}`, text: changeText(card.change, unitName, isWon) }));
  if (card.plain) article.append(el("p", { class: "plain", text: card.plain }));
  if (card.rank) article.append(el("p", { class: "rank muted", text: card.rank }));

  article.append(el("p", { class: "analogy", text: card.explanation.analogy }));
  article.append(el("p", { class: "meaning muted", text: card.explanation.meaning }));

  const details = el("details", { class: "basis" });
  details.append(el("summary", { text: "산식과 근거" }));
  const dl = el("dl");
  const row = (k, v) => { if (v) dl.append(el("dt", { text: k }), el("dd", { text: v })); };
  row("산식", card.formula);
  row("기간 기준", card.basis);
  row("대입 수치", card.substitution ? `${card.substitution} · 금액은 원문 단위(${unitName})` : null);
  if (card.missing && card.missing.length) row("없는 항목", card.missing.join(", "));
  if (card.source) {
    const dd = el("dd");
    dd.append(document.createTextNode(`${card.source.report_name}${card.source.period_name ? ` (${card.source.period_name})` : ""} · 접수번호 ${card.source.rcept_no} `));
    if (card.source.source_url) dd.append(el("a", { href: card.source.source_url, target: "_blank", rel: "noopener", text: "원문 보기" }));
    dd.append(el("br"), document.createTextNode(`원문 계정: ${card.source.accounts.join(", ")}`));
    dl.append(el("dt", { text: "출처" }), dd);
  }
  details.append(dl);
  const table = el("table", { class: "mini" });
  table.append(el("thead", {}, el("tr", {}, ...card.series.map((p) => el("th", { text: `${p.year}` })))));
  table.append(el("tbody", {}, el("tr", {}, ...card.series.map((p) => el("td", {
    text: p.readable === null ? p.label : amountText(p.readable, p.display, isWon ? "" : "", isWon),
  })))));
  details.append(el("div", { class: "table-wrap" }, table));
  article.append(details);
  return article;
}

// --- 대시보드와 재무 요약표 (C-47) ---------------------------------------------------

function findCard(data, key) {
  for (const s of data.sections) for (const c of s.cards) if (c.metric_key === key) return c;
  return null;
}

function scaleFor(values, height, pad) {
  const lo = Math.min(0, ...values), hi = Math.max(0, ...values);
  const span = hi - lo || 1;
  return (v) => pad + (height - 2 * pad) * (1 - (v - lo) / span);
}

/** 막대만 있는 작은 차트(연도 아래 표시). points: [{year, plot, readable, label}] */
function miniBars(points) {
  const W = 320, H = 150, bottom = 22;
  const values = points.filter((p) => p.plot !== null).map((p) => Number(p.plot));
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "mini-chart", role: "img", "aria-label": "연도별 막대 차트" });
  if (!values.length) return root;
  const y = scaleFor(values, H - bottom, 8);
  const slot = W / points.length;
  points.forEach((p, i) => {
    const cx = slot * i + slot / 2;
    const label = svg("text", { x: cx, y: H - 6, class: "tick", "text-anchor": "middle" });
    label.textContent = `${p.year}`;
    root.append(label);
    if (p.plot === null) return;
    const v = Number(p.plot);
    const latest = i === points.length - 1;
    root.append(svg("rect", { x: cx - 9, width: 18, rx: 9, y: Math.min(y(v), y(0)), height: Math.max(2, Math.abs(y(v) - y(0))),
      fill: latest ? "var(--c1)" : "var(--c1-soft)" }, svgTitle(`${p.year}년: ${p.readable}`)));
  });
  return root;
}

/** 선 여러 개의 작은 차트. 첫 선 아래를 옅게 칠한다. */
function miniLines(seriesList) {
  const W = 320, H = 150, bottom = 22;
  const values = seriesList.flatMap((s) => s.points.filter((p) => p.plot !== null).map((p) => Number(p.plot)));
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "mini-chart", role: "img", "aria-label": "연도별 선 차트" });
  if (!values.length) return root;
  const y = scaleFor(values, H - bottom, 10);
  const n = seriesList[0].points.length;
  const x = (i) => 16 + ((W - 32) * i) / Math.max(1, n - 1);
  seriesList[0].points.forEach((p, i) => {
    const label = svg("text", { x: x(i), y: H - 6, class: "tick", "text-anchor": "middle" });
    label.textContent = `${p.year}`;
    root.append(label);
  });
  seriesList.forEach((s, si) => {
    const color = `var(${PALETTE[si % PALETTE.length]})`;
    const pts = s.points.map((p, i) => (p.plot === null ? null : [x(i), y(Number(p.plot))])).filter(Boolean);
    if (!pts.length) return;
    if (si === 0) root.append(svg("path", { d: `M${pts[0][0]},${y(0)} ` + pts.map(([a, b]) => `L${a},${b}`).join(" ") + ` L${pts[pts.length - 1][0]},${y(0)} Z`, fill: "var(--c1-soft)", opacity: "0.6" }));
    root.append(svg("polyline", { points: pts.map(([a, b]) => `${a},${b}`).join(" "), fill: "none", stroke: color, "stroke-width": 2.5 }));
    s.points.forEach((p, i) => {
      if (p.plot === null) return;
      root.append(svg("circle", { cx: x(i), cy: y(Number(p.plot)), r: 3.5, fill: "var(--card)", stroke: color, "stroke-width": 2 }, svgTitle(`${s.name} ${p.year}년: ${p.readable}`)));
    });
  });
  return root;
}

function sparkline(points, color) {
  const W = 130, H = 44;
  const vals = points.map((p) => (p.plot === null ? null : Number(p.plot)));
  const ok = vals.filter((v) => v !== null);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "spark", "aria-hidden": "true" });
  if (ok.length < 2) return root;
  const lo = Math.min(...ok), hi = Math.max(...ok), span = hi - lo || 1;
  const pts = vals.map((v, i) => (v === null ? null : `${4 + ((W - 8) * i) / (vals.length - 1)},${4 + (H - 8) * (1 - (v - lo) / span)}`)).filter(Boolean);
  root.append(svg("polyline", { points: pts.join(" "), fill: "none", stroke: color, "stroke-width": 2, "stroke-linecap": "round" }));
  return root;
}

function renderDashboard(data) {
  const d = data.dashboard;
  const ni = d.net_income, rev = d.revenue;
  const niCard = findCard(data, "net_income");
  const panel1 = el("div", { class: "dash-panel tint-blue" },
    el("div", { class: "dash-head" },
      el("div", {}, el("span", { class: "dash-label", text: `${ni.name} · ${data.header.latest_year}년` }), el("strong", { class: "dash-big", text: ni.readable ?? ni.label })),
      el("dl", { class: "dash-minmax" },
        el("dt", { text: "최대" }), el("dd", { text: ni.max ? `${ni.max.readable} (${ni.max.year})` : "-" }),
        el("dt", { text: "최소" }), el("dd", { text: ni.min ? `${ni.min.readable} (${ni.min.year})` : "-" }))),
    miniBars(niCard.series));

  const lines = ["revenue", "operating_income", "net_income"].map((k) => { const c = findCard(data, k); return { name: c.name, points: c.series }; });
  const legend = el("ul", { class: "legend" }, ...lines.map((s, i) => {
    const li = el("li", {}, el("span", { class: "swatch line" }), document.createTextNode(s.name));
    li.firstChild.style.background = `var(${PALETTE[i]})`;
    return li;
  }));
  const panel2 = el("div", { class: "dash-panel tint-red" },
    el("div", { class: "dash-head" },
      el("div", {}, el("span", { class: "dash-label", text: `${rev.name} · ${data.header.latest_year}년` }), el("strong", { class: "dash-big", text: rev.readable ?? rev.label })),
      el("dl", { class: "dash-others" }, ...rev.others.flatMap((o) => [el("dt", { text: o.name }), el("dd", { text: o.readable ?? o.label })]))),
    legend, miniLines(lines));

  const panel3 = el("div", { class: "dash-panel ratios" }, ...d.ratios.map((r, i) => {
    const card = findCard(data, r.metric_key);
    return el("div", { class: "ratio-tile" },
      el("span", { class: "dash-label", text: r.name }),
      el("strong", { text: r.readable ?? r.label }),
      sparkline(card.series, `var(${PALETTE[i % PALETTE.length]})`));
  }));
  return el("div", { class: "dashboard" }, panel1, panel2, panel3);
}

/** 금액 칸: 짧은 값(조원·억원)을 보이고, 누르거나 마우스를 올리면 원문 단위 값을 보인다(C-49). */
function amountCell(c, compact, unit, cls) {
  const exact = c.display ? `${c.display}${unit}` : null;
  if (!compact || !c.compact) return el("td", { class: cls, text: c.display ?? c.label ?? "" });
  const td = el("td", { class: `${cls} has-exact`, tabindex: "0", title: `원문: ${exact}`, "aria-label": `${c.compact}${compact.name}, 원문 ${exact}`, text: c.compact });
  const toggle = () => {
    const showing = td.classList.toggle("show-exact");
    td.textContent = showing ? c.display : c.compact;
  };
  td.addEventListener("click", toggle);
  td.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
  return td;
}

function renderTable(data) {
  const t = data.table;
  const latestIdx = t.years.indexOf(t.latest_year);
  const compact = view.unitMode === "readable" ? t.compact_unit : null;
  const head = el("tr", {}, el("th", { class: "corner", text: `단위: ${compact ? compact.name : t.unit}` }),
    ...t.years.map((y, i) => el("th", { class: i === latestIdx ? "latest" : "", text: `${y}` })));
  const body = el("tbody");
  for (const row of t.rows) {
    body.append(el("tr", { class: `row-${row.kind}` }, el("th", { scope: "row", text: row.label }),
      ...row.cells.map((c, i) => (row.kind === "ratio"
        ? el("td", { class: i === latestIdx ? "latest" : "", text: c.display ?? c.label ?? "" })
        : amountCell(c, compact, t.unit, i === latestIdx ? "latest" : "")))));
    if (row.yoy) {
      body.append(el("tr", { class: "row-yoy" }, el("th", { scope: "row", class: "sr-only", text: `${row.label} 전년 대비` }),
        ...row.yoy.map((y, i) => el("td", { class: `${i === latestIdx ? "latest " : ""}${y.direction || ""}`,
          text: y.display ? `${y.direction === "up" ? "▲ " : y.direction === "down" ? "▼ " : ""}${y.display}` : "" }))));
    }
  }
  const box = el("section", { class: "fin-box", id: "financial-table" });
  box.append(el("div", { class: "row-between" },
    el("h2", { text: "재무 요약표" }),
    el("span", { class: "muted", text: "금액 아래 줄은 전년 대비 증감률 (▲ 증가 · ▼ 감소)" })));
  box.append(el("p", { class: "muted table-note", text: compact
    ? `${compact.note} 상단에서 "${t.unit}"을 고르면 원문 단위 표로 바뀝니다.`
    : `원문 단위(${t.unit}) 그대로입니다. 상단에서 "조·억"을 고르면 읽기 쉬운 단위로 바뀝니다.` }));
  box.append(el("div", { class: "table-wrap" }, el("table", { class: "fin" }, el("thead", {}, head), body)));
  return box;
}

// --- 화면 ---------------------------------------------------------------------------

function seriesOf(section, key, kind) {
  const card = section.cards.find((c) => c.metric_key === key);
  return { name: card.name, kind, points: card.series };
}

function factList(title, items) {
  const box = el("div", { class: "facts" });
  box.append(el("h3", { text: title }));
  if (!items.length) {
    box.append(el("p", { class: "muted", text: "해당하는 변화가 없습니다." }));
    return box;
  }
  box.append(el("ul", {}, ...items.map((t) => el("li", { text: t }))));
  return box;
}

async function switchStatements(h, fsDiv) {
  try {
    const res = await api("/api/reports", {
      method: "POST",
      body: { corp_code: h.corp_code, bsns_year: h.bsns_year, reprt_code: "11011", fs_div: fsDiv,
              level: h.level, mode: "analysis", request_id: requestId() },
    });
    openReport(res.report_id);
  } catch (error) {
    showError($("report-error"), error);
  }
}

function segmented(label, options, current, onPick) {
  const group = el("div", { class: "toggle", role: "group", "aria-label": label });
  for (const [value, text] of options) {
    const b = el("button", { type: "button", "aria-pressed": String(current === value), text });
    if (current !== value) b.addEventListener("click", () => onPick(value));
    group.append(b);
  }
  return group;
}

function metricGrid(cards, unitName, level) {
  const wrap = el("div");
  const primary = cards.filter((c) => c.primary);
  const rest = cards.filter((c) => !c.primary);
  const showAll = level === "intermediate" || primary.length === 0;
  wrap.append(el("div", { class: "metric-grid" }, ...(showAll ? cards : primary).map((c) => metricCard(c, unitName))));
  if (!showAll && rest.length) {
    const more = el("div", { class: "metric-grid", hidden: "" }, ...rest.map((c) => metricCard(c, unitName)));
    const button = el("button", { type: "button", class: "more", "aria-expanded": "false", text: `지표 더 보기 (${rest.length}개: ${rest.map((c) => c.name).join(", ")})` });
    button.addEventListener("click", () => {
      more.hidden = !more.hidden;
      button.setAttribute("aria-expanded", String(!more.hidden));
      button.textContent = more.hidden ? `지표 더 보기 (${rest.length}개: ${rest.map((c) => c.name).join(", ")})` : "지표 접기";
    });
    wrap.append(button, more);
  }
  return wrap;
}

function renderAnalysis(data) {
  view.data = data;
  const h = data.header;
  const unitName = h.display_unit.name;
  const plotUnit = { name: h.display_unit.plot_unit.name, suffix: h.display_unit.plot_unit.suffix };
  const percentUnit = { name: "%", suffix: "%" };
  const root = $("analysis-body");
  const scrollY = window.scrollY;
  root.replaceChildren();

  // 상단 고정 띠: 회사, 연결/별도, 숫자 단위, 기준 연도
  root.append(el("div", { class: "sticky-bar" },
    el("strong", { text: `${h.corp_name}${h.stock_code ? ` · ${h.stock_code}` : ""}` }),
    segmented("재무제표 기준", [["CFS", "연결"], ["OFS", "별도"]], h.fs_div, (div) => switchStatements(h, div)),
    segmented("숫자 단위", [["readable", "조·억"], ["exact", unitName]], view.unitMode, (mode) => {
      view.unitMode = mode;
      saveUnitMode(mode);
      renderAnalysis(view.data);
    }),
    el("span", { class: "badge strong", text: `기준 ${h.latest_year}년 사업보고서` })));

  const meta = el("div", { class: "report-head" });
  meta.append(el("h1", { text: `${h.corp_name} 재무 분석 · ${h.years[0]}~${h.latest_year}년 · ${h.fs_div_name}` }));
  if (h.profile) {
    const p = h.profile;
    const bits = [p.market, p.induty_code && `업종코드 ${p.induty_code}(한국표준산업분류)`, p.acc_mt && `${Number(p.acc_mt)}월 결산`,
      p.est_dt && `설립 ${p.est_dt.slice(0, 4)}.${p.est_dt.slice(4, 6)}.${p.est_dt.slice(6)}`].filter(Boolean);
    meta.append(el("p", { class: "muted", text: bits.join(" · ") }));
  }
  const src = el("p", { class: "muted" });
  src.append(document.createTextNode("출처: "));
  h.sources.forEach((s, i) => {
    if (i) src.append(document.createTextNode(" · "));
    src.append(el("a", { href: s.source_url, target: "_blank", rel: "noopener", text: `${s.report_name}(접수번호 ${s.rcept_no})` }));
  });
  meta.append(src);
  meta.append(el("p", { class: "muted", text: view.unitMode === "readable"
    ? `금액: 조·억 단위. ${h.display_unit.readable_note} 원문 단위는 ${unitName}(${h.display_unit.note}).`
    : `금액 단위: ${unitName} (${h.display_unit.note})` }));
  if (h.history_note) meta.append(el("p", { class: "note", text: h.history_note }));
  if (h.balance_failures.length) meta.append(el("p", { class: "note", text: `자산 = 부채 + 자본이 맞지 않는 연도: ${h.balance_failures.join(", ")}. 그 해의 재무상태표 지표는 "확인 필요"로 표시합니다.` }));
  meta.append(el("p", { class: "notice-inline", text: h.notice }));
  root.append(meta);

  // 대시보드(맨 위 세 칸)
  root.append(renderDashboard(data));

  // 처음이라면 이 세 가지부터
  const core = el("div", { class: "core" });
  core.append(el("h2", { text: "처음이라면 이 세 가지부터" }));
  core.append(el("ol", {}, ...data.core.map((c) => el("li", {},
    el("a", { href: `#metric-${c.metric_key}`, text: `${c.name} ${c.readable ?? c.label}` }),
    document.createTextNode(c.plain ? ` · ${c.plain}` : "")))));
  root.append(core);
  root.append(renderTable(data));

  const nav = el("nav", { class: "section-nav", "aria-label": "분석 구역" });
  nav.append(el("a", { href: "#financial-table", text: "재무 요약표" }));
  data.sections.forEach((s) => nav.append(el("a", { href: `#section-${s.key}`, text: `${s.key} ${s.title}` })));
  root.append(nav);

  const years = h.years;
  for (const section of data.sections) {
    const box = el("section", { class: "analysis-section", id: `section-${section.key}` });
    box.append(el("p", { class: "section-label", text: `${section.key}. ${section.title}` }));
    box.append(el("h2", { text: section.question }));
    if (section.answer) box.append(el("p", { class: "answer", text: section.answer }));
    if (section.key === "A") {
      box.append(factList("최근 실적 핵심 사실", section.facts));
      box.append(chart("매출액과 영업이익 추이", years, [seriesOf(section, "revenue", "bar"), seriesOf(section, "operating_income", "line")], plotUnit));
    }
    if (section.key === "B") box.append(chart("전년 대비 성장률", years, section.cards.map((c) => ({ name: c.name, kind: "bar", points: c.series })), percentUnit));
    if (section.key === "C") box.append(chart("수익성 지표 추이", years, section.cards.map((c) => ({ name: c.name, kind: "line", points: c.series })), percentUnit));
    if (section.key === "D") box.append(chart("안정성 비율 추이", years, section.cards.filter((c) => c.unit === "percent").map((c) => ({ name: c.name, kind: "line", points: c.series })), percentUnit));
    if (section.key === "E") box.append(chart("현금흐름 추이", years,
      [seriesOf(section, "operating_cash_flow", "bar"), seriesOf(section, "capex", "bar"), seriesOf(section, "fcf", "line")], plotUnit));
    if (section.cards.length) box.append(metricGrid(section.cards, unitName, h.level));
    if (section.key === "F") {
      box.append(factList("이어서 나타난 변화", section.trends));
      box.append(factList("전년 대비 눈여겨 확인할 변화", section.watch));
      box.append(factList("함께 확인할 공시 항목", section.checklist));
      box.append(el("p", { class: "muted", text: "이 정리는 공시 숫자의 변화만 적은 것이며, 기업이나 주식에 대한 평가나 투자 권유가 아닙니다." }));
    }
    root.append(box);
  }
  root.hidden = false;
  window.scrollTo(0, scrollY);
}
