(function () {
  var state = { months: 12, cats: [], currency: "CNY", series: [] };
  var EXP = "#e05d5d", INC = "#2fa36b", BAL = "#3b82c4";

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function fmt(n) { return Number(n).toFixed(2); }
  function api(path) {
    return fetch(path).then(function (r) {
      if (r.status === 401) { location.href = "/"; return null; }
      return r.json().then(function (d) { return { ok: r.ok, d: d }; });
    });
  }

  function renderSummary(s) {
    var sum = s.summary;
    var sym = { CNY: "¥", USD: "$", EUR: "€", JPY: "JP¥", GBP: "£", HKD: "HK$", TWD: "NT$" }[s.currency] || s.currency;
    function tile(label, val, cls) {
      return '<div class="trend-tile' + (cls ? " " + cls : "") + '"><span class="hint">' + label +
        "</span><b>" + val + "</b></div>";
    }
    var html = "";
    html += tile("总支出", sym + " " + fmt(sum.totalExpense), "out");
    html += tile("总收入", sym + " " + fmt(sum.totalIncome), "in");
    html += tile("总结余", (sum.balance >= 0 ? "+" : "−") + sym + " " + fmt(Math.abs(sum.balance)), sum.balance < 0 ? "out" : "in");
    html += tile("储蓄率（结余÷收入）", sum.savingsRate == null ? "—" : sum.savingsRate + "%", sum.savingsRate != null && sum.savingsRate < 0 ? "out" : "");
    html += tile("月均支出（有数据 " + sum.activeMonths + " 个月）", sym + " " + fmt(sum.avgExpense));
    html += tile("最高消费月", sum.maxMonth ? sum.maxMonth.month + " · " + fmt(sum.maxMonth.expense) : "—", "out");
    html += tile("最低消费月", sum.minMonth ? sum.minMonth.month + " · " + fmt(sum.minMonth.expense) : "—", "in");
    $("trendSummary").innerHTML = html;
    $("rangeLabel").textContent = s.range.from + " ~ " + s.range.to + " · 实时聚合账目，不影响月报结算快照";
  }

  // —— 零依赖 SVG：收支柱状 + 结余折线（负结余落到零线下方） ——
  function renderMain(series) {
    var box = $("trendChart");
    var hasData = series.some(function (s) { return s.expense > 0 || s.income > 0; });
    if (!hasData) { box.innerHTML = '<p class="sub empty">该时间段还没有账目，先去记一笔吧 ✍️</p>'; return; }
    var W = 760, H = 260, top = 14, bottom = 226, left = 8;
    var vmax = 1, vmin = 0;
    series.forEach(function (s) {
      vmax = Math.max(vmax, s.expense, s.income, s.balance);
      vmin = Math.min(vmin, s.balance);
    });
    function y(v) { return top + (vmax - v) / (vmax - vmin) * (bottom - top); }
    var slot = (W - left * 2) / series.length;
    var bw = Math.min(20, slot * 0.3);
    var svg = '<svg viewBox="0 0 ' + W + " " + H + '" class="trend-svg" role="img" aria-label="收支结余趋势图">';
    svg += '<line x1="' + left + '" y1="' + y(0) + '" x2="' + (W - left) + '" y2="' + y(0) + '" class="zero-line"/>';
    var pts = [];
    series.forEach(function (s, i) {
      var cx = left + slot * i + slot / 2;
      var ey = y(s.expense), iy = y(s.income), y0 = y(0);
      svg += '<rect x="' + (cx - bw - 1) + '" y="' + ey + '" width="' + bw + '" height="' + Math.max(0, y0 - ey) +
        '" fill="' + EXP + '" rx="2"><title>' + s.month + " 支出 " + fmt(s.expense) + "</title></rect>";
      svg += '<rect x="' + (cx + 1) + '" y="' + iy + '" width="' + bw + '" height="' + Math.max(0, y0 - iy) +
        '" fill="' + INC + '" rx="2"><title>' + s.month + " 收入 " + fmt(s.income) + "</title></rect>";
      pts.push([cx, y(s.balance), s]);
      svg += '<text x="' + cx + '" y="' + (H - 12) + '" text-anchor="middle" class="axis-label">' +
        s.month.slice(2).replace("-", "/") + "</text>";
    });
    svg += '<polyline points="' + pts.map(function (p) { return p[0] + "," + p[1]; }).join(" ") +
      '" fill="none" stroke="' + BAL + '" stroke-width="2"/>';
    pts.forEach(function (p) {
      svg += '<circle cx="' + p[0] + '" cy="' + p[1] + '" r="3.5" fill="' + BAL + '"><title>' +
        p[2].month + " 结余 " + (p[2].balance >= 0 ? "+" : "−") + fmt(Math.abs(p[2].balance)) + "</title></circle>";
    });
    svg += "</svg>";
    box.innerHTML = svg;
  }

  // —— 分类对比折线（沿用全站分类配色） ——
  function renderCats(cats) {
    var box = $("catChart"), legend = $("catLegend");
    if (!cats.length) { box.innerHTML = ""; legend.innerHTML = ""; return; }
    var W = 760, H = 240, top = 14, bottom = 206, left = 8;
    var vmax = 1;
    cats.forEach(function (c) { c.points.forEach(function (p) { vmax = Math.max(vmax, p.total); }); });
    var slot = (W - left * 2) / state.series.length;
    function y(v) { return top + (vmax - v) / vmax * (bottom - top); }
    var svg = '<svg viewBox="0 0 ' + W + " " + H + '" class="trend-svg" role="img" aria-label="分类趋势对比图">';
    svg += '<line x1="' + left + '" y1="' + bottom + '" x2="' + (W - left) + '" y2="' + bottom + '" class="zero-line"/>';
    state.series.forEach(function (s, i) {
      svg += '<text x="' + (left + slot * i + slot / 2) + '" y="' + (H - 12) +
        '" text-anchor="middle" class="axis-label">' + s.month.slice(2).replace("-", "/") + "</text>";
    });
    cats.forEach(function (c) {
      var col = LedgerColors.catColor(c.category);
      var pts = c.points.map(function (p, i) { return [left + slot * i + slot / 2, y(p.total), p]; });
      svg += '<polyline points="' + pts.map(function (p) { return p[0] + "," + p[1]; }).join(" ") +
        '" fill="none" stroke="' + col + '" stroke-width="2"/>';
      pts.forEach(function (p) {
        svg += '<circle cx="' + p[0] + '" cy="' + p[1] + '" r="3.5" fill="' + col + '"><title>' +
          esc(c.category) + " " + p[2].month + " " + fmt(p[2].total) + "</title></circle>";
      });
    });
    svg += "</svg>";
    box.innerHTML = svg;
    legend.innerHTML = cats.map(function (c) {
      var total = c.points.reduce(function (a, p) { return a + p.total; }, 0);
      return "<span>" + LedgerColors.dot(LedgerColors.catColor(c.category)) + esc(c.category) +
        " <b>" + fmt(total) + "</b></span>";
    }).join("");
  }

  function load() {
    var q = "/api/trends?months=" + state.months;
    if (state.cats.length) q += "&cats=" + encodeURIComponent(state.cats.join(","));
    return api(q).then(function (res) {
      if (!res) return;
      if (!res.ok) { $("trendChart").innerHTML = '<p class="sub empty">' + esc(res.d.error || "加载失败") + "</p>"; return; }
      state.currency = res.d.currency;
      state.series = res.d.series;
      renderSummary(res.d);
      renderMain(res.d.series);
      renderCats(res.d.categories || []);
    });
  }

  function renderCatPick(categories) {
    $("catPick").innerHTML = categories.map(function (c) {
      return '<label class="cat-check">' + LedgerColors.dot(LedgerColors.catColor(c)) +
        '<input type="checkbox" value="' + esc(c) + '"> ' + esc(c) + "</label>";
    }).join("");
  }

  $("monthsSel").addEventListener("change", function () { state.months = Number(this.value); load(); });
  $("catApplyBtn").addEventListener("click", function () {
    var picked = [];
    Array.prototype.forEach.call($("catPick").querySelectorAll("input:checked"), function (cb) { picked.push(cb.value); });
    var msg = $("catMsg");
    if (picked.length && picked.length < 2) { msg.textContent = "请至少勾选 2 个分类对比"; msg.className = "msg err"; return; }
    if (picked.length > 4) { msg.textContent = "最多同时对比 4 个分类"; msg.className = "msg err"; return; }
    msg.textContent = ""; msg.className = "msg";
    state.cats = picked;
    load();
  });
  $("catClearBtn").addEventListener("click", function () {
    Array.prototype.forEach.call($("catPick").querySelectorAll("input:checked"), function (cb) { cb.checked = false; });
    state.cats = [];
    $("catMsg").textContent = "";
    load();
  });
  $("logoutBtn").addEventListener("click", function () {
    fetch("/api/auth/logout", { method: "POST" }).then(function () { location.href = "/"; });
  });

  // 初始化：主题随账号 → 分类色 → 数据
  api("/api/auth/me").then(function (res) {
    if (!res || !res.ok) return;
    LedgerColors.applyTheme(res.d.theme || "default");
    return api("/api/meta");
  }).then(function (res) {
    if (!res) return;
    if (res.ok) {
      LedgerColors.setCategories(res.d.categoryColors);
      renderCatPick(res.d.categories);
    }
    return load();
  }).catch(function () {
    $("trendChart").innerHTML = '<p class="sub empty">加载失败，请刷新重试</p>';
  });
})();