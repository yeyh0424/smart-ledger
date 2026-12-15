(function () {
  var SYMBOL = { CNY: "¥", USD: "$", EUR: "€", JPY: "JP¥", GBP: "£", HKD: "HK$", TWD: "NT$" };
  var currency = "CNY";
  var currentMonth = "";

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function show(el, text, ok) { el.textContent = text; el.className = "msg " + (ok ? "ok" : "err"); }
  function fmt(n) { return Number(n).toFixed(2); }
  function sym() { return SYMBOL[currency] || currency; }
  function bjtNow() {
    return new Date(Date.now() + (8 * 60 + new Date().getTimezoneOffset()) * 60000);
  }
  function prevMonthStr() {
    var d = bjtNow();
    d.setDate(1); d.setDate(0);   // 上月最后一天
    return d.toISOString().slice(0, 7);
  }

  function api(method, path, body) {
    return fetch(path, {
      method: method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined
    }).then(function (r) {
      if (r.status === 401) { location.href = "/"; return null; }
      return r.json().then(function (d) { return { ok: r.ok, d: d }; });
    });
  }

  // —— 列表 ——
  function loadList() {
    return api("GET", "/api/settlements").then(function (res) {
      if (!res || !res.ok) return;
      var list = res.d.settlements;
      if (!list.length) {
        $("settleList").innerHTML = '<p class="sub empty">还没有已结算的月份。记满一个月后，每月 1 日会自动结算；也可以点右上「立即结算上月」。</p>';
        return;
      }
      var html = '<table class="entries"><thead><tr><th>月份</th><th>总支出</th><th>笔数</th><th>结算时间</th><th></th></tr></thead><tbody>';
      list.forEach(function (s) {
        html += "<tr><td>" + esc(s.month) + "</td>" +
          '<td class="amt">' + sym() + " " + fmt(s.total) + "</td>" +
          "<td>" + s.count + "</td>" +
          '<td class="note">' + esc((s.settledAt || "").slice(0, 16).replace("T", " ")) + "</td>" +
          '<td class="ops"><button data-view="' + esc(s.month) + '">查看报告</button></td></tr>';
      });
      $("settleList").innerHTML = html + "</tbody></table>";
      Array.prototype.forEach.call($("settleList").querySelectorAll("[data-view]"), function (btn) {
        btn.addEventListener("click", function () { showReport(btn.getAttribute("data-view")); });
      });
    });
  }

  // —— 报告详情 ——
  function renderReport(r) {
    currency = r.currency || currency;
    $("reportTitle").textContent = "📅 " + r.month + " 月度报告";
    $("settledAtText").textContent = "结算于 " + (r.settledAt || "").slice(0, 16).replace("T", " ") +
      " · 修改账目后可点「重新结算」更新";
    $("rSymbol").textContent = sym();
    $("rTotal").textContent = fmt(r.total);
    $("rSummary").textContent = "支出 " + r.count + " 笔 · 日均 " + sym() + " " + fmt(r.dailyAvg) +
      "（按 " + r.days + " 天计）";
    // —— 第七轮③：收入/支出/结余三栏（旧快照无 incomeTotal 则隐藏） ——
    var has3 = r.incomeTotal != null;
    $("r3col").hidden = !has3;
    if (has3) {
      $("r3out").textContent = "−" + fmt(r.total);
      $("r3in").textContent = "+" + fmt(r.incomeTotal);
      var bal = r.balance != null ? r.balance : r.incomeTotal - r.total;
      var balEl = $("r3bal");
      balEl.textContent = (bal >= 0 ? "+" : "−") + fmt(Math.abs(bal));
      balEl.className = bal >= 0 ? "in" : "out";
    }
    if (r.prevTotal > 0 && r.changePct != null) {
      var up = r.changePct > 0;
      $("rCompare").textContent = "上月（" + r.prevMonth + "）支出 " + sym() + " " + fmt(r.prevTotal) +
        "，环比" + (up ? "增加 +" : "减少 ") + r.changePct + "%";
      $("rCompare").style.color = up ? "var(--danger)" : "var(--brand-dark)";
    } else {
      $("rCompare").textContent = "上月（" + r.prevMonth + "）无账目，暂无环比";
      $("rCompare").style.color = "";
    }
    if (r.monthlyLimit) {
      $("rBudgetBox").hidden = false;
      var pct = r.percent || 0;
      var bar = $("rBudgetBar");
      bar.style.width = Math.min(100, pct) + "%";
      bar.className = "bar" + (pct >= 100 ? " danger" : pct >= 80 ? " warn" : "");
      $("rBudgetText").textContent = "该月支出为月上限的 " + pct + "%（上限 " + sym() + " " + fmt(r.monthlyLimit) + "）" +
        (pct >= 100 ? " · 超支" : pct >= 80 ? " · 接近上限" : "");
    } else {
      $("rBudgetBox").hidden = true;
    }
    $("rCategories").innerHTML = r.byCategory.map(function (c) {
      var col = LedgerColors.catColor(c.category);
      return '<span class="chip"' + LedgerColors.chipStyle(col) + ">" + LedgerColors.dot(col) +
        esc(c.category) + " " + fmt(c.total) + "（" + c.count + " 笔）</span>";
    }).join("");
    $("rMethods").innerHTML = r.byMethod.map(function (m) {
      return '<span class="chip">' + esc(m.method) + " " + fmt(m.total) + "（" + m.count + " 笔）</span>";
    }).join("");
    var max = 0;
    r.byDay.forEach(function (d) { if (d.total > max) max = d.total; });
    // —— 第八轮②：分类彩色堆叠柱（旧快照无 cats 回落单色柱） ——
    $("rDays").innerHTML = r.byDay.map(function (d) {
      var h = max > 0 ? Math.max(4, Math.round(d.total / max * 80)) : 4;
      var fill;
      if (d.cats && Object.keys(d.cats).length) {
        var segs = Object.keys(d.cats).map(function (c) { return { cat: c, amt: d.cats[c] }; })
          .sort(function (a, b) { return b.amt - a.amt; });
        fill = '<div class="daybar-fill stack" style="height:' + h + 'px">' + segs.map(function (sg) {
          var sh = Math.max(2, Math.round(sg.amt / d.total * h));
          return '<div class="stack-seg" style="height:' + sh + "px;background:" + LedgerColors.catColor(sg.cat) +
            '" title="' + esc(r.month + "-" + d.day + " " + sg.cat) + "：" + fmt(sg.amt) + '"></div>';
        }).join("") + "</div>";
      } else {
        fill = '<div class="daybar-fill" style="height:' + h + 'px"></div>';
      }
      return '<div class="daybar" title="' + esc(r.month + "-" + d.day) + "：" + fmt(d.total) + '">' +
        fill + '<div class="daybar-label">' + esc(d.day) + "</div></div>";
    }).join("");
    // —— 第八轮②：分类条形图（按分类色渲染） ——
    var cmax = 0;
    r.byCategory.forEach(function (c) { if (c.total > cmax) cmax = c.total; });
    $("rCatBars").innerHTML = r.byCategory.map(function (c) {
      var col = LedgerColors.catColor(c.category);
      var w = cmax > 0 ? Math.max(2, Math.round(c.total / cmax * 100)) : 0;
      return '<div class="cat-bar-row">' + LedgerColors.dot(col) +
        '<span class="cat-bar-name">' + esc(c.category) + "</span>" +
        '<span class="cat-bar-track"><span class="cat-bar-fill" style="width:' + w + "%;background:" + col + '"></span></span>' +
        '<b class="cat-bar-amt">' + fmt(c.total) + "</b></div>";
    }).join("");
    // —— 第七轮③：每日收支明细表（新快照才带 income/count） ——
    var newDays = r.byDay.length && r.byDay[0].income != null;
    $("rDayTableSec").hidden = !newDays;
    if (newDays) {
      var dh = '<table class="entries"><thead><tr><th>日期</th><th>支出</th><th>收入</th><th>笔数</th></tr></thead><tbody>';
      r.byDay.forEach(function (d) {
        dh += "<tr><td>" + esc(r.month + "-" + d.day) + "</td>" +
          '<td class="amt">' + (d.total ? "−" + fmt(d.total) : "—") + "</td>" +
          '<td class="amt income">' + (d.income ? "+" + fmt(d.income) : "—") + "</td>" +
          "<td>" + d.count + "</td></tr>";
      });
      $("rDayTable").innerHTML = dh + "</tbody></table>";
    }
    // —— 分类 × 支付方式交叉表 ——
    var ct = r.crossTable;
    var hasCross = ct && ct.rows && ct.rows.length;
    $("rCrossSec").hidden = !hasCross;
    if (hasCross) {
      var ch = '<table class="entries cross"><thead><tr><th>分类</th>' +
        ct.methods.map(function (m) { return "<th>" + esc(m) + "</th>"; }).join("") +
        "<th>合计</th></tr></thead><tbody>";
      ct.rows.forEach(function (row) {
        ch += "<tr><td>" + LedgerColors.catDot(row.category) + esc(row.category) + "</td>" +
          ct.methods.map(function (m) {
            return '<td class="amt">' + (row.byMethod[m] != null ? fmt(row.byMethod[m]) : "·") + "</td>";
          }).join("") +
          '<td class="amt"><b>' + fmt(row.total) + "</b></td></tr>";
      });
      $("rCross").innerHTML = ch + "</tbody></table>";
    }
    // —— 商家 TOP / 标签统计 ——
    var tm = r.topMerchants || [];
    $("rMerchantSec").hidden = !tm.length;
    if (tm.length) {
      var mh = '<table class="entries"><thead><tr><th>#</th><th>商家</th><th>支出</th><th>笔数</th></tr></thead><tbody>';
      tm.forEach(function (m, i) {
        mh += "<tr><td>" + (i + 1) + "</td><td>" + esc(m.merchant) + "</td>" +
          '<td class="amt">' + fmt(m.total) + "</td><td>" + m.count + "</td></tr>";
      });
      $("rMerchants").innerHTML = mh + "</tbody></table>";
    }
    var tags = r.byTag || [];
    $("rTagSec").hidden = !tags.length;
    if (tags.length) {
      $("rTags").innerHTML = tags.map(function (t) {
        return '<span class="chip"' + LedgerColors.chipStyle(LedgerColors.tagColor(t.tag)) + ">" +
          esc(t.tag) + " " + fmt(t.total) + "（" + t.count + " 笔）</span>";
      }).join("");
    }
    if (r.topEntries.length) {
      var html = '<table class="entries"><thead><tr><th>时间</th><th>分类</th><th>金额</th><th>方式</th><th>备注</th></tr></thead><tbody>';
      r.topEntries.forEach(function (e) {
        html += "<tr><td>" + esc(e.spentAt.slice(5, 16).replace("T", " ")) + "</td>" +
          "<td>" + LedgerColors.catDot(e.category) + esc(e.category) + "</td>" +
          '<td class="amt">' + fmt(e.amount) + "</td>" +
          "<td>" + esc(e.payMethod) + "</td>" +
          '<td class="note">' + esc(e.note || "—") + "</td></tr>";
      });
      $("rTop").innerHTML = html + "</tbody></table>";
    } else {
      $("rTop").innerHTML = '<p class="sub empty">无</p>';
    }
  }

  function showReport(month) {
    return api("GET", "/api/settlements/" + month).then(function (res) {
      if (!res) return;
      if (!res.ok) { show($("listMsg"), res.d.error || "加载失败", false); return; }
      currentMonth = month;
      renderReport(res.d);
      $("listCard").hidden = true;
      $("reportCard").hidden = false;
      show($("reportMsg"), "", true);
      window.scrollTo(0, 0);
    });
  }

  $("backBtn").addEventListener("click", function () {
    $("reportCard").hidden = true;
    $("listCard").hidden = false;
    currentMonth = "";
    loadList();
  });

  $("resettleBtn").addEventListener("click", function () {
    if (!currentMonth) return;
    api("POST", "/api/settlements/" + currentMonth + "/refresh").then(function (res) {
      if (!res) return;
      if (!res.ok) { show($("reportMsg"), res.d.error || "重新结算失败", false); return; }
      renderReport(res.d);
      show($("reportMsg"), "已按最新账目重新结算 ✓", true);
    });
  });

  $("exportReportBtn").addEventListener("click", function () {
    if (!currentMonth) return;
    location.href = "/api/settlements/" + currentMonth + "/export";
  });

  $("settlePrevBtn").addEventListener("click", function () {
    var pm = prevMonthStr();
    api("POST", "/api/settlements/" + pm + "/refresh").then(function (res) {
      if (!res) return;
      if (!res.ok) { show($("listMsg"), res.d.error || "结算失败", false); return; }
      show($("listMsg"), pm + " 结算完成 ✓", true);
      loadList().then(function () { showReport(pm); });
    });
  });

  $("logoutBtn").addEventListener("click", function () {
    fetch("/api/auth/logout", { method: "POST" }).then(function () { location.href = "/"; });
  });

  // —— 初始化 ——
  api("GET", "/api/profile").then(function (res) {
    if (res && res.ok) currency = res.d.currency;
    return api("GET", "/api/meta");
  }).then(function (res) {
    if (res && res.ok) LedgerColors.setCategories(res.d.categoryColors);
    return loadList();
  });
})();