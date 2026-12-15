(function () {
  var REIMB = { none: "无需报销", pending: "待报销", done: "已报销" };
  var WEEK = ["日", "一", "二", "三", "四", "五", "六"];
  var state = { page: 1, pageSize: 30, pages: 1, currency: "CNY" };
  var dayTotals = {};
  var selected = {};   // 批量操作选择集（跨页保留，操作后清空）
  var pageIds = [];
  var importCsv = "";  // 已解析待确认的 CSV 原文

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function fmt(n) { return Number(n).toFixed(2); }
  function show(el, text, ok) { el.textContent = text; el.className = "msg " + (ok ? "ok" : "err"); }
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

  // —— 筛选参数 ——
  function filters() {
    var f = {};
    var from = $("fFrom").value, to = $("fTo").value;
    if (from || to) { f.dateFrom = from; f.dateTo = to; }
    else if ($("fMonth").value) { f.month = $("fMonth").value; }
    if ($("fKind").value) f.kind = $("fKind").value;
    if ($("fQ").value.trim()) f.q = $("fQ").value.trim();
    if ($("fMin").value !== "") f.minAmount = $("fMin").value;
    if ($("fMax").value !== "") f.maxAmount = $("fMax").value;
    if ($("fCategory").value) f.category = $("fCategory").value;
    if ($("fMethod").value) f.method = $("fMethod").value;
    if ($("fTag").value.trim()) f.tag = $("fTag").value.trim();
    if ($("fReimburse").value) f.reimburse = $("fReimburse").value;
    return f;
  }
  function qs(f, extra) {
    var parts = [];
    Object.keys(f).forEach(function (k) {
      parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(f[k]));
    });
    Object.keys(extra || {}).forEach(function (k) {
      parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(extra[k]));
    });
    return parts.join("&");
  }

  function detailHtml(e) {
    var rows = [
      ["商家/地点", e.merchant || "—"],
      ["备注", e.note || "—"],
      ["标签", (e.tags && e.tags.length) ? e.tags.join("、") : "—"],
      ["报销状态", REIMB[e.reimburse] || e.reimburse],
      ["来源", { ocr: "票据识别（OCR）", import: "CSV 导入", recurring: "周期记账", backup: "备份导入" }[e.source] || "手动记账"],
      ["创建时间", (e.createdAt || "").replace("T", " ").slice(0, 19)],
      ["最后修改", (e.updatedAt || e.createdAt || "").replace("T", " ").slice(0, 19)]
    ];
    var html = '<div class="entry-detail"><dl>';
    rows.forEach(function (r) { html += "<dt>" + esc(r[0]) + "</dt><dd>" + esc(r[1]) + "</dd>"; });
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

  function dayHeader(date) {
    var t = dayTotals[date] || { expense: 0, income: 0, count: 0 };
    var d = new Date(date + "T00:00:00+08:00");
    var week = isNaN(d.getTime()) ? "" : " 周" + WEEK[d.getUTCDay()];
    var html = '<div class="flow-day"><span class="flow-date">' + esc(date) + week + "</span><span class=\"hint\">全天 " + t.count + " 笔</span>";
    if (t.expense) html += '<span class="flow-out">支出 −' + fmt(t.expense) + "</span>";
    if (t.income) html += '<span class="flow-in">收入 +' + fmt(t.income) + "</span>";
    return html + "</div>";
  }

  function render(d) {
    state.pages = Math.max(1, Math.ceil(d.total / state.pageSize));
    $("pageText").textContent = "第 " + d.page + "/" + state.pages + " 页";
    $("prevBtn").disabled = d.page <= 1;
    $("nextBtn").disabled = d.page >= state.pages;
    $("rangeLabel").textContent = (d.range || "").replace("~", " 至 ") + " · 按日分组";
    var box = $("flowSummary");
    box.hidden = false;
    $("sumOut").textContent = "−" + fmt(d.sum);
    $("sumIn").textContent = "+" + fmt(d.incomeSum);
    var bal = Math.round((d.incomeSum - d.sum) * 100) / 100;
    var balEl = $("sumBal");
    balEl.textContent = (bal >= 0 ? "+" : "−") + fmt(Math.abs(bal));
    balEl.className = bal >= 0 ? "in" : "out";
    $("sumCount").textContent = "共 " + d.total + " 笔";
    dayTotals = {};
    (d.dayTotals || []).forEach(function (t) { dayTotals[t.date] = t; });
    pageIds = d.entries.map(function (e) { return e.id; });
    if (!d.entries.length) {
      $("flowList").innerHTML = '<p class="sub empty">没有符合条件的账目</p>';
      updateBulkBar();
      return;
    }
    var html = '<table class="entries flow"><tbody>';
    var lastDay = "";
    d.entries.forEach(function (e) {
      var day = e.spentAt.slice(0, 10);
      if (day !== lastDay) {
        html += '<tr class="flow-day-row"><td colspan="6">' + dayHeader(day) + "</td></tr>";
        lastDay = day;
      }
      var income = e.kind === "income";
      var tagHtml = (e.tags || []).map(function (t) { return LedgerColors.tagChip(t); }).join("");
      html += "<tr>" +
        '<td class="sel-cell"><input type="checkbox" data-sel="' + e.id + '"' + (selected[e.id] ? " checked" : "") + "></td>" +
        "<td>" + esc(e.spentAt.slice(11, 16)) + "</td>" +
        "<td>" + LedgerColors.catDot(e.category) + esc(e.category) + " · " + esc(e.merchant || "—") +
        (tagHtml ? "<br>" + tagHtml : "") +
        (e.reimburse === "pending" ? ' <span class="mini-tag reimb">待报销</span>' : "") + "</td>" +
        '<td class="amt' + (income ? " income" : "") + '">' + (income ? "+" : "−") + fmt(e.amount) + "</td>" +
        "<td>" + esc(e.payMethod) + "</td>" +
        '<td class="ops"><button data-detail="' + e.id + '">详情</button></td>' +
        "</tr>" +
        '<tr class="detail-row" id="fdetail-' + e.id + '" hidden><td colspan="6">' + detailHtml(e) + "</td></tr>";
    });
    $("flowList").innerHTML = html + "</tbody></table>";
    Array.prototype.forEach.call($("flowList").querySelectorAll("[data-detail]"), function (btn) {
      btn.addEventListener("click", function () {
        var row = $("fdetail-" + btn.getAttribute("data-detail"));
        row.hidden = !row.hidden;
        btn.textContent = row.hidden ? "详情" : "收起";
      });
    });
    Array.prototype.forEach.call($("flowList").querySelectorAll("[data-sel]"), function (cb) {
      cb.addEventListener("change", function () {
        var id = Number(cb.getAttribute("data-sel"));
        if (cb.checked) selected[id] = true; else delete selected[id];
        updateBulkBar();
      });
    });
    updateBulkBar();
  }

  function selectedIds() { return Object.keys(selected).map(Number); }
  function updateBulkBar() {
    var n = selectedIds().length;
    $("bulkCount").textContent = "已选 " + n + " 条";
    $("bulkEditBtn").disabled = n === 0;
    $("bulkDelBtn").disabled = n === 0;
    $("selectAll").checked = pageIds.length > 0 && pageIds.every(function (id) { return selected[id]; });
  }
  function clearSelection() {
    selected = {};
    $("bulkEditPanel").hidden = true;
    show($("bulkMsg"), "", true);
    updateBulkBar();
  }

  function load() {
    var f = filters();
    if (!!f.dateFrom !== !!f.dateTo) {
      show($("filterMsg"), "日期区间须成对填写（或都留空按月份查）", false);
      return Promise.resolve();
    }
    show($("filterMsg"), "", true);
    return api("GET", "/api/entries?" + qs(f, { page: state.page, pageSize: state.pageSize, daily: 1 }))
      .then(function (res) {
        if (!res) return;
        if (!res.ok) { show($("filterMsg"), res.d.error || "查询失败", false); return; }
        render(res.d);
      });
  }

  $("applyBtn").addEventListener("click", function () { state.page = 1; load(); });
  $("resetBtn").addEventListener("click", function () {
    ["fFrom", "fTo", "fQ", "fMin", "fMax", "fTag"].forEach(function (id) { $(id).value = ""; });
    ["fKind", "fCategory", "fMethod", "fReimburse"].forEach(function (id) { $(id).value = ""; });
    $("fMonth").value = bjtNowLocal().slice(0, 7);
    state.page = 1;
    load();
  });
  $("exportBtn").addEventListener("click", function () {
    var f = filters();
    if (!!f.dateFrom !== !!f.dateTo) {
      show($("filterMsg"), "日期区间须成对填写后再导出", false);
      return;
    }
    location.href = "/api/entries/export?" + qs(f);
  });
  $("prevBtn").addEventListener("click", function () { if (state.page > 1) { state.page--; load(); } });
  $("nextBtn").addEventListener("click", function () { if (state.page < state.pages) { state.page++; load(); } });
  $("logoutBtn").addEventListener("click", function () {
    fetch("/api/auth/logout", { method: "POST" }).then(function () { location.href = "/"; });
  });

  // —— 批量操作 ——
  $("selectAll").addEventListener("change", function () {
    var on = this.checked;
    pageIds.forEach(function (id) { if (on) selected[id] = true; else delete selected[id]; });
    Array.prototype.forEach.call($("flowList").querySelectorAll("[data-sel]"), function (cb) { cb.checked = on; });
    updateBulkBar();
  });
  $("bulkDelBtn").addEventListener("click", function () {
    var ids = selectedIds();
    if (!ids.length) return;
    if (!confirm("确定删除选中的 " + ids.length + " 条账目？删除后进入回收站，保留 30 天可恢复。")) return;
    api("POST", "/api/entries/bulk", { action: "delete", ids: ids }).then(function (res) {
      if (!res) return;
      if (!res.ok) { show($("bulkMsg"), res.d.error || "批量删除失败", false); $("bulkEditPanel").hidden = false; return; }
      clearSelection();
      show($("filterMsg"), "已删除 " + res.d.affected + " 条 ✓", true);
      load();
    });
  });
  $("bulkEditBtn").addEventListener("click", function () {
    $("bulkEditPanel").hidden = !$("bulkEditPanel").hidden;
    show($("bulkMsg"), "", true);
  });
  $("bulkCancelBtn").addEventListener("click", function () { $("bulkEditPanel").hidden = true; });
  $("bulkApplyBtn").addEventListener("click", function () {
    var ids = selectedIds();
    if (!ids.length) return;
    var body = { action: "update", ids: ids };
    if ($("bCategory").value.trim()) body.category = $("bCategory").value.trim();
    if ($("bTags").value.trim()) body.tags = $("bTags").value.trim().split(/[、,，;；]+/).filter(Boolean);
    if ($("bReimburse").value) body.reimburse = $("bReimburse").value;
    if (!body.category && !body.tags && !body.reimburse) {
      show($("bulkMsg"), "请至少填写一项要修改的内容", false);
      return;
    }
    api("POST", "/api/entries/bulk", body).then(function (res) {
      if (!res) return;
      if (!res.ok) { show($("bulkMsg"), res.d.error || "批量修改失败", false); return; }
      clearSelection();
      show($("filterMsg"), "已修改 " + res.d.affected + " 条 ✓", true);
      load();
    });
  });

  // —— CSV 导入：预览 → 确认 ——
  function renderImportResult(d, confirmed) {
    var html = '<p class="hint">' + (confirmed
      ? "导入完成：成功 " + d.imported + " 条，跳过 " + d.skipped + " 条。"
      : "解析结果：可导入 " + d.validCount + " 条，错误 " + d.errorCount + " 条。确认后将全部入账（错误行自动跳过）。") + "</p>";
    if (!confirmed && d.preview && d.preview.length) {
      html += '<table class="entries"><thead><tr><th>时间</th><th>分类</th><th>金额</th><th>方式</th><th>商家</th></tr></thead><tbody>';
      d.preview.forEach(function (r) {
        html += "<tr><td>" + esc((r.spentAt || "").replace("T", " ").slice(0, 16)) + "</td><td>" +
          LedgerColors.catDot(r.category) + esc(r.category) + '</td><td class="amt">' +
          (r.kind === "income" ? "+" : "−") + fmt(r.amount) + "</td><td>" + esc(r.payMethod) +
          "</td><td>" + esc(r.merchant || "—") + "</td></tr>";
      });
      html += "</tbody></table>";
      if (d.validCount > d.preview.length) html += '<p class="hint">仅预览前 ' + d.preview.length + " 条。</p>";
    }
    if (d.errors && d.errors.length) {
      html += '<p class="hint">错误行（行号从表头后第 2 行起）：</p><ul class="import-errors">';
      d.errors.forEach(function (e) { html += "<li>第 " + e.line + " 行：" + esc(e.error) + "</li>"; });
      html += "</ul>";
    }
    $("importResult").innerHTML = html;
  }
  function doImport(confirmIt) {
    if (!importCsv) { show($("importMsg"), "请先选择 CSV 文件并解析预览", false); return; }
    api("POST", "/api/entries/import", { csv: importCsv, confirm: confirmIt }).then(function (res) {
      if (!res) return;
      if (!res.ok) { show($("importMsg"), res.d.error || "导入失败", false); return; }
      if (confirmIt) {
        show($("importMsg"), "导入完成 ✓", true);
        $("importConfirmBtn").disabled = true;
        importCsv = "";
        renderImportResult(res.d, true);
        load();
      } else {
        show($("importMsg"), "解析完成，请核对预览后点「确认导入」", true);
        $("importConfirmBtn").disabled = res.d.validCount === 0;
        renderImportResult(res.d, false);
      }
    });
  }
  $("importPreviewBtn").addEventListener("click", function () {
    var f = $("importFile").files[0];
    if (!f) { show($("importMsg"), "请先选择 CSV 文件", false); return; }
    if (f.size > 2 * 1024 * 1024) { show($("importMsg"), "文件超过 2MB，请拆分后导入", false); return; }
    var reader = new FileReader();
    reader.onload = function () {
      importCsv = String(reader.result || "");
      $("importConfirmBtn").disabled = true;
      doImport(false);
    };
    reader.onerror = function () { show($("importMsg"), "文件读取失败", false); };
    reader.readAsText(f, "utf-8");
  });
  $("importConfirmBtn").addEventListener("click", function () { doImport(true); });
  $("importFile").addEventListener("change", function () {
    importCsv = "";
    $("importConfirmBtn").disabled = true;
    $("importResult").innerHTML = "";
    show($("importMsg"), "", true);
  });

  // 初始化：币种 + 分类/方式选项 + 首屏
  api("GET", "/api/auth/me").then(function (res) {
    if (!res || !res.ok) return;
    state.currency = res.d.currency || "CNY";
    $("fMonth").value = bjtNowLocal().slice(0, 7);
    return api("GET", "/api/meta");
  }).then(function (res) {
    if (!res || !res.ok) return;
    LedgerColors.setCategories(res.d.categoryColors);
    var fc = $("fCategory"), fm = $("fMethod");
    res.d.categories.forEach(function (c) {
      var o = document.createElement("option"); o.value = c; o.textContent = c; fc.appendChild(o);
    });
    res.d.payMethods.forEach(function (m) {
      var o = document.createElement("option"); o.value = m; o.textContent = m; fm.appendChild(o);
    });
    return load();
  });
})();