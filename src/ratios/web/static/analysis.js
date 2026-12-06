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
let gradientSeq = 0;

/** 단조 곡선(점 사이에서 실제 값보다 위아래로 튀지 않는다). 점이 둘 이하이면 직선. */
function smoothPath(pts) {
  if (pts.length < 3) return pts.map(([a, b], i) => `${i ? "L" : "M"}${a},${b}`).join(" ");
  const n = pts.length, dx = [], m = [], t = [];
  for (let i = 0; i < n - 1; i++) { dx[i] = pts[i + 1][0] - pts[i][0]; m[i] = (pts[i + 1][1] - pts[i][1]) / dx[i]; }
  t[0] = m[0];
  for (let i = 1; i < n - 1; i++) {
    t[i] = m[i - 1] * m[i] <= 0 ? 0 : (3 * (dx[i - 1] + dx[i])) / ((2 * dx[i] + dx[i - 1]) / m[i - 1] + (dx[i] + 2 * dx[i - 1]) / m[i]);
  }
  t[n - 1] = m[n - 2];
  let d = `M${pts[0][0]},${pts[0][1]}`;
  for (let i = 0; i < n - 1; i++) {
    const h = dx[i] / 3;
    d += ` C${pts[i][0] + h},${pts[i][1] + t[i] * h} ${pts[i + 1][0] - h},${pts[i + 1][1] - t[i + 1] * h} ${pts[i + 1][0]},${pts[i + 1][1]}`;
  }
  return d;
}

/** 도넛 비율 게이지(참고 ④). value는 서버가 준 0~100 사이 값(%). 가운데에 서버 문자열을 쓴다. */
function ring(value, color, text, size = 76) {
  const r = 28, c = 2 * Math.PI * r, v = Math.max(0, Math.min(100, Number(value)));
  const root = svg("svg", { viewBox: "0 0 76 76", width: size, height: size, class: "ring", role: "img", "aria-label": text });
  root.append(svg("circle", { cx: 38, cy: 38, r, fill: "none", class: "ring-track", "stroke-width": 9 }));
  root.append(svg("circle", { cx: 38, cy: 38, r, fill: "none", stroke: color, "stroke-width": 9, "stroke-linecap": "round",
    "stroke-dasharray": `${(c * v) / 100} ${c}`, transform: "rotate(-90 38 38)" }));
  const label = svg("text", { x: 38, y: 43, "text-anchor": "middle", class: "ring-text" });
  label.textContent = text;
  root.append(label);
  return root;
}

/** 범례를 눌러 계열을 켜고 끈다(참고 ①). 꺼진 계열은 빼고 다시 그린다. 하나는 남겨 둔다. */
function chart(title, years, series, unit, see, hidden = new Set()) {
  const shown = series.filter((s) => !hidden.has(s.name));
  const figure = drawChart(title, years, shown, unit, see, series);
  const legend = figure.querySelector(".legend");
  legend.replaceChildren(...series.map((s, i) => {
    const off = hidden.has(s.name);
    const b = el("button", { type: "button", class: `legend-btn${off ? " off" : ""}`, "aria-pressed": String(!off) },
      el("span", { class: `swatch ${s.kind}` }), document.createTextNode(s.name));
    b.firstChild.style.background = `var(${PALETTE[i % PALETTE.length]})`;
    b.addEventListener("click", () => {
      const next = new Set(hidden);
      if (off) next.delete(s.name); else if (series.length - next.size > 1) next.add(s.name); else return;
      figure.replaceWith(chart(title, years, series, unit, see, next));
    });
    return el("li", {}, b);
  }));
  if (series.length > 1) legend.append(el("li", { class: "legend-hint muted", text: "이름을 누르면 선·막대를 켜고 끕니다" }));
  return figure;
}

function drawChart(title, years, series, unit, see, all) {
  const colorOf = (s) => `var(${PALETTE[all.indexOf(s) % PALETTE.length]})`;
  const hasLine = series.some((s) => s.kind === "line");
  const W = 640, H = 290, left = 64, right = hasLine ? 96 : 24, top = 28, bottom = 36;
  const values = series.flatMap((s) => s.points.map((p) => (p.plot === null ? null : Number(p.plot)))).filter((v) => v !== null);
  const figure = el("figure", { class: "chart" });
  figure.append(el("figcaption", { text: `${title} (단위: ${unit.name})` }));
  if (see) figure.append(el("p", { class: "chart-see" }, el("b", { text: "볼 것 " }), document.createTextNode(see)));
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
    const color = colorOf(s);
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
        fill: color, rx: 4,
      }, svgTitle(`${s.name} ${p.year}년: ${p.readable}`)));
    });
  });

  const tags = [];
  const lines = series.filter((s) => s.kind === "line");
  lines.forEach((s, li) => {
    const color = colorOf(s);
    // 값이 없는 해에서 끊어진 구간마다 따로 그린다
    const segments = [[]];
    s.points.forEach((p) => {
      const i = years.indexOf(p.year);
      if (i < 0 || p.plot === null) { if (segments[segments.length - 1].length) segments.push([]); return; }
      segments[segments.length - 1].push([x(i), y(Number(p.plot))]);
    });
    const parts = segments.filter((seg) => seg.length);
    // 참고 ④: 막대가 없는 차트의 첫 선 아래를 옅은 그라데이션으로 칠한다
    if (li === 0 && !bars.length) {
      const id = `grad-${++gradientSeq}`;
      const grad = svg("linearGradient", { id, x1: "0", y1: "0", x2: "0", y2: "1" },
        svg("stop", { offset: "0%", "stop-color": color, "stop-opacity": "0.28" }), svg("stop", { offset: "100%", "stop-color": color, "stop-opacity": "0.02" }));
      root.append(svg("defs", {}, grad));
      const base = y(Math.max(lo, Math.min(0, hi)));
      parts.filter((seg) => seg.length > 1).forEach((seg) => root.append(svg("path", {
        d: `${smoothPath(seg)} L${seg[seg.length - 1][0]},${base} L${seg[0][0]},${base} Z`, fill: `url(#${id})`, stroke: "none" })));
    }
    parts.forEach((seg) => root.append(svg("path", { d: smoothPath(seg), fill: "none", stroke: color, "stroke-width": 3.5, "stroke-linecap": "round", "stroke-linejoin": "round" })));
    s.points.forEach((p) => {
      const i = years.indexOf(p.year);
      if (i < 0 || p.plot === null) return;
      const latest = i === years.length - 1;
      root.append(svg("circle", { cx: x(i), cy: y(Number(p.plot)), r: latest ? 6 : 4.5, fill: latest ? color : "var(--card)", stroke: color, "stroke-width": 3 },
        svgTitle(`${s.name} ${p.year}년: ${p.readable}`)));
      if (latest) tags.push({ y: y(Number(p.plot)), text: p.readable, color });
    });
  });
  // 참고 ①: 선 끝 오른쪽에 색 이름표(최근 연도 값). 겹치지 않게 아래로 민다
  tags.sort((a, b) => a.y - b.y);
  let floor = -Infinity;
  for (const tag of tags) {
    const ty = Math.max(tag.y, floor + 22);
    floor = ty;
    const w = Math.min(right - 8, 10 + tag.text.length * 7.2);
    root.append(svg("rect", { x: W - right + 6, y: ty - 10, width: w, height: 20, rx: 5, fill: tag.color }));
    const label = svg("text", { x: W - right + 11, y: ty + 4, class: "end-tag" });
    label.textContent = tag.text;
    root.append(label);
  }

  const wrap = el("div", { class: "chart-scroll" });
  wrap.append(root);
  figure.append(wrap);
  figure.append(el("ul", { class: "legend" }));
  return figure;
}

