(function () {
  var picked = [];
  var pollTimer = null;
  var PAY_METHODS = [];
  var CATEGORIES = [];

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function show(el, text, ok) { el.textContent = text; el.className = "msg " + (ok ? "ok" : "err"); }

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

  // —— 文件选择 / 拖拽 ——
  function setPicked(files) {
    picked = Array.prototype.slice.call(files).slice(0, 10);
    $("pickedFiles").textContent = picked.length
      ? "已选 " + picked.length + " 个：" + picked.map(function (f) { return f.name; }).join("、")
      : "";
    $("uploadBtn").disabled = !picked.length;
  }
  $("fileInput").addEventListener("change", function () { setPicked(this.files); });
  var dz = $("dropzone");
  dz.addEventListener("dragover", function (e) { e.preventDefault(); dz.classList.add("over"); });
  dz.addEventListener("dragleave", function () { dz.classList.remove("over"); });
  dz.addEventListener("drop", function (e) {
    e.preventDefault(); dz.classList.remove("over");
    if (e.dataTransfer.files.length) setPicked(e.dataTransfer.files);
  });

  $("uploadBtn").addEventListener("click", function () {
    if (!picked.length) return;
    var fd = new FormData();
    picked.forEach(function (f) { fd.append("files", f, f.name); });
    $("uploadBtn").disabled = true;
    show($("uploadMsg"), "上传中…", true);
    fetch("/api/uploads", { method: "POST", body: fd })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        $("uploadBtn").disabled = false;
        if (!res.ok) { show($("uploadMsg"), res.d.error || "上传失败", false); return; }
        var txt = "已接收 " + res.d.uploads.length + " 个文件，识别中…";
        if (res.d.rejected && res.d.rejected.length) {
          txt += "（拒收 " + res.d.rejected.length + " 个：" +
            res.d.rejected.map(function (x) { return x.filename + " " + x.reason; }).join("；") + "）";
        }
        show($("uploadMsg"), txt, true);
        picked = []; $("pickedFiles").textContent = ""; $("fileInput").value = "";
        $("uploadBtn").disabled = true;
        refresh(); startPoll();
      })
      .catch(function () {
        $("uploadBtn").disabled = false;
        show($("uploadMsg"), "网络异常，请重试", false);
      });
  });

  // —— 上传记录 / 草稿渲染 ——
  var STATUS = { queued: "排队中", processing: "识别中", done: "已完成", failed: "失败" };
  function renderUploads(list) {
    if (!list.length) { $("uploadList").innerHTML = '<p class="sub empty">还没有上传记录</p>'; return; }
    var html = '<table class="entries"><thead><tr><th>文件</th><th>状态</th><th>说明</th><th></th></tr></thead><tbody>';
    list.forEach(function (u) {
      var badge = '<span class="badge ' + u.status + '">' + (STATUS[u.status] || u.status) + "</span>";
      var info = u.error ? esc(u.error) : (u.drafts || []).map(function (d) {
        return d.status === "pending" ? "待确认" : d.status === "confirmed" ? "已入账" : "已丢弃";
      }).join("、");
      html += "<tr><td>" + (u.isImage ? '<a href="/api/uploads/' + u.id + '/file" target="_blank">' + esc(u.filename) + "</a>" : esc(u.filename)) + "</td>" +
        "<td>" + badge + "</td><td class='note'>" + (info || "—") + "</td>" +
        '<td class="ops"><button data-delup="' + u.id + '" class="del">删除</button></td></tr>';
    });
    $("uploadList").innerHTML = html + "</tbody></table>";
    Array.prototype.forEach.call($("uploadList").querySelectorAll("[data-delup]"), function (btn) {
      btn.addEventListener("click", function () {
        if (!confirm("删除该上传记录及其识别结果？（已入账的账目不受影响）")) return;
        api("DELETE", "/api/uploads/" + btn.getAttribute("data-delup")).then(function () { refresh(); });
      });
    });
  }

  function renderDrafts(list) {
    if (!list.length) { $("draftList").innerHTML = '<p class="sub empty">暂无待确认条目</p>'; return; }
    var html = "";
    list.forEach(function (d) {
      html += '<div class="draft" data-draft="' + d.id + '">' +
        '<div class="hint">来源：' + esc(d.filename || "") + "</div>" +
        '<div class="form-grid">' +
        '<div><label>金额</label><input data-f="amount" type="number" min="0.01" step="0.01" value="' + (d.amount == null ? "" : d.amount) + '" placeholder="必填"></div>' +
        '<div><label>消费分类/用途</label><input data-f="category" list="catList" maxlength="12" value="' + esc(d.category || "") + '"></div>' +
        '<div><label>支付方式</label><select data-f="payMethod">' +
        PAY_METHODS.map(function (m) {
          return '<option value="' + m + '"' + (m === (d.payMethod || "其他") ? " selected" : "") + ">" + m + "</option>";
        }).join("") + "</select></div>" +
        '<div><label>消费时间</label><input data-f="spentAt" type="datetime-local" value="' + (d.spentAt ? d.spentAt.slice(0, 16) : "") + '"></div>' +
        "</div>" +
        '<label>商家/地点（选填）</label><input data-f="merchant" maxlength="40" value="' + esc(d.merchant || "") + '">' +
        '<label>备注</label><input data-f="note" maxlength="200" value="' + esc(d.note || "") + '">' +
        '<div class="draft-ops"><button class="btn" data-confirm="' + d.id + '">确认入账</button>' +
        '<button class="btn ghost" data-discard="' + d.id + '">丢弃</button>' +
        '<span class="msg" data-dmsg="' + d.id + '"></span></div>' +
        "</div>";
    });
    html += '<datalist id="catList">' + CATEGORIES.map(function (c) { return '<option value="' + esc(c) + '">'; }).join("") + "</datalist>";
    $("draftList").innerHTML = html;
    Array.prototype.forEach.call($("draftList").querySelectorAll("[data-confirm]"), function (btn) {
      btn.addEventListener("click", function () { confirmDraft(btn.getAttribute("data-confirm")); });
    });
    Array.prototype.forEach.call($("draftList").querySelectorAll("[data-discard]"), function (btn) {
      btn.addEventListener("click", function () {
        api("POST", "/api/drafts/" + btn.getAttribute("data-discard") + "/discard").then(function () { refresh(); });
      });
    });
  }

  function confirmDraft(id) {
    var box = document.querySelector('[data-draft="' + id + '"]');
    var msg = box.querySelector("[data-dmsg]");
    function val(f) { return box.querySelector('[data-f="' + f + '"]').value.trim(); }
    var body = {
      amount: val("amount") === "" ? null : Number(val("amount")),
      category: val("category"),
      payMethod: val("payMethod"),
      spentAt: val("spentAt"),
      merchant: val("merchant"),
      note: val("note")
    };
    api("POST", "/api/drafts/" + id + "/confirm", body).then(function (res) {
      if (!res) return;
      if (!res.ok) { show(msg, res.d.error || "入账失败", false); return; }
      show(msg, "已入账 ✓", true);
      refresh();
    });
  }

  function refresh() {
    return Promise.all([
      api("GET", "/api/uploads").then(function (res) { if (res && res.ok) renderUploads(res.d.uploads); return res; }),
      api("GET", "/api/drafts?status=pending").then(function (res) { if (res && res.ok) renderDrafts(res.d.drafts); })
    ]);
  }

  function startPoll() {
    if (pollTimer) return;
    pollTimer = setInterval(function () {
      api("GET", "/api/uploads").then(function (res) {
        if (!res || !res.ok) return;
        renderUploads(res.d.uploads);
        var busy = res.d.uploads.some(function (u) { return u.status === "queued" || u.status === "processing"; });
        if (!busy) {
          clearInterval(pollTimer); pollTimer = null;
          refresh();
          show($("uploadMsg"), "识别完成，请在下方核对确认 ✓", true);
        }
      });
    }, 3000);
  }

  // —— 初始化 ——
  api("GET", "/api/meta").then(function (res) {
    if (res && res.ok) { PAY_METHODS = res.d.payMethods; CATEGORIES = res.d.categories; }
    return api("GET", "/api/ai/status");
  }).then(function (res) {
    if (!res || !res.ok) return;
    var s = res.d;
    if (s.mock) show($("aiStatus"), "测试模式（模拟识别）", true);
    else if (!s.online) show($("aiStatus"), "⚠️ 本机 AI 服务未启动，识别将失败。请联系管理员启动 Ollama。", false);
    else show($("aiStatus"), "AI 就绪：" + s.model + (s.queued ? "（队列 " + s.queued + "）" : ""), true);
    return refresh();
  }).then(function () {
    // 页面打开时若有正在识别的任务，继续轮询
    api("GET", "/api/uploads").then(function (res) {
      if (res && res.ok && res.d.uploads.some(function (u) { return u.status === "queued" || u.status === "processing"; })) startPoll();
    });
  });

  $("logoutBtn").addEventListener("click", function () {
    fetch("/api/auth/logout", { method: "POST" }).then(function () { location.href = "/"; });
  });
})();