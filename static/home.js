(function () {
  var SYMBOL = { CNY: "¥", USD: "$", EUR: "€", JPY: "JP¥", GBP: "£", HKD: "HK$", TWD: "NT$" };
  var state = { month: "", page: 1, pageSize: 20, category: "", method: "", pages: 1, currency: "CNY" };
  var editing = null;

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function show(el, text, ok) { el.textContent = text; el.className = "msg " + (ok ? "ok" : "err"); }
  function fmt(n) { return Number(n).toFixed(2); }
  function bjtNowLocal() {
    var d = new Date(Date.now() + (8 * 60 + new Date().getTimezoneOffset()) * 60000);
    return d.toISOString().slice(0, 16);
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

  function loadStats() {
    return api("GET", "/api/stats?month=" + state.month).then(function (res) {
      if (!res || !res.ok) return;
      var s = res.d;
      state.currency = s.currency;
      $("currencySymbol").textContent = SYMBOL[s.currency] || s.currency;
      $("totalText").textContent = fmt(s.total);
      $("countText").textContent = "共 " + s.count + " 笔（支出 " + (s.expenseCount != null ? s.expenseCount : s.count) +
        (s.incomeCount ? " · 收入 " + s.incomeCount : "") + "）";
      $("monthLabel").textContent = state.month + " 支出";
      var inc = $("incomeText");
      if (s.incomeTotal) {
        inc.hidden = false;
        inc.textContent = "收入 +" + fmt(s.incomeTotal) + " · 结余 " +
          (s.balance >= 0 ? "+" : "−") + fmt(Math.abs(s.balance));
        inc.className = "sub income-line" + (s.balance < 0 ? " neg" : "");
      } else {
        inc.hidden = true;
      }
      if (s.monthlyLimit) {
        $("budgetBox").hidden = false;
        var pct = s.percent || 0;
        var bar = $("budgetBar");
        bar.style.width = Math.min(100, pct) + "%";
        bar.className = "bar" + (pct >= 100 ? " danger" : pct >= 80 ? " warn" : "");
        $("budgetText").textContent = "已用月上限的 " + pct + "%（上限 " +
          (SYMBOL[s.currency] || "") + " " + fmt(s.monthlyLimit) + "）" +
          (pct >= 100 ? " · 已超支！" : pct >= 80 ? " · 接近上限，注意控制" : "");
      } else {
        $("budgetBox").hidden = true;
      }
      var html = "";
      var budgets = s.categoryBudgets || {};
      s.byCategory.slice(0, 6).forEach(function (c) {
        var col = LedgerColors.catColor(c.category);
        var b = budgets[c.category];
        if (b) {
          var pct = c.total / b * 100;
          html += '<span class="chip chip-budget' + (pct >= 100 ? " over" : "") + '"' + LedgerColors.chipStyle(col) + ">" +
            LedgerColors.dot(col) + esc(c.category) + " " + fmt(c.total) + " / " + fmt(b) +
            '<span class="mini-progress"><span class="mini-bar' +
            (pct >= 100 ? " danger" : pct >= 80 ? " warn" : "") + '" style="width:' + Math.min(100, pct).toFixed(1) + '%"></span></span></span>';
        } else {
          html += '<span class="chip"' + LedgerColors.chipStyle(col) + ">" + LedgerColors.dot(col) +
            esc(c.category) + " " + fmt(c.total) + "</span>";
        }
      });
      $("breakdown").innerHTML = html;
      renderDonut(s);
    });
  }

  // —— 第八轮②：分类彩色环形图（纯 SVG，零依赖） ——
  function renderDonut(s) {
    var box = $("donutBox");
    var cats = s.byCategory || [];
    if (!s.total || !cats.length) { box.hidden = true; return; }
    box.hidden = false;
    var R = 48, C = 2 * Math.PI * R, offset = 0;
    var svg = '<svg viewBox="0 0 120 120" width="150" height="150" role="img" aria-label="分类支出环形图">' +
      '<g transform="rotate(-90 60 60)">';
    cats.forEach(function (c) {
      var frac = c.total / s.total;
      var len = frac * C;
      svg += '<circle cx="60" cy="60" r="' + R + '" fill="none" stroke="' + LedgerColors.catColor(c.category) +
        '" stroke-width="16" stroke-dasharray="' + len.toFixed(2) + " " + (C - len).toFixed(2) +
        '" stroke-dashoffset="' + (-offset).toFixed(2) + '">' +
        "<title>" + esc(c.category) + " " + fmt(c.total) + "（" + (frac * 100).toFixed(1) + "%）</title></circle>";
      offset += len;
    });
    svg += "</g>" +
      '<text x="60" y="57" text-anchor="middle" class="donut-num">' + fmt(s.total) + "</text>" +
      '<text x="60" y="72" text-anchor="middle" class="donut-cap">月支出</text></svg>';
    $("donutSvg").innerHTML = svg;
    var budgets = s.categoryBudgets || {};
    $("donutLegend").innerHTML = cats.map(function (c) {
      var col = LedgerColors.catColor(c.category);
      var b = budgets[c.category];
      return '<div class="legend-item">' + LedgerColors.dot(col) + "<span>" + esc(c.category) +
        "</span><b>" + fmt(c.total) + (b ? " / " + fmt(b) : "") + "</b>" +
        (b && c.total >= b ? '<span class="mini-tag over">超预算</span>' : "") +
        '<span class="hint">' + (c.total / s.total * 100).toFixed(1) + "%</span></div>";
    }).join("");
  }

  var REIMB = { none: "无需报销", pending: "待报销", done: "已报销" };

  function detailHtml(e) {
    var rows = [
      ["类型", e.kind === "income" ? "收入" : "支出"],
      ["商家/地点", e.merchant || "—"],
      ["备注", e.note || "—"],
      ["标签", (e.tags && e.tags.length) ? e.tags.join("、") : "—"],
      ["报销状态", REIMB[e.reimburse] || e.reimburse],
      ["来源", { ocr: "票据识别（OCR）", import: "CSV 导入", recurring: "周期记账", backup: "备份导入" }[e.source] || "手动记账"],
      ["消费时间", e.spentAt.replace("T", " ").slice(0, 19)],
      ["创建时间", (e.createdAt || "").replace("T", " ").slice(0, 19)],
      ["最后修改", (e.updatedAt || e.createdAt || "").replace("T", " ").slice(0, 19)]
    ];
    var html = '<div class="entry-detail"><dl>';
    rows.forEach(function (r) {
      html += "<dt>" + esc(r[0]) + "</dt><dd>" + esc(r[1]) + "</dd>";
    });
    html += "</dl>";
    if (e.uploadId && e.receipt) {
      html += '<div class="receipt-box"><p class="hint">关联票据：' + esc(e.receipt.filename) + "</p>";
      if (e.receipt.isImage) {
        html += '<a href="/api/uploads/' + e.uploadId + '/file" target="_blank" rel="noreferrer">' +
          '<img class="receipt-img" src="/api/uploads/' + e.uploadId + '/file" alt="票据原图"></a>';
      } else {
        html += '<a class="btn ghost" href="/api/uploads/' + e.uploadId + '/file" target="_blank" rel="noreferrer">查看票据文件</a>';
      }
      html += "</div>";
    } else if (e.uploadId) {
      html += '<p class="hint">关联票据文件已被删除</p>';
    }
    return html + "</div>";
  }

  function renderList(d) {
    state.pages = Math.max(1, Math.ceil(d.total / state.pageSize));
    $("pageText").textContent = "第 " + d.page + "/" + state.pages + " 页 · 筛选支出合计 " + fmt(d.sum) +
      (d.incomeSum ? " · 收入合计 +" + fmt(d.incomeSum) : "");
    $("prevBtn").disabled = d.page <= 1;
    $("nextBtn").disabled = d.page >= state.pages;
    if (!d.entries.length) {
      $("entryList").innerHTML = '<p class="sub empty">本月还没有账目，记一笔试试 ✍️</p>';
      return;
    }
    var html = '<table class="entries"><thead><tr><th>时间</th><th>分类</th><th>商家</th><th>金额</th><th>方式</th><th></th></tr></thead><tbody>';
    d.entries.forEach(function (e) {
      var income = e.kind === "income";
      var tagHtml = (e.tags || []).map(function (t) { return LedgerColors.tagChip(t); }).join("");
      html += "<tr>" +
        "<td>" + esc(e.spentAt.slice(5, 16).replace("T", " ")) + "</td>" +
        "<td>" + LedgerColors.catDot(e.category) + esc(e.category) + (tagHtml ? "<br>" + tagHtml : "") + "</td>" +
        "<td>" + esc(e.merchant || "—") + (e.reimburse === "pending" ? ' <span class="mini-tag reimb">待报销</span>' : "") + "</td>" +
        '<td class="amt' + (income ? " income" : "") + '">' + (income ? "+" : "−") + fmt(e.amount) + "</td>" +
        "<td>" + esc(e.payMethod) + "</td>" +
        '<td class="ops"><button data-detail="' + e.id + '">详情</button>' +
        '<button data-edit="' + e.id + '">编辑</button>' +
        '<button data-del="' + e.id + '" class="del">删除</button></td>' +
        "</tr>" +
        '<tr class="detail-row" id="detail-' + e.id + '" hidden><td colspan="6">' + detailHtml(e) + "</td></tr>";
    });
    $("entryList").innerHTML = html + "</tbody></table>";
    Array.prototype.forEach.call($("entryList").querySelectorAll("[data-detail]"), function (btn) {
      btn.addEventListener("click", function () {
        var row = $("detail-" + btn.getAttribute("data-detail"));
        row.hidden = !row.hidden;
        btn.textContent = row.hidden ? "详情" : "收起";
      });
    });
    Array.prototype.forEach.call($("entryList").querySelectorAll("[data-edit]"), function (btn) {
      btn.addEventListener("click", function () { startEdit(Number(btn.getAttribute("data-edit"))); });
    });
    Array.prototype.forEach.call($("entryList").querySelectorAll("[data-del]"), function (btn) {
      btn.addEventListener("click", function () { delEntry(Number(btn.getAttribute("data-del"))); });
    });
  }

  var lastEntries = [];
  function loadEntries() {
    var q = "/api/entries?month=" + state.month + "&page=" + state.page + "&pageSize=" + state.pageSize;
    if (state.category) q += "&category=" + encodeURIComponent(state.category);
    if (state.method) q += "&method=" + encodeURIComponent(state.method);
    return api("GET", q).then(function (res) {
      if (!res || !res.ok) return;
      lastEntries = res.d.entries;
      renderList(res.d);
    });
  }

  function refresh() { return Promise.all([loadStats(), loadEntries(), loadAlerts()]); }

  // —— 第五部分：上限提醒横幅 + 第九轮①：分类预算超支横幅 ——
  function loadAlerts() {
    return api("GET", "/api/alerts?month=" + state.month).then(function (res) {
      if (!res || !res.ok) return;
      var box = $("alertBanner");
      var pending = res.d.alerts.filter(function (a) { return !a.acked; });
      var top = pending.filter(function (a) { return a.level === "danger"; })[0] || pending[0];
      var catPending = (res.d.catAlerts || []).filter(function (a) { return !a.acked; });
      if (!top && !catPending.length) { box.hidden = true; box.innerHTML = ""; return; }
      var danger = top ? top.level === "danger" : true;
      box.className = "alert-banner " + (danger ? "danger" : "warn");
      box.hidden = false;
      var html = "";
      if (top) {
        html += '<div class="alert-line"><span>' + (top.level === "danger" ? "🚨 <b>已超出月支出上限！</b>" : "⚠️ <b>接近月支出上限</b>") +
          " 本月已支出 " + (SYMBOL[top.currency] || SYMBOL[state.currency] || "¥") + " " + fmt(top.total) +
          "，为上限（" + fmt(top.monthlyLimit) + "）的 <b>" + top.percent + "%</b>" +
          (top.level === "danger" ? "，请立即控制支出。" : "，请注意控制支出。") + "</span>" +
          '<button type="button" data-ack="' + top.id + '">知道了</button></div>';
      }
      catPending.forEach(function (a) {
        html += '<div class="alert-line"><span>🚨 分类「<b>' + esc(a.category) + "</b>」已超预算：已用 " +
          fmt(a.total) + " / 预算 " + fmt(a.budget) + "（<b>" + a.percent + "%</b>）</span>" +
          '<button type="button" data-cack="' + a.id + '">知道了</button></div>';
      });
      box.innerHTML = html;
      Array.prototype.forEach.call(box.querySelectorAll("[data-ack]"), function (btn) {
        btn.addEventListener("click", function () {
          api("POST", "/api/alerts/" + btn.getAttribute("data-ack") + "/ack").then(function (r) {
            if (r && r.ok) loadAlerts();
          });
        });
      });
      Array.prototype.forEach.call(box.querySelectorAll("[data-cack]"), function (btn) {
        btn.addEventListener("click", function () {
          api("POST", "/api/alerts/cat/" + btn.getAttribute("data-cack") + "/ack").then(function (r) {
            if (r && r.ok) loadAlerts();
          });
        });
      });
    });
  }

  function startEdit(id) {
    var e = lastEntries.filter(function (x) { return x.id === id; })[0];
    if (!e) return;
    editing = id;
    $("editId").value = id;
    $("kind").value = e.kind || "expense";
    $("amount").value = e.amount;
    $("category").value = e.category;
    $("merchant").value = e.merchant || "";
    $("payMethod").value = e.payMethod;
    $("spentAt").value = e.spentAt.slice(0, 16);
    $("tags").value = (e.tags || []).join(", ");
    $("reimburse").value = e.reimburse || "none";
    $("note").value = e.note || "";
    $("formTitle").textContent = "✏️ 编辑账目 #" + id;
    $("saveBtn").textContent = "保存修改";
    $("cancelEditBtn").hidden = false;
    $("entryForm").scrollIntoView({ behavior: "smooth" });
  }

  function endEdit() {
    editing = null;
    $("editId").value = "";
    $("entryForm").reset();
    $("spentAt").value = bjtNowLocal();
    $("formTitle").textContent = "✍️ 记一笔";
    $("saveBtn").textContent = "保存";
    $("cancelEditBtn").hidden = true;
  }

  function delEntry(id) {
    if (!confirm("确定删除这笔账目吗？删除后进入回收站，保留 30 天可恢复。")) return;
    api("DELETE", "/api/entries/" + id).then(function (res) {
      if (res && res.ok) { show($("entryMsg"), "已删除（可在回收站恢复）✓", true); refresh(); }
      else if (res) show($("entryMsg"), res.d.error || "删除失败", false);
    });
  }

  $("entryForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var body = {
      kind: $("kind").value,
      amount: Number($("amount").value),
      category: $("category").value.trim(),
      merchant: $("merchant").value.trim(),
      payMethod: $("payMethod").value,
      spentAt: $("spentAt").value,
      tags: $("tags").value.split(/[,，、;；]+/).map(function (t) { return t.trim(); }).filter(Boolean),
      reimburse: $("reimburse").value,
      note: $("note").value.trim()
    };
    var req = editing ? api("PUT", "/api/entries/" + editing, body) : api("POST", "/api/entries", body);
    req.then(function (res) {
      if (!res) return;
      if (!res.ok) { show($("entryMsg"), res.d.error || "保存失败", false); return; }
      show($("entryMsg"), editing ? "修改已保存 ✓" : "已记账 ✓", true);
      var savedMonth = body.spentAt.slice(0, 7);
      endEdit();
      if (savedMonth !== state.month) { state.month = savedMonth; $("monthPicker").value = savedMonth; }
      state.page = 1;
      refresh().then(loadMeta);
    }).catch(function () { show($("entryMsg"), "网络异常，请重试", false); });
  });

  $("cancelEditBtn").addEventListener("click", function () { endEdit(); show($("entryMsg"), "", true); });
  $("monthPicker").addEventListener("change", function () {
    if (!this.value) return;
    state.month = this.value; state.page = 1; refresh();
    if (typeof speakReset === "function") speakReset();
  });

  // MOSS 语音播报本月账单（后端代理本机 8801，同源取 WAV）
  var speakBtn = $("speakBtn"), speakAudio = null, speakBlob = null;
  function speakReset(label) {
    if (speakAudio) { speakAudio.pause(); speakAudio = null; }
    if (speakBlob) { URL.revokeObjectURL(speakBlob); speakBlob = null; }
    speakBtn.disabled = false;
    speakBtn.textContent = label || "🔊 语音播报";
  }
  speakBtn.addEventListener("click", function () {
    if (speakAudio) { speakReset(); return; }  // 播放中 → 停止
    speakBtn.disabled = true;
    speakBtn.textContent = "⏳ 合成中…";
    fetch("/api/tts/summary?month=" + encodeURIComponent(state.month))
      .then(function (r) { return r.ok ? r.blob() : r.json().then(function (j) { throw new Error(j.error || "播报失败"); }); })
      .then(function (b) {
        speakBlob = URL.createObjectURL(b);
        speakAudio = new Audio(speakBlob);
        speakAudio.onended = function () { speakReset(); };
        speakAudio.onerror = function () { speakReset("❌ 播放失败"); setTimeout(function () { speakReset(); }, 2500); };
        speakBtn.disabled = false;
        speakBtn.textContent = "⏹ 停止播报";
        return speakAudio.play();
      })
      .catch(function (err) {
        speakReset("❌ " + (err && err.message ? err.message : "语音服务暂不可用"));
        setTimeout(function () { speakReset(); }, 3000);
      });
  });
  $("filterCategory").addEventListener("change", function () { state.category = this.value; state.page = 1; loadEntries(); });
  $("filterMethod").addEventListener("change", function () { state.method = this.value; state.page = 1; loadEntries(); });
  $("prevBtn").addEventListener("click", function () { if (state.page > 1) { state.page--; loadEntries(); } });
  $("nextBtn").addEventListener("click", function () { if (state.page < state.pages) { state.page++; loadEntries(); } });
  $("logoutBtn").addEventListener("click", function () {
    fetch("/api/auth/logout", { method: "POST" }).then(function () { location.href = "/"; });
  });

  function loadMeta() {
    return api("GET", "/api/meta").then(function (res) {
      if (!res || !res.ok) return;
      LedgerColors.setCategories(res.d.categoryColors);
      var dl = $("categoryList"), fc = $("filterCategory"), pm = $("payMethod"), fm = $("filterMethod");
      var curFilter = fc.value, curPm = pm.value;
      dl.innerHTML = ""; fc.innerHTML = '<option value="">全部分类</option>';
      res.d.categories.forEach(function (c) {
        var o = document.createElement("option"); o.value = c; dl.appendChild(o);
        var o2 = document.createElement("option"); o2.value = c; o2.textContent = c; fc.appendChild(o2);
      });
      if (pm.options.length === 0) {
        res.d.payMethods.forEach(function (m) {
          var o = document.createElement("option"); o.value = m; o.textContent = m; pm.appendChild(o);
          var o2 = document.createElement("option"); o2.value = m; o2.textContent = m; fm.appendChild(o2);
        });
      }
      fc.value = curFilter; if (curPm) pm.value = curPm;
    });
  }

  // 初始化
  api("GET", "/api/auth/me").then(function (res) {
    if (!res || !res.ok) return;
    $("greeting").textContent = "你好，" + (res.d.nickname || res.d.username) + " 👋";
    state.month = bjtNowLocal().slice(0, 7);
    $("monthPicker").value = state.month;
    $("spentAt").value = bjtNowLocal();
    return loadMeta().then(refresh);
  }).catch(function () {
    $("monthLabel").textContent = "加载失败，请刷新重试";
  });
})();