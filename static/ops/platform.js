/* Althais platform pages: Command Center, Discovery (+ investigation workspace), Engineering (+ session workspace),
   Models (+ model workspace), Workflows, Impact, Integrations, Governance. Everything comes from /api/ops/...,
   scoped to the current workspace (WS). All text is escaped. Nothing is drawn that the API didn't return. */
(function () {
  'use strict';
  var Q = function (p) { return p + (p.indexOf('?') >= 0 ? '&' : '?') + 'ws=' + encodeURIComponent(window.WS || ''); };
  var pct = function (v) { return v == null ? '—' : Math.round(v * 100) + '%'; };
  var f2 = function (v) { return v == null ? '—' : Number(v).toFixed(2); };
  var dt = function (iso) { return iso ? new Date(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—'; };
  var LIFE = ['discovered', 'investigating', 'engineering', 'validating', 'deploying', 'monitoring', 'resolved'];
  var LIFE_L = { discovered: 'Discovered', investigating: 'Investigating', engineering: 'Engineering', validating: 'Validating', deploying: 'Deploying',
    monitoring: 'Monitoring', resolved: 'Resolved', requires_attention: 'Requires attention', paused: 'Paused' };
  var LIFE_T = { discovered: 'gray', investigating: 'blue', engineering: 'purple', validating: 'purple', deploying: 'purple', monitoring: 'green', resolved: 'green',
    requires_attention: 'orange', paused: 'gray' };
  function lp(s, label) { return '<span class="lp t-' + (LIFE_T[s] || 'gray') + '"><i></i>' + e(label || LIFE_L[s] || s) + '</span>'; }
  function basis(s) { return s === 'verified' ? '<span class="tag t-green">verified</span>' : s === 'correlation' ? '<span class="tag t-blue">correlation</span>' : '<span class="tag t-orange">hypothesis</span>'; }
  function syn(on, t) { return on ? '<span class=syn>' + (t || 'SYNTHETIC') + '</span>' : ''; }
  function sec(t, body, extra) { return '<section class=pf-sec><h2>' + t + (extra || '') + '</h2>' + body + '</section>'; }
  function kv(rows) { return '<div class=kv>' + rows.filter(Boolean).map(function (r) { return '<div>' + r[0] + '</div><div>' + r[1] + '</div>'; }).join('') + '</div>'; }
  function empty(t) { return '<div class=empty>' + t + '</div>'; }
  function bars(rows, opt) {      // rows: [{label, value, sub}] horizontal bars
    opt = opt || {};
    var max = Math.max.apply(null, rows.map(function (r) { return Math.abs(r.value) || 0; }).concat([1e-9]));
    return '<div class=pf-bars>' + rows.map(function (r) {
      var w = Math.max(0, (Math.abs(r.value) || 0) / max * 100);
      return '<div class=pf-bar><span class=l title="' + e(r.label) + '">' + e(r.label) + '</span><span class=b><i class="' + (r.tone || opt.tone || '') + '" style="width:' + w + '%"></i></span><span class=v>' + (opt.fmt ? opt.fmt(r.value) : r.value) + '</span></div>';
    }).join('') + '</div>';
  }
  function colchart(rows, fmt, tone) {   // vertical bars over time: [{label, value}]
    if (!rows.length) return empty('No history yet.');
    var max = Math.max.apply(null, rows.map(function (r) { return r.value; }).concat([1e-9])), W = 640, H = 120, bw = Math.min(36, (W - 20) / rows.length - 4);
    return '<svg class=pf-col viewBox="0 0 ' + W + ' ' + (H + 22) + '" preserveAspectRatio="none">' + rows.map(function (r, i) {
      var h = r.value / max * H, x = 10 + i * ((W - 20) / rows.length);
      return '<rect class="' + (tone || '') + '" x="' + x + '" y="' + (H - h) + '" width="' + bw + '" height="' + Math.max(h, r.value ? 1 : 0) + '" rx=2><title>' + e(r.label) + ': ' + e(fmt ? fmt(r.value) : r.value) + '</title></rect>' +
        (rows.length <= 16 || i % Math.ceil(rows.length / 12) === 0 ? '<text x="' + (x + bw / 2) + '" y="' + (H + 15) + '" text-anchor=middle>' + e(String(r.label).slice(5)) + '</text>' : '');
    }).join('') + '</svg>';
  }
  function code(c) { return '<pre class=pf-code><code>' + e(c) + '</code></pre>'; }
  function wsName() { return (window.WSLIST || []).filter(function (w) { return w.key === window.WS; }).map(function (w) { return w.label; })[0] || 'All workspaces'; }

  // ══ Command Center ═══════════════════════════════════════════════════════════════════════════════════════
  async function command() {
    var r = await Promise.all([j(Q('/api/ops/command')), j(Q('/api/ops/discovery')), j('/api/team').catch(function () { return null; }), j('/api/team/needs-yes').catch(function () { return null; })]), c = r[0], d = r[1];
    var caseOf = {}; d.cases.forEach(function (x) { caseOf[x.finding.id] = x.id; });
    window.PF_CASEOF = caseOf;
    var h = c.health, en = h.engine, modes = Object.keys(h.modes).map(function (k) { return '<b>' + e(h.modes[k].mode) + '</b>' + (h.modes[k].paused ? ' · <span class=err>stopped</span>' : ''); }).join(' ');
    var strip = '<div class=pf-strip>' +
      '<div><span class="pd ' + (h.healthy === h.systems && h.systems ? 'ok' : 'warn') + '"></span>' + h.healthy + ' of ' + h.systems + ' systems healthy</div>' +
      '<div>' + (h.records || 0).toLocaleString() + ' records</div>' +
      '<div>Policy&nbsp;' + (modes || '—') + '</div>' +
      '<div>Engine ' + (en.paused ? '<span class=err>stopped</span>' : (en.queue.running ? 'working' : 'idle')) + ' · ' + en.queue.queued + ' queued' + (en.queue.failed ? ' · <span class=err>' + en.queue.failed + ' failed</span>' : '') + '</div>' +
      (en.last_event ? '<div class=muted>Last: ' + e(en.last_event.event.replace(/_/g, ' ')) + ' · ' + agoText(en.last_event.at) + '</div>' : '') + '</div>';
    var nums = '<div class=pf-nums>' +
      num('Identified opportunity', money(c.opportunities.estimated), c.opportunities.count + ' problems · ' + c.opportunities.verified_findings + ' verified', '#discovery') +
      num('Verified financial impact', money(c.impact.verified_savings), c.impact.records_fixed ? c.impact.records_fixed + ' records fixed, not yet paid' : 'nothing realized yet', '#impact') +
      num('Engineering sessions', c.engineering.active, 'active · ' + (c.engineering.stages.monitoring + c.engineering.stages.resolved) + ' deployed or resolved', '#engineering', 'purple') +
      num('Models in production', c.models.production, c.models.versions + ' versions trained' + (c.models.training ? ' · ' + c.models.training + ' training' : ''), '#models', 'purple') +
      num('Active agents', c.agents.active, 'of ' + c.agents.total + ' developed', '#workforce', 'green') + '</div>';
    var att = c.attention.length ? c.attention.map(function (a) {
      var href = a.case ? '#discovery/' + a.case : a.agent ? '#workforce' : a.connector ? '#integrations' : a.kind === 'data' ? '#models' : '#engineering';
      return '<a class=pf-att href="' + href + '"><span class="pd ' + (a.kind === 'approval' ? 'warn' : a.kind === 'data' ? 'muted' : 'bad') + '"></span>' + e(a.text) + '</a>';
    }).join('') : '<div class="muted small">Nothing needs a person right now.</div>';
    return '<div class=pf-cc>' + header('Engineering console', e(wsName()) + ' · ' + (c.synthetic ? 'every connected system holds SYNTHETIC demo data' : 'live organizational data'), '') + strip + nums +
      (window.WS !== 'aerospace' && window.teamPanel ? teamPanel(r[2], r[3]) : '') +
      '<div class=pf-grid2><div class=panel><div class=pf-ph><b>How the organization connects</b><span class="small muted">systems → processes → discoveries → models and rules → agents · solid = verified, dashed = inferred or recommended</span></div><div id=pfmap class=pf-map>' + mapSVG(c.map) + '</div></div>' +
      '<div class="panel pf-feed"><div class=pf-ph><b>Live intelligence</b><span class="small muted">from the lifecycle log</span></div>' + feedList(c.feed) + '</div></div>' +
      '<div class=pf-grid3><div class=panel><div class=pf-ph><b>Requires attention</b></div>' + att + '</div>' +
      '<div class=panel><div class=pf-ph><b>Top opportunities</b><a class="small" href="#discovery">All</a></div>' + d.cases.slice(0, 5).map(function (x) {
        return '<a class=pf-opp href="#discovery/' + x.id + '"><span class=t>' + e(x.finding.title) + '</span><span class=v>' + (x.finding.impact_dollars ? money(x.finding.impact_dollars) : '—') + '</span>' + lp(x.life) + '</a>';
      }).join('') + (d.cases.length ? '' : '<div class="muted small">None found.</div>') + '</div>' +
      '<div class=panel><div class=pf-ph><b>Lifecycle</b></div>' + bars(LIFE.map(function (s) { return { label: LIFE_L[s], value: c.engineering.stages[s] || 0, tone: LIFE_T[s] }; })) + '</div></div></div>';
  }
  function num(k, v, s, href, tone) { return '<a class="pf-num ' + (tone || '') + '" href="' + href + '"><span class=k>' + k + '</span><span class=v>' + v + '</span><span class=s>' + e(s) + '</span></a>'; }
  function feedList(fs) {
    return fs.length ? '<div class=pf-fl>' + fs.map(function (f) {
      var href = f.case ? '#engineering/' + f.case : (f.event.indexOf('model') === 0 ? '#models' : '#command');
      return '<a href="' + href + '" class="pf-fi ' + e(f.tone) + '"><i></i><div><b>' + e(f.title) + '</b>' + (f.simulated ? ' ' + syn(1, 'SIM') : '') +
        '<div class=small>' + e(f.detail) + '</div><div class="small muted">' + (f.agent ? e(f.agent) + ' · ' : '') + agoText(f.at) + '</div></div></a>';
    }).join('') + '</div>' : '<div class="muted small" style="padding:12px">No events yet.</div>';
  }
  function mapSVG(m) {
    var cols = m.columns.filter(function (c) { return c.nodes.length; }), W = 1000, cw = W / Math.max(1, cols.length), nh = 38, gap = 10, pos = {};
    var H = Math.max.apply(null, cols.map(function (c) { return c.nodes.length * (nh + gap) + 34; }).concat([160]));
    var out = [];
    cols.forEach(function (c, ci) {
      var x = ci * cw + 8, w = cw - 16, top = 30 + (H - 30 - c.nodes.length * (nh + gap)) / 2;
      out.push('<text class=pf-mh x="' + (x + 2) + '" y=14>' + e(c.label) + '</text>');
      c.nodes.forEach(function (n, i) {
        var y = top + i * (nh + gap);
        pos[n.id] = { x: x, y: y, w: w };
        var cls = 'n-' + c.key + (n.live === false ? ' off' : '') + (n.status === 'hypothesis' ? ' hyp' : '');
        var act = n.finding ? 'location.hash=\'discovery/' + ((window.PF_CASEOF || {})[n.finding] || '') + '\'' : n.agent ? 'OpsWF.open(\'agent\',' + n.agent + ')' : c.key === 'solution' ? 'location.hash=\'models\'' : c.key === 'system' ? 'location.hash=\'integrations\'' : 'location.hash=\'workflows\'';
        out.push('<g class="pf-mn ' + cls + '" data-id="' + e(n.id) + '" onclick="' + act + '"><rect x="' + x + '" y="' + y + '" width="' + w + '" height="' + nh + '" rx=6 />' +
          '<text x="' + (x + 9) + '" y="' + (y + 16) + '" class=l>' + e(trunc(n.label, Math.floor(w / 6.6))) + '</text><text x="' + (x + 9) + '" y="' + (y + 30) + '" class=s>' + e(trunc(n.sub || '', Math.floor(w / 6))) + '</text><title>' + e(n.label + (n.sub ? ' · ' + n.sub : '')) + '</title></g>');
      });
    });
    var edges = m.edges.filter(function (ed) { return pos[ed.s] && pos[ed.t]; }).map(function (ed) {
      var a = pos[ed.s], b = pos[ed.t], x1 = a.x + a.w, y1 = a.y + nh / 2, x2 = b.x, y2 = b.y + nh / 2;
      if (b.x <= a.x) { x1 = a.x + a.w / 2; y1 = a.y + nh; x2 = b.x + b.w / 2; y2 = b.y; return '<path class="pf-me ' + e(ed.kind) + '" data-s="' + e(ed.s) + '" data-t="' + e(ed.t) + '" d="M' + x1 + ' ' + y1 + ' L' + x2 + ' ' + y2 + '"/>'; }
      var mx = (x1 + x2) / 2;
      return '<path class="pf-me ' + e(ed.kind) + '" data-s="' + e(ed.s) + '" data-t="' + e(ed.t) + '" d="M' + x1 + ' ' + y1 + ' C' + mx + ' ' + y1 + ' ' + mx + ' ' + y2 + ' ' + x2 + ' ' + y2 + '"/>';
    });
    return cols.length ? '<svg viewBox="0 0 ' + W + ' ' + H + '" onmouseover="PF.hl(event)" onmouseout="PF.hl(null)">' + edges.join('') + out.join('') + '</svg>' : empty('Connect a system to see how it fits together.');
  }
  function trunc(s, n) { s = String(s || ''); return s.length > n ? s.slice(0, Math.max(1, n - 1)) + '…' : s; }
  function hl(ev) {
    var svg = document.querySelector('#pfmap svg'); if (!svg) return;
    var g = ev && ev.target.closest ? ev.target.closest('.pf-mn') : null;
    svg.classList.toggle('focus', !!g);
    svg.querySelectorAll('.on').forEach(function (x) { x.classList.remove('on'); });
    if (!g) return;
    var id = g.dataset.id, seen = {}; seen[id] = 1;
    var walk = function (dir) {
      var frontier = [id];
      while (frontier.length) {
        var next = [];
        svg.querySelectorAll('.pf-me').forEach(function (p) {
          var from = dir ? p.dataset.s : p.dataset.t, to = dir ? p.dataset.t : p.dataset.s;
          if (frontier.indexOf(from) >= 0) { p.classList.add('on'); if (!seen[to]) { seen[to] = 1; next.push(to); } }
        });
        frontier = next;
      }
    };
    walk(true); walk(false);
    svg.querySelectorAll('.pf-mn').forEach(function (n) { if (seen[n.dataset.id]) n.classList.add('on'); });
  }

  // ══ Discovery ════════════════════════════════════════════════════════════════════════════════════════════
  var DSTATE = 'live', DLIFE = '';
  async function discovery(arg) {
    if (arg) return investigation(arg);
    var r = await j(Q('/api/ops/discovery?state=' + DSTATE));
    var rows = r.cases.filter(function (c) { return !DLIFE || c.life === DLIFE; });
    var chips = '<button class="' + (DSTATE === 'live' && !DLIFE ? 'on' : '') + '" onclick="PF.dfilter(\'live\',\'\')">All live <span class=muted>' + r.cases.length + '</span></button>' +
      LIFE.concat(['requires_attention']).filter(function (s) { return r.counts[s] && s !== 'resolved'; }).map(function (s) {
        return '<button class="' + (DLIFE === s ? 'on' : '') + '" onclick="PF.dfilter(\'live\',\'' + s + '\')">' + LIFE_L[s] + ' <span class=muted>' + r.counts[s] + '</span></button>';
      }).join('') + '<button class="' + (DSTATE === 'resolved' ? 'on' : '') + '" onclick="PF.dfilter(\'resolved\',\'\')">Resolved</button><button class="' + (DSTATE === 'dismissed' ? 'on' : '') + '" onclick="PF.dfilter(\'dismissed\',\'\')">Dismissed</button>';
    var pipe = '<div class=pf-pipe>' + LIFE.map(function (s) { return '<div class="' + (r.counts[s] ? 'has' : '') + '"><b>' + (r.counts[s] || 0) + '</b>' + LIFE_L[s] + '</div>'; }).join('<i>→</i>') + '</div>';
    var list = rows.map(function (c, i) {
      var f = c.finding, aw = c.awaiting.length;
      return '<a class=pf-dr href="#discovery/' + c.id + '"><span class=rk>' + (i + 1) + '</span><div class=m><div class=t>' + e(f.title) + ' ' + syn(c.simulated, 'SIM') + '</div>' +
        '<div class="small muted">' + e(c.process || '—') + (c.department ? ' · ' + e(c.department) : '') + ' · ' + f.frequency + ' records · ' + (c.agent && c.agent.name ? e(c.agent.name) : 'no agent yet') + (aw ? ' · <span class=warn>' + aw + ' awaiting approval</span>' : '') + '</div></div>' +
        '<span class=cf>' + basis(f.status) + '<span class="small muted">' + pct(f.confidence) + '</span></span>' +
        '<span class=im><b>' + (f.impact_dollars ? money(f.impact_dollars) : '—') + '</b><span class="small muted">' + (f.impact_basis === 'observed' ? 'observed' : 'estimated') + '</span></span>' +
        '<span class=pr title="priority = expected value × feasibility × risk">' + money(c.rank.priority) + '</span>' + lp(c.life, c.life_label) + '</a>';
    }).join('');
    return header('Discovery pipeline', 'Operational inefficiencies Althais found in your records, ranked by expected value, feasibility, confidence and risk. Investigation and engineering start on their own when policy allows.', '') +
      pipe + '<div class=toolbar><div class=seg>' + chips + '</div></div>' +
      (rows.length ? '<div class="panel pf-dl"><div class="pf-dr hd"><span class=rk>#</span><div class=m>Problem · process</div><span class=cf>Evidence</span><span class=im>Impact</span><span class=pr>Priority</span><span>Status</span></div>' + list + '</div>' : empty('Nothing here.'));
  }

  async function investigation(cid) {
    var d = await j('/api/ops/investigation/' + cid), f = d.finding, fb = f.finding || {}, im = fb.impact || {};
    var life = d.stage;
    var acts = d.actions.map(function (a) {
      return '<div class=wf-act><b>' + e(a.label) + '</b> <span class="tag">' + e(a.status.replace(/_/g, ' ')) + '</span> ' + syn(a.simulated, 'SIMULATED') + '<div class="small muted">' + e(a.reason) + '</div>' +
        (a.status === 'awaiting_approval' && ME.role !== 'viewer' ? '<div class=row style="margin-top:8px"><button class="btn sm" onclick="OpsWF.decide(' + a.id + ',\'approve\',this)">Approve</button><button class="btn sm ghost" onclick="OpsWF.decide(' + a.id + ',\'decline\',this)">Decline</button></div>' : '') + '</div>';
    }).join('');
    var trend = colchart(d.trend.map(function (t) { return { label: t.week, value: t.records }; }), function (v) { return v + ' records'; }, 'warn');
    return '<a class="small muted" href="#discovery">← Discovery</a>' + header(e(f.title), e(fb.cause || ''), '<a class="btn ghost" href="#engineering/' + d.id + '">Engineering session →</a>') +
      '<div class=pf-meta>' + basis(f.status) + '<span>confidence ' + pct(f.confidence) + '</span><span>' + f.frequency + ' affected records</span><span>' + (f.impact_dollars ? money(f.impact_dollars) + ' ' + (f.impact_basis === 'observed' ? 'observed' : 'estimated') : 'no dollar figure') + '</span><span>stage: <b>' + e(life.replace(/_/g, ' ')) + '</b></span>' + syn(d.simulated, 'SIMULATED') + '</div>' +
      '<div class=pf-grid2b><div>' +
      sec('Root-cause analysis', d.hypotheses.map(function (h) { return '<div class=pf-hyp>' + basis(h.basis) + '<span>' + e(h.text) + '</span></div>'; }).join('')) +
      sec('Historical trend', '<div class="small muted" style="margin-bottom:6px">Affected records per week, by the date each record carries</div>' + trend) +
      sec('Affected entities', d.entities.length ? bars(d.entities.map(function (x) { return { label: x.type + ': ' + x.value, value: x.count, sub: x.of }; }), { fmt: function (v) { return v; }, tone: 'warn' }) : empty('No concentration in one entity.')) +
      sec('Source records <span class="small muted">' + d.evidence_total + ' total, first ' + d.evidence.length + '</span>', '<div class=pf-recs>' + d.evidence.map(function (x) { return '<div><b>' + e(x.title) + '</b><span class="small muted">' + e(x.sub) + '</span></div>'; }).join('') + '</div>') +
      '</div><div>' +
      sec('Proposed intervention', '<p>' + e(d.intervention) + '</p>' + (acts || '<div class="muted small">No actions planned yet.</div>')) +
      sec('Prioritization', kv([['Expected value', money(d.rank.expected_value)], ['Feasibility', pct(d.rank.feasibility) + ' <span class="small muted">' + (d.rank.feasibility === 1 ? 'an action exists' : 'no automated action yet') + '</span>'], ['Confidence', pct(d.rank.confidence)], ['Risk factor', f2(d.rank.risk_factor)], ['Priority', '<b>' + money(d.rank.priority) + '</b>']])) +
      sec('Estimate', kv([['Method', e(im.method || '—')], ['Basis', e(im.basis || '—')]].concat((im.assumptions || []).map(function (a) { return ['Assumes', e(a)]; })))) +
      sec('Investigation log', '<div class=wf-tl>' + d.events.map(function (x) { return '<div><i class=gray></i><b>' + e(x.event.replace(/_/g, ' ')) + '</b><span class="small muted"> · ' + dt(x.at) + '</span><div class=small>' + e(x.detail) + '</div></div>'; }).join('') + '</div>') +
      (ME.role !== 'viewer' ? '<button class="btn sm ghost" onclick="OpsWF.incorrect(' + f.id + ',this)">Report as not a problem</button>' : '') +
      '</div></div>';
  }

  // ══ Engineering ══════════════════════════════════════════════════════════════════════════════════════════
  async function engineering(arg) {
    var r = await j(Q('/api/ops/engineering'));
    var sel = arg || (r.sessions[0] ? String(r.sessions[0].id) : '');
    var list = r.sessions.map(function (s) {
      return '<a class="pf-es ' + (String(s.id) === sel ? 'on' : '') + '" href="#engineering/' + s.id + '"><div class=t>' + e(s.title) + '</div><div class=row2>' + lp(s.life, s.life_label) +
        '<span class="small muted">' + (s.type === 'model' ? 'model engineering' : e(s.approach === 'ml' ? 'model + agent' : 'rules + agent')) + ' · ' + ago(s.updated_at) + '</span></div></a>';
    }).join('');
    var ws = sel ? (sel.indexOf('run') === 0 ? await runWorkspace(sel.slice(3)) : await sessionWorkspace(sel)) : empty('No engineering sessions yet. They start when Discovery finds a problem and policy allows development.');
    return header('Engineering sessions', 'Althais engineering solutions inside your organization: investigation, architecture, implementation, training, tests, sandbox validation and deployment, from the job log.', '') +
      '<div class=pf-eng><aside class=panel><div class=pf-ph><b>Sessions</b><span class="small muted">' + r.active + ' active · ' + r.completed + ' deployed</span></div>' + (list || '<div class="muted small" style="padding:12px">None.</div>') + '</aside><div class=pf-ew>' + ws + '</div></div>';
  }
  function step(n, title, state, body) { return '<div class="pf-step ' + (state || '') + '"><div class=n>' + n + '</div><div class=c><h3>' + title + '</h3>' + body + '</div></div>'; }
  async function sessionWorkspace(cid) {
    var d = await j('/api/ops/engineering/' + cid), f = d.finding, fb = f.finding || {}, a = d.architecture, inv = d.investigation || {};
    var st = function (ok) { return ok ? 'done' : ''; };
    var reached = d.events.map(function (x) { return x.event; });
    var impl = d.implementation.map(function (x) {
      return '<details class=pf-impl><summary><b>' + e(x.kind) + '</b> · ' + e(x.name) + '<span class="small muted"> ' + e(x.note) + '</span></summary>' + (x.code ? code(x.code) : '') +
        (x.generated ? '<div class="small muted" style="margin:8px 0 4px">Generated for this problem: ' + x.generated_total + ' change' + (x.generated_total === 1 ? '' : 's') + '</div><div class=pf-recs>' + x.generated.slice(0, 12).map(function (g) { return '<div><b>' + e(g.summary || g.table) + '</b><span class="small muted mono">' + e(JSON.stringify(g.set)) + '</span></div>'; }).join('') + '</div>' : '') + '</details>';
    }).join('');
    var trainRuns = d.training.length ? d.training.map(runBlock).join('') : (a.approach === 'ml' ? empty('No training run yet.') : '<div class="small muted">Not applicable: the architecture is deterministic rules.</div>');
    var tests = d.tests.length ? '<div class=pf-tests>' + d.tests.map(function (t) { return '<div class="' + (t.ok === true ? 'ok' : t.ok === false ? 'bad' : 'na') + '"><i>' + (t.ok === true ? '✓' : t.ok === false ? '✗' : '–') + '</i>' + e(t.label) + '</div>'; }).join('') + '</div>' : empty('Not validated yet.');
    var dry = d.tests.filter(function (t) { return t.key === 'dry_run'; });
    var rollback = d.actions.filter(function (x) { return x.external && x.status === 'done'; });
    return '<div class=pf-wsh><div><div class="small muted">Engineering session #' + d.id + ' · ' + e(d.industry) + '</div><h2 class=pf-wt>' + e(d.title) + '</h2><div class=pf-meta>' + lp(d.stage === 'resolved' ? 'resolved' : d.stage === 'active' || d.stage === 'monitoring' ? 'monitoring' : d.stage === 'deploying' ? 'deploying' : d.stage === 'validating' ? 'validating' : d.stage === 'investigating' ? 'investigating' : 'engineering', d.stage.replace(/_/g, ' ')) + syn(d.simulated, 'SIMULATED') + (d.waiting ? '<span class=warn>' + e(d.waiting) + '</span>' : '') + '</div></div><a class="btn sm ghost" href="#discovery/' + d.id + '">Investigation</a></div>' +
      '<div class=pf-steps>' +
      step(1, 'Problem', 'done', '<p>' + e(f.title) + '</p>' + kv([['Evidence', f.frequency + ' records · ' + basis(f.status)], ['Impact', f.impact_dollars ? money(f.impact_dollars) + ' ' + e(f.impact_basis) : '—']])) +
      step(2, 'Investigation', st(inv.systems), kv([['Systems', e((inv.systems || []).join(', ') || '—')], ['Workflow step', e(inv.workflow || '—')], ['Root cause', e(inv.cause || fb.cause || '—')]])) +
      step(3, 'Objective', 'done', '<p>' + e(d.objective) + '</p>' + (a.criteria.length ? '<ul class=wf-ul>' + a.criteria.map(function (c) { return '<li>' + e(c.label) + '</li>'; }).join('') + '</ul>' : '')) +
      step(4, 'Solution architecture', st(a.approach), '<div class=pf-alt>' + a.alternatives.map(function (x) { return '<div class="' + (x.chosen ? 'on' : '') + '"><b>' + e(x.option) + (x.chosen ? ' · selected' : '') + '</b><span class=small>' + e(x.why || '') + '</span></div>'; }).join('') + '</div>' +
        (a.capabilities.length ? '<div class="small muted" style="margin-top:8px">Capabilities: ' + e(a.capabilities.join(', ')) + '</div>' : '')) +
      step(5, 'Implementation', impl ? 'done' : '', impl || empty('Not generated yet.')) +
      step(6, 'Dataset and model training', d.training.length ? 'done' : '', (d.dataset ? '<div class="small muted">Task: ' + e(d.dataset.label) + ' · baseline: ' + e(d.dataset.baseline) + '</div>' : '') + trainRuns) +
      step(7, 'Tests', d.tests.length ? 'done' : '', tests) +
      step(8, 'Sandbox validation', dry.length ? 'done' : '', dry.length ? dry.map(function (t) { return '<p>' + e(t.label) + '</p>'; }).join('') : '<div class="small muted">' + (reached.indexOf('validated') >= 0 ? 'No change to a connected system needed a dry run.' : 'Runs during validation: the plan is applied to a copy of the records and the rules re-run.') + '</div>') +
      step(9, 'Deployment policy', d.policy.decisions.length ? 'done' : '', kv([['Mode', '<b>' + e(d.policy.mode) + '</b>' + (d.policy.paused ? ' · <span class=err>emergency stop on</span>' : '') + ' · policy v' + d.policy.version]]) +
        d.policy.decisions.map(function (x) { return '<div class=pf-dec><b>' + e(x.action) + '</b> <span class=tag>' + e(x.status.replace(/_/g, ' ')) + '</span><div class="small muted">' + e(x.reason) + '</div></div>'; }).join('')) +
      step(10, 'Versions and rollback', d.agent ? 'done' : '', (d.agent ? kv([['Agent', e(d.agent.name) + ' v' + d.agent.version + ' · ' + e(d.agent.status) + ' <button class="btn sm ghost" onclick="OpsWF.open(\'agent\',' + d.agent.id + ')">View Agent</button>'], ['Validations', d.agent.validations.length + ' recorded'], ['Artifacts', d.agent.artifacts.length + ' in its rule set']]) : '') +
        (rollback.length ? rollback.map(function (x) { return '<div class=pf-dec><b>' + e(x.label) + '</b> · ' + x.applied + ' of ' + x.steps + ' applied ' + syn(x.simulated, 'SIMULATED') + (ME.role === 'admin' ? ' <button class="btn sm ghost" onclick="OpsWF.decide(' + x.id + ',\'rollback\',this)">Roll back</button>' : '') + '</div>'; }).join('') : '<div class="small muted">Nothing executed in a connected system, so nothing to roll back.</div>')) +
      '</div>' +
      sec('Execution timeline', '<div class=pf-tlx>' + d.events.map(function (x) { return '<div><span class=at>' + dt(x.at) + '</span><b>' + e(x.event.replace(/_/g, ' ')) + '</b><span class="small muted">' + e(x.actor) + '</span><div class=small>' + e(x.detail) + '</div></div>'; }).join('') + '</div>' +
        (d.jobs.length ? '<h4>Background jobs</h4><table class="tbl pf-t"><thead><tr><th>Job</th><th>Status</th><th class=r>Attempts</th><th>Finished</th><th>Error</th></tr></thead><tbody>' + d.jobs.map(function (x) { return '<tr><td class=mono>' + e(x.kind) + '</td><td>' + e(x.status) + '</td><td class=r>' + x.attempts + '</td><td>' + dt(x.finished_at) + '</td><td class="small err">' + e(x.error || '') + '</td></tr>'; }).join('') + '</tbody></table>' : ''));
  }
  function runBlock(r) {
    var ds = r.dataset || {};
    var checks = (ds.checks || []).map(function (c) { return '<span class="tag ' + (c.ok ? 't-green' : 't-orange') + '">' + (c.ok ? '✓ ' : '✗ ') + e(c.detail) + '</span>'; }).join(' ');
    var rows = (r.candidates || []).map(function (c) {
      var t = c.test || {}, v = c.validation || {};
      return '<tr class="' + (c.selected ? 'sel' : '') + '"><td>' + (c.model_id ? '<a href="#models/' + c.model_id + '">' + e(c.label) + '</a>' : e(c.label)) + (c.selected ? ' <span class="tag t-purple">selected</span>' : '') + '</td>' +
        '<td class=r>' + f2(v.f1) + '</td><td class=r>' + f2(t.precision) + '</td><td class=r>' + f2(t.recall) + '</td><td class=r><b>' + f2(t.f1 != null ? t.f1 : t.mae) + '</b></td><td class=r>' + (t.auc != null ? f2(t.auc) : '—') + '</td><td class=r>' + (t.brier != null ? f2(t.brier) : '—') + '</td><td class=r>' + (t.latency_us_per_prediction != null ? t.latency_us_per_prediction + ' µs' : '—') + '</td></tr>';
    }).join('');
    var fc = (r.candidates || []).some(function (c) { return c.test && c.test.mae != null; });
    return '<div class=pf-run><div class=pf-runh><b>Run #' + r.id + '</b><span class="tag ' + (r.status === 'done' ? (r.promoted ? 't-green' : 't-gray') : 't-orange') + '">' + e(r.status === 'done' ? (r.promoted ? 'promoted' : 'not promoted') : r.status.replace(/_/g, ' ')) + '</span><span class="small muted">' + dt(r.started_at) + ' · ' + r.seconds + ' s · ' + e(r.trigger) + '</span>' + syn(r.synthetic, 'SYNTHETIC DATA') + '</div>' +
      '<div class=small>' + (ds.rows != null ? ds.rows + ' rows' : '') + (ds.positives != null ? ' · ' + ds.positives + ' positive (' + pct(ds.positive_rate) + ')' : '') + (ds.split ? ' · split ' + ds.split.train + ' / ' + ds.split.validation + ' / ' + ds.split.test + ' (train / validation / test)' : '') + '</div>' +
      '<div class=pf-checks>' + checks + '</div>' +
      (rows ? '<table class="tbl pf-t"><thead><tr><th>Candidate</th><th class=r>CV F1</th><th class=r>Prec.</th><th class=r>Recall</th><th class=r>' + (fc ? 'MAE' : 'Test F1') + '</th><th class=r>AUC</th><th class=r>Brier</th><th class=r>Latency</th></tr></thead><tbody>' + rows + '</tbody></table>' : '') +
      '<div class="small ' + (r.promoted ? '' : 'muted') + '">' + e(r.why) + '</div></div>';
  }
  async function runWorkspace(rid) {
    var d = await j('/api/ops/runs/' + rid);
    return '<div class=pf-wsh><div><div class="small muted">Model engineering · ' + e(d.run.industry) + '</div><h2 class=pf-wt>' + e(d.label) + '</h2><p class=muted>' + e(d.objective) + '</p></div></div>' +
      '<div class=pf-steps>' + step(1, 'Dataset construction', 'done', runBlock(d.run)) +
      step(2, 'Candidates registered', d.models.length ? 'done' : '', d.models.length ? d.models.map(function (x) { return '<div class=pf-dec><a href="#models/' + x.id + '"><b>' + e(x.architecture) + '</b> v' + x.version + '</a> · <span class=tag>' + e(x.status) + '</span><div class="small muted">' + e(x.reason) + '</div></div>'; }).join('') : empty('No model was trained: ' + e(d.run.why))) + '</div>';
  }

  // ══ Models ═══════════════════════════════════════════════════════════════════════════════════════════════
  async function models(arg) {
    if (arg) return model(arg);
    var r = await j(Q('/api/ops/models'));
    var tasks = r.tasks.map(function (t) {
      var p = t.production, lr = t.last_run, mm = p ? p.metrics : {};
      return '<div class="panel pf-task"><div class=pf-ph><b>' + e(t.label) + '</b><span class=tag>' + e(t.kind) + '</span></div><p class="small muted">' + e(t.objective) + '</p>' +
        kv([['In production', p ? '<a href="#models/' + p.id + '"><b>' + e(p.architecture) + ' v' + p.version + '</b></a>' : '<span class=muted>none: ' + e(t.baseline_label) + '</span>'],
          p && mm.f1 != null ? ['Held-out', 'F1 <b>' + f2(mm.f1) + '</b> · precision ' + f2(mm.precision) + ' · recall ' + f2(mm.recall) + ' · AUC ' + f2(mm.auc) + ' <span class=muted>(rule F1 ' + f2(mm.baseline.f1) + ')</span>'] : null,
          p && mm.mae != null ? ['Held-out', 'MAE <b>' + f2(mm.mae) + ' h</b> <span class=muted>(baseline ' + f2(mm.baseline.mae) + ' h)</span>'] : null,
          ['Last run', lr ? '<a href="#engineering/run' + lr.id + '">#' + lr.id + '</a> · ' + e(lr.status.replace(/_/g, ' ')) + ' · ' + agoText(lr.finished_at || lr.started_at) + '<div class="small muted">' + e(lr.why) + '</div>' : '<span class=muted>never trained</span>'],
          ['Versions', t.versions], ['Used by', t.agents.length ? t.agents.map(function (a) { return e(a.key.replace(/_/g, ' ')); }).join(', ') : '<span class=muted>no agent: a standalone model</span>']]) +
        (ME.role === 'admin' ? '<div class=row style="margin-top:10px"><button class="btn sm ghost" onclick="PF.train(\'' + e(t.task) + '\',this)">Train now</button></div>' : '') + '</div>';
    }).join('');
    var reg = r.models.map(function (x) {
      var mm = x.metrics;
      return '<tr onclick="location.hash=\'models/' + x.id + '\'"><td><b>' + e(x.task) + '</b> v' + x.version + '</td><td>' + e(x.architecture) + '</td><td><span class="tag ' + (x.status === 'production' ? 't-green' : 't-gray') + '">' + e(x.status) + '</span></td>' +
        '<td class=r>' + x.n_train + ' / ' + x.n_test + '</td><td class=r>' + (mm.f1 != null ? f2(mm.f1) : mm.mae != null ? f2(mm.mae) + ' h' : '—') + '</td><td class=r>' + (mm.auc != null ? f2(mm.auc) : '—') + '</td><td class=r>' + (mm.latency_us_per_prediction != null ? mm.latency_us_per_prediction + ' µs' : '—') + '</td><td class=r>' + (mm.cost_per_1k_predictions_usd != null ? '$' + Number(mm.cost_per_1k_predictions_usd).toPrecision(2) : '—') + '</td><td class=muted>' + agoText(x.created_at) + ' ' + syn(x.synthetic, 'SYN') + '</td></tr>';
    }).join('');
    var tr = r.trainers.map(function (t) { return '<div class="pf-trn ' + (t.available ? '' : 'off') + '"><b>' + e(t.label) + '</b><span class=small>' + (t.available ? 'available' : 'not available') + ' · ' + e(t.note) + '</span></div>'; }).join('');
    return header('Models', 'Specialized models Althais trained on your records: every candidate, its evaluation against the baseline, and what is in production.', '') +
      '<div class=pf-tasks>' + (tasks || empty('No prediction tasks for the connected systems.')) + '</div>' +
      sec('Registry', reg ? '<div class=panel><table class="tbl pf-t click"><thead><tr><th>Model</th><th>Architecture</th><th>Status</th><th class=r>Train / test</th><th class=r>F1 / MAE</th><th class=r>AUC</th><th class=r>Latency</th><th class=r>Cost / 1k</th><th>Trained</th></tr></thead><tbody>' + reg + '</tbody></table></div>' : empty('No models trained yet.')) +
      sec('Training capabilities', '<div class=pf-trns>' + tr + '</div><p class="small muted">Promotion gate: beats the incumbent (or rule) by ' + r.gate.margin + ' F1 on held-out records, loses no more than ' + r.gate.regression_tolerance + ' precision, reaches at least ' + r.gate.min_precision + ' precision and ' + r.gate.min_f1 + ' F1, on ' + r.gate.min_test + '+ test records. Forecasts must cut MAE by ' + Math.round(r.gate.forecast_gain * 100) + '%.</p>');
  }
  async function model(id) {
    var d = await j('/api/ops/models/' + id), x = d.model, mm = x.metrics, run = d.run;
    var cls = mm.f1 != null;
    var cmp = run ? runBlock(run) : '';
    var imp = (mm.importance || []).length ? bars(mm.importance.map(function (i) { return { label: i.feature, value: Math.max(0, i.importance) }; }), { fmt: f2, tone: 'purple' }) : '';
    var rel = (mm.reliability || []).length ? '<table class="tbl pf-t"><thead><tr><th>Score bin</th><th class=r>Records</th><th class=r>Predicted</th><th class=r>Observed</th></tr></thead><tbody>' + mm.reliability.map(function (b) { return '<tr><td>' + e(b.bin) + '</td><td class=r>' + b.n + '</td><td class=r>' + f2(b.predicted) + '</td><td class=r>' + f2(b.observed) + '</td></tr>'; }).join('') + '</tbody></table>' : '';
    var vers = colchart(d.versions.map(function (v) { return { label: '    v' + v.version + ' ' + v.kind, value: v.metrics.f1 != null ? v.metrics.f1 : (v.metrics.mae || 0) }; }), f2, 'purple');
    var drift = d.drift.available ? kv([['Status', '<b>' + e(d.drift.status) + '</b> · max PSI ' + f2(d.drift.max_psi)], ['Rows', d.drift.rows_now + ' now vs ' + d.drift.rows_trained + ' trained on']]) + bars(Object.keys(d.drift.psi).map(function (k) { return { label: k, value: d.drift.psi[k] }; }), { fmt: function (v) { return Number(v).toFixed(3); } }) : '<div class="small muted">' + e(d.drift.why) + '</div>';
    var feats = cls ? Object.keys(mm.profile || {}) : [];
    var play = cls ? feats.map(function (k) { var vals = Object.keys(mm.profile[k]); return '<label>' + e(k) + '<select data-k="' + e(k) + '">' + vals.map(function (v) { return '<option>' + e(v) + '</option>'; }).join('') + '</select></label>'; }).join('')
      : '<label>group<select data-k=group>' + Object.keys(mm.per_group || {}).map(function (g) { return '<option>' + e(g) + '</option>'; }).join('') + '</select></label><label>observed hours (optional)<input data-k=value type=number step=0.1></label>';
    var per = mm.per_group ? '<table class="tbl pf-t"><thead><tr><th>Group</th><th class=r>Model MAE</th><th class=r>Baseline MAE</th><th class=r>α</th><th class=r>β</th></tr></thead><tbody>' + Object.keys(mm.per_group).map(function (g) { var p = mm.per_group[g]; return '<tr><td>' + e(g) + '</td><td class=r>' + f2(p.model.mae) + '</td><td class=r>' + f2(p.baseline.mae) + '</td><td class=r>' + p.alpha + '</td><td class=r>' + p.beta + '</td></tr>'; }).join('') + '</tbody></table>' +
      ((mm.anomalies || []).length ? '<h4>Anomalies on held-out orders (robust z &gt; 3.5)</h4>' + mm.anomalies.map(function (a) { return '<div class=small>' + e(a.group) + ' · ' + e(a.at) + ' · ' + a.value + ' h · z ' + a.z + '</div>'; }).join('') : '<div class="small muted">No held-out anomalies.</div>') : '';
    return '<a class="small muted" href="#models">← Models</a>' + header(e(d.label) + ' <span class=muted>v' + x.version + '</span>', e(d.objective), '') +
      '<div class=pf-meta><span class="tag ' + (x.status === 'production' ? 't-green' : 't-gray') + '">' + e(x.status) + '</span><b>' + e(x.architecture) + '</b><span>' + x.n_train + ' train · ' + x.n_test + ' held-out</span><span class=mono>dataset ' + e(x.dataset_hash) + '</span>' + syn(x.synthetic, 'SYNTHETIC DATA') + '</div>' +
      '<p class=small>' + e(x.reason) + '</p>' +
      '<div class=pf-grid2b><div>' +
      sec('Evaluation on held-out records', cls ? kv([['Precision · recall · F1', f2(mm.precision) + ' · ' + f2(mm.recall) + ' · <b>' + f2(mm.f1) + '</b>'], ['Baseline (' + e(mm.baseline_label) + ')', f2(mm.baseline.precision) + ' · ' + f2(mm.baseline.recall) + ' · ' + f2(mm.baseline.f1)], ['ROC AUC', f2(mm.auc)], ['Calibration', 'Brier ' + f2(mm.brier) + ' · ECE ' + f2(mm.ece)], ['Threshold', f2(mm.threshold) + ' <span class=muted>(tuned by cross-validation)</span>'], ['Confusion', 'TP ' + mm.tp + ' · FP ' + mm.fp + ' · FN ' + mm.fn + ' · TN ' + mm.tn]])
        : kv([['MAE · RMSE', '<b>' + f2(mm.mae) + ' h</b> · ' + f2(mm.rmse) + ' h'], ['Baseline (' + e(mm.baseline_label) + ')', f2(mm.baseline.mae) + ' h · ' + f2(mm.baseline.rmse) + ' h']])) +
      (cmp ? sec('Candidates in this run', cmp) : '') +
      (imp ? sec('Feature importance <span class="small muted">F1 lost when the feature is shuffled</span>', imp) : '') +
      (rel ? sec('Reliability', rel) : '') + (per ? sec('Per series', per) : '') +
      '</div><div>' +
      sec('Operations', kv([['Latency', (mm.latency_us_per_prediction != null ? mm.latency_us_per_prediction + ' µs / prediction' : '—')], ['Inference cost', mm.cost_per_1k_predictions_usd != null ? '$' + Number(mm.cost_per_1k_predictions_usd).toPrecision(2) + ' / 1k <span class=muted>(CPU estimate)</span>' : '—'], ['Training time', (mm.train_ms != null ? Math.round(mm.train_ms) + ' ms' : '—')], ['Artifact', (mm.params_size ? (mm.params_size / 1024).toFixed(1) + ' KB sealed parameters' : 'sealed parameters')], ['Endpoint', '<span class=mono>POST /api/ops/models/' + x.id + '/predict</span>'], ['Used by', d.agents.length ? d.agents.map(function (a) { return e(a.key.replace(/_/g, ' ')) + ' (' + e(a.status) + ')'; }).join(', ') : 'no agent'], ['Retraining', e(d.retrain.rule)]])) +
      sec('Try it', '<div class=pf-play id=pfplay>' + play + '</div><button class="btn sm" onclick="PF.predict(' + x.id + ',this)">Run inference</button><div id=pfpred class=small style="margin-top:8px"></div>') +
      sec('Drift', drift) + sec('Versions <span class="small muted">' + (cls ? 'held-out F1' : 'held-out MAE') + '</span>', vers + d.versions.map(function (v) { return '<div class=small><a href="#models/' + v.id + '">v' + v.version + ' ' + e(v.architecture) + '</a> · ' + e(v.status) + ' · ' + agoText(v.created_at) + '</div>'; }).join('')) +
      '</div></div>';
  }
  async function predict(id, btn) {
    var f = {}; document.querySelectorAll('#pfplay [data-k]').forEach(function (x) { if (x.value !== '') f[x.dataset.k] = x.type === 'number' ? +x.value : x.value; });
    btn.disabled = true;
    try { var r = await post('/api/ops/models/' + id + '/predict', { features: f }); $('pfpred').innerHTML = '<span class=mono>' + e(JSON.stringify(r)) + '</span>'; }
    catch (x) { $('pfpred').innerHTML = '<span class=err>' + e(x.message) + '</span>'; }
    btn.disabled = false;
  }
  async function train(task, btn) {
    var ind = window.WS || ((await j('/api/ops/workspaces')).workspaces.filter(function (w) { return w.connected; })[0] || {}).key;
    btn.disabled = true; btn.textContent = 'Training…';
    try { var r = await post('/api/ops/models/train', { industry: ind, task: task }); alert(r.why); route(); } catch (x) { alert(x.message); btn.disabled = false; btn.textContent = 'Train now'; }
  }

  // ══ Workflows ════════════════════════════════════════════════════════════════════════════════════════════
  var WFMODE = 'current';
  async function workflows() {
    var r = await j(Q('/api/ops/workflows'));
    var body = r.workflows.map(function (w) {
      var byKey = {}; w.steps.forEach(function (s) { byKey[s.key] = s; });
      var main = [], branch = [];
      w.steps.forEach(function (s) { (s.exception ? branch : main).push(s); });
      var node = function (s) {
        var ivs = WFMODE === 'optimized' ? s.interventions : [];
        return '<div class="pf-wn ' + (s.bottleneck ? 'bn' : '') + (s.exception ? ' ex' : '') + '"><div class=dep>' + e(s.department || '') + '</div><b>' + e(s.label) + '</b>' +
          '<div class=st><span>' + s.reached.toLocaleString() + ' cases</span><span>' + pct(s.share) + '</span></div>' +
          '<div class=st><span>' + (s.median_h != null ? 'median ' + hours(s.median_h) : (s.after ? 'no timing' : 'entry')) + '</span>' + (s.p90_h != null ? '<span>p90 ' + hours(s.p90_h) + '</span>' : '') + '</div>' +
          (s.issues ? '<div class="small warn">' + s.issues + ' problem' + (s.issues > 1 ? 's' : '') + ' found here</div>' : '') + (s.bottleneck ? '<div class="small err">slowest step</div>' : '') + (s.decision ? '<div class="small muted">decision point</div>' : '') +
          ivs.map(function (iv) { return '<div class="pf-iv ' + (iv.kind) + ' ' + (iv.status === 'active' || iv.status === 'production' ? 'live' : '') + '">' + (iv.kind === 'model' ? 'Model' : 'Agent') + ': ' + e(iv.name) + '<span>' + e(iv.status) + (iv.actions_done ? ' · ' + iv.actions_done + ' actions' : '') + (iv.human_approval ? ' · human approval' : '') + '</span></div>'; }).join('') + '</div>';
      };
      var flow = '<div class=pf-flow>' + main.map(node).join('<span class=arr>→</span>') + '</div>' + (branch.length ? '<div class=pf-branch><span class="small muted">exception path from “' + e((byKey[branch[0].after] || {}).label || '') + '”</span>' + branch.map(node).join('') + '</div>' : '');
      var meas = w.measured.length ? w.measured.map(function (x) { return '<div class=pf-dec><b>' + e(x.intervention) + '</b> at ' + e(x.step) + ' · since ' + dt(x.since) + '<div class="small muted">' + e(x.result) + '</div></div>'; }).join('') : '<div class="small muted">No intervention has run yet, so there is no before and after to compare.</div>';
      return sec(e(w.label) + ' <span class="small muted">' + w.cases.toLocaleString() + ' ' + e(w.anchor.replace(/_/g, ' ')) + 's reconstructed from the records</span> ' + syn(w.synthetic), '<div class=panel style="padding:16px">' + flow + '</div>' + '<h4>Measured changes</h4>' + meas);
    }).join('');
    return header('Workflows', 'How work actually moves through the organization, reconstructed from event timestamps: steps, departments, cycle times, exceptions and bottlenecks, and where Althais has added intelligence.', '') +
      '<div class=toolbar><div class=seg><button class="' + (WFMODE === 'current' ? 'on' : '') + '" onclick="PF.wf(\'current\')">Current workflow</button><button class="' + (WFMODE === 'optimized' ? 'on' : '') + '" onclick="PF.wf(\'optimized\')">With Althais interventions</button></div></div>' +
      (body || empty('Connect a system to reconstruct its workflows.'));
  }
  function hours(h) { return h >= 48 ? (h / 24).toFixed(1) + ' d' : h >= 1 ? h.toFixed(1) + ' h' : Math.round(h * 60) + ' m'; }

  // ══ Impact ═══════════════════════════════════════════════════════════════════════════════════════════════
  async function impact() {
    var r = await j(Q('/api/ops/attribution')), s = r.summary, er = s.error_reduction;
    var rows = r.interventions.map(function (x) {
      return '<tr><td><b>' + e(x.label) + '</b><div class="small muted">' + e(x.problem) + '</div></td><td>' + e(x.department || '—') + '</td><td>' + e(x.status.replace(/_/g, ' ')) + '</td><td class=r>' + (x.records_targeted != null ? x.records_fixed + ' / ' + x.records_targeted : '—') + '</td>' +
        '<td class=r>' + money(x.estimated) + ' <span class="small muted">' + e(x.basis) + '</span></td><td class=r><b>' + money(x.verified_savings) + '</b></td><td class=small>' + e(x.attribution) + '</td></tr>';
    }).join('');
    return header('Impact', 'What Althais has actually changed, traced to the records and the intervention. Estimates, simulated systems and corrected records are never counted as realized.', '') +
      '<div class=pf-nums>' + num('Verified savings', money(s.verified_savings), 'from payment or cost records', '#impact', 'green') + num('Revenue recovered', money(s.verified_revenue_recovered), 'verified', '#impact', 'green') +
      num('Estimated opportunity', money(s.estimated_open), 'open problems, not realized', '#discovery') +
      num('Error reduction', er.share != null ? pct(er.share) : '—', er.targeted ? er.fixed + ' of ' + er.targeted + ' records fixed' + (er.simulated ? ' (simulated)' : '') : 'nothing executed yet', '#engineering') +
      num('Operating cost', '$' + s.costs.total_usd.toFixed(4), 'models + agents compute', '#models') + num('Net ROI', (s.net_roi_usd < 0 ? '−$' : '$') + Math.abs(s.net_roi_usd).toFixed(4), 'verified savings − costs', '#impact') + '</div>' +
      '<div class=pf-grid2b><div>' + sec('Opportunity found over time <span class="small muted">estimated dollars, by week discovered</span>', colchart(r.history.map(function (h) { return { label: h.week, value: h.estimated_found }; }), money, 'warn')) +
      sec('Intervention-level attribution', rows ? '<div class=panel><table class="tbl pf-t"><thead><tr><th>Intervention</th><th>Department</th><th>Status</th><th class=r>Records fixed</th><th class=r>Estimated</th><th class=r>Verified</th><th>Attribution</th></tr></thead><tbody>' + rows + '</tbody></table></div>' : empty('No interventions have run yet.')) + '</div><div>' +
      sec('By department', bars(r.departments.map(function (d) { return { label: d.department + ' (' + d.problems + ')', value: d.estimated }; }), { fmt: money, tone: 'warn' })) +
      sec('Not measured', '<p class=small>Labour hours saved: ' + e(s.labor_note) + '</p><p class=small>Costs: ' + e(s.costs.basis) + '.</p>') +
      sec('Counting rules', '<ul class=wf-ul>' + r.rules.map(function (x) { return '<li class=small>' + e(x) + '</li>'; }).join('') + '</ul>') + '</div></div>';
  }

  // ══ Integrations ═════════════════════════════════════════════════════════════════════════════════════════
  async function integrations() {
    var rr = await Promise.all([j(Q('/api/ops/integrations')), j('/api/ops/sensor').catch(function () { return null; })]), r = rr[0];
    var conns = r.connectors.map(function (c) {
      var hist = c.history.map(function (h) { return '<tr><td>' + dt(h.started_at) + '</td><td>' + e(h.status) + '</td><td class=r>+' + h.created + ' · ' + h.updated + ' changed' + (h.rejected ? ' · ' + h.rejected + ' rejected' : '') + '</td><td class="small err">' + e(h.error || '') + '</td></tr>'; }).join('');
      return '<details class="panel pf-conn"><summary><span class="pd ' + (c.health === 'ok' ? 'ok' : c.health === 'new' ? 'muted' : 'bad') + '"></span><b>' + e(c.name) + '</b>' + syn(c.synthetic) + '<span class=tag>' + e(c.kind) + '</span><span class=tag>' + e(r.industries[c.industry] || c.industry) + '</span><span class="small muted">' + e(c.permissions.join(' · ')) + '</span>' +
        (ME.role === 'admin' && c.kind !== 'webhook' && c.kind !== 'extension' ? '<button class="btn sm ghost" onclick="event.preventDefault();PF.sync(' + c.id + ',this)">Sync now</button>' : '') + '</summary>' +
        '<div class=pf-schema>' + c.schema.map(function (t) { return '<div><b class=mono>' + e(t.table) + '</b><span class="small muted">' + (t.rows != null ? t.rows + ' rows · ' : '') + t.mapped.length + ' of ' + t.columns.length + ' columns mapped' + (c.cursor_fields[t.table] ? ' · incremental on ' + e(c.cursor_fields[t.table]) : '') + '</span><div class=cols>' + t.columns.map(function (x) { return '<span class="' + (t.mapped.indexOf(x) >= 0 ? 'm' : '') + '">' + e(x) + '</span>'; }).join('') + '</div></div>'; }).join('') + '</div>' +
        (hist ? '<h4>Sync history</h4><table class="tbl pf-t"><tbody>' + hist + '</tbody></table>' : '') + '</details>';
    }).join('');
    var groups = {};
    r.catalog.filter(function (c) { return !/manufactur/i.test(c.group) || r.connectors.some(function (x) { return x.industry && x.industry !== 'healthcare'; }) || (window.WS && WS !== 'healthcare'); }).forEach(function (c) { (groups[c.group] = groups[c.group] || []).push(c); });
    var cat = Object.keys(groups).map(function (g) {
      return '<div class=pf-catg><h4>' + e(g) + '</h4>' + groups[g].map(function (c) {
        return '<div class="pf-cat ' + c.status + '"><b>' + e(c.name) + '</b><span class="tag ' + (c.status === 'available' ? 't-green' : 't-gray') + '">' + (c.status === 'available' ? 'supported' : 'planned') + '</span>' +
          '<div class="small muted">' + e(c.status === 'available' ? (c.auth + ' · ' + c.sync) : c.why) + '</div></div>';
      }).join('') + '</div>';
    }).join('');
    var form = ME.role === 'admin' ? sec('Connect a system', '<div class=panel style="padding:16px"><div class=row><select id=nkind onchange="PF.form()">' + r.catalog.filter(function (c) { return c.status === 'available'; }).map(function (c) { return '<option value="' + c.kind + '">' + e(c.name) + '</option>'; }).join('') +
      '</select><select id=nind>' + Object.keys(r.industries).map(function (k) { return '<option value="' + e(k) + '"' + (k === window.WS ? ' selected' : '') + '>' + e(r.industries[k]) + '</option>'; }).join('') + '</select><input id=nname placeholder="Name"></div><div class=row id=nform style="margin:12px 0"></div>' +
      '<div class=row><button class=btn onclick="PF.add(this)">Connect read-only</button><span class=small id=nmsg></span></div><p class="small muted">Every connection starts read-only. Writing back needs a write integration and an execution policy that allows it.</p></div>' +
      '<div class=row style="margin-top:10px">' + (r.connectors.some(function (c) { return c.kind === 'althais'; }) || (window.WS && window.WS !== 'healthcare') ? '' : '<button class="btn sm ghost" onclick="althais(this)">Connect this clinic\'s claims and payments</button>') + ((window.WS && window.WS !== 'healthcare') || !(ME.demo || r.connectors.some(function (c) { return c.kind === 'athenahealth'; })) ? '' : (function (a) { return '<button class="btn sm ghost" data-has="' + (a ? 1 : 0) + '" onclick="athena(this)">' + (a ? 'Sync athenahealth claims' : 'Connect athenahealth (read-only)') + '</button>'; })(r.connectors.some(function (c) { return c.kind === 'athenahealth'; }))) + ((window.WS && window.WS !== 'healthcare') || !(ME.demo || r.connectors.some(function (c) { return c.kind === 'oraclehealth'; })) ? '' : (function (o) { return '<button class="btn sm ghost" data-has="' + (o ? 1 : 0) + '" onclick="oracle(this)">' + (o ? 'Sync Oracle Health visits' : 'Connect Oracle Health (read-only)') + '</button>'; })(r.connectors.some(function (c) { return c.kind === 'oraclehealth'; }))) + (ME.demo ? '<button class="btn sm ghost" onclick="PF.demo(\'healthcare\',this)">Load SYNTHETIC healthcare demo</button><button class="btn sm ghost" onclick="PF.demo(\'aerospace\',this)">Load SYNTHETIC aerospace demo</button>' : '') + '</div>') : '';
    setTimeout(function () { if ($('nkind')) PF.form(); }, 0);
    return header('Integrations', 'The systems Althais reads, what it found in each schema, and how it syncs. Only connectors that are implemented are listed as supported.', '') +
      sec('Connected', conns || empty('Nothing connected yet.')) + opsAgents(rr[1]) + form +
      sec('Observe how work is done', '<div class=pf-cats><div class=pf-catg><div class="pf-cat available"><b>Browser extension</b><span class="tag t-green">supported</span><div class="small muted">Chrome and Edge. Employees enroll with consent; only approved applications are observed. <a href="#program">Watch your clinic</a> · <a href="/ops/observe/althais-observer.zip">Download</a></div></div>' +
        '<div class="pf-cat planned"><b>Desktop application</b><span class="tag t-gray">planned</span><div class="small muted">Windows and macOS, for work outside the browser. Not built yet.</div></div></div></div>') +
      sec('Catalog', '<div class=pf-cats>' + cat + '</div>');
  }
  // Ops Agents sensor (sensor_api.py): tokens it sends with. The raw token is shown once; Althais keeps only its hash.
  var OA_NEW = '';
  function opsAgents(r) {
    if (!r) return '';
    var rows = r.tokens.map(function (t) {
      var st = t.revoked_at ? '<span class="pill gray">revoked</span>' : t.online ? '<span class="pill green">online</span>' : '<span class="pill red">offline</span>';
      return '<tr><td><b>' + e(t.name) + '</b><div class="small muted">' + e(t.hostname ? t.hostname + (t.sensor_version ? ' · v' + t.sensor_version : '') : 'never connected') + '</div></td><td>' + st + '</td><td>' + dt(t.last_seen_at) + '</td><td>' + dt(t.created_at) + '<div class="small muted">' + e(t.created_by) + '</div></td>' +
        '<td class=r>' + (r.can_manage && !t.revoked_at ? '<button class="btn sm ghost" onclick="PF.revokeSensor(' + t.id + ',this)">Revoke</button>' : t.revoked_at ? '<span class="small muted">' + dt(t.revoked_at) + '</span>' : '') + '</td></tr>';
    }).join('');
    var shown = OA_NEW ? '<div class=pf-oa-new><b>Copy this token now.</b> Althais keeps only its hash and can’t show it again.<div class=row style="margin-top:8px"><input id=oatok readonly value="' + e(OA_NEW) + '" class=mono style="flex:1"><button class="btn sm" onclick="PF.copySensor(this)">Copy</button></div></div>' : '';
    OA_NEW = '';
    var make = r.can_manage ? '<div class=row style="margin-top:12px"><input id=oaname placeholder="Token name, e.g. Front desk Mac" style="width:260px"><button class="btn sm" onclick="PF.newSensor(this)">Create token</button></div>' : '';
    return sec('Ops Agents', '<div class=panel style="padding:16px"><div class=row><b>Ops Agents sensor</b>' + (r.online ? '<span class="pill green">online</span>' : r.connected ? '<span class="pill red">offline</span>' : '<span class="pill gray">not connected</span>') +
      '<span class="small muted">Sends events, issues and proposed actions here; its actions wait in Approvals. Anything that looks like patient data is refused.</span></div>' + shown +
      (rows ? '<table class="tbl pf-t" style="margin-top:12px"><thead><tr><th>Token</th><th>Status</th><th>Last seen</th><th>Created</th><th></th></tr></thead><tbody>' + rows + '</tbody></table>' : '<div class="small muted" style="margin-top:10px">No tokens yet.</div>') + make + '</div>');
  }
  var FORMS = { csv: '<input id=ftable placeholder="table name, e.g. encounters"><input type=file id=ffile accept=".csv,text/csv">',
    excel: '<input type=file id=ffile accept=".xlsx">', webhook: '<span class="small muted">A signing secret is made and shown once.</span>',
    rest: '<input id=furl placeholder="https://api.example.com" style="width:240px"><input id=fep placeholder=\'{"table":"/path"}\'><input id=ftok placeholder="token env var">',
    database: '<input id=fenv placeholder="connection string env var"><input id=ftabs placeholder=\'{"table":["col"]}\' style="width:240px">' };
  async function addConn(btn) {
    var k = $('nkind').value, b = { kind: k, industry: $('nind').value, name: $('nname').value || k, config: {} };
    btn.disabled = true;
    try {
      if (k === 'csv') { var f = $('ffile').files[0]; if (!f) throw new Error('Choose a CSV file.'); b.config = { tables: {} }; b.config.tables[$('ftable').value || 'records'] = await f.text(); }
      if (k === 'excel') { var x = $('ffile').files[0]; if (!x) throw new Error('Choose an .xlsx file.'); var buf = new Uint8Array(await x.arrayBuffer()), s = ''; for (var i = 0; i < buf.length; i++) s += String.fromCharCode(buf[i]); b.config = { workbook_b64: btoa(s) }; }
      if (k === 'rest') b.config = { base_url: $('furl').value, endpoints: JSON.parse($('fep').value || '{}'), token_env: $('ftok').value };
      if (k === 'database') b.config = { url_env: $('fenv').value, tables: JSON.parse($('ftabs').value || '{}') };
      var r = await post('/api/ops/connectors', b);
      if (r.webhook) prompt('Webhook URL and secret (copy now; the secret is not shown again):', r.webhook.url + '  secret: ' + r.webhook.secret);
      route();
    } catch (x) { $('nmsg').innerHTML = '<span class=err>' + e(x.message) + '</span>'; btn.disabled = false; }
  }

  // ══ Governance ═══════════════════════════════════════════════════════════════════════════════════════════
  async function governance() {
    var r = await j(Q('/api/ops/governance')), p = r.policy, ed = r.can_edit, ws = window.WS;
    var w = ws ? p.workspaces[ws] : null;
    var cur = ws ? (w.mode || 'inherit') : p.mode;
    var MODES = [['observe', 'Read-only', 'Discover and investigate. Nothing is developed or changed.'], ['supervised', 'Supervised execution', 'Develop, validate and deploy by itself; changes to connected systems wait for approval. Internal low-risk actions run.'],
      ['autonomous', 'Policy-authorized autonomous', 'Validated actions run inside the grants below; anything outside them waits for a person.']];
    var modes = (ws ? [['inherit', 'Inherit organization', 'Use the organization’s mode (' + p.mode + ').']] : []).concat(MODES).map(function (m) {
      return '<label class="pf-mode ' + (cur === m[0] ? 'on' : '') + '"><input type=radio name=gmode value="' + m[0] + '"' + (cur === m[0] ? ' checked' : '') + (ed ? '' : ' disabled') + '><b>' + m[1] + '</b><span class=small>' + m[2] + '</span></label>';
    }).join('');
    var acts = p.actions.map(function (a) {
      var g = a.grant, cap = a.ceiling === 'supervised';
      return '<tr data-k="' + e(a.key) + '"><td><b>' + e(a.label) + '</b><div class="small muted">' + e(a.description) + '</div></td><td class=mono>' + e(a.permission) + '</td><td><span class="tag ' + (a.risk === 'low' ? 't-green' : a.risk === 'medium' ? 't-orange' : 't-red') + '">' + e(a.risk) + '</span>' + (a.external ? ' <span class=tag>external</span>' : ' <span class=tag>internal</span>') + (a.reversible ? '' : ' <span class="tag t-red">irreversible</span>') + '</td>' +
        '<td>' + (cap ? '<span class=small>always needs a person</span>' : '<input type=checkbox class=g-on' + (g.allowed ? ' checked' : '') + (ed ? '' : ' disabled') + '> preauthorized') + '</td>' +
        '<td class=r>' + (cap ? '—' : '<input type=number min=0 data-f=max_per_day value="' + g.max_per_day + '"' + (ed ? '' : ' disabled') + ' style="width:70px">') + '</td><td class=r>' + (cap ? '—' : '<input type=number min=0 data-f=max_dollars value="' + g.max_dollars + '"' + (ed ? '' : ' disabled') + ' style="width:90px">') + '</td></tr>';
    }).join('');
    var stopOrg = p.paused, stopWs = ws && w.paused;
    var audit = r.audit.map(function (x) { return '<tr><td>' + dt(x.at) + '</td><td>' + e(x.actor) + '</td><td class=mono>' + e(x.action) + '</td><td class=small>' + e(x.detail) + '</td><td class=mono>' + e(x.model || '') + '</td></tr>'; }).join('');
    var rm = r.model_requirements;
    return header('Permissions and safety', 'What agents may do without asking' + (window.WS && (window.WSLIST || []).filter(function (w) { return w.connected; }).length > 1 ? ' in ' + e(wsName()) : '') + '. Only an admin can change this, and every change is logged.', '') +
      '<div class="pf-stop ' + (stopOrg || stopWs ? 'on' : '') + '"><div><b>Emergency stop</b><span class=small>' + (stopOrg ? 'ON for the whole organization: nothing executes.' : stopWs ? 'ON for this workspace.' : 'Off.') + '</span></div>' +
      (ed ? '<button class="btn ' + (stopOrg ? '' : 'danger') + '" onclick="PF.stop(' + (!stopOrg) + ',\'\',this)">' + (stopOrg ? 'Resume organization' : 'Stop the whole organization') + '</button>' + (ws ? '<button class="btn ghost" onclick="PF.stop(' + (!stopWs) + ',\'' + e(ws) + '\',this)">' + (stopWs ? 'Resume ' : 'Stop ') + e(wsName()) + '</button>' : '') : '') + '</div>' +
      sec('Execution mode' + (ws ? ' · ' + e(wsName()) : ' · organization'), '<div class=pf-modes>' + modes + '</div>') +
      sec('Action permissions and approval thresholds', p.actions.length ? '<div class=panel><table class="tbl pf-t wf-perm"><thead><tr><th>Action</th><th>Permission</th><th>Risk class</th><th>Authorization</th><th class=r>Max / day</th><th class=r>Max $ / action</th></tr></thead><tbody>' + acts + '</tbody></table></div>' : empty('Pick a workspace to set its action permissions.')) +
      (ed ? '<div class=row style="margin:12px 0 0"><button class=btn onclick="PF.save(this)">Save policy</button><span class="small muted">Policy v' + p.version + ' · last changed by ' + e(p.updated_by) + '</span></div>' : '') +
      '<div class=pf-grid2b><div>' + sec('Model deployment requirements', kv([['Minimum precision', rm.min_precision], ['Minimum F1', rm.min_f1], ['Must beat incumbent by', rm.margin + ' F1'], ['Precision regression allowed', rm.regression_tolerance], ['Held-out records', rm.min_test + '+'], ['Forecast MAE reduction', Math.round(rm.forecast_gain * 100) + '%']])) +
      sec('Boundaries the engine can’t cross', '<ul class=wf-ul>' + r.boundaries.map(function (b) { return '<li class=small>' + e(b) + '</li>'; }).join('') + '</ul>') + '</div><div>' +
      sec('Roles', r.roles.map(function (x) { return '<div class=pf-dec><b>' + e(x.role) + '</b><div class=small>' + e(x.can) + '</div></div>'; }).join('')) + '</div></div>' +
      sec('Audit log <span class="small muted">hash-chained; newest first</span>', audit ? '<div class=panel><table class="tbl pf-t"><thead><tr><th>When</th><th>Who</th><th>Event</th><th>Detail</th><th>Model</th></tr></thead><tbody>' + audit + '</tbody></table></div>' : empty('No events yet.'));
  }
  async function savePolicy(btn) {
    var mode = (document.querySelector('input[name=gmode]:checked') || {}).value, grants = {};
    document.querySelectorAll('.wf-perm tr[data-k]').forEach(function (tr) {
      var on = tr.querySelector('.g-on'); if (!on) return;
      grants[tr.dataset.k] = { allowed: on.checked, max_per_day: +tr.querySelector('[data-f=max_per_day]').value || 0, max_dollars: +tr.querySelector('[data-f=max_dollars]').value || 0 };
    });
    btn.disabled = true;
    try { await j('/api/ops/policy', { method: 'PUT', body: JSON.stringify({ mode: mode, grants: grants, workspace: window.WS || null }) }); route(); } catch (x) { alert(x.message); btn.disabled = false; }
  }
  async function stop(on, ws, btn) {
    if (on && !confirm('Stop all execution ' + (ws ? 'in this workspace' : 'in the organization') + ' now? Nothing executes until an admin resumes.')) return;
    btn.disabled = true;
    try { await j('/api/ops/policy', { method: 'PUT', body: JSON.stringify({ paused: on, workspace: ws || null }) }); route(); } catch (x) { alert(x.message); btn.disabled = false; }
  }

  window.PF = {
    command: command, discovery: discovery, engineering: engineering, models: models, workflows: workflows, impact: impact, integrations: integrations, governance: governance,
    hl: hl, predict: predict, train: train, save: savePolicy, stop: stop,
    dfilter: function (s, l) { DSTATE = s; DLIFE = l; route(); },
    wf: function (m) { WFMODE = m; route(); },
    form: function () { $('nform').innerHTML = FORMS[$('nkind').value] || ''; },
    add: addConn,
    newSensor: async function (b) { b.disabled = true; try { var x = await post('/api/ops/sensor/tokens', { name: ($('oaname').value || '').trim() || 'Ops Agents' }); OA_NEW = x.token; route(); } catch (x) { alert(x.message); b.disabled = false; } },
    revokeSensor: async function (id, b) { if (!confirm('Revoke this token? The sensor using it stops being accepted immediately.')) return; b.disabled = true; try { await post('/api/ops/sensor/tokens/' + id + '/revoke'); route(); } catch (x) { alert(x.message); b.disabled = false; } },
    copySensor: function (b) { var i = $('oatok'); i.select(); (navigator.clipboard ? navigator.clipboard.writeText(i.value) : Promise.reject()).then(function () { b.textContent = 'Copied'; }, function () { document.execCommand('copy'); b.textContent = 'Copied'; }); },
    sync: async function (id, b) { b.disabled = true; try { await post('/api/ops/connectors/' + id + '/sync'); route(); } catch (x) { alert(x.message); b.disabled = false; } },
    demo: async function (ind, b) { b.disabled = true; b.textContent = 'Loading…'; try { await post('/api/ops/demo/' + ind); await loadWS(); route(); } catch (x) { alert(x.message); b.disabled = false; } }
  };
})();
