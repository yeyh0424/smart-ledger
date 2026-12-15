(function () {
  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function fmt(n) { return Number(n).toFixed(2); }
  function show(text, ok) {
    var el = $("trashMsg");
    el.textContent = text;
    el.className = "msg " + (ok ? "ok" : "err");
  }
  function api(method, path) {
    return fetch(path, { method: method }).then(function (r) {
      if (r.status === 401) { location.href = "/"; return null; }
      return r.json().then(function (d) { return { ok: r.ok, d: d }; });
    });
  }

  function render(d) {
    $("emptyBtn").disabled = !d.count;
    $("trashSub").textContent = "共 " + d.count + " 条 · 删除后保留 " + d.keepDays + " 天，到期自动彻底清理（最多显示最近 200 条）。";
    if (!d.entries.length) {
      $("trashList").innerHTML = '<p class="sub empty">回收站是空的 ✨</p>';
      return;
    }
    var html = '<table class="entries"><thead><tr><th>删除时间</th><th>消费时间</th><th>分类</th><th>商家</th><th>金额</th><th></th></tr></thead><tbody>';
    d.entries.forEach(function (e) {
      var income = e.kind === "income";
      html += "<tr>" +
        "<td>" + esc((e.deletedAt || "").replace("T", " ").slice(0, 16)) + "</td>" +
        "<td>" + esc(e.spentAt.replace("T", " ").slice(0, 16)) + "</td>" +
        "<td>" + LedgerColors.catDot(e.category) + esc(e.category) + "</td>" +
        "<td>" + esc(e.merchant || "—") + "</td>" +
        '<td class="amt' + (income ? " income" : "") + '">' + (income ? "+" : "−") + fmt(e.amount) + "</td>" +
        '<td class="ops"><button data-restore="' + e.id + '">恢复</button>' +
        '<button data-purge="' + e.id + '" class="del">彻底删除</button></td>' +
        "</tr>";
    });
    $("trashList").innerHTML = html + "</tbody></table>";
    Array.prototype.forEach.call($("trashList").querySelectorAll("[data-restore]"), function (btn) {
      btn.addEventListener("click", function () {
        api("POST", "/api/trash/" + btn.getAttribute("data-restore") + "/restore").then(function (res) {
          if (!res) return;
          if (res.ok) { show("已恢复到流水 ✓", true); load(); }
          else show(res.d.error || "恢复失败", false);
        });
      });
    });
    Array.prototype.forEach.call($("trashList").querySelectorAll("[data-purge]"), function (btn) {
      btn.addEventListener("click", function () {
        if (!confirm("彻底删除这笔账目？此操作不可找回。")) return;
        api("DELETE", "/api/trash/" + btn.getAttribute("data-purge")).then(function (res) {
          if (!res) return;
          if (res.ok) { show("已彻底删除 ✓", true); load(); }
          else show(res.d.error || "删除失败", false);
        });
      });
    });
  }

  function load() {
    return api("GET", "/api/trash").then(function (res) {
      if (!res) return;
      if (res.ok) render(res.d);
      else show(res.d.error || "加载失败", false);
    });
  }

  $("emptyBtn").addEventListener("click", function () {
    if (!confirm("清空回收站？所有已删除账目将彻底删除，不可找回。")) return;
    api("DELETE", "/api/trash").then(function (res) {
      if (!res) return;
      if (res.ok) { show("已清空回收站（" + res.d.purged + " 条）✓", true); load(); }
      else show(res.d.error || "清空失败", false);
    });
  });
  $("logoutBtn").addEventListener("click", function () {
    fetch("/api/auth/logout", { method: "POST" }).then(function () { location.href = "/"; });
  });

  api("GET", "/api/auth/me").then(function (res) {
    if (!res || !res.ok) return;
    LedgerColors.applyTheme(res.d.theme || "default");
    return api("GET", "/api/meta").then(function (m) {
      if (m && m.ok) LedgerColors.setCategories(m.d.categoryColors);
      return load();
    });
  }).catch(function () { show("加载失败，请刷新重试", false); });
})();