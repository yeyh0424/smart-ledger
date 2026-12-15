(function () {
  var REIMB = { none: "无需报销", pending: "待报销", done: "已报销" };
  var rules = [];

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function fmt(n) { return Number(n).toFixed(2); }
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

  function render() {
    if (!rules.length) {
      $("ruleList").innerHTML = '<p class="sub empty">还没有周期规则，先在上方创建一个吧</p>';
      return;
    }
    var html = '<table class="entries"><thead><tr><th>每月</th><th>分类</th><th>金额</th><th>方式</th><th>状态</th><th>上次生成</th><th class="ops">操作</th></tr></thead><tbody>';
    rules.forEach(function (r) {
      var income = r.kind === "income";
      var tagHtml = (r.tags || []).map(function (t) { return LedgerColors.tagChip(t); }).join("");
      html += "<tr>" +
        "<td>" + r.dayOfMonth + " 日</td>" +
        "<td>" + LedgerColors.catDot(r.category) + esc(r.category) + " · " + esc(r.merchant || "—") +
        (tagHtml ? "<br>" + tagHtml : "") +
        (r.note ? '<br><span class="hint">' + esc(r.note) + "</span>" : "") + "</td>" +
        '<td class="amt' + (income ? " income" : "") + '">' + (income ? "+" : "−") + fmt(r.amount) + "</td>" +
        "<td>" + esc(r.payMethod) + "</td>" +
        '<td><span class="badge ' + (r.active ? "done" : "") + '">' + (r.active ? "启用中" : "已暂停") + "</span></td>" +
        "<td>" + esc(r.lastRun || "尚未生成") + "</td>" +
        '<td class="ops">' +
        '<button data-edit="' + r.id + '">编辑</button>' +
        '<button data-toggle="' + r.id + '">' + (r.active ? "暂停" : "恢复") + "</button>" +
        '<button class="del" data-del="' + r.id + '">删除</button>' +
        "</td></tr>";
    });
    $("ruleList").innerHTML = html + "</tbody></table>";
    Array.prototype.forEach.call($("ruleList").querySelectorAll("[data-edit]"), function (btn) {
      btn.addEventListener("click", function () { startEdit(Number(btn.getAttribute("data-edit"))); });
    });
    Array.prototype.forEach.call($("ruleList").querySelectorAll("[data-toggle]"), function (btn) {
      btn.addEventListener("click", function () {
        var r = rules.find(function (x) { return x.id === Number(btn.getAttribute("data-toggle")); });
        if (!r) return;
        api("PUT", "/api/recurring/" + r.id, { active: !r.active }).then(function (res) {
          if (!res) return;
          if (!res.ok) { show($("ruleMsg"), res.d.error || "操作失败", false); return; }
          show($("ruleMsg"), r.active ? "已暂停，不再生成 ✓" : "已恢复 ✓", true);
          load();
        });
      });
    });
    Array.prototype.forEach.call($("ruleList").querySelectorAll("[data-del]"), function (btn) {
      btn.addEventListener("click", function () {
        var id = Number(btn.getAttribute("data-del"));
        if (!confirm("确定删除该周期规则？已生成的账目不受影响。")) return;
        api("DELETE", "/api/recurring/" + id).then(function (res) {
          if (!res) return;
          if (!res.ok) { show($("ruleMsg"), res.d.error || "删除失败", false); return; }
          show($("ruleMsg"), "已删除 ✓", true);
          if ($("editId").value === String(id)) cancelEdit();
          load();
        });
      });
    });
  }

  function load() {
    return api("GET", "/api/recurring").then(function (res) {
      if (!res) return;
      if (!res.ok) { show($("ruleMsg"), res.d.error || "加载失败", false); return; }
      rules = res.d.rules || [];
      render();
    });
  }

  function formBody() {
    return {
      kind: $("kind").value,
      amount: $("amount").value,
      dayOfMonth: Number($("dayOfMonth").value),
      category: $("category").value.trim(),
      payMethod: $("payMethod").value,
      merchant: $("merchant").value.trim(),
      tags: $("tags").value.trim() ? $("tags").value.trim().split(/[、,，;；]+/).filter(Boolean) : [],
      reimburse: $("reimburse").value,
      note: $("note").value.trim()
    };
  }

  function startEdit(id) {
    var r = rules.find(function (x) { return x.id === id; });
    if (!r) return;
    $("editId").value = r.id;
    $("kind").value = r.kind;
    $("amount").value = r.amount;
    $("dayOfMonth").value = r.dayOfMonth;
    $("category").value = r.category;
    $("payMethod").value = r.payMethod;
    $("merchant").value = r.merchant || "";
    $("tags").value = (r.tags || []).join(", ");
    $("reimburse").value = r.reimburse;
    $("note").value = r.note || "";
    $("formTitle").textContent = "✏️ 编辑周期规则";
    $("saveBtn").textContent = "保存修改";
    $("cancelEditBtn").hidden = false;
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function cancelEdit() {
    $("editId").value = "";
    $("ruleForm").reset();
    $("formTitle").textContent = "🔁 周期记账";
    $("saveBtn").textContent = "创建规则";
    $("cancelEditBtn").hidden = true;
    show($("ruleMsg"), "", true);
  }

  $("ruleForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var id = $("editId").value;
    var req = id ? api("PUT", "/api/recurring/" + id, formBody())
                 : api("POST", "/api/recurring", formBody());
    req.then(function (res) {
      if (!res) return;
      if (!res.ok) { show($("ruleMsg"), res.d.error || "保存失败", false); return; }
      cancelEdit();
      show($("ruleMsg"), id ? "已保存 ✓" : "已创建，到日期自动生成 ✓", true);
      load();
    });
  });
  $("cancelEditBtn").addEventListener("click", cancelEdit);
  $("logoutBtn").addEventListener("click", function () {
    fetch("/api/auth/logout", { method: "POST" }).then(function () { location.href = "/"; });
  });

  api("GET", "/api/meta").then(function (res) {
    if (!res || !res.ok) return;
    LedgerColors.setCategories(res.d.categoryColors);
    var dl = $("categoryList"), pm = $("payMethod");
    res.d.categories.forEach(function (c) {
      var o = document.createElement("option"); o.value = c; dl.appendChild(o);
    });
    res.d.payMethods.forEach(function (m) {
      var o = document.createElement("option"); o.value = m; o.textContent = m; pm.appendChild(o);
    });
    return load();
  });
})();