(function () {
  var initialOverrides = {};   // 服务端已存的配色覆盖
  function show(el, text, ok) {
    el.textContent = text;
    el.className = "msg " + (ok ? "ok" : "err");
  }

  function renderColorGrid(meta) {
    var grid = document.getElementById("colorGrid");
    grid.innerHTML = "";
    meta.categories.forEach(function (c) {
      var color = (meta.categoryColors || {})[c] || LedgerColors.catColor(c);
      var row = document.createElement("label");
      row.className = "color-item";
      var input = document.createElement("input");
      input.type = "color";
      input.value = color;
      input.setAttribute("data-cat", c);
      input.setAttribute("data-base", color);
      var span = document.createElement("span");
      span.textContent = c;
      row.appendChild(input);
      row.appendChild(span);
      grid.appendChild(row);
    });
    document.getElementById("colorSec").hidden = false;
  }

  function collectColors() {
    var out = {};
    Object.keys(initialOverrides).forEach(function (k) { out[k] = initialOverrides[k]; });
    Array.prototype.forEach.call(document.querySelectorAll("#colorGrid input[data-cat]"), function (input) {
      if (input.value.toLowerCase() !== input.getAttribute("data-base").toLowerCase()) {
        out[input.getAttribute("data-cat")] = input.value.toLowerCase();
      }
    });
    return out;
  }

  function renderBudgetGrid(meta, budgets) {
    var grid = document.getElementById("budgetGrid");
    grid.innerHTML = "";
    meta.categories.forEach(function (c) {
      var row = document.createElement("label");
      row.className = "budget-item";
      var dot = document.createElement("span");
      dot.className = "cat-dot";
      dot.style.background = (meta.categoryColors || {})[c] || LedgerColors.catColor(c);
      var span = document.createElement("span");
      span.textContent = c;
      var input = document.createElement("input");
      input.type = "number";
      input.min = "0";
      input.step = "0.01";
      input.placeholder = "不限";
      input.setAttribute("data-cat", c);
      if (budgets && budgets[c] != null) input.value = budgets[c];
      row.appendChild(dot);
      row.appendChild(span);
      row.appendChild(input);
      grid.appendChild(row);
    });
    document.getElementById("budgetSec").hidden = false;
  }

  function collectBudgets() {
    var out = {};
    Array.prototype.forEach.call(document.querySelectorAll("#budgetGrid input[data-cat]"), function (input) {
      var v = input.value.trim();
      if (v !== "" && Number(v) > 0) out[input.getAttribute("data-cat")] = Number(v);
    });
    return out;   // 清空的分类不进字典 = 取消预算
  }

  fetch("/api/currencies").then(function (r) { return r.json(); }).then(function (d) {
    var sel = document.getElementById("currency");
    Object.keys(d.currencies).forEach(function (code) {
      var opt = document.createElement("option");
      opt.value = code;
      opt.textContent = code + " · " + d.currencies[code];
      sel.appendChild(opt);
    });
    return fetch("/api/profile");
  }).then(function (r) {
    if (r.status === 401) { location.href = "/"; return null; }
    return r.json();
  }).then(function (p) {
    if (!p) return;
    document.getElementById("usernameText").textContent = p.username;
    document.getElementById("createdAtText").textContent = (p.createdAt || "").slice(0, 10);
    document.getElementById("nickname").value = p.nickname || "";
    document.getElementById("email").value = p.email || "";
    document.getElementById("currency").value = p.currency || "CNY";
    document.getElementById("monthlyLimit").value = p.monthlyLimit == null ? "" : p.monthlyLimit;
    document.getElementById("theme").value = p.theme || "default";
    LedgerColors.applyTheme(p.theme || "default");   // 账号设置优先于本机缓存
    initialOverrides = p.categoryColors || {};
    return fetch("/api/meta").then(function (r) { return r.json(); }).then(function (meta) {
      LedgerColors.setCategories(meta.categoryColors);
      renderColorGrid(meta);
      renderBudgetGrid(meta, p.categoryBudgets || {});
    });
  }).catch(function () {
    show(document.getElementById("profileMsg"), "加载失败，请刷新重试", false);
  });

  document.getElementById("profileForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var msg = document.getElementById("profileMsg");
    var limitVal = document.getElementById("monthlyLimit").value;
    fetch("/api/profile", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        nickname: document.getElementById("nickname").value.trim(),
        email: document.getElementById("email").value.trim(),
        currency: document.getElementById("currency").value,
        monthlyLimit: limitVal === "" ? null : Number(limitVal),
        categoryColors: collectColors(),
        categoryBudgets: collectBudgets(),
        theme: document.getElementById("theme").value
      })
    }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        show(msg, res.ok ? "已保存 ✓" : (res.d.error || "保存失败"), res.ok);
        if (res.ok) {
          initialOverrides = res.d.categoryColors || {};
          Array.prototype.forEach.call(document.querySelectorAll("#colorGrid input[data-cat]"), function (input) {
            input.setAttribute("data-base", input.value);
          });
        }
      })
      .catch(function () { show(msg, "网络异常，请重试", false); });
  });

  document.getElementById("passwordForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var msg = document.getElementById("passwordMsg");
    fetch("/api/auth/password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        oldPassword: document.getElementById("oldPassword").value,
        newPassword: document.getElementById("newPassword").value
      })
    }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!res.ok) { show(msg, res.d.error || "修改失败", false); return; }
        show(msg, "修改成功，3 秒后跳转重新登入…", true);
        setTimeout(function () { location.href = "/"; }, 3000);
      })
      .catch(function () { show(msg, "网络异常，请重试", false); });
  });

  document.getElementById("theme").addEventListener("change", function () {
    LedgerColors.applyTheme(this.value);   // 即时预览，保存后随账号持久化
  });

  document.getElementById("logoutBtn").addEventListener("click", function () {
    fetch("/api/auth/logout", { method: "POST" }).then(function () { location.href = "/"; });
  });

  // —— 第九轮③：整库备份恢复（预览 → 确认，只增不覆盖） ——
  var restoreBackup = null;
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }
  function readRestoreFile(cb) {
    var msg = document.getElementById("restoreMsg");
    var f = document.getElementById("restoreFile").files[0];
    if (!f) { show(msg, "请先选择备份 JSON 文件", false); return; }
    if (f.size > 8 * 1024 * 1024) { show(msg, "文件超过 8MB 上限", false); return; }
    var reader = new FileReader();
    reader.onload = function () {
      try { cb(JSON.parse(reader.result)); }
      catch (err) { show(msg, "文件不是有效的 JSON", false); }
    };
    reader.onerror = function () { show(msg, "文件读取失败", false); };
    reader.readAsText(f, "utf-8");
  }
  function renderRestoreResult(d) {
    var box = document.getElementById("restoreResult");
    var html = '<div class="import-summary">可导入账目 <b>' + (d.validEntries != null ? d.validEntries : d.importedEntries) +
      '</b> 条 · 周期规则 <b>' + (d.validRules != null ? d.validRules : d.importedRules) + '</b> 条' +
      ' · 跳过账目 ' + d.errorEntries + ' 条 · 跳过规则 ' + d.errorRules + ' 条</div>';
    if (d.errors && d.errors.length) {
      html += '<ul class="import-errors">' + d.errors.map(function (e) {
        return "<li>" + (e.kind === "rule" ? "规则" : "账目") + " #" + e.index + "：" + esc(e.error) + "</li>";
      }).join("") + "</ul>";
    }
    box.innerHTML = html;
  }
  function doRestore(confirmIt) {
    var msg = document.getElementById("restoreMsg");
    readRestoreFile(function (obj) {
      restoreBackup = obj;
      fetch("/api/backup/restore", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ backup: obj, confirm: !!confirmIt })
      }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
        .then(function (res) {
          if (!res.ok) {
            show(msg, res.d.error || "校验失败", false);
            document.getElementById("restoreConfirmBtn").hidden = true;
            document.getElementById("restoreResult").innerHTML = "";
            return;
          }
          renderRestoreResult(res.d);
          if (res.d.confirmed) {
            show(msg, "导入完成 ✓ 新增账目 " + res.d.importedEntries + " 条、周期规则 " + res.d.importedRules + " 条", true);
            document.getElementById("restoreConfirmBtn").hidden = true;
          } else {
            show(msg, "预览完成，确认后将只新增数据、不覆盖现有账目", true);
            document.getElementById("restoreConfirmBtn").hidden = !(res.d.validEntries || res.d.validRules);
          }
        })
        .catch(function () { show(msg, "网络异常，请重试", false); });
    });
  }
  document.getElementById("restorePreviewBtn").addEventListener("click", function () { doRestore(false); });
  document.getElementById("restoreConfirmBtn").addEventListener("click", function () {
    if (window.confirm("确认导入备份？只新增数据，不会覆盖现有账目。")) doRestore(true);
  });
  document.getElementById("restoreFile").addEventListener("change", function () {
    document.getElementById("restoreConfirmBtn").hidden = true;
    document.getElementById("restoreResult").innerHTML = "";
    document.getElementById("restoreMsg").textContent = "";
  });
})();