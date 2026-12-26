/* The clinic program in the Ops console (clinic_program/, docs/CLINIC_PROGRAM.md):
   #findings  ranked findings: confirm / reject (billers), dispatch (admins), dispatches and engineering cases, agent registry
   #program   the observation period: consent, BAA, activate / pause / complete, staff roles, day-1 assessment
   Everything comes from /api/program; nothing here computes a number. Uses the shell's helpers: $, e, j, post, header, route. */
(function () {
  'use strict';
  var S = null;
  var money = function (v) { return '$' + Math.round(v || 0).toLocaleString(); };
  var REF = { outcomes: 'Outcomes', variance: 'Internal variance', rules: 'Rules', volume: 'How often it happens', peers: 'Peers' };
  var STATUS = { proposed: 'orange', confirmed: 'blue', dispatched: 'purple', resolved: 'green', rejected: 'gray', superseded: 'gray', recorded: 'orange', compiled: 'blue', dry_run_ok: 'green', pending: 'orange', accepted: 'green', open: 'orange', recorded: 'green', waiting: 'orange', approved: 'blue', running: 'blue', done: 'green', stopped: 'red' };
  var AGENT = { insurance_check: 'Insurance check', denials: 'Denials', appeals: 'Appeals', pre_send: 'Pre-send check', coding_feedback: 'Coding feedback', autofill: 'Autofill' };
  function put(u, b) { return j(u, { method: 'PUT', body: JSON.stringify(b || {}) }); }
  function pill(s) { return '<span class="pill ' + (STATUS[s] || 'gray') + '">' + e(s) + '</span>'; }
  async function load() { S = await j('/api/program'); return S; }
  // Every button handler gets its arguments, with the button itself last (onclick="OpsProgram.x(1,'y',this)").
  function act(fn) {
    return async function () {
      var args = Array.prototype.slice.call(arguments), b = args[args.length - 1];
      if (b && b.tagName) b.disabled = true;
      try { await fn.apply(null, args); route(); } catch (x) { if (x.message !== 'Cancelled.') alert(x.message); if (b && b.tagName) b.disabled = false; }
    };
  }

  // ── Findings ───────────────────────────────────────────────────────────────────────────────────────────────
  var BILLING = { denials: 1, appeals: 1, pre_send: 1, coding_feedback: 1 };     // shown only once a clinic has given claim files
  function roleName(r) { return !r ? 'staff' : r === 'front_desk' ? 'the front desk' : r.replace(/_/g, ' ') + 's'; }

  // The discovery agent's map: every task it saw, where it happens, how long it takes, and what it found there.
  function mins(s) { return s >= 90 ? (s / 60).toFixed(1) + ' min' : s + ' s'; }
  function mapHTML(M, more) {
    if (!M.tasks || !M.tasks.length) return '';
    var top = M.tasks[0].hours_month || 1, apps = M.apps;
    var stat = function (n, l) { return '<div><b>' + n.toLocaleString() + '</b><span>' + l + '</span></div>'; };
    var rows = M.tasks.map(function (t, i) {
      var total = t.path.reduce(function (a, p) { return a + p.seconds; }, 0) || 1;
      var path = t.path.slice(0, 6).map(function (p) { return '<span class="dm-s a' + (apps.indexOf(p.app) % 5) + '">' + e(p.screen) + '</span>'; }).join('<i>→</i>') + (t.path.length > 6 ? '<i>→ …</i>' : '');
      var flags = t.flags.map(function (f) { return '<a class="pill ' + (f.label === 'Agent could do it' ? 'purple' : 'orange') + '" href="#findings" onclick="OpsProgram.show(' + f.finding + ');return false">' + e(f.label) + '</a>'; }).join(' ');
      return '<details class=dm-t' + (i ? '' : ' open') + '><summary><span class=dm-n><b>' + e(t.name) + '</b><span class=dm-p>' + path + '</span></span>' +
        '<span class=dm-c>' + t.runs_month.toLocaleString() + '<small>times a month</small></span><span class=dm-c>' + t.median_min + ' min<small>each time</small></span>' +
        '<span class=dm-h><span class=dm-bar><span style="width:' + Math.max(2, Math.round(t.hours_month / top * 100)) + '%"></span></span><b>' + t.hours_month + ' h</b></span><span class=dm-f>' + flags + '</span></summary>' +
        '<div class=dm-w><div class=dm-tl>' + t.path.map(function (p) { return '<div class="a' + (apps.indexOf(p.app) % 5) + '" style="flex:' + Math.max(p.seconds / total, .08) + '"><b>' + e(p.screen) + '</b><span>' + e(p.app) + ' · ' + mins(p.seconds) + '</span></div>'; }).join('') + '</div>' +
        '<p class="small muted">' + t.people + ' people (' + e(t.role) + ') did this ' + t.runs + ' times while Althais watched. ' + Math.round(t.same_path * 100) + '% went the same way' + (t.ways > 1 ? '; there were ' + t.ways + ' ways of doing it' : '') + '.</p></div></details>';
    }).join('');
    return '<div class="panel dm" id=dm><div class=dm-hd><div><b>What the discovery agent saw</b><p class="small muted">' + M.people + ' people over ' + M.days + ' working days. It keeps which screens, in what order and for how long. Never names, typed values or screenshots.</p></div>' +
      '<div class=dm-stats>' + stat(M.steps, 'steps watched') + stat(M.runs, 'pieces of work') + stat(M.tasks.length, 'kinds of task') + stat(M.findings, 'findings') + '</div></div>' + (more || '') + rows + '</div>';
  }

  function card(f) {
    // time findings lead with hours (the dollars are only those hours at the staff rate); billing findings lead with dollars
    var hrs = f.estimated_hours_per_month, usd = f.estimated_dollars;
    var nums = hrs ? hrs + ' h/mo' + (usd ? ' <span class="small muted" style="font-weight:400">≈ ' + money(usd) + ' of staff time</span>' : '') : usd ? money(usd) + '/mo' : f.finding_type === 'slow_handoff' ? 'A wait, not staff time' : 'Delay or risk: not priced';
    var cand = f.finding_type === 'automation_candidate', who = cand ? roleName(f.evidence.counts.role) : '', ready = f.ehr_workflow === 'openemr_insurance_check';
    var agent = ready ? 'Agent ready: insurance check' : cand ? 'Opportunity: record it once, then an agent runs it' : f.matched_agent_id ? (AGENT[f.matched_agent_id] || f.matched_agent_id) : 'No agent for this yet';
    var btns = '';
    if (f.status === 'proposed') btns = '<button class="btn sm" onclick="OpsProgram.decide(' + f.id + ',\'confirmed\',this)">Confirm</button><button class="btn sm ghost" onclick="OpsProgram.decide(' + f.id + ',\'rejected\',this)">Not a problem</button>';
    if (ready && (f.status === 'confirmed' || f.status === 'dispatched')) btns = '<button class="btn sm" onclick="OpsProgram.ehrFix(' + f.id + ',this)">Check the next day\'s appointments</button>';
    else if (f.status === 'confirmed' && S.admin) btns = '<button class="btn sm" onclick="OpsProgram.dispatch(' + f.id + ',this)">' + (cand ? 'Ask ' + e(who) + ' to record it' : 'Dispatch to ' + e(f.matched_agent_id ? (AGENT[f.matched_agent_id] || f.matched_agent_id) : 'engineering')) + '</button>';
    if (f.ehr_fixable && (f.status === 'confirmed' || f.status === 'dispatched'))
      btns += '<button class="btn sm ghost" onclick="OpsProgram.ehrFix(' + f.id + ',this)">Fix these visits in OpenEMR</button>';
    var peer = f.evidence.peer ? '<div class="small muted">Peers (' + f.evidence.peer.group_size + ' clinics): ' + e(String(f.evidence.peer.peers)) + '</div>' : '';
    return '<div class="panel pg-f" id="pg-f' + f.id + '"><div class=pg-fh><div><b>' + e(f.title) + '</b><div class="small muted">' + e(REF[f.reference_point_used] || f.reference_point_used) +
      ' · ' + e(cand ? 'routine task' : f.finding_type.replace(/_/g, ' ')) + ' · ' + e(f.confidence) + ' confidence · ' + e(agent) + '</div></div><div class=pg-fn><b>' + nums + '</b>' + pill(f.status) + '</div></div>' +
      '<ul class=pg-ev>' + f.evidence.text.map(function (t) { return '<li>' + e(t) + '</li>'; }).join('') + '</ul>' +
      (f.hypothesis ? '<div class="small pg-hyp">' + e(f.hypothesis) + '</div>' : '') + peer +
      '<div class="small"><b>Suggested fix:</b> ' + e(f.suggested_fix) + '</div>' +
      (f.decided_by ? '<div class="small muted">' + e(f.decision === 'rejected' ? 'Rejected' : 'Confirmed') + ' by ' + e(f.decided_by) + (f.decision_note ? ': ' + e(f.decision_note) : '') + '</div>' : '') +
      (btns ? '<div class=row style="margin-top:10px">' + btns + '</div>' : '') + '</div>';
  }
  function registryHTML() {
    return '<div class=panel><table class=pg-t><tr><th>Agent</th><th>Handles</th><th>Status</th><th>Eval</th><th>Path per step (clearinghouse > EHR API > screen)</th></tr>' +
      S.registry.filter(function (r) { return S.has_claims || !BILLING[r.agent_id]; }).map(function (r) {
        var steps = r.steps.map(function (s) { return '<span class=pg-step>' + e(s.step.replace(/_/g, ' ')) + ': <b>' + e(s.chosen.path) + '</b></span>'; }).join(' ');
        var sel = S.admin ? '<select onchange="OpsProgram.agent(\'' + e(r.agent_id) + '\',this)">' + ['shadow', 'approval_required', 'disabled'].map(function (s) {
          return '<option' + (s === r.status ? ' selected' : '') + '>' + s + '</option>'; }).join('') + '</select>' : e(r.status);
        return '<tr><td><b>' + e(r.name) + '</b><div class="small muted">' + e(r.runs_on) + '</div></td><td class=small>' + e(r.problem_types.join(', ').replace(/_/g, ' ')) +
          '</td><td>' + sel + '</td><td class=small>' + (r.eval_set && !r.min_eval ? '<span class=muted>' + e(r.eval_set) + '</span>' : r.eval_set ? Math.round(r.eval_score * 100) + '% <span class=muted>(needs ' + Math.round(r.min_eval * 100) + '%)</span><div class=muted>' + e(r.eval_set) + '</div>' : '<span class=muted>no eval yet</span>') +
          '</td><td class=small>' + (steps || '<span class=muted>none</span>') + '</td></tr>';
      }).join('') + '</table></div>';
  }
  function dispatchesHTML() {
    var rows = S.dispatches.map(function (d) {
      return '<div class=tm-row><span>Finding ' + d.finding_id + ' → <b>' + e(d.mode === 'engineering' ? 'engineering case' : d.mode === 'record' ? 'recording request to ' + ((d.summary.role || 'staff').replace(/_/g, ' ')) : (AGENT[d.agent_id] || d.agent_id)) + '</b> <span class="small muted">' + e(d.mode) +
        (d.tasks ? ' · ' + d.tasks + ' claim(s) in Agent review' : '') + (d.summary && d.summary.note ? ' · ' + e(d.summary.note) : '') + '</span></span>' + pill(d.status) + '</div>';
    }).join('');
    var cases = S.engineering_cases.map(function (c) {
      var next = { open: ['building', 'declined'], building: ['testing', 'declined'], testing: ['approved', 'building', 'declined'] }[c.status] || [];
      return '<div class=tm-row><span>Case ' + c.id + ': <b>' + e(c.summary.title || c.finding_type) + '</b> <span class="small muted">' + e(c.finding_type.replace(/_/g, ' ')) +
        (c.owner ? ' · ' + e(c.owner) : '') + '</span></span><span>' + pill(c.status) + (S.admin ? next.map(function (n) {
          return ' <button class="btn sm ghost" onclick="OpsProgram.caseTo(' + c.id + ',\'' + n + '\',this)">' + n + '</button>'; }).join('') : '') + '</span></div>';
    }).join('');
    return '<div class=panel><div class=pf-ph><b>Dispatches</b></div><div class=tm-pb>' + (rows || '<div class="muted small">Nothing dispatched yet.</div>') + '</div></div>' +
      '<div class=panel><div class=pf-ph><b>Engineering cases</b><span class="small muted">A person builds, tests and approves each agent. Nothing auto-deploys.</span></div><div class=tm-pb>' +
      (cases || '<div class="muted small">None.</div>') + '</div></div>';
  }
  // Agent work in the EHR: jobs a person approves; the extension runs them in the browser where the EHR is signed in
  var ehrTimer = 0;
  function clock(t) { var h = +t.split(':')[0]; return (h % 12 || 12) + ':' + t.split(':')[1] + (h < 12 ? ' AM' : ' PM'); }
  function ehrHTML(R) {
    if (!R.jobs.length) return '';
    var waiting = R.jobs.filter(function (j) { return j.status === 'waiting'; });
    if (R.workflow.id === 'openemr_insurance_check') R.jobs.sort(function (a, b) { return a.id - b.id; });
    var rows = R.jobs.map(function (j) {
      var last = j.log.length ? j.log[j.log.length - 1].outcome.replace(/_/g, ' ') : '';
      var ins = R.workflow.id === 'openemr_insurance_check';
      return '<div class=tm-row style="align-items:flex-start"><span><b>' + (ins ? e(clock(j.visit)) + ' appointment' : 'Visit ' + e(j.visit)) + '</b> <span class="small muted">' + (ins ? '' : 'claim ' + e(j.claim_id)) +
        (j.status === 'running' ? ' · step ' + j.step + ' of ' + j.steps + (last ? ' (' + e(last) + ')' : '') : '') +
        (j.status === 'done' ? ' · ' + (ins ? 'active, note saved and checked in ' + j.seconds + ' s' : 'saved, re-opened and checked') : '') + (j.approved_by && !ins ? ' · approved by ' + e(j.approved_by) : '') + '</span>' +
        (j.escalation ? '<br><span class=small style="color:#b42318">Handed to a person: ' + e(j.escalation) + '</span>' : '') + '</span>' + pill(j.status) + '</div>';
    }).join('');
    var fin = R.jobs.filter(function (j) { return j.status === 'done' || j.status === 'stopped'; }), ok = fin.filter(function (j) { return j.status === 'done'; });
    var sum = R.by_hand_min && fin.length === R.jobs.length ? '<div class=dm-sum><b>' + ok.length + ' checked, ' + (fin.length - ok.length) + ' need a person</b><span class=small>The agent took ' +
      mins(fin.reduce(function (a, j) { return a + j.seconds; }, 0)) + ' for ' + fin.length + ' appointments. By hand, this clinic takes about ' + Math.round(R.by_hand_min * fin.length) + ' min.' + (fin[0].approved_by ? ' Approved by ' + e(fin[0].approved_by) + '.' : '') + '</span></div>' : '';
    var noun = R.workflow.id === 'openemr_insurance_check' ? 'appointment' : 'visit';
    return '<div class=panel style="padding:16px 18px"><b>Agent work in the EHR</b><p class="small muted" style="margin:4px 0 10px">' + e(R.workflow.name) + '. Runs in the browser where OpenEMR is signed in; ' +
      'stops and hands the ' + noun + ' to a person on ' + e(R.workflow.stop_on.join(', ')) + '.</p>' + sum + '<div>' +
      (waiting.length ? '<div class=row style="margin-bottom:8px"><button class="btn sm" onclick="OpsProgram.ehrApprove(this)">Approve ' + waiting.length + ' ' + noun + (waiting.length > 1 ? 's' : '') + '</button>' +
        '<span class="small muted">Steps: ' + e(R.steps.join(' → ')) + '</span></div>' : '') + rows + '</div></div>';
  }
  async function ehrRefresh() {
    clearTimeout(ehrTimer);
    var box = document.getElementById('pg-ehr');
    if (!box) return;
    try {
      var R = await j('/api/program/ehr-jobs');
      box.innerHTML = ehrHTML(R);
      if (R.jobs.some(function (x) { return x.status === 'approved' || x.status === 'running'; })) ehrTimer = setTimeout(ehrRefresh, 1500);
    } catch (x) {}
  }

  async function findings() {
    await load();
    var M = {};
    try { M = await j('/api/program/map'); } catch (x) {}
    setTimeout(ehrRefresh, 50);
    var open = S.findings.filter(function (f) { return f.status === 'proposed'; }).length;
    var btn = '<div class=row><button class="btn" onclick="OpsProgram.discover(this)">Run discovery</button>' +
      (S.admin && S.test_mode && !M.steps && !S.has_claims ? '<button class="btn ghost" onclick="OpsProgram.demoOffice(this)">Load demo clinic</button>' +
        '<details class=dm-more><summary class="btn ghost">Billing demos</summary><div><button class="btn sm ghost" onclick="OpsProgram.demo(this)">Load SYNTHETIC clinic</button><button class="btn sm ghost" onclick="OpsProgram.demoEmr(this)">Load OpenEMR demo clinic</button></div></details>' : '') +
      (S.admin ? '<a class="btn ghost" href="#observation">Install the extension</a>' : '') + '</div>';
    var body = S.findings.length ? S.findings.map(card).join('') : '<div class="panel muted" style="padding:18px">No findings yet. Start an observation period and install the extension for the people who will take part, then run discovery.</div>';
    return header('Findings', (S.has_claims ? 'What Althais found in this clinic\'s own records and observed work, priced in dollars and hours against reference points: payer outcomes, the clinic\'s own best performers, billing rules. ' :
      'Where this clinic\'s time goes, found by watching how the work gets done and comparing it with the clinic\'s own best. ') +
      (open ? open + ' waiting for your answer.' : ''), btn) + mapHTML(M) + '<div class=pg-wrap><div>' + body + '</div><div><div id=pg-ehr></div>' + dispatchesHTML() + '</div></div>' +
      '<h2 style="margin:26px 0 10px">Agent registry</h2>' + registryHTML();
  }

  // ── Observation period ─────────────────────────────────────────────────────────────────────────────────────
  // Recorded tasks ("Record this task" in the Ops Observer): templates only, compiled by an admin, dry run before live
  function recordingsHTML(R) {
    var rows = R.recordings.map(function (r) {
      var last = R.runs.filter(function (w) { return w.recording_id === r.id; })[0];
      return '<div class=tm-row style="align-items:flex-start"><span><b>' + e(r.name) + '</b> <span class="small muted">' + r.steps.length + ' steps · ' + e(r.host) +
        (r.params && r.params.length ? ' · fills: ' + r.params.map(e).join(', ') : '') + '</span>' +
        (r.vendor_note ? '<br><span class="small" style="color:#b42318">' + e(r.vendor_note) + '</span>' : '') +
        (last ? '<br><span class="small muted">Last run: ' + e(last.mode.replace('_', ' ')) + ', ' + e(last.status) + (last.approved_by ? ', approved by ' + e(last.approved_by) : '') + (last.escalation ? ' — ' + e(last.escalation) : '') + '</span>' : '') +
        '</span><span>' + pill(r.status) + (S.admin && r.status === 'recorded' ? ' <button class="btn sm" onclick="OpsProgram.compile(' + r.id + ',this)">Compile</button>' : '') + '</span></div>';
    }).join('');
    var reqs = (R.requests || []).map(function (q) {
      return '<div class=tm-row><span>Asked of ' + e(q.role ? q.role.replace(/_/g, ' ') + 's' : 'staff') + ': <b>' + e(q.name) + '</b></span>' + pill(q.status) + '</div>';
    }).join('');
    return '<div class=panel style="padding:18px"><b>Recorded tasks</b><p class="small muted">From "Record this task" in the extension. Only screens, buttons and which fields were filled are kept, never the values. ' +
      'A compiled task runs as a dry run (no writes) before it can run for real, and every real run needs a person\'s approval. Synthetic patients and sandbox systems only.</p>' +
      (reqs ? '<p class="small muted" style="margin-top:10px">Recording requests (from confirmed automation candidates; staff see them in the extension)</p>' + reqs : '') +
      (rows || '<p class="small muted">Nothing recorded yet.</p>') + '</div>';
  }

  async function period() {
    await load();
    var p = S.period, a = S.admin, h = '';
    if (!p || p.status === 'complete') {
      h = '<div class="panel" style="padding:18px"><p>An observation period watches how work flows for about two weeks (read-only), then discovery prices what it found. ' +
        'Only action types, screen templates, times and anonymous staff roles are kept: never field values, names, tab titles, full addresses or screenshots.</p>' +
        (a ? '<div class=row><input id=pgdays type=number min=3 max=60 value=14 style="width:90px"> days <button class="btn" onclick="OpsProgram.start(this)">Start an observation period</button></div>' : '') + '</div>';
      if (p) h += '<p class="small muted">The last period ran ' + e(p.start_date) + ' to ' + e(p.end_date) + '.</p>';
      return header('Observation period', 'Phase 0 and 1: connect read-only, then observe.', '') + h;
    }
    var ctl = { pending_consent: ['activate'], active: ['pause', 'complete'], paused: ['resume', 'complete'] }[p.status] || [];
    h += '<div class=panel style="padding:18px"><div class=pg-fh><div><b>' + e(p.start_date) + ' to ' + e(p.end_date) + '</b> ' + pill(p.status.replace('_', ' ')) +
      (p.test_mode ? ' <span class="pill gray">TEST MODE: synthetic data only</span>' : '') + '<div class="small muted">' + (S.recording ? 'Recording now. ' : 'Not recording. ') +
      S.events + ' steps kept, ' + S.refused + ' refused by the PHI check (counted, never stored).</div></div><div>' +
      (a ? ctl.map(function (c) { return '<button class="btn sm' + (c === 'complete' ? ' ghost' : '') + '" onclick="OpsProgram.periodAction(\'' + c + '\',this)">' + c + '</button>'; }).join(' ') : '') + '</div></div>' +
      (p.needs.length ? '<ul class=pg-ev>' + p.needs.map(function (n) { return '<li>' + e(n) + '</li>'; }).join('') + '</ul>' : '') + '</div>';
    var c = p.consent;
    h += '<div class=panel style="padding:18px"><b>Clinic consent</b>' + (c.recorded ? '<p class=small>Signed ' + e(c.date) + ' by ' + e(c.signer) + ' (' + e(c.title) + '). Kept: ' + e(c.document) + '. Recorded by ' + e(c.recorded_by) + '.</p>' :
      (a ? '<div class=row style="margin-top:8px;flex-wrap:wrap"><input id=pgs placeholder="Who signed"><input id=pgt placeholder="Their title"><input id=pgd type=date><input id=pgdoc placeholder="Where the signed copy is kept"><button class="btn sm" onclick="OpsProgram.consent(this)">Record consent</button></div>' : '<p class="small muted">Not recorded yet.</p>')) +
      '<p class="small muted">BAA: ' + (p.baa_confirmed ? 'confirmed by Althais.' : p.test_mode ? 'not needed in test mode (synthetic data only).' : 'waiting for Althais to confirm the signed BAA. Until then, no real patient data.') + '</p></div>';
    var d1 = p.day1 || {};
    if (S.has_claims) h += '<div class=panel style="padding:18px"><b>Day 1: revenue assessment</b><p class=small>' + (d1.ran ? (d1.claims + ' claims and ' + d1.payments + ' payments read; ' + money(d1.found) + ' found (the Lost Money analysis); ' + d1.new_cases + ' new Recovery cases.') : e(d1.why || 'Not run.')) + '</p>' +
      (a ? '<button class="btn sm ghost" onclick="OpsProgram.assess(this)">' + (d1.ran ? 'Run it again' : 'Run the assessment now') + '</button>' : '') + '</div>';
    if (a) {
      h += '<div class=panel style="padding:18px"><b>Staff roles</b><p class="small muted">Roles turn steps into handoffs (front desk → biller). Only the role and a pseudonymous reference are stored with the steps.</p>' +
        (S.staff.length ? S.staff.map(function (s) {
          return '<div class=tm-row><span>' + e(s.name || 'Staff ' + s.staff_ref.slice(0, 6)) + ' <span class="small muted">' + e({clinic_observer: 'clinic Observer', ops_observer: 'Ops Observer', role_only: 'role set earlier'}[s.source] || s.source) + '</span></span><select onchange="OpsProgram.role(\'' + s.staff_ref + '\',this)">' +
            ['unknown', 'front_desk', 'biller', 'coder', 'clinician', 'manager', 'other'].map(function (r) { return '<option value="' + r + '"' + (r === s.role ? ' selected' : '') + '>' + r.replace('_', ' ') + '</option>'; }).join('') + '</select></div>';
        }).join('') : '<p class="small muted">No one is enrolled in an Observer yet (Clinic tools → Task mining, or Configuration → Observation).</p>') + '</div>';
    }
    try { h += recordingsHTML(await j('/api/program/recordings')); } catch (x) {}
    return header('Observation period', 'Phase 0 and 1: read-only observation with the clinic\'s consent. Staff see when it\'s on and can pause it in the extension.', '') + h;
  }

  // Value-based care: HCC suggestions (coder decides), acceptance, quality-gap CSV
  async function vbc() {
    var V = await j('/api/program/vbc'), A = V.acceptance, a = S && S.admin;
    if (!S) { try { await load(); a = S.admin; } catch (x) {} }
    var pct = function (r) { return r == null ? '—' : Math.round(r * 100) + '%'; };
    var cats = Object.keys(A.by_category).sort().map(function (c) {
      var d = A.by_category[c];
      return '<tr><td>' + e(c) + '</td><td align=right>' + d.accepted + '</td><td align=right>' + d.rejected + '</td><td align=right>' + d.pending + '</td><td align=right>' + pct(d.rate) + '</td></tr>';
    }).join('');
    var rows = V.suggestions.map(function (s) {
      return '<div class="panel pg-card" style="padding:14px 16px;margin-bottom:10px"><div class=row style="justify-content:space-between"><span><b>' + e(s.icd10) + '</b> ' + e(s.description) +
        ' <span class="small muted">' + e(s.category) + ' · patient ' + e(s.patient_ref.slice(0, 8)) + ' · ' + e(s.source) + '</span></span>' + pill(s.status) + '</div>' +
        '<blockquote class=small style="margin:8px 0;padding-left:10px;border-left:3px solid #ccd">' + e(s.quote) + '</blockquote>' +
        (s.status === 'pending' ? '<div class=row><button class="btn sm" onclick="OpsProgram.vbcDecide(' + s.id + ',\'accepted\',this)">Accept</button> <button class="btn sm ghost" onclick="OpsProgram.vbcDecide(' + s.id + ',\'rejected\',this)">Reject</button></div>'
          : '<p class="small muted">' + e(s.status) + ' by ' + e(s.decided_by) + (s.reason ? ': ' + e(s.reason) : '') + '</p>') + '</div>';
    }).join('');
    var tools = '<div class=row style="gap:8px;flex-wrap:wrap">' +
      (V.test_mode && a ? '<button class="btn sm" onclick="OpsProgram.vbcDemo(this)">Load 40 synthetic charts</button>' : '') +
      (V.phi_allowed ? '<button class="btn sm ghost" onclick="OpsProgram.vbcGaps(this)">Quality-gap CSV' + (V.test_mode ? ' (synthetic panel)' : '') + '</button>' : '') + '</div>';
    return header('Value-based care', 'Conditions a note documents and addresses but the visit didn\'t code, each with the note\'s own words. A coder accepts or rejects every one; nothing goes on a claim from here.', tools) +
      '<p class="small" style="color:#b42318">' + e(V.mapping_note) + '</p>' +
      (V.phi_allowed ? '' : '<p class="small muted">No patient data until Althais confirms the clinic\'s signed BAA.</p>') +
      '<div class=panel style="padding:16px;margin-bottom:14px"><b>Acceptance</b> <span class="small muted">' + A.total.accepted + ' accepted, ' + A.total.rejected + ' rejected, ' + A.total.pending + ' waiting · rate ' + pct(A.total.rate) + '</span>' +
      (cats ? '<table class=small style="margin-top:8px;width:100%"><tr><th align=left>Category</th><th align=right>Accepted</th><th align=right>Rejected</th><th align=right>Waiting</th><th align=right>Rate</th></tr>' + cats + '</table>' : '') + '</div>' +
      (rows || '<p class="small muted">No suggestions yet.</p>');
  }

  window.OpsProgram = {
    vbc: vbc,
    vbcDecide: act(function (id, d) {
      var reason = d === 'rejected' ? prompt('Why is it rejected? (no patient details)') : '';
      if (d === 'rejected' && !reason) throw new Error('Cancelled.');
      return post('/api/program/vbc/' + id + '/decide', { decision: d, reason: reason || '' });
    }),
    vbcDemo: act(function () { return post('/api/program/vbc/demo'); }),
    demoOffice: act(function () { return post('/api/program/demo?dataset=office'); }),
    agentMap: async function () {                            // the Discovery Agent page: the map, then what to fix first
      try {
        await load();
        var open = S.findings.filter(function (f) { return f.status === 'proposed' || f.status === 'confirmed' || f.status === 'dispatched'; }).slice(0, 5);
        var h = mapHTML(await j('/api/program/map'));
        return h && h + (open.length ? '<div class="panel dm"><div class=dm-hd><div><b>What it would fix first</b><p class="small muted">Nothing changes until someone here confirms it.</p></div><a class="btn sm" href="#findings">Review findings</a></div>' +
          open.map(function (f) { return '<a class=dm-fx href="#findings" onclick="OpsProgram.show(' + f.id + ')"><span>' + e(f.title) + '</span><b>' + (f.estimated_hours_per_month ? f.estimated_hours_per_month + ' h/mo' : f.estimated_dollars ? money(f.estimated_dollars) + '/mo' : 'a wait') + '</b>' + pill(f.status) + '</a>'; }).join('') + '</div>' : '');
      } catch (x) { return ''; }
    },
    show: function (id, n) { var c = document.getElementById('pg-f' + id); if (!c && (n || 0) < 20) { if (!n) location.hash = 'findings'; setTimeout(function () { OpsProgram.show(id, (n || 0) + 1); }, 200); } if (c) { c.scrollIntoView({ block: 'center', behavior: 'smooth' }); c.classList.add('hl'); setTimeout(function () { c.classList.remove('hl'); }, 2400); } },
    demoEmr: act(function () { return post('/api/program/demo?dataset=openemr'); }),
    ehrFix: act(function (id) { return post('/api/program/findings/' + id + '/ehr-fix', { base: 'http://localhost:8300', limit: 5 }); }),
    ehrApprove: async function (btn) {
      btn.disabled = true;
      try {
        var R = await j('/api/program/ehr-jobs');
        await post('/api/program/ehr-jobs/approve', { ids: R.jobs.filter(function (x) { return x.status === 'waiting'; }).map(function (x) { return x.id; }) });
      } catch (x) { alert(x.message); }
      ehrRefresh();
    },
    vbcGaps: async function (btn) {
      btn.disabled = true;
      try {
        var r = await fetch('/api/program/vbc/gaps.csv', { method: 'POST', credentials: 'same-origin', headers: { 'content-type': 'application/json' }, body: '{}' });
        if (!r.ok) throw new Error((await r.json()).error || 'Failed');
        var a = document.createElement('a'); a.href = URL.createObjectURL(await r.blob()); a.download = 'quality-gaps.csv'; a.click();
      } catch (x) { alert(x.message); }
      btn.disabled = false;
    },
    findings: findings, period: period,
    decide: act(function (id, d) {
      var note = d === 'rejected' ? prompt('Why isn\'t this a problem here? Your answer teaches the agents what this clinic considers normal.') : (prompt('Anything to add? (optional)') || '');
      if (note === null) throw new Error('Cancelled.');
      if (d === 'rejected' && !note.trim()) throw new Error('Say why, so the agents learn from it.');
      return post('/api/program/findings/' + id + '/decide', { decision: d, note: note });
    }),
    dispatch: act(function (id) { return post('/api/program/findings/' + id + '/dispatch'); }),
    discover: act(function () { return post('/api/program/discover'); }),
    demo: act(function () { if (!confirm('Load a SYNTHETIC clinic (made-up staff, claims and problems) into this test-mode clinic?')) throw new Error('Cancelled.'); return post('/api/program/demo'); }),
    agent: async function (id, sel) { try { await put('/api/program/registry/' + id, { status: sel.value }); } catch (x) { alert(x.message); } route(); },
    caseTo: act(function (id, status) { return post('/api/program/engineering/' + id, { status: status, note: prompt('Note (optional)') || '' }); }),
    start: act(function () { return post('/api/program/period', { days: +$('pgdays').value || 14 }); }),
    assess: act(function () { return post('/api/program/period/assessment'); }),
    compile: act(function (id) { return post('/api/program/recordings/' + id + '/compile'); }),
    periodAction: act(function (action) { return post('/api/program/period/' + action); }),
    consent: act(function () { return post('/api/program/period/consent', { signer: $('pgs').value, title: $('pgt').value, date: $('pgd').value, document: $('pgdoc').value }); }),
    role: async function (ref, sel) { try { await put('/api/program/staff/' + ref, { role: sel.value }); } catch (x) { alert(x.message); route(); } }
  };
})();
