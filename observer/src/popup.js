// The person's switch. Recording needs their agreement first, and only covers the clinic's listed sites and dates.
const $ = (id) => document.getElementById(id);
const ask = (m) => new Promise((r) => chrome.runtime.sendMessage(m, r));

function draw(st) {
  $("clinic").textContent = st.clinic || "";
  $("consent").hidden = !!st.consentAt;
  $("main").hidden = !st.consentAt;
  $("rec").checked = !!st.recording;
  $("rec").disabled = !st.active;
  $("reclabel").textContent = st.recording ? "Recording" : "Recording is off";
  $("why").textContent = !st.active ? (st.windowEnd ? "Outside your clinic's observation dates (" + (st.windowStart || "…") + " to " + st.windowEnd + ")." : "Your clinic has paused observation.") : "";
  $("sites").innerHTML = "";
  for (const s of st.sites || []) { const li = document.createElement("li"); li.textContent = s.host + " (" + s.app.replace(/_/g, " ") + ")"; $("sites").appendChild(li); }
  $("pairbox").hidden = !!st.paired;
  $("counts").textContent = st.paired ? (st.sent ? st.sent + " steps sent this session" : "Paired with Althais.") : "Not paired yet: steps stay in this browser's memory and are cleared when it closes.";
}

$("agree").onchange = () => { $("ok").disabled = !$("agree").checked; };
$("ok").onclick = async () => draw(await ask({ t: "consent" }));
$("rec").onchange = async () => draw(await ask({ t: "recording", on: $("rec").checked }));
$("pair").onclick = async () => {
  $("pair").disabled = true;
  const st = await ask({ t: "pair", code: $("code").value });
  $("perr").textContent = st.error || "";
  $("pair").disabled = false;
  draw(st);
};
ask({ t: "status" }).then(draw);