/** 현금 증감 폭포 차트(조언1 ③). 막대의 시작·끝 좌표는 서버가 준다. 기초·기말은 회색, 활동마다 색이 다르다. */
function waterfall(w, unit) {
  const figure = el("figure", { class: "chart wide" });
  figure.append(el("figcaption", { text: `${w.year}년 현금은 어떻게 변했나 (단위: ${unit.name})` }));
  if (!w.steps.length) {
    figure.append(el("p", { class: "muted", text: w.note }));
    return figure;
  }
  figure.append(el("p", { class: "chart-see" }, el("b", { text: "볼 것 " }), document.createTextNode(w.see)));
  const W = 960, H = 320, left = 64, right = 16, top = 30, bottom = 52;
  const vals = w.steps.flatMap((s) => [Number(s.start), Number(s.end)]);
  const ticks = niceTicks(Math.min(0, ...vals), Math.max(0, ...vals));
  const lo = ticks[0], hi = ticks[ticks.length - 1];
  const y = (v) => top + (H - top - bottom) * (1 - (v - lo) / (hi - lo));
  const slot = (W - left - right) / w.steps.length;
  const bw = Math.min(64, slot * 0.62);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${w.year}년 현금 증감 폭포 차트` });
  for (const t of ticks) {
    root.append(svg("line", { x1: left, x2: W - right, y1: y(t), y2: y(t), class: t === 0 ? "axis zero" : "axis" }));
    const label = svg("text", { x: left - 8, y: y(t) + 4, class: "tick", "text-anchor": "end" });
    label.textContent = `${t.toLocaleString("ko-KR")}${unit.suffix}`;
    root.append(label);
  }
  w.steps.forEach((s, i) => {
    const cx = left + slot * i + slot / 2;
    const a = Number(s.start), b = Number(s.end);
    root.append(svg("rect", { x: cx - bw / 2, width: bw, y: Math.min(y(a), y(b)), height: Math.max(2, Math.abs(y(a) - y(b))), rx: 4, class: `wf-${s.kind}` },
      svgTitle(`${s.label.replace("\n", " ")}: ${s.readable}`)));
    if (i < w.steps.length - 1) {
      root.append(svg("line", { x1: cx + bw / 2, x2: cx + slot - bw / 2, y1: y(b), y2: y(b), class: "wf-link" }));
    }
    const value = svg("text", { x: cx, y: Math.min(y(a), y(b)) - 7, class: "wf-value", "text-anchor": "middle" });
    value.textContent = s.readable;
    root.append(value);
    s.label.split("\n").forEach((line, j) => {
      const t = svg("text", { x: cx, y: H - bottom + 18 + j * 15, class: j ? "tick" : "wf-label", "text-anchor": "middle" });
      t.textContent = line;
      root.append(t);
    });
  });
  const wrap = el("div", { class: "chart-scroll" });
  wrap.append(root);
  figure.append(wrap);
  if (w.fact) figure.append(el("p", { class: "chart-fact", text: w.fact }));
  return figure;
}

/** 배당(DART 공시 값 그대로). 표, 사실 문장, 출처. */
function renderDividends(d) {
  const box = el("div", { class: "div-box" });
  box.append(el("h3", { text: "배당은 얼마나 했나?" }));
  if (!d.available) {
    box.append(el("p", { class: "muted", text: d.note }));
    return box;
  }
  const table = el("table", { class: "div-table" });
  table.append(el("thead", {}, el("tr", {}, el("th", { text: "항목" }), ...d.years.map((y) => el("th", { text: `${y}` })))));
  table.append(el("tbody", {}, ...d.rows.map((r) => el("tr", {}, el("th", { scope: "row", text: r.label }),
    ...r.cells.map((c) => el("td", { class: c.display === "자료 없음" ? "na-cell" : "", text: c.display }))))));
  box.append(el("div", { class: "table-wrap" }, table));
  const facts = d.facts.length ? el("ul", { class: "div-facts" }, ...d.facts.map((f) => el("li", { text: f }))) : null;
  if (d.gauge) box.append(el("div", { class: "div-gauge" }, ring(d.gauge.value, "var(--c3)", `${Number(d.gauge.value).toFixed(1)}%`, 92),
    el("div", {}, el("p", { class: "dash-label", text: d.gauge.label }), facts)));
  else if (facts) box.append(facts);
  box.append(el("p", { class: "muted div-note", text: d.note }));
  const src = el("p", { class: "muted div-note" }, document.createTextNode("출처: DART 배당에 관한 사항 · "));
  d.sources.forEach((s, i) => {
    if (i) src.append(document.createTextNode(" · "));
    src.append(el("a", { href: s.url, target: "_blank", rel: "noopener", text: `${s.report_name}(접수번호 ${s.rcept_no})` }));
  });
  box.append(src);
  return box;
}

/** 현금흐름 항목 설명 표: 항목, 뜻, 최근 연도 값(서버 문자열). */
function cashTable(section, unitName) {
  const rows = ["operating_cash_flow", "investing_cash_flow", "financing_cash_flow", "capex", "fcf"]
    .map((k) => section.cards.find((c) => c.metric_key === k)).filter((c) => c && c.applicable);
  const table = el("table", { class: "cash-table" });
  table.append(el("thead", {}, el("tr", {}, el("th", { text: "항목" }), el("th", { text: "뜻" }), el("th", { text: `${rows[0]?.year ?? ""}년` }))));
  table.append(el("tbody", {}, ...rows.map((c) => el("tr", {},
    el("th", { scope: "row", text: c.name }),
    el("td", { text: c.explanation.analogy }),
    el("td", { class: "num", text: c.value ? amountText(c.value.readable, c.value.display, unitName, true) : c.label })))));
  return el("div", { class: "table-wrap cash-table-wrap" }, table);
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

  const more = el("button", { type: "button", class: "detail-toggle", "aria-expanded": "false", text: "자세히 보기 · 계산 방법과 출처" });
  more.addEventListener("click", () => toggleDetail(article, card, unitName, more));
  article.append(more);
  return article;
}

/** 지표 상세: 숫자 → 계산 방법 → 뜻 → 5년 변화 → 확인할 사실·확인할 점 → 출처 (PRD 6-2, 조언1 ②의 ROE 화면). */
function toggleDetail(article, card, unitName, button) {
  const open = article.classList.toggle("expanded");
  button.setAttribute("aria-expanded", String(open));
  button.textContent = open ? "접기" : "자세히 보기 · 계산 방법과 출처";
  article.querySelector(".detail")?.remove();
  if (!open) return;
  article.append(metricDetail(card, unitName));
  article.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

function metricDetail(card, unitName) {
  const d = card.detail;
  const isWon = card.unit === "won";
  const box = el("div", { class: "detail" });
  const head = el("div", { class: "detail-head" });
  head.append(el("p", { class: "detail-kicker", text: d.title }));
  head.append(el("p", { class: "detail-value", text: card.value ? amountText(card.value.readable, card.value.display, unitName, isWon) : card.label }));
  head.append(el("p", { class: "detail-name", text: card.name }));
  head.append(el("p", { class: "detail-meaning", text: card.explanation.meaning }));
  box.append(head);

  box.append(el("h4", { text: "계산 방법" }));
  if (d.fraction) {
    const frac = el("div", { class: "formula", role: "math", "aria-label": card.formula });
    frac.append(el("span", { class: "f-name", text: `${card.name.split(" (")[0]} =` }),
      el("span", { class: "frac" }, el("span", { text: d.fraction.numerator }), el("span", { text: d.fraction.denominator })));
    if (d.fraction.multiplier) frac.append(el("span", { class: "f-mult", text: d.fraction.multiplier }));
    box.append(frac);
  } else {
    box.append(el("p", { class: "formula-text", text: card.formula }));
  }
  const basis = [card.basis && `기간 기준: ${card.basis}`, card.substitution && `대입: ${card.substitution} (원문 단위 ${unitName})`].filter(Boolean);
  basis.forEach((t) => box.append(el("p", { class: "muted detail-sub", text: t })));

  box.append(el("h4", { text: `최근 ${card.series.length}년간 변화` }));
  const table = el("table", { class: "detail-table" });
  table.append(el("thead", {}, el("tr", {}, el("th", { text: "연도" }), el("th", { text: card.name.split(" (")[0] }), el("th", { text: "출처" }))));
  const lost = (view.data.header.collection?.missing_years || []).map((y) => el("tr", {},
    el("td", { text: `${y}` }), el("td", { class: "na-cell error-cell", text: "수집 오류" }),
    el("td", { class: "muted", text: `${view.data.header.collection.report_name}을 받지 못함` })));
  table.append(el("tbody", {}, ...lost, ...card.series.map((p) => {
    const src = p.source ? `${p.source.report_name}${p.source.period_name ? ` ${p.source.period_name}` : ""}` : "";
    return el("tr", { class: p.year === card.year ? "latest" : "" },
      el("td", { text: `${p.year}` }),
      el("td", { class: p.readable === null ? "na-cell" : "", text: p.readable === null ? p.label : amountText(p.readable, p.display, unitName, isWon) }),
      el("td", { class: "muted", text: src }));
  })));
  const trend = el("div", { class: "detail-trend" }, el("div", { class: "table-wrap" }, table), miniLines([{ name: card.name, points: card.series }]));
  box.append(trend);
  if (d.badge) box.append(el("span", { class: `trend-badge ${d.badge.direction}`, text: d.badge.text }));

  const two = el("div", { class: "detail-two" });
  if (d.facts.length) two.append(el("div", { class: "detail-facts" }, el("h4", { text: "이 수치에서 확인할 사실" }), el("ul", {}, ...d.facts.map((f) => el("li", { text: f })))));
  if (d.checks.length) two.append(el("div", { class: "detail-checks" }, el("h4", { text: "해석할 때 확인할 점" }), el("ul", {}, ...d.checks.map((c) => el("li", { text: c })))));
  box.append(two);

  const s = card.source;
  const dl = el("dl", { class: "source-panel" });
  const row = (k, v) => { if (v) dl.append(el("dt", { text: k }), el("dd", { text: v })); };
  row("출처", s ? `DART ${s.report_name}${s.period_name ? ` (${s.period_name})` : ""}` : null);
  row("사업연도", s ? `${s.bsns_year}년` : null);
  row("재무제표", s ? s.fs_div_name : null);
  row("원문 계정", s ? s.accounts.join(", ") : null);
  row("단위", isWon ? `원문 ${unitName} · 화면 ${view.unitMode === "exact" ? unitName : "조·억 반올림"}` : "%(소수 둘째 자리 반올림)");
  row("접수번호", s ? s.rcept_no : null);
  row("조회일", s ? s.fetched_at : null);
  row("데이터 상태", card.value ? "정상" : card.label);
  if (card.searched && card.searched.length) {
    row("찾으려 한 계정", card.searched.map((a) => `${a.names.join(" · ") || a.key}${a.account_ids.length ? ` (${a.account_ids.join(", ")})` : ""}`).join(" / "));
  }
  const foot = el("div", { class: "source-box" }, el("h4", { text: "출처와 데이터 상태" }), dl);
  if (s && s.source_url) foot.append(el("a", { class: "source-link", href: s.source_url, target: "_blank", rel: "noopener", text: "원본 공시 보기 →" }));
  box.append(foot);
  return box;
}

document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  document.querySelectorAll(".metric.expanded .detail-toggle").forEach((b) => b.click());
});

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
function miniBars(points, labels = {}) {
  const W = 320, H = 170, bottom = 22, top = 20;
  const values = points.filter((p) => p.plot !== null).map((p) => Number(p.plot));
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "mini-chart", role: "img", "aria-label": "연도별 막대 차트" });
  if (!values.length) return root;
  const lo = Math.min(0, ...values), hi = Math.max(0, ...values), span = hi - lo || 1;
  const y = (v) => top + (H - bottom - top - 4) * (1 - (v - lo) / span);
  const slot = W / points.length;
  points.forEach((p, i) => {
    const cx = slot * i + slot / 2;
    if (p.plot !== null && labels[p.year]) {
      const v0 = Number(p.plot);
      const value = svg("text", { x: cx, y: (v0 >= 0 ? y(v0) : y(0)) - 6, class: `bar-label${i === points.length - 1 ? " latest" : ""}`, "text-anchor": "middle" });
      value.textContent = labels[p.year];
      root.append(value);
    }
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

const PART_OF_WHOLE = new Set(["equity_ratio", "operating_margin", "net_margin"]);

/** 막대 위에 쓸 짧은 값: 요약표의 단위(조원·억원)로 반올림한 값. 원문 단위를 고르면 쓰지 않는다. */
function barLabels(data, key) {
  const row = data.table.rows.find((r) => r.key === key);
  const unit = data.table.compact_unit;
  if (!row || !unit || view.unitMode !== "readable") return {};
  const short = unit.name.replace("원", "");
  return Object.fromEntries(row.cells.filter((c) => c.compact).map((c) => [c.year, `${c.compact}${short}`]));
}

/** 연도와 값이 보이는 작은 추이(점마다 연도, 첫해와 올해에 값). 무엇에서 무엇으로 변했는지 읽히게 한다. */
function trendMini(points, color) {
  const W = 260, H = 74, padX = 26, top = 18, bottom = 18;
  const pts = points.map((p, i) => ({ ...p, i })).filter((p) => p.plot !== null);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "trend-mini", role: "img",
    "aria-label": pts.length ? `${pts[0].year}년 ${pts[0].readable}에서 ${pts[pts.length - 1].year}년 ${pts[pts.length - 1].readable}` : "값 없음" });
  points.forEach((p, i) => {
    const tx = padX + ((W - padX * 2) * i) / Math.max(1, points.length - 1);
    const t = svg("text", { x: tx, y: H - 3, class: "tick", "text-anchor": "middle" });
    t.textContent = `'${String(p.year).slice(2)}`;
    root.append(t);
  });
  if (pts.length < 2) return root;
  const vals = pts.map((p) => Number(p.plot));
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
  const x = (i) => padX + ((W - padX * 2) * i) / Math.max(1, points.length - 1);
  const y = (v) => top + (H - top - bottom) * (1 - (v - lo) / span);
  root.append(svg("path", { d: smoothPath(pts.map((p) => [x(p.i), y(Number(p.plot))])), fill: "none", stroke: color, "stroke-width": 2.5 }));
  pts.forEach((p, k) => {
    const edge = k === 0 || k === pts.length - 1;
    root.append(svg("circle", { cx: x(p.i), cy: y(Number(p.plot)), r: edge ? 4 : 2.5, fill: k === pts.length - 1 ? color : "var(--card)", stroke: color, "stroke-width": 2 },
      svgTitle(`${p.year}년: ${p.readable}`)));
    if (edge) {
      const label = svg("text", { x: x(p.i), y: y(Number(p.plot)) - 7, class: `trend-label${k === pts.length - 1 ? " latest" : ""}`,
        "text-anchor": k === 0 ? "start" : "end" });
      label.textContent = p.readable;
      root.append(label);
    }
  });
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
    miniBars(niCard.series, barLabels(data, "net_income")),
    el("p", { class: "dash-see" }, el("b", { text: "볼 것 " }),
      document.createTextNode("막대 위 숫자가 그해 당기순이익입니다. 진한 막대가 올해이고, 막대가 높을수록 순이익이 많았던 해입니다.")));

  const lines = d.lines.map((k) => { const c = findCard(data, k); return { name: c.name, points: c.series }; });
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
    const color = `var(${PALETTE[i % PALETTE.length]})`;
    const last = card.series[card.series.length - 1];
    // 고리는 "전체 가운데 일부"인 비율에만 쓴다(자산 중 자본, 매출 중 이익). ROE·부채비율을 고리로 그리면 100% 중 일부처럼 잘못 읽힌다
    const partOfWhole = PART_OF_WHOLE.has(r.metric_key) && last && last.plot !== null && Number(last.plot) >= 0 && Number(last.plot) <= 100;
    const c = card.change || {};
    const delta = c.points || c.percent;
    const head = el("div", { class: "ratio-head" }, el("span", { class: "dash-label", text: r.name }),
      delta ? el("span", { class: `kpi-pill ${c.direction || ""}`, title: "전년 대비", text: `${c.direction ? `${ARROWS[c.direction]} ` : ""}${delta.replace(/^[+-]/, "")}` }) : null);
    const value = partOfWhole ? ring(last.plot, color, r.readable, 64) : el("strong", { class: "ratio-big", text: r.readable ?? r.label });
    return el("div", { class: "ratio-tile" }, head,
      el("div", { class: "ratio-row" }, value, card.plain ? el("p", { class: "ratio-plain", text: card.plain }) : null),
      trendMini(card.series, color));
  }));
  void panel2; // 매출액·영업이익 칸은 맨 위 핵심 타일, A 구역 차트와 겹쳐 보이지 않는다(C-55)
  return el("div", { class: "dashboard two" }, panel1, panel3);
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
        ...row.yoy.map((y, i) => el("td", { class: `${i === latestIdx ? "latest " : ""}${y.direction || ""}${y.heat ? ` heat-${y.heat}` : ""}`,
          text: y.display ? `${y.direction === "up" ? "▲ " : y.direction === "down" ? "▼ " : ""}${y.display}` : "" }))));
    }
  }
  const box = el("section", { class: "fin-box", id: "financial-table" });
  box.append(el("div", { class: "row-between" },
    el("h2", { text: "재무 요약표" }),
    el("span", { class: "muted", text: "금액 아래 줄은 전년 대비 증감률 (▲ 증가 · ▼ 감소)" })));
  box.append(el("p", { class: "muted table-note", text: compact ? compact.note : `원문 단위(${t.unit}) 그대로입니다.` }));
  box.append(el("div", { class: "table-wrap" }, el("table", { class: "fin" }, el("thead", {}, head), body)));
  if (t.omitted.length) box.append(el("p", { class: "muted table-note", text: `이 회사의 재무제표 구조에 맞지 않아 뺀 행: ${t.omitted.join(", ")}.` }));
  return box;
}

