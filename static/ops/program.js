/* The clinic program in the Ops console (clinic_program/, docs/CLINIC_PROGRAM.md):
   #findings  ranked findings: confirm / reject (billers), dispatch (admins), dispatches and engineering cases, agent registry
   #program   the observation period: consent, BAA, activate / pause / complete, staff roles, day-1 assessment
   Everything comes from /api/program; nothing here computes a number. Uses the shell's helpers: $, e, j, post, header, route. */
(function () {
  'use strict';
  var S = null;
  var money = function (v) { return '$' + Math.round(v || 0).toLocaleString(); };
  var REF = { outcomes: 'Outcomes', variance: 'Compared within your clinic', rules: 'Rules', volume: 'How often it happens', peers: 'Peers' };
  var STATUS = { proposed: 'orange', confirmed: 'blue', dispatched: 'purple', resolved: 'green', rejected: 'gray', superseded: 'gray', recorded: 'orange', compiled: 'blue', dry_run_ok: 'green', pending: 'orange', accepted: 'green', open: 'orange', recorded: 'green', waiting: 'orange', approved: 'blue', running: 'blue', done: 'green', stopped: 'red' };
  var AGENT = { insurance_check: 'Insurance check', denials: 'Denials', appeals: 'Appeals', pre_send: 'Pre-send check', coding_feedback: 'Coding feedback', autofill: 'Autofill' };
  function put(u, b) { return j(u, { method: 'PUT', body: JSON.stringify(b || {}) }); }
  var WORDS = { proposed: 'new', dispatched: 'being fixed', superseded: 'replaced', dry_run_ok: 'tested' };      // what a clinic reads for our status names
  function pill(s) { return '<span class="pill ' + (STATUS[s] || 'gray') + '">' + e(WORDS[s] || String(s).replace(/_/g, ' ')) + '</span>'; }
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
  function plural(n, w) { return n + ' ' + w + (n === 1 ? '' : 's'); }
  function roleName(r) { return !r ? 'staff' : r === 'front_desk' ? 'the front desk' : r.replace(/_/g, ' ') + 's'; }

  // The discovery agent's map: every task it saw, where it happens, how long it takes, and what it found there.
  function mins(s) { return s >= 90 ? (s / 60).toFixed(1) + ' min' : s + ' s'; }
  // The clinic's day as one line, booking to getting paid: where the hours go and where the problems are. Click a stage to see only that.
  var STAGE = '', ALLROWS = false;
  function lineHTML(M) {
    var st = (M.stages || []).filter(function (s) { return s.tasks || s.problems; });
    if (st.length < 3) return '';                              // only a corner of the clinic was watched: there's no line to draw yet
    var top = Math.max.apply(null, st.map(function (s) { return s.hours_month; })) || 1;
    return '<div class=pl role=group aria-label="From booking to getting paid">' + st.map(function (s) {
      return '<button class="pl-s' + (STAGE === s.id ? ' on' : '') + '" aria-pressed=' + (STAGE === s.id) + ' onclick="OpsProgram.stage(\'' + s.id + '\')"><b>' + e(s.label) + '</b><span class=pl-h>' + s.hours_month.toLocaleString() + ' h a month</span>' +
        '<i class=pl-b><i style="width:' + Math.max(3, Math.round(s.hours_month / top * 100)) + '%"></i></i><span class="pl-p' + (s.problems ? ' has' : '') + '">' + (s.problems ? plural(s.problems, 'problem') : 'Nothing found') + '</span></button>';
    }).join('') + '</div>';
  }
  function mapHTML(M, more) {
    if (!M.tasks || !M.tasks.length) return '';
    var top = M.tasks[0].hours_month || 1, apps = M.apps;
    var stat = function (n, l) { return '<div><b>' + n.toLocaleString() + '</b><span>' + l + '</span></div>'; };
    var shown = M.tasks.filter(function (t) { return !STAGE || t.stage === STAGE; }), extra = STAGE || ALLROWS || shown.length <= 8 ? 0 : shown.length - 6;
    if (extra) shown = shown.slice(0, 6);
    var rows = shown.map(function (t, i) {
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
      '<div class=dm-stats>' + stat(M.steps, 'steps watched') + stat(M.runs, 'pieces of work') + stat(M.tasks.length, 'kinds of task') + stat(M.findings, 'findings') + '</div></div>' + (more || '') + lineHTML(M) + rows +
      (extra ? '<button class="btn ghost dm-all" onclick="OpsProgram.allRows()">Show the other ' + extra + ' kinds of work</button>' : '') + '</div>';
  }

  function card(f) {
    // time findings lead with hours (the dollars are only those hours at the staff rate); billing findings lead with dollars
    var hrs = f.estimated_hours_per_month, usd = f.estimated_dollars;
    var nums = hrs ? hrs + ' h/mo' + (usd ? ' <span class="small muted" style="font-weight:400">≈ ' + money(usd) + ' of staff time</span>' : '') : usd ? money(usd) + '/mo' : f.finding_type === 'slow_handoff' ? 'A wait, not staff time' : f.evidence.counts.record ? 'Found in the records' : 'Delay or risk: not priced';
    var cand = f.finding_type === 'automation_candidate', who = cand ? roleName(f.evidence.counts.role) : '', ready = S.test_mode && f.ehr_workflow === 'openemr_insurance_check';
    var agent = !S.test_mode && !S.has_claims ? (f.status === 'dispatched' ? 'Althais is working on it' : 'Confirm it, then ask Althais to fix it') : ready ? 'Agent ready: insurance check' : cand ? 'Opportunity: record it once, then an agent runs it' : f.matched_agent_id ? (AGENT[f.matched_agent_id] || f.matched_agent_id) + ' can help with this' : 'No agent for this yet';
    var btns = '';
    if (f.status === 'proposed') btns = '<button class="btn sm" onclick="OpsProgram.decide(' + f.id + ',\'confirmed\',this)">Confirm</button><button class="btn sm ghost" onclick="OpsProgram.no(' + f.id + ',this)">Not a problem</button>';
    if (ready && (f.status === 'confirmed' || f.status === 'dispatched')) btns = '<button class="btn sm" onclick="OpsProgram.ehrFix(' + f.id + ',this)">Check the next day\'s appointments</button>';
    else if (f.status === 'confirmed' && S.admin) btns = '<button class="btn sm" onclick="OpsProgram.dispatch(' + f.id + ',this)">' + (!S.test_mode && (cand || !f.matched_agent_id || f.matched_agent_id === 'autofill') ? 'Ask Althais to fix this' : cand ? 'Ask ' + e(who) + ' to record it' : 'Dispatch to ' + e(f.matched_agent_id ? (AGENT[f.matched_agent_id] || f.matched_agent_id) : 'engineering')) + '</button>';
    if (S.test_mode && f.ehr_fixable && (f.status === 'confirmed' || f.status === 'dispatched'))
      btns += '<button class="btn sm ghost" onclick="OpsProgram.ehrFix(' + f.id + ',this)">Fix these visits in OpenEMR</button>';
    var peer = f.evidence.peer ? '<div class="small muted">Peers (' + f.evidence.peer.group_size + ' clinics): ' + e(String(f.evidence.peer.peers)) + '</div>' : '';
    return '<div class="panel pg-f" id="pg-f' + f.id + '"><div class=pg-fh><div><b>' + e(f.title) + '</b><div class="small muted">' + e(agent) + '</div></div><div class=pg-fn><b>' + nums + '</b>' + pill(f.status) + '</div></div>' +
      '<div class=pg-fix><b>Suggested fix:</b> ' + e(f.suggested_fix) + '</div>' +
      '<details><summary>How Althais knows</summary><ul class=pg-ev>' + f.evidence.text.map(function (t) { return '<li>' + e(t) + '</li>'; }).join('') + '</ul>' + (f.hypothesis ? '<div class="small pg-hyp">' + e(f.hypothesis) + '</div>' : '') + peer +
      '<div class="small muted">' + e(REF[f.reference_point_used] || f.reference_point_used) + ' · ' + e(f.confidence) + ' confidence</div></details>' +
      (f.decided_by ? '<div class="small muted" style="margin-top:8px">' + e(f.decision === 'rejected' ? 'Marked not a problem' : 'Confirmed') + ' by ' + e(f.decided_by) + (f.decision_note ? ': ' + e(f.decision_note) : '') + '</div>' : '') +
      (btns ? '<div class=row style="margin-top:12px">' + btns + '</div><div id="pg-no' + f.id + '"></div>' : '') + '</div>';
  }
  function registryHTML() {
    return '<div class=panel><table class=pg-t><tr><th>Agent</th><th>Handles</th><th>Status</th><th>Eval</th><th>Path per step (clearinghouse > EHR API > screen)</th></tr>' +
      S.registry.filter(function (r) { return S.has_claims || !BILLING[r.agent_id]; }).map(function (r) {
        var steps = r.steps.map(function (s) { return '<span class=pg-step>' + e(s.step.replace(/_/g, ' ')) + ': <b>' + e(s.chosen.path) + '</b></span>'; }).join(' ');
        var sel = S.admin ? '<select onchange="OpsProgram.agent(\'' + e(r.agent_id) + '\',this)">' + ['shadow', 'approval_required', 'disabled'].map(function (s) {
          return '<option' + (s === r.status ? ' selected' : '') + '>' + s + '</option>'; }).join('') + '</select>' : e(r.status);
        return '<tr><td>' + ORB.who(r.agent_id, '<b>' + e(r.name) + '</b>') + '<div class="small muted">' + e(r.runs_on) + '</div></td><td class=small>' + e(r.problem_types.join(', ').replace(/_/g, ' ')) +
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
      return '<div class=tm-row><span>Case ' + c.id + ': <b>' + e(c.summary.title || c.finding_type) + '</b> <span class="small muted">' + e(S.test_mode ? c.finding_type.replace(/_/g, ' ') : { open: 'We have your request', building: 'We’re building the fix', testing: 'We’re testing the fix', approved: 'Ready', declined: 'We can’t fix this one' }[c.status] || '') +
        (c.owner && S.test_mode ? ' · ' + e(c.owner) : '') + '</span></span><span>' + pill(c.status) + (S.admin && S.test_mode ? next.map(function (n) {
          return ' <button class="btn sm ghost" onclick="OpsProgram.caseTo(' + c.id + ',\'' + n + '\',this)">' + n + '</button>'; }).join('') : '') + '</span></div>';
    }).join('');
    return (S.test_mode || S.has_claims ? '<div class=panel><div class=pf-ph><b>Handed to an agent</b></div><div class=tm-pb>' + (rows || '<div class="muted small">Nothing dispatched yet.</div>') + '</div></div>' : '') +
      '<div class=panel><div class=pf-ph><b>' + (S.test_mode || S.has_claims ? 'Engineering cases' : 'What Althais is fixing') + '</b><span class="small muted">People at Althais build and test each fix. Nothing changes here by itself.</span></div><div class=tm-pb>' +
      (cases || '<div class="muted small">Nothing yet.</div>') + '</div></div>';
  }
  // Agent work in the EHR: jobs a person approves; the extension runs them in the browser where the EHR is signed in
  var ehrTimer = 0, GO_EHR = false, EHR_SIG = null;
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
        (j.escalation ? '<br><span class=small style="color:var(--red)">Handed to a person: ' + e(j.escalation) + '</span>' : '') + '</span>' + pill(j.status) + '</div>';
    }).join('');
    var fin = R.jobs.filter(function (j) { return j.status === 'done' || j.status === 'stopped'; }), ok = fin.filter(function (j) { return j.status === 'done'; });
    var sum = R.by_hand_min && fin.length === R.jobs.length ? '<div class=dm-sum><b>' + ok.length + ' checked, ' + (fin.length - ok.length) + ' need a person</b><span class=small>The agent took ' +
      mins(fin.reduce(function (a, j) { return a + j.seconds; }, 0)) + ' for ' + fin.length + ' appointments. By hand, this clinic takes about ' + Math.round(R.by_hand_min * fin.length) + ' min.' + (fin[0].approved_by ? ' Approved by ' + e(fin[0].approved_by) + '.' : '') + '</span></div>' : '';
    var noun = R.workflow.id === 'openemr_insurance_check' ? 'appointment' : 'visit';
    return '<div class=panel style="padding:16px 18px">' + ORB.who(R.workflow.id === 'openemr_insurance_check' ? 'insurance_check' : 'visit_fix', '<b>' + (R.workflow.id === 'openemr_insurance_check' ? 'Insurance check' : 'OpenEMR visit fix') + '</b>') + '<p class="small muted" style="margin:10px 0">' + e(R.workflow.name) + '. Runs in the browser where OpenEMR is signed in; ' +
      'stops and hands the ' + noun + ' to a person on ' + e(R.workflow.stop_on.join(', ')) + '.</p>' + sum + '<div>' +
      (waiting.length ? '<div class=row style="margin-bottom:8px"><button class="btn sm" onclick="OpsProgram.ehrApprove(this)">Approve ' + waiting.length + ' ' + noun + (waiting.length > 1 ? 's' : '') + '</button>' +
        '<span class="small muted">Steps: ' + e(R.steps.join(' → ')) + '</span></div>' : '') + rows + '</div></div>';
  }
  // Discovery in the records: the agent reads the EHR's own lists in the browser where it's signed in, and changes nothing
  var recTimer = 0, REC = null;
  function recHTML(R) {
    var l = R.look, on = l && (l.status === 'approved' || l.status === 'running');
    var btn = '<button class="btn sm' + (l ? ' ghost' : '') + '"' + (on ? ' disabled' : '') + ' onclick="OpsProgram.look(this)">' + (on ? 'Looking…' : l ? 'Look again' : 'Look through the records') + '</button>';
    var say = !l ? 'The other half of discovery: it opens OpenEMR’s own lists and counts what fell through, like visits never billed or results nobody opened. It reads only. Names and numbers never leave the browser; only the counts do.'
      : l.status === 'approved' ? 'Waiting for the browser where OpenEMR is signed in.'
      : l.status === 'running' ? (l.now || 'Opening the first list') + '. ' + l.read + ' of ' + R.lists + ' lists read, ' + plural(l.found, 'thing') + ' found so far.'
      : l.status === 'stopped' ? 'Stopped after ' + l.read + ' of ' + R.lists + ' lists. ' + (l.why || '') + (l.kinds ? ' What it read is below.' : '')
      : 'Read ' + l.read + ' of ' + R.lists + ' lists, ' + l.rows.toLocaleString() + ' lines, in ' + mins(l.seconds) + '. ' + (l.found ? 'It found ' + plural(l.found, 'thing') + ' of ' + plural(l.kinds, 'kind') + ', shown below by stage.' : 'It found nothing wrong.') + ' Nothing was changed.';
    return '<div class=panel style="padding:16px 18px"><div class=pg-fh style="align-items:center"><div>' + ORB.who('discovery', '<b>Look through the records</b>') + '<p class="small muted" style="margin-top:8px">' + e(say) + '</p></div>' + btn + '</div>' +
      (on ? '<div class=pg-bar role=progressbar aria-valuemin=0 aria-valuemax=' + R.lists + ' aria-valuenow=' + l.read + '><i style="width:' + Math.round(l.read / R.lists * 100) + '%"></i></div>' : '') + '</div>';
  }
  async function recRefresh() {
    clearTimeout(recTimer);
    var box = document.getElementById('pg-rec');
    if (!box || !S.test_mode) return;
    try {
      var R = await j('/api/program/records'), st = R.look ? R.look.status : '';
      var was = REC;
      REC = st;
      if ((was === 'approved' || was === 'running') && (st === 'done' || st === 'stopped')) return route();      // what it found is on the page now
      box.innerHTML = recHTML(R);
      if (st === 'approved' || st === 'running') recTimer = setTimeout(recRefresh, st === 'running' ? 1500 : 4000);
    } catch (x) {}
  }
  // The same half of discovery for a clinic on Tebra: through Tebra's API, from Althais's server, so no add-on
  var tebTimer = 0, LISTNAME = { appointments: 'schedule', charges: 'visits and charges', patients: 'patients', payments: 'payments' };
  function tebHTML(R) {
    var l = R.look, on = l && l.status === 'running', no = l ? l.lists.filter(function (x) { return !x.ok; }) : [], rows = l ? l.lists.reduce(function (a, x) { return a + x.rows; }, 0) : 0;
    var btn = R.blocked ? '' : '<button class="btn sm' + (l ? ' ghost' : '') + '"' + (on ? ' disabled' : '') + ' onclick="OpsProgram.tebraLook(this)">' + (on ? 'Looking…' : l ? 'Look again' : R.connected ? 'Look through Tebra' : 'Try it on a made-up practice') + '</button>';
    var say = R.blocked ? R.blocked
      : !l ? (R.connected ? 'Reads the schedule, charges, patients and payments through Tebra’s own API and counts what fell through. It can’t change anything in Tebra, and only the counts are kept.' : 'For a clinic on Tebra: reads the schedule, charges, patients and payments through Tebra’s own API, with no add-on. This clinic isn’t connected to Tebra, so this uses a made-up practice.')
      : on ? (l.now || 'Starting') + '. ' + l.lists.length + ' of ' + R.lists + ' lists read.'
      : l.status === 'stopped' ? 'It stopped. ' + l.why
      : 'Read ' + rows.toLocaleString() + ' lines' + (l.seconds > 1 ? ' in ' + mins(l.seconds) : '') + '. ' + (l.found ? 'It found ' + plural(l.found, 'thing') + ' of ' + plural(l.kinds, 'kind') + ', shown below by stage.' : no.length ? '' : 'It found nothing wrong.') + ' Nothing was changed.';
    return '<div class=panel style="padding:16px 18px"><div class=pg-fh style="align-items:center"><div>' + ORB.who('discovery', '<b>Look through Tebra</b>' + ((l ? l.made_up : !R.connected) ? ' <span class="tag t-gray">made-up practice</span>' : '')) + '<p class="small muted" style="margin-top:8px">' + e(say) + '</p>' +
      (on ? '' : no.map(function (x) { return '<p class=small style="margin-top:6px"><b>Not read: ' + e(LISTNAME[x.name] || x.name) + '.</b> ' + e(x.why) + '</p>'; }).join('')) + '</div>' + btn + '</div>' +
      (on ? '<div class=pg-bar role=progressbar aria-label="Lists read" aria-valuemin=0 aria-valuemax=' + R.lists + ' aria-valuenow=' + l.lists.length + '><i style="width:' + Math.round(l.lists.length / R.lists * 100) + '%"></i></div>' : '') + '</div>';
  }
  async function tebRefresh() {
    clearTimeout(tebTimer);
    var box = document.getElementById('pg-teb');
    if (!box) return;
    try {
      var R = await j('/api/program/tebra');
      if (!R.connected && !R.can_demo && !R.look) return;
      var on = R.look && R.look.status === 'running', was = box.dataset.on;
      box.dataset.on = on ? '1' : '';
      if (was && !on) return route();                        // what it found is on the page now
      box.innerHTML = tebHTML(R);
      if (on) tebTimer = setTimeout(tebRefresh, 1500);
    } catch (x) {}
  }
  async function ehrRefresh() {
    clearTimeout(ehrTimer);
    var box = document.getElementById('pg-ehr');
    if (!box) return;
    try {
      var R = await j('/api/program/ehr-jobs');
      var h = ehrHTML(R), sig = R.jobs.map(function (x) { return x.status; }).join();
      box.innerHTML = h && box.dataset.title ? '<h2 style="margin-top:26px">' + box.dataset.title + '</h2>' + h : h;
      if (EHR_SIG !== null && EHR_SIG !== sig) drawPath();                                     // the numbers in the path bar and the menu follow
      EHR_SIG = sig;
      if (GO_EHR && R.jobs.length) { GO_EHR = false; box.scrollIntoView({ block: 'start', behavior: 'smooth' }); }
      if (R.jobs.some(function (x) { return x.status === 'approved' || x.status === 'running'; })) ehrTimer = setTimeout(ehrRefresh, 1500);
    } catch (x) {}
  }

  var SEAT = {};
  window.addEventListener('hashchange', function () { SEAT = {}; });
  // What the page was last drawn from. Picking a stage or answering a finding redraws from this, with no trip to the server.
  var MAP = {}, RECR = null, TEBR = null;
  async function findings() {
    var none = function () { return null; };
    var got = await Promise.all([load(), j('/api/program/map').catch(none), j('/api/program/records').catch(none), j('/api/program/tebra').catch(none)]);
    MAP = got[1] || {}; RECR = got[2]; TEBR = got[3];
    return findingsHTML();
  }
  function leadText() {
    var open = S.findings.filter(function (f) { return f.status === 'proposed'; }).length;
    return open ? plural(open, 'finding') + ' to look at. Say which are real problems; nothing changes until you do.' : !S.findings.length ? 'Where the clinic’s time goes, and what’s worth fixing.' : 'You’ve answered everything here. New findings appear as Althais learns more.';
  }
  function tebShown(R) { return !!R && !!(R.connected || R.can_demo || R.look); }
  function findingsHTML() {
    var M = MAP;
    var btn = '<div class=row>' + (S.admin && S.test_mode && !M.steps && !S.has_claims ? '<button class="btn" onclick="OpsProgram.demoFull(this)">Load demo clinic</button>' +
        '<details class=dm-more><summary class="btn ghost">Other demos</summary><div><button class="btn sm ghost" onclick="OpsProgram.demoOffice(this)">Front desk only (smaller)</button><button class="btn sm ghost" onclick="OpsProgram.demo(this)">Load SYNTHETIC clinic</button><button class="btn sm ghost" onclick="OpsProgram.demoEmr(this)">Load OpenEMR demo clinic</button></div></details>' : '') +
      (M.steps || S.has_claims ? '<button class="btn ghost" onclick="OpsProgram.discover(this)">Check again now</button>' : '') + '</div>';
    return header('Findings', leadText(), btn) +
      (S.test_mode ? '<div id=pg-rec>' + (RECR ? recHTML(RECR) : '') + '</div>' : '') + '<div id=pg-teb' + (TEBR && TEBR.look && TEBR.look.status === 'running' ? ' data-on=1' : '') + '>' + (tebShown(TEBR) ? tebHTML(TEBR) : '') + '</div><div id=pg-ehr></div><div id=pg-body>' + bodyHTML() + '</div>';
  }
  function bodyHTML() {
    var M = MAP, empty = !S.findings.length;
    // new ones first. A card keeps its place while you're on the page, so the next button is where you just clicked
    var rank = { proposed: 0, confirmed: 1, dispatched: 2, resolved: 3 }, by = function (f) { return SEAT[f.id] != null ? SEAT[f.id] : 1000 + (rank[f.status] == null ? 4 : rank[f.status]); };
    var list = S.findings.slice().sort(function (a, b) { return by(a) - by(b); });
    list.forEach(function (f, i) { SEAT[f.id] = i; });
    if (STAGE && !(M.stages || []).some(function (s) { return s.id === STAGE; })) STAGE = '';
    var here = list.filter(function (f) { return !STAGE || f.stage === STAGE; });
    // Work that isn't a problem, only routine: kept apart once there's a lot of it, so the problems aren't buried. One with an agent ready stays on top.
    var calm = here.filter(function (f) { return f.finding_type === 'automation_candidate' && f.status === 'proposed' && !(S.test_mode && f.ehr_workflow); });
    if (calm.length > 3 && calm.length < here.length) here = here.filter(function (f) { return calm.indexOf(f) < 0; }); else calm = [];
    var name = STAGE ? (M.stages.filter(function (s) { return s.id === STAGE; })[0] || {}).label : '';
    var body = empty ? '<div class="hm-list hm-ok"><i style="background:var(--muted)"></i><span>Nothing found yet. ' + (M.steps ? 'Althais needs to see a task a couple of dozen times before it says anything about it.' : S.admin ? '<a href="#program" style="text-decoration:underline">Set up watching</a> and findings appear here after the first night.' : 'Findings appear here once your clinic’s admin sets up watching.') + '</span></div>' : (here.length ? here.map(card).join('') : '<div class="hm-list hm-ok"><i style="background:var(--muted)"></i><span>Nothing to fix in this part of the clinic.</span></div>') +
      (calm.length ? '<details class=pg-more id=pg-calm><summary>Routine work an agent could take (' + calm.length + ')</summary>' + calm.map(card).join('') + '</details>' : '');
    var fixing = S.engineering_cases.length || S.dispatches.length, tech = S.test_mode || S.has_claims;
    return mapHTML(M) + (empty ? '' : '<h2 id=pg-fixh>What to fix' + (name ? ': ' + e(name.toLowerCase()) : '') + (name ? ' <button class="btn sm ghost" onclick="OpsProgram.stage(\'\')">Show every stage</button>' : '') + '</h2>') + body +
      (tech ? '<details class=pg-more><summary>For Althais: what was handed to whom, and the agent registry</summary>' + dispatchesHTML() + registryHTML() + '</details>' : fixing ? '<div class=pg-more>' + dispatchesHTML() + '</div>' : '');
  }
  // Redraw the map and the list where they are: the page doesn't move, and opened cards stay open. False when Findings isn't on screen.
  function redraw() {
    var box = document.getElementById('pg-body');
    if (!box || !S) return false;
    var open = [].map.call(box.querySelectorAll('.pg-f details[open]'), function (d) { return d.closest('.pg-f').id; }), more = [].map.call(box.querySelectorAll('details.pg-more'), function (d) { return d.open; });
    var at = document.activeElement && box.contains(document.activeElement) ? document.activeElement.getAttribute('onclick') : '';
    box.innerHTML = bodyHTML();
    var lead = document.querySelector('#view .head .lead');
    if (lead) lead.textContent = leadText();
    open.forEach(function (id) { var c = document.getElementById(id), d = c && c.querySelector('details'); if (d) d.open = true; });
    [].forEach.call(box.querySelectorAll('details.pg-more'), function (d, i) { if (more[i]) d.open = true; });
    if (at) { var b = [].filter.call(box.querySelectorAll('button'), function (x) { return x.getAttribute('onclick') === at; })[0]; if (b) b.focus({ preventScroll: true }); }
    return true;
  }

  // ── Observation period ─────────────────────────────────────────────────────────────────────────────────────
  // Recorded tasks ("Record this task" in the Ops Observer): templates only, compiled by an admin, dry run before live
  function recordingsHTML(R) {
    var rows = R.recordings.map(function (r) {
      var last = R.runs.filter(function (w) { return w.recording_id === r.id; })[0];
      return '<div class=tm-row style="align-items:flex-start"><span><b>' + e(r.name) + '</b> <span class="small muted">' + r.steps.length + ' steps · ' + e(r.host) +
        (r.params && r.params.length ? ' · fills: ' + r.params.map(e).join(', ') : '') + '</span>' +
        (r.vendor_note ? '<br><span class="small" style="color:var(--red)">' + e(r.vendor_note) + '</span>' : '') +
        (last ? '<br><span class="small muted">Last run: ' + e(last.mode.replace('_', ' ')) + ', ' + e(last.status) + (last.approved_by ? ', approved by ' + e(last.approved_by) : '') + (last.escalation ? ' — ' + e(last.escalation) : '') + '</span>' : '') +
        '</span><span>' + pill(r.status) + (S.admin && r.status === 'recorded' ? ' <button class="btn sm" onclick="OpsProgram.compile(' + r.id + ',this)">Compile</button>' : '') + '</span></div>';
    }).join('');
    var reqs = (R.requests || []).map(function (q) {
      return '<div class=tm-row><span>Asked of ' + e(q.role ? q.role.replace(/_/g, ' ') + 's' : 'staff') + ': <b>' + e(q.name) + '</b></span>' + pill(q.status) + '</div>';
    }).join('');
    return '<div class=panel style="padding:18px">' + ORB.who('record_repeat', '<b>Record and repeat</b>') + '<p style="margin-top:10px" class="small muted">From "Record this task" in the extension. Only screens, buttons and which fields were filled are kept, never the values. ' +
      'A compiled task runs as a dry run (no writes) before it can run for real, and every real run needs a person\'s approval. Synthetic patients and sandbox systems only.</p>' +
      (reqs ? '<p class="small muted" style="margin-top:10px">Recording requests (from confirmed automation candidates; staff see them in the extension)</p>' + reqs : '') +
      (rows || '<p class="small muted">Nothing recorded yet.</p>') + '</div>';
  }

  // ── Watch your clinic: one list from "nothing set up" to "watching", then who is taking part and how it's going ──
  var G = null, LINKS = [];                                     // the setup state; links just made (shown once)
  var ROLE = { front_desk: 'Front desk', clinician: 'Clinical staff', biller: 'Billing', coder: 'Coding', manager: 'Manager', other: 'Other', unknown: 'No role yet' };
  var PST = { on: ['green', 'taking part'], joined: ['blue', 'joined, no work seen yet'], quiet: ['orange', 'not seen for 2 days'], paused: ['gray', 'paused'], invited: ['orange', 'link not used yet'] };
  function day(iso) { return new Date(iso + 'T12:00:00').toLocaleDateString(undefined, { month: 'short', day: 'numeric' }); }
  function roleSel(v, on) { return '<select ' + on + '>' + (v === 'unknown' ? '<option value="" selected>Pick a role</option>' : '') + G.roles.map(function (r) { return '<option value="' + r + '"' + (r === v ? ' selected' : '') + '>' + ROLE[r] + '</option>'; }).join('') + '</select>'; }
  function peopleForm() {
    return '<div id=sg-new>' + personRow() + '</div><div class=row style="margin-top:10px"><button class="btn sm ghost" onclick="OpsProgram.moreRow()">Add another</button><button class="btn sm" onclick="OpsProgram.people(this)">Make their links</button></div>';
  }
  // pick someone who has an Althais sign-in (their role fills in), or "Someone not listed" to type a name
  function personRow() {
    var typed = '<input placeholder="Name" aria-label=Name>';
    if (!G.staff.length) return '<div class=sg-p>' + typed + roleSel('front_desk', 'aria-label=Role') + '</div>';
    return '<div class=sg-p><select class=sg-who aria-label=Person onchange="OpsProgram.who(this)"><option value="">Choose a person</option>' + G.staff.map(function (p, i) {
      return '<option value="' + i + '">' + e(p.name) + '</option>'; }).join('') + '<option value=new>Someone not listed\u2026</option></select>' + typed.replace('<input', '<input hidden') + roleSel('front_desk', 'aria-label=Role') + '</div>';
  }
  function rowName(r) {
    var s = r.querySelector('.sg-who');
    return !s || s.value === 'new' ? r.querySelector('input').value.trim() : s.value === '' ? '' : G.staff[+s.value].name;
  }
  function linksHTML() {
    if (!LINKS.length) return '';
    return '<div class=sg-links><b>Send each person their own link</b><p class="small muted">Shown once. Email or text it to them, or open it here if this is the computer they work on. It works for 7 days and for one browser.</p>' + LINKS.map(function (l, i) {
      return '<div class=tm-row><span>' + e(l.name) + ' <span class="small muted">' + e(ROLE[l.role]) + '</span></span><span class=row style="gap:6px"><button class="btn sm" onclick="OpsProgram.copy(' + i + ',\'message\',this)">Copy message</button><button class="btn sm ghost" onclick="OpsProgram.copy(' + i + ',\'link\',this)">Copy link only</button><button class="btn sm ghost" onclick="OpsProgram.openLink(' + i + ')">Open on this computer</button></span></div>';
    }).join('') + '</div>';
  }
  function peopleHTML() {
    var rows = G.people.map(function (p) {
      var s = PST[p.state];
      return '<div class=sg-r><span><b>' + e(p.name) + '</b></span>' + roleSel(p.role, 'aria-label="Role" onchange="OpsProgram.role(\'' + p.staff_ref + '\',this)"') + '<span class="pill ' + s[0] + '">' + s[1] + '</span><span class="small muted">' + (p.old ? '<a href="/observer" target=_blank>Old add-on: update it</a>' : p.steps ? p.steps.toLocaleString() + ' steps' : '') + '</span>' +
        '<button class="btn sm ghost" onclick="OpsProgram.drop(' + p.id + ',this)">Remove</button></div>';
    }).join('') + G.invited.map(function (p) {
      return '<div class=sg-r><span><b>' + e(p.name) + '</b></span><span class=small>' + e(ROLE[p.role] || '') + '</span><span class="pill orange">' + PST.invited[1] + '</span><span></span><button class="btn sm ghost" data-n="' + e(p.name) + '" data-r="' + e(p.role) + '" onclick="OpsProgram.relink(this)">New link</button></div>';
    }).join('');
    return rows ? '<div class=sg-list>' + rows + '</div>' : '';
  }
  function sitesHTML() {
    return G.sites.length ? '<div class=sg-list>' + G.sites.map(function (s, i) {
      var low = s.recognised != null && s.recognised < .5;
      return '<div class="sg-r sg-s"><span><b>' + e(s.app) + '</b> <span class="small muted">' + e(s.match) + '</span></span><span class=small>' + (low ? '<span class="pill orange">Only ' + Math.round(s.recognised * 100) + '% of its screens recognised</span>' : s.steps ? s.steps.toLocaleString() + ' steps' : '') + '</span>' +
        '<button class="btn sm ghost" onclick="OpsProgram.dropSite(' + i + ',this)">Remove</button></div>' + (low ? '<p class="small muted sg-low">Althais can\'t yet tell many of this system\'s screens apart, so findings about it will be thin. Send Althais its name and we\'ll add its screens.</p>' : '');
    }).join('') + '</div>' : '';
  }
  function siteForm() {
    return '<div class=sg-p><input id=sg-app placeholder="What it is, e.g. our EHR" aria-label="What it is"><input id=sg-url placeholder="Its web address, e.g. app.yourehr.com" aria-label="Web address"><button class="btn sm" onclick="OpsProgram.site(this)">Add</button></div>' +
      '<p class="small muted">Open the system, copy the address from the top of the browser and paste it here. Only the site part is kept. Add the EHR, payer portals, and anything else the office uses in a browser. Programs that aren\'t in a browser can\'t be watched yet.</p>';
  }
  function step(k, n, title, body, note) {
    var ok = G.done[k], cur = G.next === k;
    return '<li class="sg' + (ok ? ' ok' : cur ? ' cur' : '') + '"><span class=sg-n>' + (ok ? '✓' : n) + '</span><div><div class=sg-t><b>' + title + '</b>' + (note ? '<span class="small muted">' + note + '</span>' : '') + '</div>' + (body || '') + '</div></li>';
  }

  async function period() {
    await load();
    var p = S.period, a = S.admin;
    if (!a) return header('Watch your clinic', 'An administrator sets this up.', '') + '<div class="panel" style="padding:18px">' + (p && p.status !== 'complete' ? 'Watching runs ' + day(p.start_date) + ' to ' + day(p.end_date) + ' (' + e(p.status.replace('_', ' ')) + ').' : 'Nothing is being watched right now.') + '</div>';
    G = await j('/api/program/setup');
    var open = p && p.status !== 'complete' ? p : null, c = open && open.consent, h = '';
    if (open && open.status !== 'pending_consent') {
      var on = open.status === 'active', pr = G.progress || { day: 0, of: 0 };
      h += '<div class="panel sg-now"><div><b>' + (on ? (S.recording ? 'Watching: day ' + pr.day + ' of ' + pr.of : 'Watching starts ' + day(open.start_date)) : 'Paused') + '</b><p class="small muted">' + day(open.start_date) + ' to ' + day(open.end_date) + '. It stops by itself after the last day. Findings update every night.</p>' +
        '<div class=sg-bar><span style="width:' + (pr.of ? Math.round(pr.day / pr.of * 100) : 0) + '%"></span></div></div><div class=dm-stats><div><b>' + G.people.filter(function (x) { return x.state === 'on'; }).length + '</b><span>taking part</span></div><div><b>' + G.steps.toLocaleString() + '</b><span>steps kept</span></div></div>' +
        '<div class=row><a class="btn sm" href="#agent">See what it found</a><button class="btn sm ghost" onclick="OpsProgram.periodAction(\'' + (on ? 'pause' : 'resume') + '\',this)">' + (on ? 'Pause' : 'Resume') + '</button><button class="btn sm ghost" onclick="OpsProgram.endPeriod(this)">End now</button></div>' +
        (S.refused ? '<p class="small muted sg-wide">' + S.refused.toLocaleString() + ' steps were thrown away because something in them could have been patient information.</p>' : '') + '</div>';
      if (open.test_mode) h += '<p class="small"><span class="pill gray">Test clinic</span> Made-up data only.</p>';
      h += '<div class=panel style="padding:18px"><b>People</b>' + peopleHTML() + linksHTML() + '<details class=sg-add' + (G.people.length || G.invited.length ? '' : ' open') + '><summary>Add people</summary>' + peopleForm() + '</details></div>' +
        '<div class=panel style="padding:18px"><b>Sites being watched</b>' + sitesHTML() + '<details class=sg-add' + (G.sites.length ? '' : ' open') + '><summary>Add a site</summary>' + siteForm() + '</details></div>';
    } else {
      if (p && !open) h += '<div class="panel" style="padding:16px 18px"><b>The last period ran ' + day(p.start_date) + ' to ' + day(p.end_date) + '.</b> <a href="#agent">See what it found</a></div>';
      h += '<ol class=sg-ol>' +
        step('start', 1, 'Choose how long', open ? '<p class=small>' + day(open.start_date) + ' to ' + day(open.end_date) + ' <button class="btn sm ghost" onclick="OpsProgram.endPeriod(this)">Start over</button></p>' :
          '<p class="small muted">Two weeks is enough to see most routines at least a few times.</p><div class=row><input id=pgdays type=number min=3 max=60 value=14 aria-label=Days style="width:80px"> days, from <input id=pgfrom type=date aria-label="Start date" value="' + new Date(Date.now() - new Date().getTimezoneOffset() * 6e4).toISOString().slice(0, 10) + '"><button class="btn sm" onclick="OpsProgram.start(this)">Set these dates</button></div>') +
        step('consent', 2, 'Get the clinic\'s signed consent', c && c.recorded ? '<p class=small>Signed ' + day(c.date) + ' by ' + e(c.signer) + ', ' + e(c.title) + '. Kept: ' + e(c.document) + '.</p>' : open ?
          '<p class="small muted">Someone who can sign for the clinic signs it. <a href="/observer/consent" target=_blank>Print a consent form</a> (have your lawyer read it first).</p><div class=sg-f><label>Who signed<input id=pgs></label><label>Their title<input id=pgt placeholder="Practice owner"></label><label>Date signed<input id=pgd type=date></label><label>Where the signed copy is<input id=pgdoc placeholder="Office shared drive"></label></div><button class="btn sm" onclick="OpsProgram.consent(this)">Save</button>' : '') +
        step('baa', 3, 'Business associate agreement with Althais', open && !G.done.baa ? '<p class="small muted">Althais confirms this once it\'s signed. You can do the other steps while you wait.</p>' : open && open.test_mode ? '<p class=small>Not needed for a test clinic: made-up data only.</p>' : open ? '<p class=small>Confirmed by Althais.</p>' : '') +
        step('sites', 4, 'Say which sites to watch', sitesHTML() + (open ? siteForm() : '')) +
        step('people', 5, 'Invite the people taking part', (open ? '<p class="small muted">Each person gets their own link, agrees for themselves, and can pause at any time. A role is only named in findings when at least three people in it did the task.</p>' : '') + peopleHTML() + linksHTML() + (open ? peopleForm() : '')) +
        step('watching', 6, 'Start watching', open ? (open.needs.length ? '<p class="small muted">' + (G.done.consent ? 'Waiting for Althais to confirm the agreement.' : 'Record the consent first.') + '</p>' : '<p class="small muted">Only the sites and people above. Althais changes nothing.</p>') + '<button class="btn" ' + (open.needs.length ? 'disabled ' : '') + 'onclick="OpsProgram.periodAction(\'activate\',this)">Start watching</button>' : '') + '</ol>';
    }
    if (S.has_claims && p) { var d1 = p.day1 || {};
      h += '<div class=panel style="padding:18px"><b>Day 1: revenue assessment</b><p class=small>' + (d1.ran ? (d1.claims + ' claims and ' + d1.payments + ' payments read; ' + money(d1.found) + ' found (the Lost Money analysis); ' + d1.new_cases + ' new Recovery cases.') : e(d1.why || 'Not run.')) + '</p>' +
        '<button class="btn sm ghost" onclick="OpsProgram.assess(this)">' + (d1.ran ? 'Run it again' : 'Run the assessment now') + '</button></div>'; }
    try { var R = await j('/api/program/recordings'); if (R.recordings.length || (R.requests || []).length) h += recordingsHTML(R); } catch (x) {}
    return header('Watch your clinic', 'Althais watches how the office works for a couple of weeks, then shows where the time goes. It keeps which screens, in what order and for how long. Never patient names, typed values or screenshots.', '') + '<div class=sg-page>' + h + '</div>';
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
        '<blockquote class=small style="margin:8px 0;padding-left:10px;border-left:3px solid var(--line)">' + e(s.quote) + '</blockquote>' +
        (s.status === 'pending' ? '<div class=row><button class="btn sm" onclick="OpsProgram.vbcDecide(' + s.id + ',\'accepted\',this)">Accept</button> <button class="btn sm ghost" onclick="OpsProgram.vbcDecide(' + s.id + ',\'rejected\',this)">Reject</button></div>'
          : '<p class="small muted">' + e(s.status) + ' by ' + e(s.decided_by) + (s.reason ? ': ' + e(s.reason) : '') + '</p>') + '</div>';
    }).join('');
    var tools = '<div class=row style="gap:8px;flex-wrap:wrap">' +
      (V.test_mode && a ? '<button class="btn sm" onclick="OpsProgram.vbcDemo(this)">Load 40 synthetic charts</button>' : '') +
      (V.phi_allowed ? '<button class="btn sm ghost" onclick="OpsProgram.vbcGaps(this)">Quality-gap CSV' + (V.test_mode ? ' (synthetic panel)' : '') + '</button>' : '') + '</div>';
    return header(ORB.who('vbc', '<span>Value-based care</span>'), 'Conditions a note documents and addresses but the visit didn\'t code, each with the note\'s own words. A coder accepts or rejects every one; nothing goes on a claim from here.', tools) +
      '<p class="small muted" style="margin:0 0 14px">' + e(V.mapping_note) + '</p>' +
      (V.phi_allowed ? '' : '<p class="small muted">No patient data until Althais confirms the clinic\'s signed BAA.</p>') +
      '<div class=panel style="padding:16px;margin-bottom:14px"><b>Acceptance</b> <span class="small muted">' + A.total.accepted + ' accepted, ' + A.total.rejected + ' rejected, ' + A.total.pending + ' waiting · rate ' + pct(A.total.rate) + '</span>' +
      (cats ? '<table class=small style="margin-top:8px;width:100%"><tr><th align=left>Category</th><th align=right>Accepted</th><th align=right>Rejected</th><th align=right>Waiting</th><th align=right>Rate</th></tr>' + cats + '</table>' : '') + '</div>' +
      (rows || '<div class="hm-list hm-ok"><i style="background:var(--muted)"></i>No suggestions yet. They appear once Althais has read some notes.</div>');
  }

  window.OpsProgram = {
    vbc: vbc, ehr: function () { recRefresh(); tebRefresh(); return ehrRefresh(); },
    vbcDecide: act(function (id, d) {
      var reason = d === 'rejected' ? prompt('Why is it rejected? (no patient details)') : '';
      if (d === 'rejected' && !reason) throw new Error('Cancelled.');
      return post('/api/program/vbc/' + id + '/decide', { decision: d, reason: reason || '' });
    }),
    vbcDemo: act(function () { return post('/api/program/vbc/demo'); }),
    demoFull: act(function () { return post('/api/program/demo?dataset=full'); }),
    stage: function (id) { STAGE = STAGE === id ? '' : id; if (location.hash !== '#findings') location.hash = 'findings'; else if (!redraw()) route(); },
    allRows: function () { ALLROWS = true; if (!redraw()) route(); },
    demoOffice: act(function () { return post('/api/program/demo?dataset=office'); }),
    // Where a clinic that hasn't started (or is waiting) should go next; '' once there's something to look at
    nextStep: async function () {
      try {
        await load();
        if (!S.admin) return '';
        var g = await j('/api/program/setup'), n = { start: 'Choose how long to watch', consent: 'Get the clinic\'s signed consent', baa: 'Waiting for Althais to confirm the agreement', sites: 'Say which sites to watch', people: 'Invite the people taking part', watching: 'Start watching' }[g.next];
        if (S.findings.length) return '';
        if (!g.next) return '<a class=tm-banner href="#program"><b>Watching: day ' + g.progress.day + ' of ' + g.progress.of + '</b><span>' + g.steps.toLocaleString() + ' steps so far. A task has to be seen a couple of dozen times before Althais says anything about it.</span><span class=muted>See who has joined →</span></a>';
        return '<a class=tm-banner href="#program"><b>' + (g.done.start ? 'Next: ' : 'Start here: ') + e(n) + '</b><span>Step ' + (['start', 'consent', 'baa', 'sites', 'people', 'watching'].indexOf(g.next) + 1) + ' of 6 to find out where the clinic\'s time goes</span><span class=muted>Continue →</span></a>';
      } catch (x) { return ''; }
    },
    agentMap: async function (brief) {                            // the Discovery Agent page: the map, then what to fix first
      try {
        await load();
        var open = S.findings.filter(function (f) { return f.status === 'proposed' || f.status === 'confirmed' || f.status === 'dispatched'; }).slice(0, 5);
        var h = mapHTML(await j('/api/program/map'));
        var s = /dm-stats/.test(h) && brief ? '<div class="panel dm">' + h.slice(h.indexOf('<div class=dm-hd>'), h.indexOf('<details') < 0 ? undefined : h.indexOf('<details')) + '</div>' : h;     // the map itself lives on Findings
        return h && s + (open.length ? '<div class="panel dm"><div class=dm-hd><div><b>What it would fix first</b><p class="small muted">Nothing changes until someone here confirms it.</p></div><a class="btn sm" href="#findings">Review findings</a></div>' +
          open.map(function (f) { return '<a class=dm-fx href="#findings" onclick="OpsProgram.show(' + f.id + ')"><span>' + e(f.title) + '</span><b>' + (f.estimated_hours_per_month ? f.estimated_hours_per_month + ' h/mo' : f.estimated_dollars ? money(f.estimated_dollars) + '/mo' : 'a wait') + '</b>' + pill(f.status) + '</a>'; }).join('') + '</div>' : '');
      } catch (x) { return ''; }
    },
    show: function (id, n) { var c = document.getElementById('pg-f' + id); if (!c && (n || 0) < 20) { if (!n) location.hash = 'findings'; setTimeout(function () { OpsProgram.show(id, (n || 0) + 1); }, 200); } if (!c && STAGE) { STAGE = ''; if (redraw()) c = document.getElementById('pg-f' + id); else route(); } if (c) { var d = c.closest('details:not([open])'); if (d) d.open = true; c.scrollIntoView({ block: 'center', behavior: 'smooth' }); c.classList.add('hl'); setTimeout(function () { c.classList.remove('hl'); }, 2400); } },
    demoEmr: act(function () { return post('/api/program/demo?dataset=openemr'); }),
    ehrFix: act(function (id) { GO_EHR = true; return post('/api/program/findings/' + id + '/ehr-fix', { base: 'http://localhost:8300', limit: 5 }); }),
    look: act(function () { return post('/api/program/records/look', { base: 'http://localhost:8300' }); }),
    tebraLook: async function (btn) {
      btn.disabled = true;
      btn.textContent = 'Looking…';
      setTimeout(tebRefresh, 700);                            // follow it while the request is still open
      try { await post('/api/program/tebra/look', {}); clearTimeout(tebTimer); route(); } catch (x) { alert(x.message); tebRefresh(); }
    },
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
    decide: async function (id, d, b) {
      var box = document.getElementById('pg-why' + id), note = d === 'rejected' ? box.value.trim() : '';
      if (d === 'rejected' && !note) { box.focus(); return alert('Say why, so Althais learns what’s normal here.'); }
      if (b) b.disabled = true;
      try {
        var f = (await post('/api/program/findings/' + id + '/decide', { decision: d, note: note })).finding;
        S.findings = S.findings.filter(function (x) { return x.id !== id || d !== 'rejected'; }).map(function (x) { return x.id === id ? Object.assign({}, x, f, { decision: d }) : x; });
        if (!redraw()) return;                                  // they've moved to another page
        drawPath({ findings_new: S.findings.filter(function (x) { return x.status === 'proposed'; }).length });
        var got = await Promise.all([load(), j('/api/program/map')]);         // the counts per stage follow
        MAP = got[1];
        if (!document.querySelector('#pg-body .pg-no')) redraw();              // unless they're typing a reason by now
      } catch (x) { alert(x.message); if (b) b.disabled = false; }
    },
    no: function (id) {                                       // ask why, in the card
      var b = document.getElementById('pg-no' + id);
      b.innerHTML = '<div class=pg-no><input id="pg-why' + id + '" maxlength=300 placeholder="Why isn’t this a problem here? (no patient details)"><button class="btn sm" onclick="OpsProgram.decide(' + id + ',\'rejected\',this)">Save</button><button class="btn sm ghost" onclick="this.parentNode.remove()">Cancel</button></div>';
      var i = document.getElementById('pg-why' + id); i.focus(); i.onkeydown = function (ev) { if (ev.key === 'Enter') OpsProgram.decide(id, 'rejected', b.querySelector('.btn')); };
    },
    dispatch: act(function (id) { return post('/api/program/findings/' + id + '/dispatch'); }),
    discover: act(function () { return post('/api/program/discover'); }),
    demo: act(function () { if (!confirm('Load a SYNTHETIC clinic (made-up staff, claims and problems) into this test-mode clinic?')) throw new Error('Cancelled.'); return post('/api/program/demo'); }),
    agent: async function (id, sel) { try { await put('/api/program/registry/' + id, { status: sel.value }); } catch (x) { alert(x.message); } route(); },
    caseTo: act(function (id, status) { return post('/api/program/engineering/' + id, { status: status, note: prompt('Note (optional)') || '' }); }),
    start: act(function () { return post('/api/program/period', { days: +$('pgdays').value || 14, start_date: $('pgfrom').value || null }); }),
    endPeriod: act(function () { if (!confirm('End this observation period? Watching stops for everyone. What was found stays.')) throw new Error('Cancelled.'); LINKS = []; return post('/api/program/period/complete'); }),
    moreRow: function () { $('sg-new').insertAdjacentHTML('beforeend', personRow()); $('sg-new').lastChild.querySelector('.sg-who,input').focus(); },
    who: function (s) {
      var r = s.parentNode, inp = r.querySelector('input'), typed = s.value === 'new';
      inp.hidden = !typed;
      r.querySelector('select[aria-label=Role]').value = typed || s.value === '' ? 'front_desk' : G.staff[+s.value].role;
      if (typed) inp.focus();
    },
    openLink: function (i) { window.open(LINKS[i].link, '_blank', 'noopener'); },
    people: act(async function () {
      var ps = Array.prototype.map.call(document.querySelectorAll('#sg-new .sg-p'), function (r) { return { name: rowName(r), role: r.querySelector('select[aria-label=Role]').value }; }).filter(function (x) { return x.name; });
      if (!ps.length) throw new Error('Choose at least one person.');
      if (ps.some(function (x, i) { return ps.some(function (y, k) { return k < i && y.name.toLowerCase() === x.name.toLowerCase(); }); })) throw new Error('The same person is on the list twice.');
      LINKS = (await post('/api/program/setup/people', { people: ps })).people.concat(LINKS.filter(function (l) { return !ps.some(function (x) { return x.name === l.name; }); }));
    }),
    relink: act(async function (b) { LINKS = (await post('/api/program/setup/people', { people: [{ name: b.dataset.n, role: b.dataset.r || 'other' }] })).people.concat(LINKS.filter(function (l) { return l.name !== b.dataset.n; })); }),
    copy: async function (i, k, b) { var t = LINKS[i][k]; try { await navigator.clipboard.writeText(t); b.textContent = 'Copied'; } catch (x) { prompt('Copy this:', t); } },
    drop: act(function (id) { if (!confirm('Remove this person? Their browser stops sending and they would need a new link to rejoin.')) throw new Error('Cancelled.'); return post('/api/ops/observe/enrollments/' + id + '/revoke'); }),
    site: act(function () { return post('/api/program/setup/sites', { sites: [{ match: $('sg-url').value, app: $('sg-app').value }] }); }),
    dropSite: act(function (i) { var s = G.sites.filter(function (x, k) { return k !== i; }).map(function (x) { return { match: x.match, app: x.app }; }); return put('/api/ops/observe/policy', { sites: s }); }),
    assess: act(function () { return post('/api/program/period/assessment'); }),
    compile: act(function (id) { return post('/api/program/recordings/' + id + '/compile'); }),
    periodAction: act(function (action) { return post('/api/program/period/' + action); }),
    consent: act(function () { return post('/api/program/period/consent', { signer: $('pgs').value, title: $('pgt').value, date: $('pgd').value, document: $('pgdoc').value }); }),
    role: async function (ref, sel) { if (!sel.value) return; try { await put('/api/program/staff/' + ref, { role: sel.value }); } catch (x) { alert(x.message); route(); } }
  };
})();
