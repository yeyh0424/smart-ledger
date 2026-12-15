(function () {
  var mode = "login";
  var tabLogin = document.getElementById("tabLogin");
  var tabRegister = document.getElementById("tabRegister");
  var nicknameRow = document.getElementById("nicknameRow");
  var submitBtn = document.getElementById("submitBtn");
  var msg = document.getElementById("msg");
  var password = document.getElementById("password");

  function setMode(m) {
    mode = m;
    tabLogin.classList.toggle("on", m === "login");
    tabRegister.classList.toggle("on", m === "register");
    nicknameRow.hidden = m === "login";
    submitBtn.textContent = m === "login" ? "登入" : "注册并登入";
    password.autocomplete = m === "login" ? "current-password" : "new-password";
    msg.textContent = "";
    msg.className = "msg";
  }
  tabLogin.addEventListener("click", function () { setMode("login"); });
  tabRegister.addEventListener("click", function () { setMode("register"); });

  document.getElementById("authForm").addEventListener("submit", function (e) {
    e.preventDefault();
    msg.textContent = "";
    msg.className = "msg";
    submitBtn.disabled = true;
    var body = {
      username: document.getElementById("username").value.trim(),
      password: password.value
    };
    if (mode === "register") body.nickname = document.getElementById("nickname").value.trim();
    fetch("/api/auth/" + mode, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        submitBtn.disabled = false;
        if (!res.ok) {
          msg.textContent = res.d.error || "操作失败，请重试";
          msg.className = "msg err";
          return;
        }
        location.href = "/";
      })
      .catch(function () {
        submitBtn.disabled = false;
        msg.textContent = "网络异常，请重试";
        msg.className = "msg err";
      });
  });
})();