// --- 화면 ---------------------------------------------------------------------------

function seriesOf(data, key, kind) {
  const card = findCard(data, key);
  return { name: card.name, kind, points: card.series };
}

/** 구역을 패널로(참고 ①): 머리 막대(구역 이름, 질문, 접기 단추)와 본문. */
function panelize(box) {
  const label = box.querySelector(":scope > .section-label");
  const title = box.querySelector(":scope > h2");
  const body = el("div", { class: "panel-body" });
  [...box.childNodes].filter((n) => n !== label && n !== title).forEach((n) => body.append(n));
  const button = el("button", { type: "button", class: "panel-toggle", "aria-expanded": "true", text: "접기 ▴" });
  button.addEventListener("click", () => {
    body.hidden = !body.hidden;
    box.classList.toggle("collapsed", body.hidden);
    button.setAttribute("aria-expanded", String(!body.hidden));
    button.textContent = body.hidden ? "펼치기 ▾" : "접기 ▴";
  });
  box.classList.add("panel");
  box.append(el("div", { class: "panel-head" }, el("div", { class: "titles" }, label, title), button), body);
  return box;
}

/** 알림 상자(참고 ④ Alerts): warn은 노랑, info는 녹청. 문장은 서버의 사실 문장 그대로. */
function alertList(title, items, kind) {
  const box = el("div", { class: "alerts" }, el("h3", { text: title }));
  if (!items.length) { box.append(el("p", { class: "muted", text: "해당하는 변화가 없습니다." })); return box; }
  box.append(...items.map((t) => el("div", { class: `alert-card ${kind}` }, el("span", { class: "alert-icon", text: kind === "warn" ? "!" : "i" }), el("p", { text: t }))));
  return box;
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

function metricGrid(allCards, unitName, level) {
  const wrap = el("div");
  const cards = allCards.filter((c) => c.applicable); // 해당 없는 지표는 카드로 만들지 않고 구역 끝에 한 줄로 적는다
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

  // 맨 위 띠: 회사, 연결/별도, 숫자 단위 (docs/09 2절)
  const chips = [h.stock_code, h.sector.name, `${h.years[0]}~${h.latest_year}년 · ${h.years.length}개 연도`, `기준 ${h.latest_year}년 사업보고서`].filter(Boolean);
  root.append(el("div", { class: "hero" },
    el("div", { class: "hero-row" }, el("h1", { text: h.corp_name }), ...chips.map((c) => el("span", { class: "hero-chip", text: c }))),
    el("div", { class: "hero-row" },
      segmented("재무제표 기준", [["CFS", "연결"], ["OFS", "별도"]], h.fs_div, (div) => switchStatements(h, div)),
      segmented("숫자 단위", [["readable", "조·억"], ["exact", unitName]], view.unitMode, (mode) => {
        view.unitMode = mode;
        saveUnitMode(mode);
        renderAnalysis(view.data);
      }),
      el("span", { class: "hero-hint", text: h.fs_div === "CFS" ? "연결: 모회사와 종속회사를 한 회사처럼 합쳐 봄" : "별도: 이 법인 하나만 봄" })),
    el("p", { class: "hero-unit", text: view.unitMode === "readable"
      ? `금액: 조·억 단위로 반올림(카드·차트·문장 공통). 재무 요약표는 ${data.table.compact_unit ? `${data.table.compact_unit.name} 한 단위로 맞춤` : "원문 단위"}. 정확한 값은 원문 단위(${unitName})로 바꾸거나 칸을 눌러 확인.`
      : `금액: 원문 단위 ${unitName} 그대로(카드·표·차트 공통). ${h.display_unit.note}` })));
  root.querySelector(".hero .hero-row").append(copyMenu(data),
    el("a", { class: "hero-btn", href: `/api/reports/${data.report_id ?? state.reportId}/export?part=report&format=md`,
      download: `${h.corp_name}_${h.latest_year}_${h.fs_div_name}_분석리포트.md`, text: "리포트 파일 받기" }));
  root.append(renderKpis(data, unitName));

  const meta = el("div", { class: "report-head" });
  if (h.profile) {
    const p = h.profile;
    const bits = [p.market, h.sector.name, p.induty_code && `업종코드 ${p.induty_code}(한국표준산업분류)`, p.acc_mt && `${Number(p.acc_mt)}월 결산`,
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
  if (h.collection) {
    const banner = el("div", { class: "collect-error", role: "status" },
      el("strong", { text: `${h.collection.label} · ${h.collection.missing_years.join("~")}년` }),
      el("span", { text: ` ${h.collection.note} 차트와 표에서 이 두 해는 비어 있습니다.` }));
    const retry = el("button", { type: "button", text: "다시 가져오기" });
    retry.addEventListener("click", () => document.getElementById("refresh")?.click());
    banner.append(retry);
    meta.append(banner);
  } else if (h.history_note) meta.append(el("p", { class: "note", text: h.history_note }));
  if (h.balance_failures.length) meta.append(el("p", { class: "note", text: `자산 = 부채 + 자본이 맞지 않는 연도: ${h.balance_failures.join(", ")}. 그 해의 재무상태표 지표는 "확인 필요"로 표시합니다.` }));
  meta.append(el("p", { class: "notice-inline", text: h.notice }));
  root.append(meta);

  root.append(renderSteps(data));
  const watch = (data.sections.find((s) => s.key === "F") || {}).watch || [];
  if (watch.length) {
    root.append(el("div", { class: "alert-strip", role: "note", "aria-label": "눈여겨 확인할 변화" },
      ...watch.slice(0, 2).map((w, i) => el("div", { class: "alert-card warn" }, el("span", { class: "alert-icon", text: "!" }), el("p", { text: w }),
        i === 0 ? el("a", { href: "#section-F", text: watch.length > 2 ? `모두 보기(${watch.length}) →` : "자세히 →" }) : null))));
  }
  // 대시보드(세 칸)
  root.append(renderDashboard(data));

  // 처음이라면 이 세 가지부터
  const core = el("div", { class: "core" });
  core.append(el("h2", { text: "처음이라면 이 세 가지부터" }));
  core.append(el("ol", {}, ...data.core.map((c) => el("li", {},
    el("a", { href: `#metric-${c.metric_key}`, text: `${c.name} ${c.readable ?? c.label}` }),
    document.createTextNode([c.plain, c.relation].filter(Boolean).map((t) => ` · ${t}`).join(""))))));
  root.append(core);
  root.append(renderTable(data));

  const nav = el("nav", { class: "section-nav", "aria-label": "분석 구역" });
  nav.append(el("strong", { class: "nav-corp", text: h.corp_name }));
  nav.append(el("a", { href: "#financial-table", text: "요약표" }));
  data.sections.forEach((s) => nav.append(el("a", { href: `#section-${s.key}`, text: s.title })));
  nav.append(el("a", { href: "#section-compare", text: "회사 비교" }));
  nav.append(el("a", { href: "#section-timeline", text: "공시 타임라인" }));
  const dict = el("button", { type: "button", class: "nav-dict", text: "용어 사전" });
  dict.addEventListener("click", () => openDrawer());
  nav.append(dict);
  root.append(nav);

  const years = h.years;
  for (const section of data.sections) {
    const box = el("section", { class: "analysis-section", id: `section-${section.key}` });
    box.append(el("p", { class: "section-label", text: section.title }));
    box.append(el("h2", { text: section.question }));
    if (section.answer) box.append(el("p", { class: "answer", text: section.answer }));
    if (section.notice) box.append(el("p", { class: "note sector-note", text: section.notice }));
    // 핵심 숫자는 맨 위 타일에 있으므로 여기서는 숫자 사이의 관계만 보인다(조언3 문제 ⑤)
    if (section.key === "A" && section.relations.length) box.append(factList("숫자 사이의 관계", section.relations));
    // 어떤 지표를 그릴지는 서버가 정한다. 값이 한 해도 없는 지표는 빠져서 온다.
    const figures = section.charts.map((c) => {
      const figure = chart(c.title, years, c.series.map((s) => seriesOf(data, s.metric_key, s.kind)), c.unit === "won" ? plotUnit : percentUnit, c.see);
      if (c.note) figure.append(el("p", { class: "muted chart-note", text: c.note }));
      return figure;
    });
    // 차트가 홀수 개면 마지막 차트가 한 줄을 다 쓴다. 폭포 차트는 맨 위에 넓게 둔다(조언1 ③의 그림)
    if (figures.length > 1 && figures.length % 2) figures[figures.length - 1].classList.add("wide");
    if (section.waterfall && section.waterfall.steps.length) figures.unshift(waterfall(section.waterfall, plotUnit));
    if (figures.length > 1) box.append(el("div", { class: "chart-grid" }, ...figures));
    else if (figures.length) box.append(figures[0]);
    if (section.waterfall && !section.waterfall.steps.length) box.append(el("p", { class: "muted chart-note", text: section.waterfall.note }));
    if (section.key === "E") box.append(cashTable(section, unitName));
    if (section.key === "E" && section.dividends) box.append(renderDividends(section.dividends));
    if (section.cards.length) box.append(metricGrid(section.cards, unitName, h.level));
    if (section.not_applicable.length) {
      box.append(el("p", { class: "muted na-list", text: `이 회사에 맞지 않아 뺀 지표 ${section.not_applicable.length}개: `
        + section.not_applicable.map((n) => `${n.name}(${n.reason})`).join(", ") }));
    }
    if (section.key === "F") {
      box.append(alertList("전년 대비 눈여겨 확인할 변화", section.watch, "warn"));
      box.append(alertList("이어서 나타난 변화", section.trends, "info"));
      box.append(factList("함께 확인할 공시 항목", section.checklist));
      box.append(el("p", { class: "muted", text: "이 정리는 공시 숫자의 변화만 적은 것이며, 기업이나 주식에 대한 평가나 투자 권유가 아닙니다." }));
    }
    root.append(panelize(box));
  }
  root.append(panelize(renderCompare(data)));
  root.append(panelize(renderTimeline(data.timeline)));
  root.hidden = false;
  window.scrollTo(0, scrollY);
  watchSections(nav);
  linkTerms(root); // 본문 문장 속 용어를 누르면 뜻이 보인다(C-61)
}

/** 공시 타임라인(조언1 ⑤, PRD 6-9): 왼쪽 분류 필터, 연도별 변동 포인트와 공시 카드. 제목은 DART가 준 그대로다. */
// --- 직접 고른 회사 비교 (F-28, C-51). 순위·업종 평균을 만들지 않고, 고른 회사만 같은 기준으로 나란히 둔다 ------------
const COMPARE_MAX = 3;
let compareToken = 0;

function loadPicked(reportId) {
  try { return JSON.parse(localStorage.getItem(`ratios.compare.${reportId}`)) || []; } catch { return []; }
}

function savePicked(reportId, picked) {
  try { localStorage.setItem(`ratios.compare.${reportId}`, JSON.stringify(picked)); } catch { /* 저장이 막혀도 화면은 동작한다 */ }
}

function renderCompare(data) {
  const h = data.header;
  const reportId = data.report_id ?? state.reportId;
  const token = ++compareToken;
  let picked = loadPicked(reportId);
  const box = el("section", { class: "analysis-section", id: "section-compare" });
  box.append(el("p", { class: "section-label", text: "회사 비교" }));
  box.append(el("h2", { text: "고른 회사와 같은 기준으로 나란히 보면?" }));
  box.append(el("p", { class: "muted", text: `${h.latest_year}년 · ${h.fs_div_name} 기준으로 맞춰 봅니다. 비교할 회사는 직접 고릅니다(최대 ${COMPARE_MAX}곳). 이 서비스는 순위나 업종 평균을 만들지 않습니다.` }));

  const input = el("input", { type: "search", placeholder: "비교할 회사 이름 (예: 신한지주, ㅅㅎㅈㅈ)", "aria-label": "비교할 회사 검색", autocomplete: "off" });
  const list = el("ul", { class: "suggest", role: "listbox", hidden: "" });
  const chips = el("div", { class: "cmp-chips" });
  const result = el("div", { class: "cmp-result" });
  box.append(el("div", { class: "cmp-picker" }, el("div", { class: "combo" }, input, list), chips), result);

  const drawChips = () => {
    chips.replaceChildren(el("span", { class: "cmp-chip base" }, el("i", { class: "cmp-dot", style: "background: var(--c1)" }), document.createTextNode(`${h.corp_name} (지금 보는 회사)`)));
    picked.forEach((p, i) => {
      const remove = el("button", { type: "button", "aria-label": `${p.corp_name} 빼기`, text: "×" });
      remove.addEventListener("click", () => { picked = picked.filter((x) => x.corp_code !== p.corp_code); savePicked(reportId, picked); drawChips(); run(); });
      chips.append(el("span", { class: "cmp-chip" }, el("i", { class: "cmp-dot", style: `background: var(${PALETTE[(i + 1) % PALETTE.length]})` }), document.createTextNode(p.corp_name), remove));
    });
  };

  let timer = null;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if (!q) { list.hidden = true; return; }
    timer = setTimeout(async () => {
      let res;
      try { res = await api(`/api/companies?q=${encodeURIComponent(q)}&limit=8`); } catch { return; }
      list.replaceChildren(...res.candidates.filter((c) => c.corp_code !== h.corp_code).map((c) => {
        const li = el("li", { role: "option" }, el("strong", { text: c.corp_name }), el("span", { class: "muted", text: c.stock_code || "" }));
        li.addEventListener("mousedown", (e) => {
          e.preventDefault();
          list.hidden = true;
          input.value = "";
          if (picked.some((p) => p.corp_code === c.corp_code)) return;
          if (picked.length >= COMPARE_MAX) { result.prepend(el("p", { class: "note", text: `비교할 회사는 최대 ${COMPARE_MAX}곳까지 고를 수 있습니다.` })); return; }
          picked = [...picked, { corp_code: c.corp_code, corp_name: c.corp_name }];
          savePicked(reportId, picked);
          drawChips();
          run();
        });
        return li;
      }));
      list.hidden = list.children.length === 0;
    }, 200);
  });
  input.addEventListener("blur", () => setTimeout(() => { list.hidden = true; }, 150));

  const run = async () => {
    if (token !== compareToken) return; // 화면을 다시 그렸으면 이전 요청은 버린다
    if (!picked.length) {
      result.replaceChildren(el("p", { class: "cmp-empty", text: "위에서 회사를 고르면 같은 연도·같은 기준의 지표가 여기에 나란히 보입니다." }));
      return;
    }
    let out;
    try {
      out = await api(`/api/reports/${reportId}/comparison`, { method: "POST", body: { corp_codes: picked.map((p) => p.corp_code) } });
    } catch (error) {
      result.replaceChildren(el("p", { class: "note", text: error.message || "비교하지 못했습니다." }));
      return;
    }
    if (token !== compareToken) return;
    const notes = [];
    if (out.pending.length) notes.push(el("p", { class: "note", text: `${out.pending.join(", ")}: DART에서 ${out.bsns_year} 사업보고서(${out.fs_div_name})를 받는 중입니다…` }));
    if (out.failed.length) notes.push(el("p", { class: "note", text: `${out.failed.join(", ")}: ${out.bsns_year}년 ${out.fs_div_name} 재무제표를 받지 못해 비교에서 뺐습니다.` }));
    result.replaceChildren(...notes, ...(out.comparison ? renderComparison(out.comparison) : []));
    if (out.pending.length) setTimeout(run, 1500);
  };
  drawChips();
  run();
  return box;
}

/** 참고 ③: 지표 하나의 최근 연도 값을 회사마다 막대 하나로. 막대 위에 값, 0선 아래는 음수. */
function companyBars(c, cmp) {
  const W = 320, H = 190, top = 26, bottom = 40, pad = 18;
  const last = c.series.map((s) => s.points[s.points.length - 1]);
  const vals = last.map((p) => (p.plot === null ? null : Number(p.plot)));
  const ok = vals.filter((v) => v !== null);
  const card = el("div", { class: "cmp-card" }, el("h4", { text: `${c.title} · ${cmp.year}년` }));
  if (!ok.length) { card.append(el("p", { class: "muted", text: "값이 없습니다." })); return card; }
  const lo = Math.min(0, ...ok), hi = Math.max(0, ...ok), span = hi - lo || 1;
  const y = (v) => top + (H - top - bottom) * (1 - (v - lo) / span);
  const slot = (W - pad * 2) / c.series.length;
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${c.title} 회사별 막대` });
  root.append(svg("line", { x1: pad, x2: W - pad, y1: y(0), y2: y(0), class: "axis zero" }));
  c.series.forEach((s, i) => {
    const cx = pad + slot * i + slot / 2;
    const v = vals[i];
    const name = svg("text", { x: cx, y: H - 20, class: "tick", "text-anchor": "middle" });
    name.textContent = s.name.length > 7 ? `${s.name.slice(0, 6)}…` : s.name;
    root.append(name);
    if (v === null) {
      const na = svg("text", { x: cx, y: y(0) - 6, class: "na", "text-anchor": "middle" });
      na.textContent = "–";
      root.append(na);
      return;
    }
    const bw = Math.min(46, slot * 0.6);
    root.append(svg("rect", { x: cx - bw / 2, width: bw, y: Math.min(y(v), y(0)), height: Math.max(2, Math.abs(y(v) - y(0))), rx: 5,
      fill: `var(${PALETTE[i % PALETTE.length]})` }, svgTitle(`${s.name}: ${last[i].readable}`)));
    const label = svg("text", { x: cx, y: v >= 0 ? y(v) - 6 : y(v) + 14, class: "bar-val", "text-anchor": "middle" });
    label.textContent = last[i].readable;
    root.append(label);
  });
  card.append(root);
  return card;
}

let cmpView = "metric";

/** 참고 ③처럼 줄이 회사, 칸이 지표인 표. 맨 아래 줄은 고른 회사들의 평균. */
function companyTable(cmp) {
  const groupRow = el("tr", {}, el("th", { rowspan: "2", text: `${cmp.year}년` }),
    ...cmp.groups.map((g) => el("th", { colspan: String(g.rows.length), scope: "colgroup", text: g.title })));
  const nameRow = el("tr", {}, ...cmp.groups.flatMap((g) => g.rows.map((r) => el("th", { scope: "col", text: r.name }))));
  const body = el("tbody", {}, ...cmp.companies.map((c, ci) => el("tr", {},
    el("th", { scope: "row", class: "cmp-company" }, el("i", { class: "cmp-dot", style: `background: var(${PALETTE[ci % PALETTE.length]})` }), document.createTextNode(c.name)),
    ...cmp.groups.flatMap((g) => g.rows.map((r) => el("td", { class: r.cells[ci].status === "ok" ? "" : "na-cell", text: r.cells[ci].display }))))));
  body.append(el("tr", { class: "cmp-avg-row" }, el("th", { scope: "row", text: `고른 ${cmp.companies.length}개사 평균` }),
    ...cmp.groups.flatMap((g) => g.rows.map((r) => el("td", { text: r.average ?? "–" })))));
  return el("table", { class: "cmp-table by-company" }, el("thead", {}, groupRow, nameRow), body);
}

function renderComparison(cmp) {
  const parts = [];
  if (cmp.mixed_note) parts.push(el("p", { class: "note sector-note", text: cmp.mixed_note }));
  const head = el("tr", {}, el("th", { text: `${cmp.year}년` }),
    ...cmp.companies.map((c, i) => el("th", {}, el("i", { class: "cmp-dot", style: `background: var(${PALETTE[i % PALETTE.length]})` }), document.createTextNode(c.name))),
    el("th", { class: "cmp-avg", text: `고른 ${cmp.companies.length}개사 평균` }));
  const body = el("tbody");
  for (const g of cmp.groups) {
    body.append(el("tr", { class: "cmp-group" }, el("th", { colspan: String(cmp.companies.length + 2), scope: "colgroup" },
      el("span", { class: "cmp-group-title", text: g.title }), document.createTextNode(` ${g.question}`))));
    for (const r of g.rows) {
      body.append(el("tr", {}, el("th", { scope: "row", text: r.name }),
        ...r.cells.map((c) => el("td", { class: c.status === "ok" ? "" : "na-cell", text: c.display })),
        el("td", { class: "cmp-avg", text: r.average ?? "–" })));
    }
  }
  parts.push(el("div", { class: "cmp-cards" }, ...cmp.charts.slice(0, 3).map((c) => companyBars(c, cmp))));
  const metricTable = el("table", { class: "cmp-table" }, el("thead", {}, head), body);
  const tableWrap = el("div", { class: "table-wrap cmp-table-wrap" });
  const views = [["metric", "지표별로 보기"], ["company", "회사별로 보기"]];
  const switcher = el("div", { class: "cmp-view", role: "group", "aria-label": "표 방향" });
  const drawTable = () => {
    tableWrap.replaceChildren(cmpView === "company" ? companyTable(cmp) : metricTable);
    switcher.replaceChildren(...views.map(([v, label]) => {
      const b = el("button", { type: "button", "aria-pressed": String(cmpView === v), text: label });
      b.addEventListener("click", () => { cmpView = v; drawTable(); });
      return b;
    }));
  };
  drawTable();
  parts.push(switcher, tableWrap);
  parts.push(el("p", { class: "muted cmp-note", text: `${cmp.average_note} 금액(규모, 현금흐름)은 회사 크기가 달라 평균을 내지 않습니다.` }));
  if (cmp.facts.length) parts.push(factList("차이를 숫자로", cmp.facts));
  const figures = cmp.charts.map((c) => chart(`${c.title} · 5년`, c.years, c.series.map((s) => ({ name: s.name, kind: "bar", points: s.points })), c.unit,
    "막대 색은 회사마다 같습니다. 같은 해의 막대끼리 비교합니다."));
  const more = el("details", { class: "cmp-more" }, el("summary", { text: "5년 흐름 차트 보기" }), el("div", { class: "chart-grid" }, ...figures));
  parts.push(more);
  parts.push(el("p", { class: "muted", text: `${cmp.notice}. 비교는 숫자의 차이만 보여 주며 어느 회사가 낫다는 평가가 아닙니다.` }));
  return parts;
}

const TL_SHOWN = 5;

function renderTimeline(tl) {
  const box = el("section", { class: "analysis-section", id: "section-timeline" });
  box.append(el("p", { class: "section-label", text: "공시 타임라인" }));
  box.append(el("h2", { text: "숫자가 변한 해에 어떤 공시가 있었나?" }));
  if (!tl.available) {
    box.append(el("p", { class: "muted", text: tl.note }));
    return box;
  }
  box.append(el("p", { class: "answer", text: tl.guide }));
  const filters = [["all", "전체"], ["A", "정기공시"], ["B", "주요사항보고"], ["corrected", "정정 공시만"]];
  let current = "all";
  const expanded = new Set(); // 묶음마다 처음 몇 건만 보이고 나머지는 접는다
  const feed = el("div", { class: "tl-feed" });
  const side = el("aside", { class: "tl-side" }, el("h3", { text: "분류" }));
  const draw = () => {
    feed.replaceChildren();
    for (const g of tl.groups) {
      const items = g.items.filter((i) => current === "all" || (current === "corrected" ? i.corrected : i.kind === current));
      const group = el("div", { class: "tl-group" });
      const head = el("div", { class: "tl-year" }, el("span", { class: "tl-dot" }), el("strong", { text: g.title }));
      if (g.points.length) {
        head.append(el("span", { class: "tl-points" }, ...g.points.map((p) => el("span", { class: `tl-point ${p.direction || ""}` },
          document.createTextNode(`${p.name} `), el("b", { text: `${p.direction === "up" ? "▲ " : p.direction === "down" ? "▼ " : ""}${p.text}` })))));
      }
      group.append(head);
      if (g.annual) {
        group.append(el("p", { class: "tl-annual" }, document.createTextNode("이 해의 변화 이유 확인: "),
          el("a", { href: g.annual.url, target: "_blank", rel: "noopener", text: `${g.annual.title} 원문 →` })));
      }
      if (!items.length) group.append(el("p", { class: "muted tl-empty", text: "이 분류의 공시가 없습니다." }));
      const shown = expanded.has(g.title) ? items : items.slice(0, TL_SHOWN);
      for (const i of shown) {
        group.append(el("a", { class: `tl-card kind-${i.kind}`, href: i.url, target: "_blank", rel: "noopener" },
          el("span", { class: "tl-meta" }, el("span", { class: "tl-kind", text: i.kind_name }), document.createTextNode(` · ${i.date}`),
            i.corrected ? el("span", { class: "tl-fix", text: "정정" }) : null),
          el("span", { class: "tl-title", text: i.title }),
          el("span", { class: "tl-no", text: `접수번호 ${i.rcept_no} · DART 원문 보기 →` })));
      }
      if (items.length > TL_SHOWN) {
        const open = expanded.has(g.title);
        const more = el("button", { type: "button", class: "tl-more", text: open ? "접기" : `${items.length - TL_SHOWN}건 더 보기` });
        more.addEventListener("click", () => { if (open) expanded.delete(g.title); else expanded.add(g.title); draw(); });
        group.append(more);
      }
      feed.append(group);
    }
  };
  for (const [value, label] of filters) {
    const id = `tl-filter-${value}`;
    const input = el("input", { type: "radio", name: "tl-filter", id, value });
    if (value === current) input.checked = true;
    input.addEventListener("change", () => { current = value; draw(); });
    side.append(el("label", { for: id }, input, document.createTextNode(` ${label}`)));
  }
  side.append(el("p", { class: "muted", text: `DART 공시검색 · ${tl.count}건 · 조회일 ${tl.fetched_at || "-"}` }));
  draw();
  box.append(el("div", { class: "tl-wrap" }, side, feed));
  return box;
}

/** 복사 메뉴(조언2 ③): 표 CSV·Markdown, 사실 문장, 리포트 주소. 글자는 서버가 만든다. */
function copyMenu(data) {
  const id = data.report_id ?? state.reportId;
  const items = [
    ["표 복사 (CSV, 엑셀용)", () => fetchText(`/api/reports/${id}/export?part=table&format=csv`)],
    ["표 복사 (Markdown)", () => fetchText(`/api/reports/${id}/export?part=table&format=md`)],
    ["사실 문장 복사 (출처 포함)", () => fetchText(`/api/reports/${id}/export?part=facts&format=md`)],
    ["이 리포트 주소 복사", async () => `${location.origin}/?report=${id}`],
  ];
  const menu = el("div", { class: "copy-menu", hidden: "" });
  const status = el("span", { class: "copy-status", role: "status" });
  const button = el("button", { type: "button", class: "hero-btn", "aria-expanded": "false", "aria-haspopup": "true", text: "복사 ▾" });
  button.addEventListener("click", (e) => {
    e.stopPropagation();
    menu.hidden = !menu.hidden;
    button.setAttribute("aria-expanded", String(!menu.hidden));
  });
  for (const [label, get] of items) {
    const b = el("button", { type: "button", text: label });
    b.addEventListener("click", async () => {
      menu.hidden = true;
      button.setAttribute("aria-expanded", "false");
      try {
        await copyText(await get());
        status.textContent = label.includes("주소") ? "주소를 복사했습니다. 이 PC에서만 열립니다." : "복사했습니다.";
      } catch {
        status.textContent = "복사하지 못했습니다. 다시 시도해 주세요.";
      }
      setTimeout(() => { status.textContent = ""; }, 3000);
    });
    menu.append(b);
  }
  document.addEventListener("click", () => { menu.hidden = true; button.setAttribute("aria-expanded", "false"); });
  return el("div", { class: "copy-wrap" }, button, menu, status);
}

async function fetchText(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(String(res.status));
  return res.text();
}

async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
  const area = el("textarea", { class: "sr-only" });
  area.value = text;
  document.body.append(area);
  area.select();
  const ok = document.execCommand("copy");
  area.remove();
  if (!ok) throw new Error("copy failed");
}

/** 핵심 타일 4개: 최근 연도 값, 전년 대비, 작은 추세선. 문자열은 모두 서버가 만든 것이다. */
function renderKpis(data, unitName) {
  // 참고 ④: 이름 + 오른쪽 위 증감 알약, 큰 값, 아래 가로 막대(5년 최저~최고 가운데 지금 위치)
  const box = el("div", { class: "kpis" });
  data.summary.forEach((s, i) => {
    const isWon = findCard(data, s.metric_key).unit === "won";
    const tile = el("a", { class: `kpi k${i + 1}`, href: `#metric-${s.metric_key}` });
    const c = s.change;
    const amount = c.percent || c.points;
    const pill = s.readable && (amount || c.label)
      ? el("span", { class: `kpi-pill ${c.direction || ""}`, title: "전년 대비", text: amount ? `${c.direction ? `${ARROWS[c.direction]} ` : ""}${amount.replace(/^[+-]/, "")}` : c.label })
      : null;
    tile.append(el("span", { class: "kpi-top" }, el("span", { class: "kpi-label", text: `${s.name.split(" (")[0]} · ${s.year}년` }), pill));
    tile.append(el("strong", { text: s.readable ? amountText(s.readable, s.display, unitName, isWon) : s.label }));
    if (s.range) {
      // C안(C-64): 회색 줄 위에 녹청 점 하나로 5년 최저~최고 가운데 올해 위치만 보인다
      const bar = el("span", { class: "kpi-bar", role: "img", "aria-label": `최근 ${s.range.years}년 가운데 위치 ${s.range.position}%` });
      const dot = el("span", { class: "kpi-dot" });
      dot.style.left = `${s.range.position}%`;
      bar.append(dot);
      tile.append(bar, el("span", { class: "kpi-range" }, el("span", { text: `최저 ${s.range.low_year}` }), el("span", { text: `최고 ${s.range.high_year}` })));
    }
    box.append(tile);
  });
  return el("div", {}, box, renderUpDown(data));
}

