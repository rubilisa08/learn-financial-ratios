// 질문 도우미 창 (docs/08, D-20). 답과 인용은 서버가 검사한 것을 그대로 보여 준다.
"use strict";

const LEARNING_SUGGESTIONS = ["ROE는 왜 평균 자본총계로 나누나요?", "유동비율은 무엇을 보는 비율인가요?", "연결과 별도는 무엇이 다른가요?"];

function askItem(q) {
  const li = el("li", { class: "ask-item" });
  li.append(el("p", { class: "ask-q", text: q.question }));
  if (q.kind === "not_in_data") li.append(el("span", { class: "badge ask-kind", text: "자료로 답할 수 없는 질문" }));
  li.append(el("p", { class: "ask-a", text: q.text }));
  if (q.cited && q.cited.length) {
    const chips = el("p", { class: "ask-cited" }, document.createTextNode("근거: "));
    q.cited.forEach((c, i) => {
      if (i) chips.append(document.createTextNode(" · "));
      const label = `${c.name || c.metric_key} ${c.year}년`;
      const target = document.getElementById(`metric-${c.metric_key}`);
      chips.append(target ? el("a", { href: `#metric-${c.metric_key}`, text: label }) : document.createTextNode(label));
    });
    li.append(chips);
  }
  if (q.see_also && q.see_also.length) {
    // 확인할 곳에 접수번호(14자리)가 있으면 DART 원문으로 바로 간다(PRD 6-10 공시 근거 연결)
    const more = el("div", { class: "ask-more" }, el("strong", { text: "더 확인할 곳" }));
    const list = el("ul");
    for (const s of q.see_also) {
      const no = (s.match(/\b(\d{14})\b/) || [])[1];
      list.append(el("li", {}, no ? el("a", { href: `https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${no}`, target: "_blank", rel: "noopener", text: s }) : document.createTextNode(s)));
    }
    more.append(list);
    li.append(more);
  }
  const badge = q.source === "ai" && q.checked ? "AI가 쓴 문장 · 숫자는 코드가 확인함" : "고정 안내";
  li.append(el("span", { class: "badge", text: q.reused ? `${badge} · 저장된 답` : badge }));
  if (typeof linkTerms === "function") linkTerms(li.querySelector(".ask-a"));
  return li;
}

async function sendQuestion(question) {
  const input = $("ask-input");
  const button = $("ask-send");
  $("ask-error").hidden = true;
  button.disabled = true;
  input.disabled = true;
  const pending = el("li", { class: "ask-item muted", text: "답을 만드는 중… (최대 20초)" });
  $("ask-history").append(pending);
  try {
    const res = await api(`/api/reports/${state.reportId}/questions`, { method: "POST", body: { question, request_id: requestId() } });
    pending.replaceWith(askItem(res));
    input.value = "";
  } catch (error) {
    pending.remove();
    showError($("ask-error"), error);
  } finally {
    input.disabled = false;
    button.disabled = input.value.trim() === "";
    input.focus();
  }
}

async function renderAsk(data) {
  const panel = $("ask-panel");
  panel.hidden = false;
  if (panel.dataset.reportId === String(state.reportId)) return;
  panel.dataset.reportId = String(state.reportId);
  panel.open = false;
  $("ask-error").hidden = true;
  $("ask-history").replaceChildren();

  const suggestions = data.suggestions || (data.sections ? data.sections.map((s) => s.question) : LEARNING_SUGGESTIONS);
  $("ask-chips").replaceChildren(...suggestions.map((text) => {
    const chip = el("button", { type: "button", class: "chip", text });
    chip.addEventListener("click", () => sendQuestion(text));
    return chip;
  }));
  try {
    const res = await api(`/api/reports/${state.reportId}/questions`);
    $("ask-notice").textContent = res.notice;
    $("ask-history").replaceChildren(...res.questions.map(askItem));
  } catch (error) {
    showError($("ask-error"), error);
  }
}

$("ask-input").addEventListener("input", (e) => { $("ask-send").disabled = e.target.value.trim() === ""; });
$("ask-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("ask-form").requestSubmit(); }
});
$("ask-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const question = $("ask-input").value.trim();
  if (question) sendQuestion(question);
});
