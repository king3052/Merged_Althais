/* The autonomous workforce views for /ops: the Discovery live feed, AI workforce, lifecycle board, permissions, and the
   detail drawer (agent, activity, evidence, model). Uses the page's helpers ($, e, money, ago, j, post, header, ico, ME).
   Everything shown comes from /api/ops/feed, /cases, /workforce, /policy and /models: stored backend state, never animation. */
(function () {
  'use strict';
  var STAGE_TONE = { investigating: 'blue', developing: 'purple', training: 'purple', validating: 'purple', deploying: 'purple', active: 'green',
    monitoring: 'green', improving: 'purple', resolved: 'green', requires_attention: 'red', paused: 'gray' };
  var LABEL = { investigating: 'Investigating', developing: 'Developing', training: 'Training', validating: 'Validating', deploying: 'Deploying', active: 'Active',
    monitoring: 'Monitoring', improving: 'Improving', resolved: 'Resolved', requires_attention: 'Requires Attention', paused: 'Paused' };
  var AGENT_TONE = { active: 'green', improving: 'purple', developing: 'purple', training: 'purple', validating: 'purple', ready: 'blue', paused: 'gray', suspended: 'red', failed: 'red' };
  var MODE_TEXT = {
    observe: ['Observe', 'Discovers and investigates. Develops nothing and changes nothing.'],
    supervised: ['Supervised', 'Develops, validates and deploys agents by itself. Changes to connected systems wait for approval.'],
    autonomous: ['Autonomous', 'Validated agents act on their own inside the permissions below. Anything outside them waits for a person.']
  };
  var CAN_DECIDE = function () { return ME.role === 'admin' || ME.role === 'biller'; };
  var IS_ADMIN = function () { return ME.role === 'admin'; };
  function stagePill(s) { return '<span class="pill ' + (STAGE_TONE[s] || 'gray') + ' wf-stage s-' + e(s) + '"><span class=pd></span>' + e(LABEL[s] || s) + '</span>'; }
  function agentPill(s) { return '<span class="pill ' + (AGENT_TONE[s] || 'gray') + '">' + e((s || '').replace(/_/g, ' ').replace(/^./, function (c) { return c.toUpperCase(); })) + '</span>'; }
  function syn(on) { return on ? '<span class=syn title="Demo data and a simulated system: nothing real was changed">SIMULATED</span>' : ''; }

  function engineStrip(en) {
    var on = !en.paused && en.mode !== 'observe';
    var state = en.paused ? '<span class="wf-live off red">Emergency stop on</span>' : on ? '<span class=wf-live>Operating</span>' : '<span class="wf-live off">Observe mode</span>';
    var q = en.queue || {};
    var last = en.last_event ? 'Last: ' + e(en.last_event.event.replace(/_/g, ' ')) + ' · ' + agoText(en.last_event.at) + '' : 'No activity yet';
    return '<div class=wf-strip>' + state + '<span class=wf-sep></span><span>Mode <b>' + e(MODE_TEXT[en.mode][0]) + '</b></span><span class=wf-sep></span>' +
      '<span>' + (q.running ? q.running + ' running · ' : '') + (q.queued || 0) + ' queued' + (q.failed ? ' · <span class=err>' + q.failed + ' failed</span>' : '') + '</span>' +
      '<span class=wf-sep></span><span class=muted>' + last + '</span><span style="margin-left:auto" class=row>' +
      (IS_ADMIN() ? '<button class="btn sm ghost" onclick="OpsWF.runNow(this)">' + ico('sync', 14) + 'Run due work now</button>' : '') +
      '<a class="btn sm ghost" href="#permissions">' + ico('sliders', 14) + 'Configure Permissions</a></span></div>';
  }

  // ── Discovery: the live feed ─────────────────────────────────────────────────────────────────────────
  var FEED = 'live', FILTER = '';
  function caseCard(c, open) {
    var f = c.finding, inv = c.investigation || {}, ag = c.agent || {};
    var crumbs = c.stages_seen.map(function (s) { return '<span class="' + (s === c.case_stage ? 'on' : '') + '">' + e(LABEL[s]) + '</span>'; }).join('<i>›</i>');
    var acts = c.actions.length ? c.actions_done + ' done' + (c.awaiting.length ? ' · ' + c.awaiting.length + ' awaiting approval' : '') +
      (c.actions.filter(function (a) { return a.status === 'blocked'; }).length ? ' · ' + c.actions.filter(function (a) { return a.status === 'blocked'; }).length + ' needs a person' : '') : '—';
    var done = c.actions.filter(function (a) { return a.status === 'done'; }).map(function (a) {
      return '<li>' + e(a.label) + ': ' + (a.applied != null ? a.applied + ' of ' + a.steps + ' applied' : '') + (a.outcome ? ' · verified ' + a.outcome.fixed + ' of ' + a.outcome.targeted + ' fixed' : '') + (a.simulated ? ' <span class=syn>SIMULATED</span>' : '') + '</li>';
    }).join('');
    var o = c.outcome;
    var verified = o ? 'Fix verified: ' + o.fixed + ' of ' + o.targeted + ' records' + (o.simulated ? ' (simulated system)' : '') +
      (o.value ? '<div class="small muted">Value of the fixed records ' + money(o.value) + ', estimated. It counts as savings only once paid.</div>' : '') : '<span class=muted>None yet</span>';
    var approvals = c.awaiting.map(function (a) {
      return '<div class=wf-approve><div><b>' + e(a.label) + '</b> · ' + a.steps + ' change' + (a.steps === 1 ? '' : 's') + (a.dollars ? ' · ' + money(a.dollars) : '') + (a.simulated ? ' <span class=syn>SIMULATED</span>' : '') +
        '<div class="small muted">' + e(a.reason) + '</div></div>' + (CAN_DECIDE() ? '<button class="btn sm" onclick="OpsWF.decide(' + a.id + ',\'approve\',this)">Approve</button><button class="btn sm ghost" onclick="OpsWF.decide(' + a.id + ',\'decline\',this)">Decline</button>' : '') + '</div>';
    }).join('');
    var agentBtns = ag.id ? '<button class="btn sm ghost" onclick="OpsWF.open(\'agent\',' + ag.id + ')">View Agent</button>' +
      (ag.approach === 'ml' || ag.model_id ? '<button class="btn sm ghost" onclick="OpsWF.open(\'model\',' + ag.id + ')">View Model</button>' : '') +
      (CAN_DECIDE() && ag.status !== 'paused' && ag.status !== 'suspended' ? '<button class="btn sm ghost" onclick="OpsWF.pause(' + ag.id + ',true,this)">Pause Agent</button>' : '') +
      (CAN_DECIDE() && (ag.status === 'paused' || (ag.status === 'suspended' && IS_ADMIN())) ? '<button class="btn sm ghost" onclick="OpsWF.pause(' + ag.id + ',false,this)">Resume Agent</button>' : '') : '';
    return '<div class="find wf-case ' + (open ? 'open' : '') + '" id=f' + c.id + '>' +
      '<div class=find-h onclick="this.parentNode.classList.toggle(\'open\')">' + stagePill(c.stage) + '<span class=t>' + e(f.title) + '</span>' + syn(c.simulated) +
      '<span class="pill gray">' + e(f.industry) + '</span><span class=d title="estimated impact">' + (f.impact_dollars ? money(f.impact_dollars) : '—') + '</span></div>' +
      '<div class=wf-sub><span class=wf-crumbs>' + crumbs + '</span><span class="small muted">' + agoText(c.updated_at) + '</span></div>' +
      (c.waiting ? '<div class=wf-wait>' + e(c.waiting) + '</div>' : '') + approvals +
      '<div class=find-b><div class=kv>' +
      '<div>Inefficiency</div><div>' + e(f.title) + ' <span class="pill ' + (f.status === 'verified' ? 'green' : 'blue') + '">' + (f.status === 'verified' ? 'Verified' : 'Hypothesis') + '</span></div>' +
      '<div>Evidence</div><div>' + f.frequency + ' record' + (f.frequency === 1 ? '' : 's') + ' · confidence ' + Math.round(f.confidence * 100) + '%' + (inv.cause ? '<div class="small muted">' + e(inv.cause) + '</div>' : '') + '</div>' +
      '<div>Systems · workflow</div><div>' + e((inv.systems || []).join(', ') || '—') + (inv.workflow ? ' · ' + e(inv.workflow) : '') + '</div>' +
      '<div>Estimated impact</div><div>' + (f.impact_dollars ? money(f.impact_dollars) + ' <span class=muted>(' + (f.impact_basis === 'observed' ? 'observed in the records' : 'estimated') + ')</span>' : '<span class=muted>No dollar figure</span>') + '</div>' +
      '<div>Agent</div><div>' + (ag.id ? e(ag.name) + ' v' + ag.version + ' · ' + agentPill(ag.status) + ' · ' + e(ag.model_id ? 'specialized model' : ag.approach === 'ml' ? 'deterministic rule (model candidate didn’t beat it)' : 'deterministic rules') : '<span class=muted>' + e(ag.name || 'none') + ' (not developed)</span>') + '</div>' +
      '<div>Stage</div><div>' + e(LABEL[c.stage]) + '</div>' +
      '<div>Actions</div><div>' + acts + (done ? '<ul class=wf-ul>' + done + '</ul>' : '') + '</div>' +
      '<div>Verified impact</div><div>' + verified + '</div></div>' +
      '<div class=row style="margin-top:16px">' + agentBtns +
      '<button class="btn sm ghost" onclick="OpsWF.open(\'activity\',' + c.id + ')">View Activity</button>' +
      '<button class="btn sm ghost" onclick="OpsWF.open(\'evidence\',' + c.id + ')">View Evidence</button>' +
      '<a class="btn sm ghost" href="#impact">View Impact</a><a class="btn sm ghost" href="#permissions">Configure Permissions</a></div></div></div>';
  }

  async function discovery(arg) {
    var r = await j('/api/ops/feed?state=' + (FEED === 'resolved' || FEED === 'dismissed' ? FEED : 'live'));
    var cs = r.cases.filter(function (c) { return !FILTER || c.stage === FILTER; });
    var n = r.counts;
    var live = Object.keys(n).filter(function (k) { return k !== 'resolved'; }).reduce(function (t, k) { return t + n[k]; }, 0);
    var chips = [['live', '', 'All live', live]].concat(['requires_attention', 'active', 'monitoring', 'investigating', 'developing', 'validating', 'paused']
      .filter(function (s) { return n[s]; }).map(function (s) { return ['live', s, LABEL[s], n[s]]; }))
      .concat([['resolved', '', 'Resolved', n.resolved || 0], ['dismissed', '', 'Dismissed', null]]);
    var seg = chips.map(function (x) {
      var on = FEED === x[0] && FILTER === x[1];
      return '<button class="' + (on ? 'on' : '') + '" onclick="OpsWF.filter(\'' + x[0] + '\',\'' + x[1] + '\')">' + e(x[2]) + (x[3] != null ? ' <span class=muted>' + x[3] + '</span>' : '') + '</button>';
    }).join('');
    var empty = r.engine.mode === 'observe' && !r.cases.length ? 'Nothing found yet. Althais checks connected systems every few hours.' : 'Nothing here.';
    return header('Discovery', 'A live feed of operational inefficiencies and what Althais is doing about each one.', '') + engineStrip(r.engine) +
      '<div class=toolbar><div class="seg wf-seg">' + seg + '</div></div>' +
      (cs.length ? cs.map(function (c) { return caseCard(c, String(c.id) === arg); }).join('') : '<div class=empty>' + empty + '</div>');
  }

  // ── AI workforce ─────────────────────────────────────────────────────────────────────────────────────
  async function agents() {
    var r = await j('/api/ops/workforce?ws=' + encodeURIComponent(window.WS || ''));
    var cnt = {};
    r.agents.forEach(function (a) { cnt[a.status] = (cnt[a.status] || 0) + 1; });
    var lanes = ['active', 'improving', 'developing', 'validating', 'paused', 'suspended'].map(function (s) {
      return '<div class=stat><div class=k>' + s[0].toUpperCase() + s.slice(1) + '</div><div class=v>' + (cnt[s] || 0) + '</div></div>';
    }).join('');
    var cards = r.agents.map(function (a) {
      var s = a.stats;
      return '<div class=agent><h3>' + ORB.dot(a.name) + e(a.name) + ORB.text(a.name) + ' <span class="small muted">v' + a.version + '</span>' + agentPill(a.status) + '<span class="pill gray">' + e(a.industry) + '</span>' + syn(s.simulated) + '</h3>' +
        '<div class=muted style="margin-top:4px">' + e(a.purpose) + '</div>' +
        '<div class="small wf-meta">' + (a.process && a.process.length ? '<span>Process: <b>' + e(a.process.join(', ')) + '</b></span>' : '') + '<span>Systems: ' + e((a.systems || []).join(', ') || '—') + '</span><span>Tools: ' + e((a.tools || []).join(', ') || '—') + '</span>' +
        '<span>Error rate ' + (s.error_rate == null ? '—' : Math.round(s.error_rate * 100) + '%') + '</span><span>Escalation rate ' + (s.escalation_rate == null ? '—' : Math.round(s.escalation_rate * 100) + '%') + '</span><span>Financial contribution: <b>$0 verified</b>' + (s.resolved_value_estimated ? ' · ' + money(s.resolved_value_estimated) + ' estimated' : '') + '</span></div>' + (a.status_reason ? '<div class=wf-wait style="margin:10px 0 0">' + e(a.status_reason) + '</div>' : '') +
        '<div class=wf-stats><div><b>' + s.actions_done + '</b>actions done</div><div><b>' + s.verified_ok + '</b>verified fixes</div><div><b>' + s.failed + '</b>failed</div>' +
        '<div><b>' + s.corrections + '</b>corrections</div><div><b>' + s.awaiting + '</b>awaiting approval</div><div><b>' + s.resolved + '/' + s.cases + '</b>cases resolved</div>' +
        '<div><b>' + (a.model ? 'Model v' + a.model.version : 'Rules') + '</b>' + (a.model ? 'F1 ' + a.model.metrics.f1.toFixed(2) : a.approach === 'ml' ? 'model candidate rejected' : 'deterministic') + '</div></div>' +
        '<div class=row style="margin-top:14px"><button class="btn sm ghost" onclick="OpsWF.open(\'agent\',' + a.id + ')">View Agent</button><button class="btn sm ghost" onclick="OpsWF.open(\'agentlog\',' + a.id + ')">View Activity</button>' +
        (a.approach === 'ml' ? '<button class="btn sm ghost" onclick="OpsWF.open(\'model\',' + a.id + ')">View Model</button>' : '') + '<a class="btn sm ghost" href="#impact">View Impact</a>' +
        (CAN_DECIDE() && a.status !== 'paused' && a.status !== 'suspended' ? '<button class="btn sm ghost" onclick="OpsWF.pause(' + a.id + ',true,this)">Pause Agent</button>' : '') +
        (CAN_DECIDE() && (a.status === 'paused' || (a.status === 'suspended' && IS_ADMIN())) ? '<button class="btn sm ghost" onclick="OpsWF.pause(' + a.id + ',false,this)">Resume Agent</button>' : '') + '</div></div>';
    }).join('');
    var empty = r.mode === 'observe' ? 'No agents yet: the organization is in Observe mode, so Althais investigates problems but doesn’t develop agents. An admin can change this in Configure Permissions.'
      : 'No agents yet. Althais develops one when it finds a problem an agent can fix.';
    return header('Developed agents', 'Agents Althais developed for your organization, what they do, and how they’re performing.', '<a class=btn href="#governance">' + ico('sliders', 17) + 'Permissions and safety</a>') +
      engineStrip(r.engine) + '<div class=lanes>' + lanes + '</div>' + (cards || '<div class=empty>' + empty + '</div>');
  }

  // ── Workflows: the lifecycle board ───────────────────────────────────────────────────────────────────
  async function workflows() {
    var r = await j('/api/ops/feed?state=all');
    var cols = ['investigating', 'developing', 'training', 'validating', 'deploying', 'active', 'monitoring', 'requires_attention', 'resolved'];
    var by = {};
    r.cases.forEach(function (c) { if (c.finding.state !== 'dismissed') (by[c.stage] = by[c.stage] || []).push(c); });
    var shown = cols.filter(function (s) { return (by[s] || []).length; }).concat((by.paused || []).length ? ['paused'] : []).concat((by.improving || []).length ? ['improving'] : []);
    return header('Workflows', 'Discover → Investigate → Develop → Validate → Deploy → Execute → Learn. Where every problem is right now.', '') + engineStrip(r.engine) +
      (shown.length ? '<div class=wf-board>' + shown.map(function (s) {
        return '<div class=wf-col><div class=wf-col-h>' + stagePill(s) + '<span class=muted>' + by[s].length + '</span></div>' + by[s].map(function (c) {
          return '<a class=wf-tile href="#discovery/' + c.id + '"><b>' + e(c.finding.title) + '</b><span class="small muted">' + e(c.agent.name || '') + (c.waiting ? ' · ' + e(c.waiting) : '') + '</span>' + syn(c.simulated) + '</a>';
        }).join('') + '</div>';
      }).join('') + '</div>' : '<div class=empty>Nothing in progress.</div>') +
      '<p class=note>Columns appear only for stages a problem is actually in. Each move is a job the background worker ran, recorded in the audit log.</p>';
  }

  // ── Permissions ──────────────────────────────────────────────────────────────────────────────────────
  async function permissions() {
    var p = await j('/api/ops/policy'), ed = p.can_edit, dis = ed ? '' : ' disabled';
    var modes = p.modes.map(function (k) {
      return '<label class="wf-mode ' + (p.mode === k ? 'on' : '') + '"><input type=radio name=wfmode value="' + k + '"' + (p.mode === k ? ' checked' : '') + dis + '><b>' + MODE_TEXT[k][0] + '</b><span>' + MODE_TEXT[k][1] + '</span></label>';
    }).join('');
    var rows = p.actions.map(function (a) {
      var g = a.grant, locked = a.ceiling === 'supervised';
      return '<tr data-k="' + e(a.key) + '"><td><b>' + e(a.label) + '</b><div class="small muted">' + e(a.description) + '</div></td><td>' + e(a.industry) + '</td>' +
        '<td><span class=mono>' + e(a.permission) + '</span><div class="small muted">' + (a.external ? 'changes a connected system' : 'inside Althais') + ' · ' + e(a.risk) + ' risk' + (a.reversible ? ' · reversible' : '') + '</div></td>' +
        '<td>' + (locked ? '<span class="pill orange">Always a person</span><div class="small muted">set by the ' + e(a.industry) + ' rules</div>'
          : '<label class=row><input type=checkbox class=g-on' + (g.allowed ? ' checked' : '') + dis + '> preauthorized</label>') + '</td>' +
        '<td class=r>' + (locked ? '—' : '<input class=wf-num type=number min=0 max=10000 value="' + g.max_per_day + '"' + dis + ' data-f=max_per_day>') + '</td>' +
        '<td class=r>' + (locked ? '—' : '<input class=wf-num type=number min=0 step=50 value="' + g.max_dollars + '"' + dis + ' data-f=max_dollars>') + '</td></tr>';
    }).join('');
    return header('Permissions', 'What your agents may do on their own. Agents can’t change any of this: only an admin can, and every change is logged.', '') +
      '<div class="panel wf-stop ' + (p.paused ? 'on' : '') + '"><div><b>Emergency stop</b><div class="small muted">' + (p.paused ? 'On: no agent executes anything until it’s turned off.' : 'Off. Turn it on to stop every agent immediately.') + '</div></div>' +
      (ed ? '<button class="btn ' + (p.paused ? '' : 'ghost') + '" onclick="OpsWF.stop(' + (!p.paused) + ',this)">' + (p.paused ? 'Resume agents' : 'Stop all agents') + '</button>' : '') + '</div>' +
      '<h2>Autonomy</h2><div class=wf-modes>' + modes + '</div>' +
      '<h2>Preauthorized actions <span class="small muted">(used in Autonomous mode)</span></h2><div class=panel style="padding:0 8px"><table class="tbl wf-perm"><thead><tr><th>Action</th><th>Industry</th><th>Permission</th><th>Authorization</th><th class=r>Max per day</th><th class=r>Max $ per action</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
      (ed ? '<div class=row style="margin-top:14px"><button class=btn onclick="OpsWF.savePolicy(this)">Save permissions</button><span class="small muted" id=wfmsg>Policy v' + p.version + (p.updated_by ? ' · last changed by ' + e(p.updated_by) : '') + '</span></div>'
        : '<p class=note>Only an admin can change these.</p>') +
      '<p class=note>Even in Autonomous mode, an action runs by itself only if it passed validation (including a dry run on a copy of the records where possible), is preauthorized here, and is within its limits. Anything else waits for a person. Agents that keep failing are suspended automatically.</p>';
  }

  // ── drawer ───────────────────────────────────────────────────────────────────────────────────────────
  function drawer(title, body) {
    var d = $('wfdrawer');
    if (!d) { document.body.insertAdjacentHTML('beforeend', '<div class=wf-scrim id=wfscrim onclick="OpsWF.close()"></div><aside class=wf-drawer id=wfdrawer role=dialog aria-modal=true></aside>'); d = $('wfdrawer'); }
    d.innerHTML = '<div class=wf-dh><b>' + title + '</b><button class=icon-btn onclick="OpsWF.close()" aria-label=Close>' + ico('x', 18) + '</button></div><div class=wf-db>' + body + '</div>';
    document.body.classList.add('wf-open');
  }
  function timeline(evs) {
    return evs.length ? '<div class=wf-tl>' + evs.map(function (x) {
      return '<div><i class="' + (STAGE_TONE[x.event] || (x.event.indexOf('fail') >= 0 || x.event.indexOf('blocked') >= 0 || x.event === 'agent_suspended' ? 'red' : 'gray')) + '"></i><b>' + e(x.event.replace(/_/g, ' ')) + '</b>' + (x.simulated ? ' <span class=syn>SIMULATED</span>' : '') +
        '<span class="small muted"> · ' + new Date(x.at).toLocaleString() + ' · ' + e(x.actor) + '</span><div class=small>' + e(x.detail) + '</div></div>';
    }).join('') + '</div>' : '<div class=empty>No activity yet.</div>';
  }
  function L(t, xs) { return xs && xs.length ? '<h4>' + t + '</h4><ul class=wf-ul>' + xs.map(function (x) { return '<li>' + x + '</li>'; }).join('') + '</ul>' : ''; }
  function modelBlock(d) {
    var inc = d.incumbent;
    var rows = d.models.map(function (x) {
      var mm = x.metrics;
      return '<tr><td>v' + x.version + ' ' + e(x.kind) + (x.synthetic ? ' <span class=syn>SYNTHETIC DATA</span>' : '') + '</td><td>' + e(x.status) + '</td><td class=r>' + mm.precision.toFixed(2) + '</td><td class=r>' + mm.recall.toFixed(2) + '</td><td class=r>' + mm.f1.toFixed(2) +
        '</td><td class=r>' + (mm.baseline ? mm.baseline.f1.toFixed(2) : '—') + '</td><td class=r>' + (mm.latency_us_per_prediction != null ? mm.latency_us_per_prediction + ' µs' : '—') + '</td></tr><tr><td colspan=7 class="small muted">' + e(x.reason) + ' · ' + x.n_train + ' train / ' + x.n_test + ' held out</td></tr>';
    }).join('');
    return (inc ? '<div class=kv><div>In use</div><div><b>' + e(inc.name) + '</b></div><div>Held-out precision</div><div>' + (inc.metrics.precision || 0).toFixed(2) + '</div><div>Recall · F1</div><div>' + (inc.metrics.recall || 0).toFixed(2) + ' · ' + (inc.metrics.f1 || 0).toFixed(2) + '</div></div>' : '<div class=empty>This agent uses deterministic rules; no model task applies.</div>') +
      (rows ? '<h4>Versions</h4><table class="tbl wf-mt"><thead><tr><th>Model</th><th>Status</th><th class=r>Prec.</th><th class=r>Recall</th><th class=r>F1</th><th class=r>Rule F1</th><th class=r>Latency</th></tr></thead><tbody>' + rows + '</tbody></table>' : '') +
      '<h4>Trainers</h4><ul class=wf-ul>' + d.trainers.map(function (t) { return '<li><b>' + e(t.kind) + '</b> ' + (t.available ? '' : '<span class="pill gray">not available</span> ') + e(t.note) + '</li>'; }).join('') + '</ul>' +
      '<p class=note>A candidate replaces what’s in use only if it beats it on held-out records and doesn’t lose precision. Otherwise it is kept as rejected, with the reason.</p>';
  }
  async function open(kind, id) {
    drawer('Loading…', '<div class=empty>Loading…</div>');
    try {
      if (kind === 'activity' || kind === 'evidence') {
        var c = await j('/api/ops/cases/' + id), f = c.finding, fb = f.finding || {}, im = fb.impact || {};
        if (kind === 'activity') {
          drawer('Activity · ' + e(f.title), timeline(c.events) + (c.actions.length ? '<h4>Actions</h4>' + c.actions.map(function (a) {
            return '<div class=wf-act><b>' + e(a.label) + '</b> <span class="pill gray">' + e(a.status.replace(/_/g, ' ')) + '</span>' + (a.simulated ? ' <span class=syn>SIMULATED</span>' : '') +
              '<div class="small muted">' + e(a.reason) + '</div><ul class=wf-ul>' + a.summaries.slice(0, 8).map(function (s) { return '<li class=small>' + e(s) + '</li>'; }).join('') + '</ul>' +
              (a.status === 'done' && a.external && IS_ADMIN() ? '<button class="btn sm ghost" onclick="OpsWF.decide(' + a.id + ',\'rollback\',this)">Roll back</button>' : '') + '</div>';
          }).join('') : ''));
        } else {
          var v = c.validation && c.validation.results ? c.validation.results : [];
          drawer('Evidence · ' + e(f.title), '<div class=kv><div>Status</div><div>' + (f.status === 'verified' ? 'Verified: each record shows it directly' : 'Hypothesis: a pattern, not a confirmed cause') + '</div>' +
            '<div>Likely cause</div><div>' + e(fb.cause) + '</div><div>Impact</div><div>' + money(im.dollars) + ' <span class=muted>(' + e(im.basis) + ')</span><div class="small muted">' + e(im.method) + '</div>' +
            (im.assumptions || []).map(function (a) { return '<div class="small muted">Assumes: ' + e(a) + '</div>'; }).join('') + '</div></div>' +
            '<h4>' + c.evidence_total + ' records</h4><ul class=wf-ul>' + c.evidence.map(function (x) { return '<li><b>' + e(x.title) + '</b> <span class="small muted">' + e(x.sub) + '</span></li>'; }).join('') + (c.evidence_total > c.evidence.length ? '<li class=muted>…and ' + (c.evidence_total - c.evidence.length) + ' more</li>' : '') + '</ul>' +
            (v.length ? '<h4>Validation</h4><ul class=wf-ul>' + v.map(function (r) { return '<li>' + (r.ok === true ? '✓ ' : r.ok === false ? '✗ ' : '– ') + e(r.label) + '</li>'; }).join('') + '</ul>' : '') +
            (CAN_DECIDE() && f.state !== 'dismissed' ? '<div class=row style="margin-top:16px"><button class="btn sm ghost" onclick="OpsWF.incorrect(' + f.id + ',this)">Report as not a problem</button><span class="small muted">Corrections teach the agent and are logged.</span></div>' : ''));
        }
        return;
      }
      var d = await j('/api/ops/workforce/' + id), p = d.plan || {};
      if (kind === 'model') { drawer('Model · ' + e(d.name), modelBlock(d)); return; }
      if (kind === 'agentlog') { drawer('Activity · ' + e(d.name), timeline(d.events.slice().reverse())); return; }
      var s = d.stats;
      var inUse = d.incumbent ? d.incumbent.name : 'deterministic rules';
      drawer(e(d.name) + ' <span class="small muted">v' + d.version + '</span>', agentPill(d.status) + (d.status_reason ? '<div class=wf-wait>' + e(d.status_reason) + '</div>' : '') +
        '<p class=muted>' + e(d.purpose) + '</p><div class=wf-stats><div><b>' + s.actions_done + '</b>actions</div><div><b>' + s.verified_ok + '</b>verified fixes</div><div><b>' + s.failed + '</b>failed</div><div><b>' + s.corrections + '</b>corrections</div><div><b>' + s.compute_ms + ' ms</b>compute used</div></div>' +
        '<div class=kv style="margin-top:14px"><div>Approach</div><div>' + e(p.approach === 'ml' ? 'Train and benchmark a specialized model' : 'Deterministic rules') + '<div class="small muted">' + e(p.approach_why || '') + '</div></div>' +
        '<div>In use now</div><div>' + e(inUse) + (d.last_training ? '<div class="small muted">' + e(d.last_training.why) + '</div>' : '') + '</div>' +
        '<div>Language model</div><div class=small>' + e(p.llm || '') + '</div>' +
        '<div>Reads</div><div>' + e(((p.systems || {}).reads || []).join(', ') || '—') + '</div><div>Writes</div><div>' + (((p.systems || {}).writes || []).map(function (w) { return e(w.table) + ' in ' + e(w.system || '—') + (w.channel ? ' <span class=syn>SANDBOX</span>' : ' <span class="small muted">(' + e(w.note) + ')</span>'); }).join('<br>') || 'Nothing outside Althais') + '</div>' +
        '<div>Permissions</div><div class=mono>' + e((p.permissions_needed || []).join(', ')) + '</div></div>' +
        L('Capabilities', (p.capabilities || []).map(e)) + L('Validation criteria', (p.criteria || []).map(function (c) { return e(c.label); })) + L('Also required (declared)', (p.declared_validation || []).map(e)) +
        L('In its rule set', d.artifacts.map(function (a) { return e(a.description || a.kind); })) +
        (d.actions.length ? '<h4>Recent actions</h4>' + d.actions.slice(0, 10).map(function (a) { return '<div class="small">' + e(a.label) + ' · <b>' + e(a.status.replace(/_/g, ' ')) + '</b>' + (a.outcome ? ' · ' + a.outcome.fixed + ' of ' + a.outcome.targeted + ' fixed' : '') + (a.simulated ? ' <span class=syn>SIMULATED</span>' : '') + '</div>'; }).join('') : '') +
        '<div class=row style="margin-top:16px"><button class="btn sm ghost" onclick="OpsWF.open(\'agentlog\',' + d.id + ')">View Activity</button>' + (d.approach === 'ml' ? '<button class="btn sm ghost" onclick="OpsWF.open(\'model\',' + d.id + ')">View Model</button>' : '') +
        (CAN_DECIDE() && d.status !== 'paused' && d.status !== 'suspended' ? '<button class="btn sm ghost" onclick="OpsWF.pause(' + d.id + ',true,this)">Pause Agent</button>' : '') +
        (CAN_DECIDE() && (d.status === 'paused' || (d.status === 'suspended' && IS_ADMIN())) ? '<button class="btn sm ghost" onclick="OpsWF.pause(' + d.id + ',false,this)">Resume Agent</button>' : '') + '</div>');
    } catch (x) { drawer('Error', '<div class="empty err">' + e(x.message) + '</div>'); }
  }
  function close() { document.body.classList.remove('wf-open'); }
  document.addEventListener('keydown', function (ev) { if (ev.key === 'Escape') close(); });

  async function after(btn, p) { if (btn) btn.disabled = true; try { await p; close(); route(); } catch (x) { if (btn) btn.disabled = false; alert(x.message); } }

  window.OpsWF = {
    discovery: discovery, agents: agents, workflows: workflows, permissions: permissions, open: open, close: close,
    filter: function (feed, f) { FEED = feed; FILTER = f; route(); },
    decide: function (id, d, btn) { after(btn, post('/api/ops/actions/' + id + '/' + d)); },
    pause: function (id, on, btn) { after(btn, post('/api/ops/workforce/' + id + '/' + (on ? 'pause' : 'resume'))); },
    incorrect: function (fid, btn) { if (confirm('Mark this as not a problem? The agent stops work on it and the correction is logged.')) after(btn, post('/api/ops/findings/' + fid + '/incorrect')); },
    runNow: function (btn) { after(btn, post('/api/ops/engine/run')); },
    stop: function (on, btn) { if (!on || confirm('Stop every agent now? Nothing executes until you resume.')) after(btn, j('/api/ops/policy', { method: 'PUT', body: JSON.stringify({ paused: on }) })); },
    savePolicy: function (btn) {
      var mode = (document.querySelector('input[name=wfmode]:checked') || {}).value, grants = {};
      document.querySelectorAll('.wf-perm tr[data-k]').forEach(function (tr) {
        var on = tr.querySelector('.g-on'); if (!on) return;
        grants[tr.dataset.k] = { allowed: on.checked, max_per_day: +tr.querySelector('[data-f=max_per_day]').value || 0, max_dollars: +tr.querySelector('[data-f=max_dollars]').value || 0 };
      });
      after(btn, j('/api/ops/policy', { method: 'PUT', body: JSON.stringify({ mode: mode, grants: grants }) }));
    }
  };
})();
