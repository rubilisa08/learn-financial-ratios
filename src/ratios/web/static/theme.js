// 화면을 그리기 전에 테마를 정한다(C-63). CSP(script-src 'self') 때문에 HTML 안에 두지 않고 파일로 둔다(C-70).
"use strict";
document.documentElement.dataset.theme = (function () {
  try { return localStorage.getItem("ratios.theme") || "light"; } catch (e) { return "light"; }
})();