/** 연도별 증감 칸(C-64): 어느 해에 전년보다 늘고(▲ 빨강) 줄었는지(▼ 파랑). 색은 증감 뜻에만 쓴다. */
function renderUpDown(data) {
  const row = el("div", { class: "updown" });
  for (const s of data.summary) {
    if (!s.updown.years.length) continue;
    const marks = { up: "▲", down: "▼", flat: "–" };
    row.append(el("div", { class: "ud-box", "aria-label": `${s.name.split(" (")[0]} 전년 대비: 늘어난 해 ${s.updown.up}, 줄어든 해 ${s.updown.down}` },
      el("strong", { class: "ud-name", text: `${s.name.split(" (")[0]} · 전년 대비` }),
      el("span", { class: "ud-years" }, ...s.updown.years.map((y) => el("span", {
        class: `ud-year ${y.direction || "none"}`, title: `${y.year}년: ${y.direction === "up" ? "늘었다" : y.direction === "down" ? "줄었다" : y.direction === "flat" ? "같았다" : "비교할 수 없다"}`,
        text: `${String(y.year).slice(2)} ${y.direction ? marks[y.direction] : "·"}` })))));
  }
  return row;
}

/** 분석 순서 안내: 단계를 누르면 그 구역으로 간다. */
function renderSteps(data) {
  const list = el("ol", { class: "steps", "aria-label": "분석 순서" });
  data.steps.forEach((s, i) => {
    const body = [el("span", { class: "step-no", text: `${i + 1}` }), el("strong", { text: s.title })];
    if (s.note) body.push(el("span", { class: "step-items", text: s.note }));
    s.items.forEach((it) => body.push(el("span", { class: "step-items" }, document.createTextNode(`${it.name} `), el("b", { text: it.value }))));
    const src = data.header.sources[0];
    const href = s.target ? `#section-${s.target}` : src && src.source_url;
    const link = href ? el("a", { href, ...(s.target ? {} : { target: "_blank", rel: "noopener" }) }, ...body) : el("div", {}, ...body);
    list.append(el("li", {}, link));
  });
  return list;
}

/** 화면을 내리면 지금 보는 구역을 바로가기에 표시한다. */
let sectionWatcher = null;
function watchSections(nav) {
  if (sectionWatcher) sectionWatcher.disconnect();
  if (!("IntersectionObserver" in window)) return;
  const links = new Map([...nav.querySelectorAll("a")].map((a) => [a.getAttribute("href").slice(1), a]));
  sectionWatcher = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      links.forEach((a) => a.removeAttribute("aria-current"));
      links.get(e.target.id)?.setAttribute("aria-current", "true");
    }
  }, { rootMargin: "-20% 0px -70% 0px" });
  links.forEach((_, id) => { const target = document.getElementById(id); if (target) sectionWatcher.observe(target); });
}
