// The made-up portals a clinic works in all day (prior authorization, claim status, clearinghouse, intake, referrals), for the
// OpenEMR demo clinic. Each behaves the way the real kind wastes time: requests stay pending, status is slow, a batch with no payer
// ID comes back. Everything is invented and nothing typed here leaves the page.
(function () {
  var page = document.body.dataset.page, $ = function (id) { return document.getElementById(id); }, out = $('out'), f = $('f');
  function show(rows, note) {
    out.textContent = '';
    var dl = document.createElement('dl');
    rows.forEach(function (r) { var dt = document.createElement('dt'), dd = document.createElement('dd'); dt.textContent = r[0]; dd.textContent = r[1]; if (r[2]) dd.className = r[2]; dl.append(dt, dd); });
    out.append(dl);
    if (note) { var p = document.createElement('p'); p.className = 'muted'; p.style.marginTop = '16px'; p.textContent = note; out.append(p); }
  }
  function say(t) { out.textContent = ''; var p = document.createElement('p'); p.className = 'muted'; p.textContent = t; out.append(p); }
  function filled(ids) { var ok = true; ids.forEach(function (i) { var bad = !$(i).value.trim(); $(i).classList.toggle('bad', bad); if (bad) ok = false; }); return ok; }
  var SEND = {
    'prior-auth': function () {
      if (!filled(['member', 'code', 'dx', 'why'])) return show([['Request', 'Not sent', 'no']], 'Every field is needed before the plan will look at it.');
      show([['Request', 'Received'], ['Decision', 'Pending'], ['Usual time', '3 to 5 business days']], 'Check back under Authorization status. This portal doesn\u2019t send updates.');
    },
    'claim-status': function () {
      if (!filled(['claim'])) return say('Enter a claim number.');
      say('Asking the plan. This can take a few minutes\u2026');
      setTimeout(function () { show([['Claim', 'In process'], ['Received', 'Yes', 'ok'], ['Paid', 'Not yet']], 'Allow 30 days from the date received.'); }, +(new URLSearchParams(location.search).get('wait') || 90) * 1000);
    },
    'clearinghouse': function () {
      if (!filled(['batch'])) return say('Pick a batch.');
      if (!$('payer').value.trim()) { $('payer').classList.add('bad'); return show([['Batch', 'Rejected', 'no'], ['Reason', 'Payer ID is missing']], 'Fix it and send the batch again.'); }
      $('payer').classList.remove('bad'); show([['Batch', 'Accepted', 'ok'], ['Sent to', 'the made-up payer']], 'Nothing left this page.');
    },
    'intake': function () { show([['Form', 'Accepted', 'ok']], 'Now type it into the EHR: this form isn\u2019t connected to it.'); },
    'referral': function () { if (!filled(['spec', 'why'])) return say('Both fields are needed.'); show([['Referral', 'Sent', 'ok']], 'Nothing left this page.'); }
  };
  if (f) f.addEventListener('submit', function (ev) { ev.preventDefault(); SEND[page](); });
  if (page === 'intake') { var P = [['Jordan', 'Zztest-201', '555-0100', 'Sore throat for three days'], ['Riley', 'Zztest-202', '555-0101', 'Follow-up on a sprained wrist']][Math.floor(Math.random() * 2)];
    ['fname', 'lname', 'phone', 'why'].forEach(function (i, k) { $(i).value = P[k]; }); }
  if (page === 'auth-status') {
    [['PA-1041', 'Knee MRI', 9], ['PA-1042', 'Sleep study', 6], ['PA-1043', 'CT, abdomen', 4], ['PA-1044', 'Physical therapy', 2]].forEach(function (r) {
      var b = document.createElement('button'); b.type = 'button'; b.textContent = r[0] + ' \u00b7 ' + r[1]; b.style.cssText = 'display:block;width:100%;margin:0 0 10px;text-align:left;background:#e8efeb;color:#1b2a24';
      b.onclick = function () { show([['Request', r[0]], ['For', r[1]], ['Sent', r[2] + ' days ago'], ['Decision', 'Pending', '']], 'Nothing has changed.'); }; $('list').append(b);
    });
  }
})();
