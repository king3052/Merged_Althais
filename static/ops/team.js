/* Althais operations team: Command Center, Discovery Agent, AI Employees, Approvals, Organization, onboarding,
   opportunities and the Advanced Engineering hub. Everything is drawn from /api/ops/...; nothing is invented here.
   Uses the shell's helpers: $, e, money, ago, j, post, header, ADMIN, route. */
(function () {
  'use strict';
  var Q = function (p) { return p + (p.indexOf('?') >= 0 ? '&' : '?') + 'ws=' + encodeURIComponent(window.WS || ''); };
  var pct = function (v) { return v == null ? '—' : Math.round(v * 100) + '%'; };
  var dt = function (iso) { return iso ? new Date(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—'; };
  var plural = function (n, w) { return n + ' ' + w + (n === 1 ? '' : 's'); };
  function sec(title, body, extra) { return '<section class=tm-sec><div class=tm-sh><h2>' + title + '</h2>' + (extra || '') + '</div>' + body + '</section>'; }
  function panel(title, body, extra) { return '<div class=panel><div class=pf-ph><b>' + title + '</b>' + (extra || '') + '</div><div class=tm-pb>' + body + '</div></div>'; }
  function none(t) { return '<div class="muted small tm-none">' + t + '</div>'; }
  // Ops Agents (sensor_api.py): what the sensor sent, with its source badge, and whether it is online (a heartbeat in the last 2 minutes)
  var OA = '<span class="tag t-purple">Ops Agents</span>';
  function since(iso) { var a = ago(iso); return a === 'now' ? 'just now' : a + ' ago'; }
  var SEV = { critical: 'red', high: 'red', medium: 'orange', warning: 'orange', low: 'gray', info: 'gray' };
  function sensorPill(s) { return !s.connected ? '<span class="pill gray">Not connected</span>' : s.online ? '<span class="pill green">Sensor online</span>' : '<span class="pill red">Sensor offline</span>'; }
  function sensorRow(x) {
    return '<div class=tm-row><span>' + OA + ' ' + e(x.title) + '<span class="small muted"> · ' + e([x.type || x.status, x.occurred_at ? since(x.last_seen || x.occurred_at) : ''].filter(Boolean).join(' · ')) + '</span></span>' +
      (x.severity ? '<span class="pill ' + (SEV[x.severity] || 'gray') + '">' + e(x.severity) + '</span>' : '') + '</div>';
  }
  // The Ops Agents live feed, mirrored: every event it sends, newest first, same type filters, refreshed every 5 s.
  var FEED_F = [['', 'All'], ['lead', 'Leads'], ['email', 'Emails'], ['booking', 'Bookings'], ['failed_payment', 'Payments'], ['app_error', 'Errors'],
    ['screen_activity', 'Screen'], ['activity', 'Activity'], ['possible_issue', 'Friction']];
  var FEED_TYPE = '', FEED_TIMER = null;
  function feedRow(x) {
    var n = (x.external_id.match(/^oa-evt-(\d+)$/) || [])[1];
    return '<div class=tm-row><span>' + OA + ' ' + e(x.title) + '<span class="small muted"> · ' + e([String(x.type || '').replace(/_/g, ' '), String(x.source || '').replace(/_/g, ' '),
      x.occurred_at ? since(x.occurred_at) : '', n ? '#' + n : ''].filter(Boolean).join(' · ')) + '</span></span>' +
      (x.severity && x.severity !== 'info' ? '<span class="pill ' + (SEV[x.severity] || 'gray') + '">' + e(x.severity) + '</span>' : '') + '</div>';
  }
  function feedFilters() {
    return '<span class=oa-ff>' + FEED_F.map(function (f) { return '<button class="btn sm ' + (f[0] === FEED_TYPE ? '' : 'ghost') + '" onclick="OpsTeam.feedType(\'' + f[0] + '\')">' + f[1] + '</button>'; }).join('') + '</span>';
  }
  async function feedTick() {
    var box = $('oa-feed');
    if (!box) { clearInterval(FEED_TIMER); FEED_TIMER = null; return; }      // left the Command Center
    try {
      var r = await j('/api/ops/sensor/feed?limit=50&type=' + encodeURIComponent(FEED_TYPE));
      if (!$('oa-feed')) return;
      box.innerHTML = r.events.length ? r.events.map(feedRow).join('') : none('Nothing of this type yet.');
      var p = $('oa-pill'); if (p) p.innerHTML = sensorPill(r) + ' <span class="small muted">' + (r.last_heartbeat_at ? 'last heartbeat ' + since(r.last_heartbeat_at) : 'no heartbeat yet') + '</span>';
    } catch (x) { /* keep the last list; the next tick retries */ }
  }
  function feedStart() { if (!FEED_TIMER) FEED_TIMER = setInterval(feedTick, 5000); setTimeout(feedTick, 0); }
  function sensorSec(s) {
    if (!s || (!s.connected && !s.events.length && !s.issues.length)) return '';
    var beat = s.last_heartbeat_at ? 'last heartbeat ' + since(s.last_heartbeat_at) : 'no heartbeat yet';
    setTimeout(feedStart, 0);
    return sec('Ops Agents', '<div class=tm-g2>' + panel('Issues', s.issues.length ? s.issues.map(sensorRow).join('') : none('No issues reported.')) +
      panel('Live feed <span class="small muted">updating</span>', '<div class=oa-feedwrap>' + feedFilters() + '<div id=oa-feed>' +
        (s.events.length ? s.events.map(feedRow).join('') : none('No events yet.')) + '</div></div>') + '</div>',
      '<span id=oa-pill>' + sensorPill(s) + ' <span class="small muted">' + beat + '</span></span> <a class=small href="#integrations">Set up</a>');
  }
  function basis(b) { return b === 'verified' ? '<span class="tag t-green">verified</span>' : b === 'hypothesis' ? '<span class="tag t-orange">hypothesis</span>' : '<span class="tag t-blue">inferred</span>'; }
  var ST = { active: ['green', 'On'], paused: ['gray', 'Paused'], recommended: ['orange', 'Recommended'], available: ['blue', 'Available'], not_available: ['gray', 'Not available yet'], retired: ['gray', 'Retired'] };
  function st(s) { var x = ST[s] || ['gray', s]; return '<span class="pill ' + x[0] + '"><span class=pd></span>' + e(x[1]) + '</span>'; }
  var IST = { open: ['blue', 'Open'], needs_input: ['orange', 'Needs input'], concluded: ['green', 'Concluded'], monitoring: ['purple', 'Monitoring'], closed: ['gray', 'Closed'] };
  function ist(s) { var x = IST[s] || ['gray', s]; return '<span class="pill ' + x[0] + '">' + e(x[1]) + '</span>'; }
  function kv(rows) { return '<div class=kv>' + rows.filter(Boolean).map(function (r) { return '<div>' + r[0] + '</div><div>' + r[1] + '</div>'; }).join('') + '</div>'; }
  function list(items) { return items.length ? '<ul class=tm-ul>' + items.map(function (x) { return '<li>' + x + '</li>'; }).join('') + '</ul>' : ''; }

  // ══ Command Center ═════════════════════════════════════════════════════════════════════════════════════════
  // One Home for everyone: what is waiting for this person, where the time goes, what the agents are doing.
  function hsec(title, body, link) { return '<section class=hm-sec><div class=hm-h><h2>' + title + '</h2>' + (link || '') + '</div>' + body + '</section>'; }
  function hrow(href, n, title, sub) { return '<a class=hm-r href="' + e(href) + '"><span class=n>' + n + '</span><span class=x><b>' + e(title) + '</b><span>' + e(sub) + '</span></span><span class=go>→</span></a>'; }
  function hello() { var h = new Date().getHours(), n = String(ME.name || '').trim().split(/\s+/)[0]; return 'Good ' + (h < 12 ? 'morning' : h < 18 ? 'afternoon' : 'evening') + (n ? ', ' + n : ''); }
  function watchLine(w) {
    return w.on && w.progress ? 'Althais is watching how the office works: day ' + w.progress.day + ' of ' + w.progress.of + '.' : w.status === 'paused' ? 'Watching is paused.' : '';
  }
  function clock12(t) { var h = +String(t).split(':')[0]; return isNaN(h) ? t : (h % 12 || 12) + ':' + String(t).split(':')[1] + (h < 12 ? ' AM' : ' PM'); }
  function handed(rows) {
    return '<div class=hm-list>' + rows.map(function (x) { return '<div class=hm-r><span class="n time">' + e(clock12(x.at)) + '</span><span class=x><b>Check this patient’s insurance before the visit</b><span>' + e(x.why) + '</span></span></div>'; }).join('') + '</div>';
  }
  function staffHome(H) {
    return '<div class=tm>' + header(e(hello()), e(watchLine(H.watching) || 'Here is what Althais is doing at ' + (ME.org || 'your clinic') + '.'), '') +
      hsec('Needs someone', H.handed_back.length ? handed(H.handed_back) : '<div class="hm-list hm-ok"><i></i>Nothing right now. If an agent can’t finish something, it shows up here.</div>') +
      (H.asked.length ? hsec('Show Althais how you do this', '<div class=hm-list>' + H.asked.map(function (t) { return '<div class=hm-r><span class=x><b>' + e(t) + '</b><span>Next time you do it, open the Althais add-on and press Record this task.</span></span></div>'; }).join('') + '</div>') : '') +
      hsec('What the agents are doing', ORB.list('mini')) +
      (H.watching.on ? hsec('What is recorded about you', '<div class="hm-list hm-r" style="display:block"><p style="margin:0 0 8px">Which kind of screen you’re on and how long steps take. Never patient names, anything you type, or pictures of your screen. Results are shown by role, not by person.</p><p class="small muted" style="margin:0">Pause or leave any time from the add-on’s icon in your browser. <a href="/observer/consent" target=_blank style="text-decoration:underline">Read what you agreed to</a></p></div>') : '') + '</div>';
  }
  async function home() {
    var H = await (window.HOMEP || j('/api/program/home'));
    if (H.staff) return staffHome(H);
    var h = await j(Q('/api/ops/home')), M = {}, conn = h.onboarding.connected;
    try { M = await j('/api/program/map'); } catch (x) {}
    var tasks = (M.tasks || []).slice().sort(function (a, b) { return b.hours_month - a.hours_month; }), top = tasks.length ? tasks[0].hours_month || 1 : 1;
    var wait = H.waiting.map(function (w) { return hrow(w.href, w.n, w.title, w.sub); }).join('') +
      ((h.approvals.sensor || []).length ? hrow('#approvals', h.approvals.sensor.length, 'From Ops Agents', 'Actions a sensor proposed.') : '');
    var su = H.setup, start = su ? '<div class=hm-start><div><b>' + (su.step === 1 ? 'Find out where the clinic’s time goes' : e(su.waiting_on_us ? su.title : 'Next: ' + su.title)) + '</b><span>' +
      (su.waiting_on_us ? 'You’re done for now. We’ll confirm the signed agreement, then you can start.' : su.step === 1 ? 'Althais watches how the office works for a couple of weeks, then shows what to fix. Setup takes about ten minutes.' : 'Step ' + su.step + ' of ' + su.of + ' before Althais can start watching.') + '</span></div>' +
      (su.can ? '<a class="btn' + (su.waiting_on_us ? ' ghost' : '') + '" href="#program">' + (su.step === 1 ? 'Start setup' : su.waiting_on_us ? 'See setup' : 'Continue setup') + '</a>' : '<span class="small muted">Your clinic’s admin does this.</span>') + '</div>' : '';
    var X = h.metrics, nums = conn ? '<div class=pf-nums>' +
      num('Could be saved or recovered', money(X.potential.value), plural(X.potential.problems, 'open problem') + ' · estimated', '#agent', X.potential.note) +
      num('Actually paid', money(X.realized.value), X.realized.simulated ? money(X.realized.simulated) + ' in test mode, not counted' : 'by payers, after approved changes', '#impact', X.realized.note, 'green') +
      num('Being fixed', X.resolving.value, X.resolving.resolved + ' resolved', '#workflows', '', 'purple') + '</div>' : '';
    return '<div class=tm>' + header(e(hello()), e(watchLine(H.watching) || (ME.org || h.organization)) + (h.synthetic ? ' <span class=syn>SYNTHETIC DATA</span>' : ''), '') + start +
      hsec('Waiting for you', '<div class=hm-list>' + (wait || '<div class=hm-ok><i></i>Nothing is waiting for you.</div>') + '</div>') + nums +
      (tasks.length ? hsec('Where the time goes', '<div class=hm-list>' + tasks.slice(0, 4).map(function (t) {
        return '<a class=hm-t href="#findings"><span><b>' + e(t.name) + '</b><small>' + t.runs_month.toLocaleString() + ' times a month, ' + t.median_min + ' min each</small></span><span class=b><i style="width:' + Math.max(3, Math.round(t.hours_month / top * 100)) + '%"></i></span><span class=h>' + t.hours_month + ' h/mo</span></a>';
      }).join('') + '</div>', '<a href="#findings">See all ' + tasks.length + ' tasks and what to fix</a>') : '') +
      hsec('What the agents are doing', ORB.list('mini'), '<a href="#employees">All agents</a>') + sensorSec(h.sensor) +
      (conn && h.activity.length ? hsec('Recent activity', activity(h.activity.slice(0, 8))) : '') + '</div>';
  }
  function num(k, v, s, href, title, tone) { return '<a class="pf-num ' + (tone || '') + '" href="' + href + '" title="' + e(title || '') + '"><span class=k>' + k + '</span><span class=v>' + v + '</span><span class=s>' + e(s) + '</span></a>'; }
  function bpart(t, items, empty, warn) { return '<div class="tm-bp' + (warn && items.length ? ' warn' : '') + '"><div class=tm-k>' + t + '</div>' + (items.length ? list(items.map(e)) : none(empty)) + '</div>'; }
  function qline(q) { return '<a class=tm-q href="#agent/q' + q.id + '"><span class="tag ' + (q.kind === 'demonstration' ? 't-purple' : 't-blue') + '">' + (q.kind === 'demonstration' ? 'show' : 'ask') + '</span><span>' + e(q.text) + '<span class="small muted"> · ' + e(q.audience) + '</span></span></a>'; }
  function oppTable(rows) {
    return '<div class=tm-table><div class="tm-tr tm-th tm-opp"><span>Opportunity</span><span>Value</span><span>Confidence</span><span>Feasibility</span><span>Risk</span><span>Status</span></div>' + rows.map(function (o) {
      return '<a class="tm-tr tm-opp" href="#opportunity/' + o.id + '"><span><b>' + e(o.title) + '</b><span class="small muted">' + e([o.department, o.role ? '→ ' + o.role : ''].filter(Boolean).join(' · ')) + ' · ' + plural(o.evidence_count, 'record') + ' ' + basis(o.status) + '</span></span>' +
        '<span>' + (o.dollars ? money(o.dollars) + '<span class="small muted"> ' + e(o.basis) + '</span>' : '<span class=muted>no estimate</span>') + '</span><span>' + pct(o.confidence) + '</span><span>' + e(o.feasibility) + '</span><span>' + e(o.risk) + '</span><span class=small>' + e(String(o.stage).replace(/_/g, ' ')) + '</span></a>';
    }).join('') + '</div>';
  }
  function activity(items) {
    return items.length ? '<div class=pf-fl>' + items.map(function (f) {
      var href = f.case ? '#discovery/' + f.case : f.event === 'agent_run' || f.event === 'answered' ? '#agent' : '#advanced';
      return '<a href="' + href + '" class="pf-fi ' + e(f.tone || '') + '"><i></i>' + (f.agent ? ORB.dot(f.agent) : '') + '<div><b>' + e(f.title) + '</b>' + (f.simulated ? ' <span class=syn>SIM</span>' : '') +
        '<div class=small>' + e(f.detail || '') + '</div><div class="small muted">' + (f.agent ? e(f.agent) + ORB.text(f.agent, ', now: ') + ' · ' : '') + since(f.at) + '</div></div></a>';
    }).join('') + '</div>' : none('Nothing has happened yet.');
  }

  // the organization graph, with an evidence inspector
  function graph(m) {
    var cols = m.columns.filter(function (c) { return c.nodes.length; }), W = Math.max(1000, cols.length * 160), cw = W / Math.max(1, cols.length), nh = 38, gap = 10, pos = {}, out = [];
    if (!cols.length) return none('Connect a system to see how the organization fits together.');
    var H = Math.max.apply(null, cols.map(function (c) { return c.nodes.length * (nh + gap) + 34; }).concat([160]));
    cols.forEach(function (c, ci) {
      var x = ci * cw + 6, w = cw - 12, top = 30 + (H - 30 - c.nodes.length * (nh + gap)) / 2;
      out.push('<text class=pf-mh x="' + (x + 2) + '" y=14>' + e(c.label) + '</text>');
      c.nodes.forEach(function (n, i) {
        var y = top + i * (nh + gap); pos[n.id] = { x: x, y: y, w: w };
        out.push('<g class="pf-mn n-' + c.key + (n.live === false ? ' off' : '') + (n.status === 'hypothesis' ? ' hyp' : '') + '" data-id="' + e(n.id) + '" onclick="OpsTeam.inspect(\'' + e(n.id) + '\')"><rect x="' + x + '" y="' + y + '" width="' + w + '" height="' + nh + '" rx=6 />' +
          '<text x="' + (x + 8) + '" y="' + (y + 16) + '" class=l>' + e(trunc(n.label, Math.floor(w / 6.6))) + '</text><text x="' + (x + 8) + '" y="' + (y + 30) + '" class=s>' + e(trunc(n.sub || '', Math.floor(w / 6))) + '</text><title>' + e(n.label + (n.sub ? ' · ' + n.sub : '')) + '</title></g>');
      });
    });
    var edges = m.edges.filter(function (d) { return pos[d.s] && pos[d.t]; }).map(function (d) {
      var a = pos[d.s], b = pos[d.t], x1 = a.x + a.w, y1 = a.y + nh / 2, x2 = b.x, y2 = b.y + nh / 2, mx = (x1 + x2) / 2;
      if (b.x <= a.x) return '<path class="pf-me ' + e(d.kind) + '" data-s="' + e(d.s) + '" data-t="' + e(d.t) + '" d="M' + (a.x + a.w / 2) + ' ' + (a.y + nh) + ' L' + (b.x + b.w / 2) + ' ' + b.y + '"/>';
      return '<path class="pf-me ' + e(d.kind) + '" data-s="' + e(d.s) + '" data-t="' + e(d.t) + '" d="M' + x1 + ' ' + y1 + ' C' + mx + ' ' + y1 + ' ' + mx + ' ' + y2 + ' ' + x2 + ' ' + y2 + '"/>';
    });
    return '<div class=tm-graph><div id=pfmap class=pf-map><svg viewBox="0 0 ' + W + ' ' + H + '" onmouseover="PF.hl(event)" onmouseout="PF.hl(null)">' + edges.join('') + out.join('') + '</svg></div>' +
      '<aside class=tm-insp id=tminsp><div class="muted small">Select a node to see what Althais knows about it, how it knows it, and the supporting records.</div></aside></div>';
  }
  function trunc(s, n) { s = String(s || ''); return s.length > n ? s.slice(0, Math.max(1, n - 1)) + '…' : s; }
  async function inspect(id) {
    var el = $('tminsp'); if (!el) return;
    el.innerHTML = '<div class="muted small">Loading…</div>';
    try {
      var n = await j('/api/ops/team/node?id=' + encodeURIComponent(id));
      el.innerHTML = '<div class=tm-ih><b>' + e(n.title) + '</b>' + basis(n.basis) + '</div>' + kv(n.facts.map(function (f) { return [e(f[0]), e(f[1])]; })) +
        (n.evidence.length ? '<div class=tm-k style="margin-top:12px">Evidence</div><ul class="tm-ul small">' + n.evidence.map(function (x) { return '<li>' + e(x) + '</li>'; }).join('') + '</ul>' : '') +
        (n.link ? '<a class="btn sm ghost" style="margin-top:12px" href="' + e(n.link) + '">Open</a>' : '');
    } catch (x) { el.innerHTML = '<div class=err>' + e(x.message) + '</div>'; }
  }

  // ══ Discovery Agent ════════════════════════════════════════════════════════════════════════════════════════
  function agTitle(k, name) { return k === 'discovery' ? '<span>' + name + '</span>' : ORB.who('role:' + k, '<span>' + name + '</span>'); }
  function hero() { return '<div class=orb-hero>' + ORB.dot('discovery', 190) + '<div>' + ORB.text('discovery') + '<p class="small muted">The main agent. It watches, finds what costs the most time, and hands each fix to the agent that can do it.</p></div></div>'; }
  async function agent(arg) {
    if (arg && arg[0] === 'q') { setTimeout(function () { var x = document.getElementById('q' + arg.slice(1)); if (x) { x.scrollIntoView({ block: 'center' }); x.classList.add('hl'); } }, 50); arg = ''; }
    if (arg) return investigation(arg);
    var r = await j(Q('/api/ops/agent')), u = r.understanding, seen = window.OpsProgram ? (await OpsProgram.agentMap(true)) || (await OpsProgram.nextStep()) : '';     // the work it watched, or what to do so it can
    if (!r.active && !r.runs.length && !seen) return header(agTitle('discovery', 'Discovery Agent'), 'Althais&#39;s first AI teammate: it learns how the organization operates and finds what is worth improving.', '') +
      '<div class=empty>The Discovery Agent isn&#39;t active yet.' + (ADMIN ? '<br><a class=btn href="#onboarding">Set up and activate</a>' : ' An administrator activates it during setup.') + '</div>' + hero();
    var ctl = ADMIN ? '<div class=tm-btns><button class="btn sm ghost" onclick="OpsTeam.agentDo(\'run\',this)">Run a cycle now</button><button class="btn sm ghost" onclick="OpsTeam.agentDo(\'' + (r.active ? 'pause' : 'resume') + '\',this)">' + (r.active ? 'Pause' : 'Resume') + '</button></div>' : '';
    var status = '<div class="pf-strip ag-card' + (r.status === 'working' ? ' working' : '') + '"' + AG.style('discovery') + '>' +
      (r.last_run ? '<div>Last cycle ' + since(r.last_run.finished_at || r.last_run.started_at) + ' (' + e(r.last_run.trigger) + ')</div>' : '<div>No cycle yet</div>') +
      '<div>Next: ' + e(seen && !u.systems.connected ? 'tonight, from the work it watches' : r.upcoming[0] ? (r.upcoming[0].when ? dt(r.upcoming[0].when) : r.upcoming[0].why) : '—') + '</div><div>' + plural(r.queue.queued, 'job') + ' queued</div></div>';
    var open = r.questions.filter(function (q) { return q.status === 'open'; }), done = r.questions.filter(function (q) { return q.status !== 'open'; });
    var qs = open.length ? open.map(function (q) {
      return '<div class=tm-qa id="q' + q.id + '"><div><span class="tag ' + (q.kind === 'demonstration' ? 't-purple' : 't-blue') + '">' + (q.kind === 'demonstration' ? 'demonstration requested' : 'question') + '</span> <span class="small muted">for ' + e(q.audience || 'the team') + ' · ' + since(q.at) + '</span></div>' +
        '<div class=tm-qt>' + e(q.text) + '</div><div class="small muted">Why: ' + e(q.why) + '</div>' +
        (q.kind === 'demonstration' ? '<div class=tm-btns><a class="btn sm ghost" href="#program">Watch your clinic</a>' + (ADMIN ? '<button class="btn sm ghost" onclick="OpsTeam.qDismiss(' + q.id + ',this)">Not now</button>' : '') + '</div>' :
          '<div class=tm-ans><textarea id="qa' + q.id + '" rows=2 placeholder="Your answer becomes verified knowledge, attributed to you."></textarea><button class="btn sm" onclick="OpsTeam.answer(' + q.id + ',this)">Answer</button>' + (ADMIN ? '<button class="btn sm ghost" onclick="OpsTeam.qDismiss(' + q.id + ',this)">Dismiss</button>' : '') + '</div>') + '</div>';
    }).join('') : none('No questions waiting. The agent asks when the records can&#39;t answer something.');
    var steps = u.process_steps.steps;
    var mapped = steps.length ? '<div class=tm-chips>' + steps.map(function (s) { return '<span class="tag ' + (s.has_data ? 't-green' : 't-gray') + '" title="' + e(s.department) + '">' + e(s.label) + '</span>'; }).join('') + '</div><div class="small muted" style="margin-top:6px">' + u.process_steps.with_data + ' of ' + u.process_steps.total + ' process steps have records · ' + (u.workflows_observed ? plural(u.workflows_observed, 'observed session') : 'no observed sessions') + '</div>' : none('No process mapped yet.');
    var invs = r.investigations;
    var areas = invs.filter(function (i) { return i.kind === 'coverage' && i.status !== 'closed'; });
    var known = kv([['Systems connected', u.systems.connected + (u.systems.synthetic ? ' (' + u.systems.synthetic + ' SYNTHETIC)' : '')], ['Records read', (u.records || 0).toLocaleString() + (u.events ? '<span class="small muted"> · with ' + u.events.toLocaleString() + ' events and links</span>' : '')],
      ['Departments with data', u.departments.stated ? u.departments.with_data + ' of ' + u.departments.stated + ' named at setup' : 'none named at setup'], ['Verified facts', u.knowledge.verified + ' (+' + u.knowledge.inferred + ' inferred)'],
      ['Problems', u.findings.verified + ' verified, ' + u.findings.hypothesis + ' unconfirmed']]);
    return header(agTitle('discovery', 'Discovery Agent'), 'Continuously learns how ' + e(r.profile.name || 'the organization') + ' operates, investigates what costs it most, and recommends what to change. Every fact shows its source.', ctl) + hero() + status + seen +
      (seen && !u.systems.connected ? '<details class=dm-rest><summary class="btn ghost sm">Connected systems and open questions</summary>' : '<div>') +
      '<div class=tm-g2>' + panel('Current activity', r.current ? '<a class=tm-link href="#agent/' + r.current.id + '">' + e(r.current.title) + '</a> ' + ist(r.current.status) + '<p class=small>' + e(concl(r.current)) + '</p>' + checks(r.current.checks.slice(0, 4)) : none('Nothing open right now.')) +
      panel('Knowledge sources', r.sources.length ? r.sources.map(function (s) { return '<div class=tm-row><span>' + e(s.name) + ' <span class="small muted">' + e(s.kind) + '</span></span><span>' + (s.synthetic ? '<span class=syn>SYNTHETIC</span> ' : '') + (s.simulated ? '<span class=syn>SIMULATED</span> ' : '') + '<span class="pill ' + (s.health === 'ok' ? 'green' : s.health === 'new' ? 'gray' : 'red') + '">' + e(s.health) + '</span></span></div>'; }).join('') : none('No systems connected. <a href="#integrations">Connect one</a>.'), '<a class=small href="#integrations">Integrations</a>') + '</div>' +
      '<div class=tm-g2>' + panel('What Althais knows', known) + panel('What it doesn&#39;t know yet', u.unknown.length ? list(u.unknown.map(e)) : none('Nothing flagged.')) + '</div>' +
      sec('Questions awaiting answers' + (open.length ? ' <span class="pill orange">' + open.length + '</span>' : ''), qs) +
      '<div class=tm-g2>' + panel('Recently discovered problems', r.recent.length ? r.recent.map(function (x) { return '<a class=tm-row href="#opportunity/' + x.finding + '"><span>' + e(x.title) + ' ' + basis(x.status) + '</span><b>' + (x.dollars ? money(x.dollars) : '') + '</b></a>'; }).join('') : none('None yet.')) +
      panel('Recommended solutions', r.recent.filter(function (x) { return x.role; }).map(function (x) { return '<a class=tm-row href="#opportunity/' + x.finding + '"><span>' + e(x.role) + '<span class="small muted"> for ' + e(trunc(x.title, 60)) + '</span></span></a>'; }).join('') || none('None yet.')) + '</div>' +
      '<div class=tm-g2>' + panel('Workflows mapped', mapped, '<a class=small href="#workflows">Workflows</a>') + panel('Areas needing investigation', areas.length ? areas.map(function (i) { return '<a class=tm-row href="#agent/' + i.id + '"><span>' + e(i.title) + '</span>' + ist(i.status) + '</a>'; }).join('') : none('No gaps flagged.')) + '</div>' +
      sec('Investigation history', invs.length ? '<div class=tm-table>' + invs.map(function (i) { return '<a class=tm-tr href="#agent/' + i.id + '"><span><b>' + e(i.title) + '</b><span class="small muted">' + e(i.kind) + (i.department ? ' · ' + e(i.department) : '') + '</span></span><span class=small>' + e(trunc(i.conclusion, 110)) + '</span><span>' + (i.kind === 'finding' ? pct(i.confidence) : '') + '</span><span>' + ist(i.status) + '</span></a>'; }).join('') + '</div>' : none('No investigations yet.')) +
      sec('Cycles', r.runs.length ? '<div class=tm-table>' + r.runs.slice(0, 12).map(function (x) { var s = x.summary; return '<div class=tm-tr><span>' + dt(x.started_at) + '</span><span class=small>' + e(x.trigger) + '</span><span class=small>' + e(Object.keys(s).filter(function (k) { return s[k] && k !== 'error_text'; }).map(function (k) { return s[k] + ' ' + k.replace(/_/g, ' '); }).join(', ') || 'nothing new') + '</span><span>' + (x.status === 'failed' ? '<span class="pill red">failed</span>' : '<span class="pill gray">' + e(x.status) + '</span>') + '</span></div>'; }).join('') + '</div>' : none('No cycles yet.')) +
      (seen && !u.systems.connected ? '</details>' : '</div>');
  }
  // an investigation's conclusion often opens with its own title ("Verified from the records: <title>. Waiting on..."):
  // under the title, show only what it adds
  function concl(i) { var c = String(i.conclusion || ''), t = String(i.title || ''); var k = c.indexOf(t); if (t && k >= 0 && k < 40) { var rest = c.slice(k + t.length).replace(/^[\s.:;,-]+/, ''); return rest ? rest.charAt(0).toUpperCase() + rest.slice(1) : c; } return c; }
  function checks(cs) { return cs.length ? '<div class=tm-checks>' + cs.map(function (c) { return '<div><span class=tm-k>' + e(c.check) + '</span> ' + basis(c.basis) + '<div>' + e(c.result) + '</div></div>'; }).join('') + '</div>' : ''; }
  async function investigation(id) {
    var i = await j('/api/ops/agent/investigations/' + encodeURIComponent(id));
    return header(e(i.title), e(i.kind.charAt(0).toUpperCase() + i.kind.slice(1)) + ' investigation · ' + (i.department ? e(i.department) + ' · ' : '') + 'updated ' + since(i.updated_at) + '', '<a class="btn ghost" href="#agent">Back</a>') +
      '<div class=tm-g2>' + panel('Hypothesis', '<p>' + e(i.hypothesis || '—') + '</p>' + kv([['Status', ist(i.status)], ['Confidence', pct(i.confidence)], ['Process', e(i.process || '—')]])) +
      panel('Conclusion', '<p>' + e(i.conclusion) + '</p>' + (i.recommendation ? '<div class=tm-k>Recommendation</div><p>' + e(i.recommendation) + '</p>' : '') + (i.finding ? '<a class="btn sm ghost" href="#opportunity/' + i.finding + '">See the opportunity</a>' : '')) + '</div>' +
      sec('Checks run', checks(i.checks) || none('No checks.')) +
      sec('Questions and answers', i.questions.length ? i.questions.map(function (q) { return '<div class=tm-qa><div class=tm-qt>' + e(q.text) + '</div>' + (q.status === 'answered' ? '<div><b>' + e(q.answered_by) + ':</b> ' + e(q.answer) + '</div>' : '<div class="small muted">' + e(q.status) + (q.status === 'open' ? ' · <a href="#agent/q' + q.id + '">answer</a>' : '') + '</div>') + '</div>'; }).join('') : none('None asked.'));
  }

  // ══ Opportunity ═════════════════════════════════════════════════════════════════════════════════════════════
  async function opportunity(id) {
    var o = await j('/api/ops/opportunities/' + encodeURIComponent(id)), ps = o.proposed_solution, im = o.impact;
    return header(e(o.problem), (o.department ? e(o.department) + ' · ' : '') + e(o.process || '') + ' · ' + basis(o.status) + ' · stage: ' + e(String(o.stage).replace(/_/g, ' ')), '<a class="btn ghost" href="#command">Back</a>') +
      '<div class=pf-nums>' + num('Financial impact', im.dollars ? money(im.dollars) : '—', im.dollars ? im.basis : 'no dollar estimate', '#opportunity/' + o.id, im.method) + num('Confidence', pct(o.confidence), o.status, '#opportunity/' + o.id) +
      num('Feasibility', e(o.feasibility), 'difficulty to fix', '#opportunity/' + o.id) + num('Risk', e(o.risk), 'of the change', '#opportunity/' + o.id) + num('Evidence', o.evidence_count, 'records', '#opportunity/' + o.id) + '</div>' +
      '<div class=tm-g2>' + panel('Root cause', '<p>' + e(o.root_cause) + '</p>' + kv([['Basis', basis(o.root_cause_basis)], ['Affected workflow', e(o.affected_workflows.join(', ') || '—')]])) +
      panel('How the impact was estimated', kv([['Method', e(im.method || '—')], ['Inputs', e(Object.keys(im.inputs || {}).map(function (k) { return k.replace(/_/g, ' ') + ': ' + (typeof im.inputs[k] === 'object' ? JSON.stringify(im.inputs[k]) : im.inputs[k]); }).join(' · ') || '—')]]) + list((im.assumptions || []).map(e))) + '</div>' +
      sec('Proposed solution', '<p>' + e(ps.summary) + '</p>' + kv([['Solution type', e(ps.kind)], ['Why this type', e(ps.why)], ['Language model', e(ps.llm)], ['AI employee', e(ps.employee || '—')],
        ['Actions', ps.actions.map(function (a) { return '<div class=tm-act><b>' + e(a.label) + '</b> <span class="small muted">(' + (a.external ? 'changes a connected system' : 'inside Althais') + ', ' + e(a.risk) + ' risk' + (a.ceiling === 'supervised' ? ', a person approves each' : '') + ')</span><div class=small>' + e(a.description || '') + '</div></div>'; }).join('') || '—']])) +
      '<div class=tm-g2>' + panel('Implementation requirements', kv([['Reads', e(o.requirements.reads.join(', ') || '—')], ['Writes', o.requirements.writes.map(function (w) { return e(w.action + ' → ' + (w.system || 'no write channel') + (w.simulated ? ' (SIMULATED)' : '') + (w.note ? ': ' + w.note : '')); }).join('<br>') || 'nothing outside Althais'], ['Permissions', e(o.requirements.permissions.join(', '))], ['Execution cost', e(o.execution_cost)]])) +
      panel('Risk and success criteria', list(o.risk_assessment.map(e)) + '<div class=tm-k>Success criteria</div>' + list(o.success_criteria.map(e))) + '</div>' +
      (o.questions.length ? sec('Questions about this', o.questions.map(function (q) { return '<div class=tm-qa><div class=tm-qt>' + e(q.text) + '</div><div class="small muted">' + e(q.status) + (q.status === 'answered' ? ' by ' + e(q.answered_by) + ': ' + e(q.answer) : '') + '</div></div>'; }).join('')) : '') +
      sec('Ranking', '<div class="small muted">' + e(o.rank_inputs.formula) + ' = ' + e(o.score) + (o.skill ? ' · reuses a solution validated in ' + plural(o.skill.validated_orgs, 'organization') : '') + '</div>') +
      sec('Evidence', '<div class=tm-chips>' + o.evidence.map(function (x) { return '<span class=tag>' + e(x) + '</span>'; }).join('') + '</div>' + (o.case ? '<a class="btn sm ghost" style="margin-top:10px" href="#discovery/' + o.case + '">Open the engineering case</a>' : ''));
  }

  // ══ AI Employees ═══════════════════════════════════════════════════════════════════════════════════════════
  async function employees(arg) {
    if (arg && !STAFF) return employeeDetail(arg);
    return header('Agents', STAFF ? 'What each agent is doing right now.' : 'What each agent is doing right now, from its own records. Open one to see its work.', '') + ORB.list() + (STAFF ? '' : work('Latest work'));
  }
  // the agents' work in the EHR (program.js draws it and keeps it live); the heading shows only when there is some
  function work(title) { return '<div id=pg-ehr data-title="' + title + '"></div>'; }
  function settings() {
    var g = function (title, rows) { return hsec(title, '<div class=hm-list>' + rows.map(function (r) { return '<a class=hm-r href="' + r[0] + '"><span class=x><b>' + r[1] + '</b><span>' + r[2] + '</span></span><span class=go>→</span></a>'; }).join('') + '</div>'); };
    var app = ['#app', 'App and notifications', 'Put Althais on your phone or computer, and choose whether it can notify you.'];
    if (STAFF) return header('Settings', '', '') + g('You', [app, ['#account', 'Your account', 'Your password, two-step sign-in and where you’re signed in.'], ['/emr', 'Open the Althais EMR', 'Charts and schedule, if your clinic uses them here.']]);
    return header('Settings', ADMIN ? 'How Althais works at your clinic.' : 'Only an admin can change most of these.', '') +
      g('You', [app, ['#account', 'Your account', 'Your password, two-step sign-in and where you’re signed in.']]) +
      g('Your clinic', (ADMIN ? [['#program', 'Watch your clinic', 'Who is taking part, which sites are watched, and the dates.'], ['#people', 'People and roles', 'Who can sign in, and what each person can do.']] : []).concat([
        ['#integrations', 'Integrations', 'Systems Althais reads. Optional: watching works without them.'], ['#governance', 'Permissions and safety', 'What agents may do without asking, the emergency stop and the audit log.']])) +
      g('Reports', [['#impact', 'Impact', 'What Althais changed, and what it was worth.'], ['#workflows', 'Workflows', 'How work moves through your connected systems.'], ['#organization', 'Organization', 'What Althais knows about the clinic, and where it learned it.']]) +
      g('For technical teams', [['#roles', 'AI Employees', 'Roles built on the connected-system agents: put one to work or pause it.'], ['#advanced', 'Advanced Engineering', 'Models, engineering sessions and raw records. Not needed day to day.']]);
  }
  async function roles() {
    var r = await j(Q('/api/ops/employees'));
    var rows = r.employees.map(function (x) {
      return '<a class="tm-emp ag-card' + (x.status === 'not_available' ? ' off' : '') + '"' + AG.style(x.role) + ' href="#employees/' + e(x.role) + '"><div class=tm-emp-h>' + (x.status === 'not_available' ? '<b>' + e(x.name) + '</b>' : ORB.who('role:' + x.role, '<b>' + e(x.name) + '</b>')) + st(x.status) + '</div>' +
        '<div class="small muted">' + AG.role(x.role, e(x.department)) + '</div><div class=small>' + e(x.status === 'not_available' ? x.why_unavailable : (x.responsibilities[0] || '')) + '</div>' +
        (x.status === 'not_available' ? '' : '<div class="tm-emp-s small">' + [plural(x.open_problems, 'open problem'), x.queue + ' queued', x.done + ' done', x.exceptions ? '<span class=err>' + x.exceptions + ' exceptions</span>' : ''].filter(Boolean).join(' · ') + '</div>') + '</a>';
    }).join('');
    return header('AI Employees', 'Persistent workers with a role, responsibilities, authorized access, memory and a queue. Each inherits what the Discovery Agent has learned about its department. A role shows as operational only when its skills are built.', '') +
      '<div class=tm-emps>' + (rows || none('No roles for the connected industries.')) + '</div>';
  }
  async function employeeDetail(role) {
    var x = await j('/api/ops/employees/' + encodeURIComponent(role)), p = x.performance || {};
    var btn = x.can_edit && x.status !== 'not_available' ? (x.status === 'active' ? '<button class="btn ghost" onclick="OpsTeam.hire(\'' + e(role) + '\',\'pause\',this)">Pause</button>' :
      x.status === 'paused' ? '<button class=btn onclick="OpsTeam.hire(\'' + e(role) + '\',\'resume\',this)">Resume</button>' : '<button class=btn onclick="OpsTeam.hire(\'' + e(role) + '\',\'hire\',this)">Put to work</button>') : '';
    var acts = function (rows) { return rows.length ? '<div class=tm-table>' + rows.map(function (a) { return '<div class=tm-tr><span><b>' + e(a.label) + '</b><span class="small muted">' + e((a.summaries || [])[0] || '') + '</span></span><span class=small>' + e(a.reason || '') + '</span><span>' + (a.simulated ? '<span class=syn>SIM</span> ' : '') + '<span class="pill gray">' + e(a.status.replace(/_/g, ' ')) + '</span></span><span class="small muted">' + ago(a.executed_at || a.created_at) + '</span></div>'; }).join('') + '</div>' : none('None.'); };
    return header(x.status === 'not_available' ? e(x.name) : agTitle(role, e(x.name)), AG.role(role, e(x.department)) + ' · ' + st(x.status) + (x.since ? ' · since ' + dt(x.since) + ' by ' + e(x.hired_by) : ''), '<div class=tm-btns>' + btn + '<a class="btn ghost" href="#roles">All roles</a></div>') +
      (x.status === 'not_available' ? '<div class=empty>' + e(x.why_unavailable) + '</div>' : '') +
      '<div class=pf-nums>' + num('Open problems', x.open_problems, 'assigned by discovery', '#employees/' + role) + num('Queue', x.queue, 'planned or waiting', '#employees/' + role) +
      num('Completed', x.done, 'actions', '#employees/' + role, '', 'green') + num('Exceptions', x.exceptions, 'failed, blocked or rolled back', '#employees/' + role) +
      num('Error rate', p.error_rate == null ? '—' : pct(p.error_rate), (p.corrections || 0) + ' human corrections', '#employees/' + role) + '</div>' +
      '<div class=tm-g2>' + panel('Role', kv([['Responsibilities', list(x.responsibilities.map(e)) || '—'], ['Objectives', list(x.objectives.map(e)) || '—'], ['Escalates to', e(x.escalate_to)], ['Triggers', e((x.triggers || []).join(', ') || '—')],
        ['Skills', x.skills.map(function (s) { var a = x.agents.filter(function (g) { return g.template === s.template; })[0]; return e(s.name) + ' <span class="small muted">' + (a ? e(a.status) + ' v' + a.version + ', ' + e(a.approach) : 'not built yet') + '</span>'; }).join('<br>')]])) +
      panel('Authorized access and approvals', kv([['Mode', e(x.mode) + (x.paused ? ' · <span class=err>stopped</span>' : '')], ['Permissions', e(x.permissions.join(', '))]]) +
        '<div class=tm-k style="margin-top:10px">Human approval</div>' + (x.approval_rules.length ? list(x.approval_rules.map(function (a) { return '<b>' + e(a.action) + '</b>: ' + (a.needs_person ? 'needs a person. ' : 'may run. ') + e(a.rule); })) : none('No problems assigned yet, so nothing to approve.')), '<a class=small href="#governance">Governance</a>') + '</div>' +
      sec('Current work', '<p class=small>' + e(x.current || 'Nothing in progress.') + '</p>' + acts(x.tasks)) +
      sec('Exceptions and escalations', acts(x.exceptions_list)) + sec('Execution history', acts(x.history)) +
      sec('Problems it works on', x.problems.length ? oppTable(x.problems) : none('None assigned.')) +
      sec('Memory inherited from the Discovery Agent', x.memory.length ? x.memory.slice(0, 20).map(kitem).join('') : none('Nothing in its department yet.'), '<span class="small muted">only its department and organization-wide facts</span>');
  }
  function kitem(k) { return '<div class=tm-kn><div>' + basis(k.basis) + ' <span class="tag">' + e(k.type) + '</span>' + (k.scope ? ' <span class="small muted">' + e(k.scope) + '</span>' : '') + (k.version > 1 ? ' <a class="small" href="javascript:void 0" onclick="OpsTeam.history(\'' + e(k.key) + '\',this)">v' + k.version + '</a>' : '') + '</div><div>' + e(k.text) + '</div><div class="small muted">Source: ' + e(k.sources.map(function (s) { return s.label; }).join('; ')) + ' · ' + since(k.at) + '</div></div>'; }

  // ══ Approvals ═══════════════════════════════════════════════════════════════════════════════════════════════
  async function approvals(arg) {
    var r = await j(Q('/api/ops/approvals'));
    if (arg && /^[as]\d+$/.test(arg)) setTimeout(function () {             // opened from a notification: show that item
      var el = $('ap-' + arg), v = $('view');
      if (el) { el.classList.add('hl'); el.scrollIntoView({ block: 'center' }); }
      else if (v) v.insertAdjacentHTML('afterbegin', '<div class="tm-qa hl small">That request isn\u2019t waiting any more: someone already decided it. Recent decisions are listed below.</div>');
    }, 0);
    var acts = r.actions.length ? r.actions.map(function (a) {
      return '<div class=tm-qa id="ap-a' + a.id + '"><div class=tm-emp-h><b>' + e(a.label) + '</b><span>' + (a.simulated ? '<span class=syn>SIMULATED</span> ' : '') + '<span class="pill ' + (a.external ? 'orange' : 'blue') + '">' + (a.external ? 'production change' : 'automation') + '</span></span></div>' +
        '<div class="small muted">' + e(a.employee) + ' · for “' + e(a.problem) + '” · risk ' + e(a.risk) + (a.dollars ? ' · touches ' + money(a.dollars) : '') + '</div><div class=small>' + e(a.reason) + '</div>' + list((a.summaries || []).slice(0, 6).map(e)) +
        (r.can_approve ? '<div class=tm-btns><button class="btn sm" onclick="OpsTeam.act(' + a.id + ',\'approve\',this)">Approve</button><button class="btn sm ghost" onclick="OpsTeam.act(' + a.id + ',\'decline\',this)">Decline</button><a class="btn sm ghost" href="#discovery/' + a.case + '">Evidence</a></div>' : '') + '</div>';
    }).join('') : none('No changes are waiting for approval.');
    var hires = r.hires.length ? r.hires.map(function (x) { return '<div class=tm-row><span><b class=ag-n>' + AG.glyph(x.role, 14) + e(x.name) + '</b><span class="small muted"> · ' + plural(x.open_problems, 'open problem') + ' in ' + e(x.department) + '</span></span>' + (r.can_edit ? '<button class="btn sm" onclick="OpsTeam.hire(\'' + e(x.role) + '\',\'hire\',this)">Put to work</button>' : '') + '</div>'; }).join('') : none('No roles recommended.');
    var perms = r.permissions.length ? r.permissions.map(function (p) { return '<div class=tm-row><span>' + e(p.label) + '<span class="small muted"> · ' + e(p.reason) + '</span></span><a class="btn sm ghost" href="#governance">Review permissions</a></div>'; }).join('') : none('No actions blocked by permissions.');
    var sen = (r.sensor || []).length ? r.sensor.map(function (a) {
      return '<div class=tm-qa id="ap-s' + a.id + '"><div class=tm-emp-h><b>' + e(a.title) + '</b><span>' + OA + ' <span class="pill ' + (a.risk === 'HIGH' || a.risk === 'high' ? 'red' : 'orange') + '">risk ' + e(a.risk || '—') + '</span></span></div>' +
        '<div class="small muted">' + (a.issue_title ? 'for “' + e(a.issue_title) + '” · ' : '') + e(a.external_id) + '</div>' + (a.detail ? '<div class=small>' + e(a.detail) + '</div>' : '') +
        (r.can_approve ? '<div class=tm-btns><input id="oan' + a.id + '" placeholder="Note (optional)" style="flex:1;min-width:160px"><button class="btn sm" onclick="OpsTeam.sensor(' + a.id + ',\'approve\',this)">Approve</button><button class="btn sm ghost" onclick="OpsTeam.sensor(' + a.id + ',\'reject\',this)">Reject</button></div>' : '') + '</div>';
    }).join('') : none('No actions from Ops Agents are waiting.');
    var senDone = (r.sensor_decided || []).length ? r.sensor_decided.map(function (a) {
      var res = a.result_status ? '<span class="pill ' + (a.result_status === 'done' ? 'green' : 'red') + '">' + e(a.result_status) + '</span>' : a.decision === 'approved' ? '<span class="pill gray">waiting for Ops Agents</span>' : '';
      return '<div class=tm-row><span>' + OA + ' ' + e(a.title) + '<span class="small muted"> · ' + e(a.decision) + ' by ' + e(a.decided_by) + (a.note ? ': “' + e(a.note) + '”' : '') + (a.result_output ? ' · ' + e(a.result_output) : '') + '</span></span>' + res + '</div>';
    }).join('') : '';
    var H = await (window.HOMEP || j('/api/program/home')), jobs = H.waiting.filter(function (w) { return w.key === 'findings' || w.key === 'handed'; });
    var body = (jobs.length ? sec('In Findings', '<div class=hm-list>' + jobs.map(function (w) { return hrow(w.href, w.n, w.title, w.sub); }).join('') + '</div>') : '') +
      (r.actions.length ? sec('Changes to approve', acts) : '') +
      (r.claim_reviews ? sec('Claims and letters', '<div class=hm-list>' + hrow('/agent-review', r.claim_reviews, plural(r.claim_reviews, 'draft') + ' to review', 'Nothing is sent without your approval.') + '</div>') : '') +
      ((r.sensor || []).length || senDone ? sec('From Ops Agents', ((r.sensor || []).length ? sen : '') + (senDone ? '<div class="tm-k" style="margin-top:12px">Recently decided</div>' + senDone : '')) : '') +
      (r.hires.length ? sec('AI employees recommended', hires) : '') + (r.permissions.length ? sec('Blocked by permissions', perms) : '');
    return header('Approvals', 'Everything waiting for a yes or no. Agents don’t change anything outside Althais without one.', '') +
      work('Agent work') + (body || H.jobs && (H.jobs.waiting || H.jobs.going || H.jobs.done || H.jobs.stopped) ? body : '<div class="hm-list hm-ok"><i></i>Nothing is waiting for you. When an agent needs a decision, it shows up here.</div>');
  }

  // ══ Onboarding ══════════════════════════════════════════════════════════════════════════════════════════════
  var OSTEP = 0;
  async function onboarding(arg) {
    var r = await j('/api/ops/onboarding'), p = r.profile, s = Number(arg) || OSTEP || p.step || 1;
    OSTEP = s;
    if (!r.can_edit) return header('Setting up Althais', '', '') + '<div class=empty>An administrator completes setup.</div>';
    var rail = '<ol class=tm-rail>' + r.steps.map(function (t, i) { var n = i + 1; return '<li class="' + (n === s ? 'on' : n < (p.step || 1) || (p.completed && n <= 6) ? 'done' : '') + '"><a href="#onboarding/' + n + '"><i>' + n + '</i>' + e(t) + '</a></li>'; }).join('') + '</ol>';
    var body = [null, step1, step2, step3, step4, step5, step6][s](r, p);
    return '<div class=tm-onb>' + header('Set up Althais', 'Althais learns how your organization operates, finds what costs it most, and engineers the fix. You don&#39;t need to know what to automate: finding that out is its job.', '') + rail + '<div class="panel tm-step">' + body + '</div></div>';
  }
  function fld(label, html, hint) { return '<label class=tm-f><span>' + label + '</span>' + html + (hint ? '<small class=muted>' + hint + '</small>' : '') + '</label>'; }
  function step1(r, p) {
    var sys = (p.systems || []).map(function (x) { return x.name + (x.category ? ' — ' + x.category : ''); }).join('\n');
    return '<h2>Your organization</h2>' + fld('Organization name', '<input id=o_name value="' + e(p.name || ME.org || '') + '">') +
      fld('Industry', '<select id=o_ind>' + r.industries.map(function (i) { return '<option value="' + e(i.key) + '"' + (i.key === (p.industry || 'healthcare') ? ' selected' : '') + '>' + e(i.label) + '</option>'; }).join('') + '</select>', 'Healthcare is the first fully supported industry.') +
      fld('Size', '<input id=o_size value="' + e(p.size || '') + '" placeholder="e.g. 3 physicians, 14 staff">') +
      fld('Departments', '<input id=o_dep value="' + e((p.departments || []).join(', ')) + '" placeholder="Front desk, Billing, Clinical, Coding">', 'Comma-separated. The Discovery Agent asks about any department it has no data for.') +
      fld('Operational objectives', '<textarea id=o_obj rows=3 placeholder="One per line">' + e((p.objectives || []).join('\n')) + '</textarea>') +
      fld('Primary software systems', '<textarea id=o_sys rows=3 placeholder="eClinicalWorks — EHR&#10;Office Ally — clearinghouse">' + e(sys) + '</textarea>', 'One per line, “name — category”. Connecting them is the next step.') +
      '<div class=tm-btns><button class=btn onclick="OpsTeam.save1(this)">Save and continue</button></div>';
  }
  function step2(r, p) {
    var stated = (p.systems || []);
    var con = r.connectors.map(function (c) { var state = c.health === 'failing' ? ['red', 'disconnected'] : c.simulated ? ['orange', 'simulated'] : ['green', 'connected']; return '<div class=tm-row><span><b>' + e(c.name) + '</b><span class="small muted"> · ' + e(c.kind) + ' · ' + e(c.industry) + (c.last_sync ? ' · synced ' + since(c.last_sync) + '' : ' · never synced') + '</span></span><span>' + (c.synthetic ? '<span class=syn>SYNTHETIC</span> ' : '') + '<span class="pill ' + state[0] + '">' + state[1] + '</span></span></div>'; }).join('');
    var names = r.connectors.map(function (c) { return c.name.toLowerCase(); });
    var notyet = stated.filter(function (x) { return !names.some(function (n) { return n.indexOf(x.name.toLowerCase()) >= 0; }); }).map(function (x) { return '<div class=tm-row><span>' + e(x.name) + '<span class="small muted"> · ' + e(x.category || '') + '</span></span><span class="pill gray">not connected</span></div>'; }).join('');
    return '<h2>Connect systems</h2><p>You can skip this. Althais can start by watching how the office works, with nothing connected.</p><p class="muted small">It can also connect read-only, through authorized APIs, approved exports or a read-only database user. Nothing is written back during discovery. OAuth connectors are not built yet; CSV, REST, webhook and database connections are.</p>' +
      (con || notyet ? con + notyet : none('Nothing connected yet.')) +
      '<div class=tm-btns>' + (r.test_mode ? '<button class="btn ghost" onclick="OpsTeam.demo(this)">Use the SYNTHETIC three-physician clinic</button>' : '') + '<button class="btn ghost" onclick="althais(this)">Connect the claims already in Althais</button><a class="btn ghost" href="#integrations">Other connections</a></div>' +
      '<div class="small muted">Legend: <span class="pill green">connected</span> real system · <span class="pill orange">simulated</span> a stand-in with no real system behind it · <span class="pill red">disconnected</span> failing · <span class="pill gray">not connected</span> named at setup, no connection yet. Systems Althais has no adapter for are unsupported and say so on Integrations.</div>' +
      '<div class=tm-btns><button class=btn onclick="OpsTeam.go(3)">' + (r.connectors.length ? 'Continue' : 'Skip: start by watching') + '</button></div>';
  }
  function step3(r, p) {
    var a = p.access || {}, level = a.actions || 'read_only', deps = p.departments || [];
    var chk = function (id, items, on) { return items.length ? items.map(function (x) { return '<label class=tm-c><input type=checkbox name=' + id + ' value="' + e(x) + '"' + (!on || !on.length || on.indexOf(x) >= 0 ? ' checked' : '') + '> ' + e(x) + '</label>'; }).join('') : '<span class="muted small">None listed.</span>'; };
    return '<h2>Permissions</h2><p class="muted small">Choose what Althais may read and do. The default is read-only discovery. You can change this any time in Governance, and every change is audited.</p>' +
      fld('Departments Althais may learn about', '<div class=tm-cs>' + chk('dep', deps, a.departments) + '</div>') +
      fld('Systems it may read', '<div class=tm-cs>' + chk('sys', r.connectors.map(function (c) { return c.name; }), a.systems) + '</div>') +
      fld('What it may do', Object.keys(r.access_levels).map(function (k) { return '<label class=tm-c><input type=radio name=lvl value="' + k + '"' + (k === level ? ' checked' : '') + '> ' + e(r.access_levels[k]) + '</label>'; }).join('<br>'),
        'Whatever you choose, a person approves every change to a claim or any connected system the industry rules mark as supervised.') +
      '<div class=tm-btns><button class=btn onclick="OpsTeam.save3(this)">Save and continue</button></div>';
  }
  function step4(r, p) {
    return '<h2>Meet the Discovery Agent</h2><p>Your first AI teammate. Once active it:</p>' + list(['reads the systems you authorized and builds a map of how work flows through them',
      'investigates where money and time are lost, with the evidence for every finding', 'asks your team targeted questions when the records can&#39;t answer something, and requests a demonstration where no system covers the work',
      'estimates what each problem costs and what fixing it would take, and recommends the AI employee or tool for it', 'keeps watching after a fix is deployed to check the problem is really gone']) +
      '<p class="small muted">It runs every hour and whenever new data arrives. It changes nothing in your systems.</p>' +
      (p.agent_active ? '<p><span class="pill green">Active</span> since ' + dt(p.activated_at) + '</p><div class=tm-btns><button class=btn onclick="OpsTeam.go(5)">See the assessment</button></div>' :
        '<div class=tm-btns><button class=btn onclick="OpsTeam.activate(this)">Activate the Discovery Agent</button></div>');
  }
  function step5(r, p) {
    var u = r.assessment;
    if (!u) return '<h2>Initial assessment</h2>' + none('Activate the Discovery Agent first.');
    return '<h2>Initial assessment</h2><div class=tm-g2><div><div class=tm-k>What Althais learned</div>' + kv([['Systems', String(u.systems.connected)], ['Records', (u.records || 0).toLocaleString() + (u.events ? ' <span class="small muted">· ' + u.events.toLocaleString() + ' events and links</span>' : '')], ['Process steps with data', u.process_steps.with_data + ' of ' + u.process_steps.total],
      ['Departments with data', u.departments.with_data + ' of ' + u.departments.stated], ['Problems found', u.findings.verified + ' verified, ' + u.findings.hypothesis + ' to confirm']]) + '</div>' +
      '<div><div class=tm-k>Still unknown</div>' + (list(u.unknown.map(e)) || none('Nothing flagged.')) + '</div></div>' +
      '<div class=tm-k style="margin-top:16px">Opportunities discovered</div>' + (r.opportunities.length ? oppTable(r.opportunities) : none('None yet: the first discovery may take a minute. Refresh shortly.')) +
      '<div class=tm-btns><button class=btn onclick="OpsTeam.go(6)">Continue</button><button class="btn ghost" onclick="route()">Refresh</button></div>';
  }
  function step6(r, p) {
    var opps = r.opportunities.filter(function (o) { return o.role; });
    return '<h2>Deploy solutions</h2><p class="muted small">Review each recommendation&#39;s evidence, then put the recommended AI employee to work. Under ' + e(r.mode) + ' mode, ' +
      (r.mode === 'observe' ? 'Althais prepares nothing that changes your systems; raise it in Governance for a test deployment.' : 'changes are prepared and wait in Approvals.') + '</p>' +
      (opps.length ? opps.map(function (o) { return '<div class=tm-row><span><a href="#opportunity/' + o.id + '"><b>' + e(o.title) + '</b></a><span class="small muted"> → ' + e(o.role) + (o.dollars ? ' · ' + money(o.dollars) + ' ' + e(o.basis) : '') + '</span></span><button class="btn sm ghost" onclick="OpsTeam.hire(\'' + e(o.role_key) + '\',\'hire\',this)">Put to work</button></div>'; }).join('') : none('No recommendations yet.')) +
      '<div class=tm-btns><button class=btn onclick="OpsTeam.finish(this)">Go to the Command Center</button></div>';
  }

  // ══ Organization ════════════════════════════════════════════════════════════════════════════════════════════
  var KQ = '', KT = '';
  async function organization() {
    var r = await j(Q('/api/ops/organization?q=' + encodeURIComponent(KQ) + '&type=' + encodeURIComponent(KT))), u = r.understanding, p = r.profile;
    var types = Object.keys(r.types).sort();
    var filt = '<div class=tm-kf><input id=kq placeholder="Search what Althais knows" value="' + e(KQ) + '" onkeydown="if(event.key===\'Enter\')OpsTeam.kfind()"><select id=kt onchange="OpsTeam.kfind()"><option value="">All kinds</option>' +
      types.map(function (t) { return '<option value="' + e(t) + '"' + (t === KT ? ' selected' : '') + '>' + e(t) + ' (' + r.types[t] + ')</option>'; }).join('') + '</select><button class="btn sm ghost" onclick="OpsTeam.kfind()">Search</button></div>';
    return '<div class=tm>' + header('Organization', e(p.name || 'Your organization') + (p.industry ? ' · ' + e(p.industry) : '') + (p.size ? ' · ' + e(p.size) : '') + ' · what Althais knows, where it learned it, and what it doesn&#39;t know', '<a class="btn ghost" href="#intelligence">Graph explorer</a>') +
      '<div class=tm-g2>' + panel('Known', kv([['Systems connected', String(u.systems.connected)], ['Records', (u.records || 0).toLocaleString() + (u.events ? ' <span class="small muted">· ' + u.events.toLocaleString() + ' events and links</span>' : '')], ['Process steps with data', u.process_steps.with_data + ' of ' + u.process_steps.total],
        ['Departments with data', u.departments.stated ? u.departments.with_data + ' of ' + u.departments.stated : 'none named at setup'], ['Facts', u.knowledge.verified + ' verified, ' + u.knowledge.inferred + ' inferred']])) +
      panel('Unknown', list(u.unknown.map(e)) || none('Nothing flagged.')) + '</div>' +
      sec('How the organization connects', graph(r.map), '<span class="small muted">systems → processes → problems → solutions → tools → AI employees → outcomes</span>') +
      sec('Shared memory', filt + (r.knowledge.length ? r.knowledge.map(kitem).join('') : none('Nothing matches.')), '<span class="small muted">' + e(r.retrieval) + (r.scoped ? ' · showing your departments only' : '') + '</span>') +
      (r.skills.length ? sec('Reusable skills', '<div class=tm-table>' + r.skills.map(function (s) { return '<div class=tm-tr><span><b>' + e(s.rule.replace(/_/g, ' ')) + '</b><span class="small muted">' + e(s.template) + ' · ' + e(s.approach) + '</span></span><span class=small>' + e(s.actions.join(', ')) + '</span><span>' + plural(s.validated_orgs, 'org') + '</span></div>'; }).join('') + '</div>', '<span class="small muted">validated solutions; no customer data</span>') : '') + '</div>';
  }

  // ══ Advanced Engineering ════════════════════════════════════════════════════════════════════════════════════
  function advanced() {
    var tiles = [['console', 'Engineering console', 'Systems health, policy, engine queue, models and lifecycle counts: the technical view behind Home.'],
      ['discovery', 'Discovery pipeline', 'Every case from discovered to resolved, with its investigation workspace.'],
      ['engineering', 'Engineering sessions', 'How each solution was designed, built, tested and validated, with its code and criteria.'],
      ['models', 'Models', 'Specialized models, training runs, holdout metrics and the promotion gate.'],
      ['workforce', 'Developed agents', 'The developed agents behind each AI employee: versions, specs, actions and outcomes.'],
      ['taskmining', 'Task mining', 'The first version: the billing team\'s own recorder, from before Watch your clinic. It uses a separate add-on.'],
      ['observation', 'Observation', 'Opt-in, scoped browser observation: policy, enrollments and the events stored.'],
      ['intelligence', 'Graph explorer', 'The full knowledge graph, record by record.']];
    return header('Advanced Engineering', 'The engineering underneath the operations team. Nothing here is needed day to day.', '') +
      '<div class=tm-emps>' + tiles.map(function (t) { return '<a class=tm-emp href="#' + t[0] + '"><div class=tm-emp-h><b>' + t[1] + '</b></div><div class="small muted">' + t[2] + '</div></a>'; }).join('') + '</div>';
  }

  // ══ actions ═════════════════════════════════════════════════════════════════════════════════════════════════
  async function busy(btn, fn) { if (btn) btn.disabled = true; try { await fn(); } catch (x) { alert(x.message); if (btn) btn.disabled = false; } }
  function vals(name) { return Array.prototype.slice.call(document.querySelectorAll('input[name=' + name + ']:checked')).map(function (x) { return x.value; }); }
  window.OpsTeam = {
    home: home, agent: agent, opportunity: opportunity, employees: employees, approvals: approvals, onboarding: onboarding, settings: settings, roles: roles, organization: organization, advanced: advanced, inspect: inspect,
    agentDo: function (a, b) { busy(b, async function () { await post('/api/ops/agent/' + a); route(); }); },
    answer: function (id, b) { var t = $('qa' + id).value.trim(); if (!t) { $('qa' + id).focus(); return; } busy(b, async function () { await post('/api/ops/questions/' + id + '/answer', { text: t }); route(); }); },
    qDismiss: function (id, b) { busy(b, async function () { await post('/api/ops/questions/' + id + '/dismiss'); route(); }); },
    hire: function (role, a, b) { busy(b, async function () { await post('/api/ops/employees/' + encodeURIComponent(role) + '/' + a); route(); }); },
    act: function (id, a, b) { busy(b, async function () { await post('/api/ops/actions/' + id + '/' + a); route(); }); },
    feedType: function (t) { FEED_TYPE = t; var f = document.querySelector('.oa-ff'); if (f) f.outerHTML = feedFilters(); feedTick(); },
    sensor: function (id, a, b) { var n = $('oan' + id); busy(b, async function () { await post('/api/ops/sensor/actions/' + id + '/' + a, { note: n ? n.value.trim() : '' }); route(); }); },
    history: async function (key, el) {
      var r = await j('/api/ops/organization/history?key=' + encodeURIComponent(key));
      el.closest('.tm-kn').insertAdjacentHTML('beforeend', '<div class=tm-hist>' + r.versions.map(function (v) { return '<div><b>v' + v.version + '</b> ' + basis(v.basis) + ' <span class="small muted">' + dt(v.at) + '</span><div class=small>' + e(v.text) + '</div></div>'; }).join('') + '</div>');
      el.removeAttribute('onclick');
    },
    kfind: function () { KQ = $('kq').value; KT = $('kt').value; route(); },
    go: function (n) { OSTEP = n; location.hash = 'onboarding/' + n; route(); },
    save1: function (b) {
      busy(b, async function () {
        var sys = $('o_sys').value.split('\n').map(function (l) { var p = l.split(/\s+[—-]\s+/); return { name: (p[0] || '').trim(), category: (p[1] || '').trim() }; }).filter(function (x) { return x.name; });
        await j('/api/ops/onboarding', { method: 'PUT', body: JSON.stringify({ name: $('o_name').value, industry: $('o_ind').value, size: $('o_size').value, departments: $('o_dep').value,
          objectives: $('o_obj').value.split('\n'), systems: sys, step: 2 }) });
        OpsTeam.go(2);
      });
    },
    save3: function (b) {
      busy(b, async function () {
        var lvl = (document.querySelector('input[name=lvl]:checked') || {}).value || 'read_only';
        await j('/api/ops/onboarding', { method: 'PUT', body: JSON.stringify({ access: { departments: vals('dep'), systems: vals('sys'), actions: lvl }, step: 4 }) });
        OpsTeam.go(4);
      });
    },
    demo: function (b) { b.textContent = 'Loading the SYNTHETIC clinic…'; busy(b, async function () { await post('/api/ops/demo/healthcare'); if (window.loadWS) await loadWS(); route(); }); },
    activate: function (b) { busy(b, async function () { await post('/api/ops/onboarding/activate'); try { await post('/api/ops/engine/run'); } catch (x) { }
      var r = await j('/api/ops/onboarding');                 // nothing connected: there's no assessment to show, so go and set up watching
      if (!r.connectors.length) { await post('/api/ops/onboarding/complete'); location.hash = 'program'; return; }
      OpsTeam.go(5); }); },
    finish: function (b) { busy(b, async function () { await post('/api/ops/onboarding/complete'); location.hash = 'command'; }); }
  };
})();
