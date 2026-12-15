/* 第八轮：多色彩识别 + 主题配色（全站共享） */
window.LedgerColors = (function () {
  var PALETTE = ["#e05d5d", "#3b82c4", "#e8873d", "#8a63d2", "#d25fa8",
                 "#2fa3a0", "#5b8c3e", "#6f7bd9", "#c9a227", "#8a97a5",
                 "#16a34a", "#0ea5e9", "#f59e0b", "#ef4444", "#8b5cf6",
                 "#ec4899", "#14b8a6", "#84cc16", "#f97316", "#64748b"];
  var THEMES = ["default", "warm", "forest", "violet", "dark"];
  var catMap = {};

  function hash(s) {
    var h = 0;
    for (var i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
    return h;
  }
  function setCategories(m) { catMap = m || {}; }
  function catColor(c) { return catMap[c] || PALETTE[hash("cat:" + c) % PALETTE.length]; }
  function tagColor(t) { return PALETTE[hash("tag:" + t) % PALETTE.length]; }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function dot(c) { return '<span class="cat-dot" style="background:' + esc(c) + '"></span>'; }
  function catDot(category) { return dot(catColor(category)); }
  function chipStyle(c) { return ' style="border-color:' + esc(c) + ";color:" + esc(c) + '"'; }
  function tagChip(t) { return '<span class="mini-tag"' + chipStyle(tagColor(t)) + ">" + esc(t) + "</span>"; }

  // —— 主题：localStorage 即时生效，个人信息页保存后随账号持久化 ——
  function applyTheme(t) {
    if (THEMES.indexOf(t) < 0) t = "default";
    document.documentElement.setAttribute("data-theme", t);
    try { localStorage.setItem("ledgerTheme", t); } catch (e) {}
  }
  try {
    var saved = localStorage.getItem("ledgerTheme");
    if (saved && THEMES.indexOf(saved) >= 0) document.documentElement.setAttribute("data-theme", saved);
  } catch (e) {}

  return {
    PALETTE: PALETTE, THEMES: THEMES, setCategories: setCategories,
    catColor: catColor, tagColor: tagColor, dot: dot, catDot: catDot,
    chipStyle: chipStyle, tagChip: tagChip, applyTheme: applyTheme
  };
})();