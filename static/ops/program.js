/* The clinic program in the Ops console (clinic_program/, docs/CLINIC_PROGRAM.md):
   #findings  ranked findings: confirm / reject (billers), dispatch (admins), dispatches and engineering cases, agent registry
   #program   the observation period: consent, BAA, activate / pause / complete, staff roles, day-1 assessment
   Everything comes from /api/program; nothing here computes a number. Uses the shell's helpers: $, e, j, post, header, route. */
(function () {
  'use strict';
  var S = null;
  var money = function (v) { return '$' + Math.round(v || 0).toLocaleString(); };
  var REF = { outcomes: 'Outcomes', variance: 'Internal variance', rules: 'Rules', peers: 'Peers' };
  var STATUS = { proposed: 'orange', confirmed: 'blue', dispatched: 'purple', resolved: 'green', rejected: 'gray', superseded: 'gray' };
  var AGENT = { denials: 'Denials', appeals: 'Appeals', pre_send: 'Pre-send check', coding_feedback: 'Coding feedback', autofill: 'Autofill' };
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
  function card(f) {
    var nums = [f.estimated_dollars ? money(f.estimated_dollars) + '/mo' : '', f.estimated_hours_per_month ? f.estimated_hours_per_month + ' h/mo' : ''].filter(Boolean).join(' · ') || 'Delay or risk: not priced';
    var agent = f.matched_agent_id ? (AGENT[f.matched_agent_id] || f.matched_agent_id) : 'No agent yet: an engineering case';
    var btns = '';
    if (f.status === 'proposed') btns = '<button class="btn sm" onclick="OpsProgram.decide(' + f.id + ',\'confirmed\',this)">Confirm</button><button class="btn sm ghost" onclick="OpsProgram.decide(' + f.id + ',\'rejected\',this)">Not a problem</button>';
    if (f.status === 'confirmed' && S.admin) btns = '<button class="btn sm" onclick="OpsProgram.dispatch(' + f.id + ',this)">Dispatch to ' + e(f.matched_agent_id ? (AGENT[f.matched_agent_id] || f.matched_agent_id) : 'engineering') + '</button>';
    var peer = f.evidence.peer ? '<div class="small muted">Peers (' + f.evidence.peer.group_size + ' clinics): ' + e(String(f.evidence.peer.peers)) + '</div>' : '';
    return '<div class="panel pg-f"><div class=pg-fh><div><b>' + e(f.title) + '</b><div class="small muted">' + e(REF[f.reference_point_used] || f.reference_point_used) +
      ' · ' + e(f.finding_type.replace(/_/g, ' ')) + ' · ' + e(f.confidence) + ' confidence · ' + e(agent) + '</div></div><div class=pg-fn><b>' + nums + '</b>' + pill(f.status) + '</div></div>' +
      '<ul class=pg-ev>' + f.evidence.text.map(function (t) { return '<li>' + e(t) + '</li>'; }).join('') + '</ul>' +
      (f.hypothesis ? '<div class="small pg-hyp">' + e(f.hypothesis) + '</div>' : '') + peer +
      '<div class="small"><b>Suggested fix:</b> ' + e(f.suggested_fix) + '</div>' +
      (f.decided_by ? '<div class="small muted">' + e(f.decision === 'rejected' ? 'Rejected' : 'Confirmed') + ' by ' + e(f.decided_by) + (f.decision_note ? ': ' + e(f.decision_note) : '') + '</div>' : '') +
      (btns ? '<div class=row style="margin-top:10px">' + btns + '</div>' : '') + '</div>';
  }
  function registryHTML() {
    return '<div class=panel><table class=pg-t><tr><th>Agent</th><th>Handles</th><th>Status</th><th>Eval</th><th>Path per step (clearinghouse > EHR API > screen)</th></tr>' +
      S.registry.map(function (r) {
        var steps = r.steps.map(function (s) { return '<span class=pg-step>' + e(s.step.replace(/_/g, ' ')) + ': <b>' + e(s.chosen.path) + '</b></span>'; }).join(' ');
        var sel = S.admin ? '<select onchange="OpsProgram.agent(\'' + e(r.agent_id) + '\',this)">' + ['shadow', 'approval_required', 'disabled'].map(function (s) {
          return '<option' + (s === r.status ? ' selected' : '') + '>' + s + '</option>'; }).join('') + '</select>' : e(r.status);
        return '<tr><td><b>' + e(r.name) + '</b><div class="small muted">' + e(r.runs_on) + '</div></td><td class=small>' + e(r.problem_types.join(', ').replace(/_/g, ' ')) +
          '</td><td>' + sel + '</td><td class=small>' + (r.eval_set ? Math.round(r.eval_score * 100) + '% <span class=muted>(needs ' + Math.round(r.min_eval * 100) + '%)</span><div class=muted>' + e(r.eval_set) + '</div>' : '<span class=muted>no eval yet</span>') +
          '</td><td class=small>' + (steps || '<span class=muted>none</span>') + '</td></tr>';
      }).join('') + '</table></div>';
  }
  function dispatchesHTML() {
    var rows = S.dispatches.map(function (d) {
      return '<div class=tm-row><span>Finding ' + d.finding_id + ' → <b>' + e(d.mode === 'engineering' ? 'engineering case' : (AGENT[d.agent_id] || d.agent_id)) + '</b> <span class="small muted">' + e(d.mode) +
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
  async function findings() {
    await load();
    var open = S.findings.filter(function (f) { return f.status === 'proposed'; }).length;
    var btn = '<div class=row><button class="btn" onclick="OpsProgram.discover(this)">Run discovery</button>' +
      (S.admin && S.period && S.period.test_mode ? '<button class="btn ghost" onclick="OpsProgram.demo(this)">Load SYNTHETIC clinic</button>' : '') + '</div>';
    var body = S.findings.length ? S.findings.map(card).join('') : '<div class="panel muted" style="padding:18px">No findings yet. Start an observation period, connect the clinic\'s claim and payment files, then run discovery.</div>';
    return header('Findings', 'What Althais found in this clinic\'s own records and observed work, priced in dollars and hours against reference points: payer outcomes, the clinic\'s own best performers, billing rules. ' +
      (open ? open + ' waiting for your answer.' : ''), btn) + '<div class=pg-wrap><div>' + body + '</div><div>' + dispatchesHTML() + '</div></div>' +
      '<h2 style="margin:26px 0 10px">Agent registry</h2>' + registryHTML();
  }

  // ── Observation period ─────────────────────────────────────────────────────────────────────────────────────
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
    h += '<div class=panel style="padding:18px"><b>Day 1: revenue assessment</b><p class=small>' + (d1.ran ? (d1.claims + ' claims and ' + d1.payments + ' payments read; ' + money(d1.found) + ' found (the Lost Money analysis); ' + d1.new_cases + ' new Recovery cases.') : e(d1.why || 'Not run.')) + '</p>' +
      (a ? '<button class="btn sm ghost" onclick="OpsProgram.assess(this)">' + (d1.ran ? 'Run it again' : 'Run the assessment now') + '</button>' : '') + '</div>';
    if (a) {
      h += '<div class=panel style="padding:18px"><b>Staff roles</b><p class="small muted">Roles turn steps into handoffs (front desk → biller). Only the role and a pseudonymous reference are stored with the steps.</p>' +
        (S.staff.length ? S.staff.map(function (s) {
          return '<div class=tm-row><span>' + e(s.name || 'Staff ' + s.staff_ref.slice(0, 6)) + ' <span class="small muted">' + e({clinic_observer: 'clinic Observer', ops_observer: 'Ops Observer', role_only: 'role set earlier'}[s.source] || s.source) + '</span></span><select onchange="OpsProgram.role(\'' + s.staff_ref + '\',this)">' +
            ['unknown', 'front_desk', 'biller', 'coder', 'clinician', 'manager', 'other'].map(function (r) { return '<option value="' + r + '"' + (r === s.role ? ' selected' : '') + '>' + r.replace('_', ' ') + '</option>'; }).join('') + '</select></div>';
        }).join('') : '<p class="small muted">No one is enrolled in an Observer yet (Clinic tools → Task mining, or Configuration → Observation).</p>') + '</div>';
    }
    return header('Observation period', 'Phase 0 and 1: read-only observation with the clinic\'s consent. Staff see when it\'s on and can pause it in the extension.', '') + h;
  }

  window.OpsProgram = {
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
    periodAction: act(function (action) { return post('/api/program/period/' + action); }),
    consent: act(function () { return post('/api/program/period/consent', { signer: $('pgs').value, title: $('pgt').value, date: $('pgd').value, document: $('pgdoc').value }); }),
    role: async function (ref, sel) { try { await put('/api/program/staff/' + ref, { role: sel.value }); } catch (x) { alert(x.message); route(); } }
  };
})();
