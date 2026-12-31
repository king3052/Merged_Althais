(function () {
  "use strict";

  var form = document.getElementById("demo-form");
  if (!form) return;

  function $(id) { return document.getElementById(id); }
  var msg = $("msg"), btn = $("btn"), label = $("btn-label");
  var idleLabel = label.textContent;
  var endpoint = form.getAttribute("data-endpoint") || "/request-demo";
  /* Book a demo has first/last name fields; Join Althais (/pilot) shares this script and has one full-name field */
  var split = !!$("first_name");
  var fields = (split ? ["first_name", "last_name"] : ["full_name"]).concat(["email", "practice_name", "phone"]);
  var extras = ["job_title", "practice_size", "emr", "interest", "message"];

  function showMsg(text, badIds) {
    msg.textContent = text;
    msg.hidden = false;
    fields.forEach(function (id) { $(id).classList.toggle("bad", (badIds || []).indexOf(id) !== -1); });
  }
  function clearMsg() {
    msg.hidden = true;
    fields.forEach(function (id) { $(id).classList.remove("bad"); });
  }
  function setBusy(busy) {
    btn.disabled = busy;
    label.textContent = busy ? "Sending…" : idleLabel;
  }

  fields.forEach(function (id) { $(id).addEventListener("input", function () { $(id).classList.remove("bad"); }); });
  /* dropdowns read as placeholders until a choice is made */
  document.querySelectorAll("#demo-form select").forEach(function (sel) { var f = function () { sel.classList.toggle("empty", !sel.value); }; sel.addEventListener("change", f); f(); });

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    clearMsg();

    var first = split ? $("first_name").value.trim() : "", last = split ? $("last_name").value.trim() : "";
    var name = split ? (first + " " + last).trim() : $("full_name").value.trim();
    var email = $("email").value.trim();
    var practice = $("practice_name").value.trim();
    var phone = $("phone").value.trim();

    var missing = [];
    if (split) { if (!first) missing.push("first_name"); if (!last) missing.push("last_name"); }
    else if (!name) missing.push("full_name");
    if (!email) missing.push("email");
    if (!practice) missing.push("practice_name");
    if (missing.length) { showMsg(split ? "Add your first and last name, work email and organization name to continue." : "Add your name, work email and organization name to continue.", missing); $(missing[0]).focus(); return; }
    if (email.indexOf("@") === -1) { showMsg("That email address does not look right. Please check it.", ["email"]); $("email").focus(); return; }

    setBusy(true);
    var body = new URLSearchParams();
    body.set("full_name", name);
    body.set("email", email);
    body.set("practice_name", practice);
    body.set("phone", phone);
    extras.forEach(function (id) { var el = $(id); if (el) body.set(id, el.value.trim()); });

    fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: body.toString()
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) { return { ok: res.ok, data: data }; });
    }).then(function (r) {
      if (r.ok && r.data && r.data.ok) {
        $("form-wrap").hidden = true;
        $("success").hidden = false;
        $("form-card").scrollIntoView({ block: "nearest", behavior: "smooth" });
      } else {
        showMsg((r.data && (r.data.error || r.data.detail)) && typeof (r.data.error || r.data.detail) === "string" ? (r.data.error || r.data.detail) : "Something went wrong on our end. Please try again.");
        setBusy(false);
      }
    }).catch(function () {
      showMsg("We could not reach the server. Check your connection and try again.");
      setBusy(false);
    });
  });
})();
