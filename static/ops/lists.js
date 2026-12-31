/* The menu's table pages: Agents (for staff), Apps, Inference, Training, Evals and Reports, and one training on its own page.
   Each turns what the server already has into the shape dash.js draws (OpsDash.page), so every tab has the same search, chart, columns,
   filter, sort and pages. Numbers come from the records; a missing one is shown as missing.
   Uses the shell's helpers: $, e, j, ME, ADMIN, STAFF, TITLES, HIDDEN, and ORB for the agents' live status. */
(function () {
  'use strict';
  var pc = function (v) { return (v * 100).toFixed(1) + '%'; }, f3 = function (v) { return Number(v).toFixed(3); }, n0 = function (v) { return Number(v).toLocaleString(undefined, { maximumFractionDigits: 2 }); };
  var at = function (v) { return new Date(v).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }); };
  var took = function (s) { return s < 90 ? n0(Math.round(s * 10) / 10) + 's' : Math.floor(s / 60) + 'm ' + Math.round(s % 60) + 's'; };
  var ms = function (v) { return n0(v) + ' ms'; }, pad = function (n) { return String(n).padStart(4, '0'); };
  var pill = function (p) { return '<span class="ds-st ' + p[1] + '">' + e(p[0]) + '</span>'; };
  var link = function (h, t) { return '<a class="btn ghost" href="' + h + '">' + t + '</a>'; };
  var RUN = { done: ['Succeeded', 'on'], running: ['Running', 'wait'], queued: ['Queued', 'wait'], failed: ['Failed', 'bad'], cancelled: ['Stopped', ''] };
  var trained = '<br><a class="btn sm" style="margin-top:14px" href="#modelengine">Train a model</a>';
  function by(a) { var o = {}; a.forEach(function (x) { o[x.id] = x; }); return o; }
  function row(id, name, sub, c, more) { return Object.assign({ id: String(id), name: name, sub: sub, c: c, k: 'a', text: '' }, more || {}); }
  async function engine() { var r = await Promise.all([j('/api/engine/state'), j('/api/engine/studio').catch(function () { return { sessions: [] }; })]); r[0].W = by(r[0].workloads); r[0].M = by(r[0].models); r[0].S = {}; r[1].sessions.forEach(function (s) { s.runs.forEach(function (x) { r[0].S[x.id] = s.id; var q = r[0].runs.filter(function (z) { return z.id === x.id; })[0]; if (q && r[0].W[q.workload_id]) r[0].W[q.workload_id].name = s.title; }); }); return r[0]; }
  function name(E, w) { return E.W[w] ? E.W[w].name : 'Deleted'; }
  // one column of numbers per measure, drawn by run or by version
  function measures(rows, ks) { var o = {}; ks.forEach(function (k) { if (rows.some(function (r) { return r.m[k[0]] != null; })) o[k[1]] = { l: k[1], s: [{ name: k[1], k: 'a', v: rows.map(function (r) { return r.m[k[0]] == null ? null : r.m[k[0]]; }) }] }; }); return o; }
  var SCORES = [['accuracy', 'Accuracy'], ['f1', 'F1'], ['precision', 'Precision'], ['recall', 'Recall'], ['coverage', 'Coverage']];

  var P = {
    training: async function () {
      var E = await engine(), rs = E.runs.slice().sort(function (a, b) { return b.id - a.id; }), best = {};
      E.models.forEach(function (m) { if (m.chosen || !best[m.run_id]) best[m.run_id] = m; });
      var asc = rs.filter(function (r) { return best[r.id]; }).reverse().map(function (r) { return { r: r, m: best[r.id].metrics }; }), live = rs.some(function (r) { return r.status === 'running' || r.status === 'queued'; });
      return { lead: 'Every model training, newest first. Open one to see it step by step.', live: live, act: link('#modelengine', 'New training'), first: 'Train ID', unit: 'Runs', by: 'run',
        meta: [['runs', n0(rs.length)], ['succeeded', n0(rs.filter(function (r) { return r.status === 'done'; }).length)], ['failed', n0(rs.filter(function (r) { return r.status === 'failed'; }).length)], ['live models', n0(E.models.filter(function (m) { return m.active; }).length)], ['spent this month', '$' + Number(E.month_spent || 0).toFixed(2)]],
        xs: asc.map(function (q) { return q.r.id; }), xl: function (i) { return 'run_' + pad(asc[i].r.id); }, tip: function (i) { return name(E, asc[i].r.workload_id); }, vf: f3, charts: measures(asc, SCORES),
        rows: rs.map(function (r) { var m = best[r.id], R = r.report || {}, d = R.dataset || {}; return row(r.id, 'run_' + pad(r.id), name(E, r.workload_id), { status: r.status, model: m ? m.what : null, acc: m && m.metrics.accuracy, f1: m && m.metrics.f1, ex: d.checked, dur: R.seconds, at: r.started_at || r.created_at, why: r.config && r.config.why }, { href: E.S[r.id] ? '#run/' + r.id : '/models/engine', task: name(E, r.workload_id), text: [r.error, r.outcome].join(' ') }); }),
        cols: [{ k: 'status', l: 'Status', f: function (v) { return pill(RUN[v] || [v, '']); } }, { k: 'model', l: 'Best model', f: e, none: 'none' }, { k: 'acc', l: 'Accuracy', f: f3, none: 'unscored' }, { k: 'f1', l: 'F1', f: f3, none: 'unscored' }, { k: 'ex', l: 'Examples', f: n0, r: 1, none: '—' }, { k: 'dur', l: 'Duration', f: took, r: 1, none: '—' }, { k: 'why', l: 'Why', f: e, none: '—' }, { k: 'at', l: 'Started', f: at, r: 1 }],
        groups: [['', 'Runs'], ['task', 'Model']], find: 'Search for text in runs', empty: ['Nothing has been trained yet', 'Give Althais examples with the right answers and it trains a model.' + trained] };
    },

    evals: async function () {
      var E = await engine(), ms_ = E.models.slice().sort(function (a, b) { return b.id - a.id; }), asc = ms_.slice().reverse().map(function (m) { return { x: m, m: m.metrics }; });
      return { lead: 'How each model did on examples it never saw, and the checks it must pass before it can go live.', first: 'Model', unit: 'Evals', by: 'model',
        meta: [['models', n0(ms_.length)], ['passed every check', n0(ms_.filter(function (m) { return m.gates.length && m.gates.every(function (g) { return g.ok; }); }).length)], ['accuracy to reach', pc(E.settings.target)], ['fewest test examples', n0(E.settings.min_test)]],
        xs: asc.map(function (q) { return q.x.id; }), xl: function (i) { return String(i + 1); }, tip: function (i) { return asc[i].x.public_id; }, vf: f3, charts: measures(asc, SCORES),
        rows: ms_.map(function (m) { var q = m.metrics, ok = m.gates.filter(function (g) { return g.ok; }).length; return row(m.id, m.public_id, m.what, { res: m.gates.length ? ok / m.gates.length : null, acc: q.accuracy, f1: q.f1, p: q.precision, r: q.recall, cov: q.coverage, ms: q.p50_ms, n: q.n }, { task: name(E, m.workload_id), k: m.active ? 'a' : 'z', live: m.active, gates: m.gates, m: q, text: name(E, m.workload_id) + (m.active ? ' live' : '') }); }),
        cols: [{ k: 'res', l: 'Checks', f: function (v, t) { return pill(v === 1 ? ['Passed', 'on'] : ['Failed', 'bad']) + '<small>' + t.gates.filter(function (g) { return g.ok; }).length + ' of ' + t.gates.length + '</small>'; }, none: 'not checked' }, { k: 'acc', l: 'Accuracy', f: f3, none: 'unscored', best: true }, { k: 'f1', l: 'F1', f: f3, none: 'unscored' }, { k: 'p', l: 'Precision', f: f3, none: 'unscored' }, { k: 'r', l: 'Recall', f: f3, none: 'unscored' }, { k: 'cov', l: 'Coverage', f: f3, none: 'unscored' }, { k: 'ms', l: 'Typical time', f: ms, r: 1, none: '—' }, { k: 'n', l: 'Tested on', f: n0, r: 1, none: '—' }],
        detail: function (t) { return '<table>' + t.gates.map(function (g) { return '<tr><td class=l>' + pill(g.ok ? ['Passed', 'on'] : ['Failed', 'bad']) + '</td><td class=l>' + e(g.name) + '</td><td class=l><span class=muted>' + e(g.detail) + '</span></td></tr>'; }).join('') + '</table>' + (t.m.ci95 ? '<p class="small muted">On new examples like these, expect between ' + pc(t.m.ci95[0]) + ' and ' + pc(t.m.ci95[1]) + ' right.</p>' : ''); },
        groups: [['', 'Models'], ['task', 'Task']], only: [['live', 'Live now']], find: 'Search for text in evals', empty: ['No evals yet', 'Every training ends with a test on examples the model never saw.' + trained] };
    },

    inference: async function () {
      var E = await engine(), on = E.models.filter(function (m) { return m.active; }), dep = E.deployments, keys = E.keys.filter(function (k) { return !k.revoked; });
      return { lead: 'Models your programs can call now.', act: link('/models/engine#play', 'Open the playground'), first: 'Model', unit: 'Deployments',
        meta: [['live models', n0(on.length)], ['API keys', n0(keys.length)], ['address', location.origin + '/api/engine/v1', 1]],
        rows: on.map(function (m) { var q = m.metrics, d = dep.filter(function (x) { return x.model_id === m.id && x.action === 'deploy'; })[0]; return row(m.id, m.public_id, name(E, m.workload_id), { st: 1, what: m.what, calls: ((E.W[m.workload_id] || {}).calls || []).reduce(function (a, c) { return a + c.n; }, 0), acc: q.accuracy, ms: q.p50_ms, p95: q.p95_ms, cost: q.cost == null ? null : q.cost * 1000, at: d ? d.at : null }, { text: m.what }); }),
        cols: [{ k: 'st', l: 'Status', f: function () { return pill(['Live', 'on']); } }, { k: 'what', l: 'Kind', f: e }, { k: 'calls', l: 'Calls', f: n0, r: 1 }, { k: 'acc', l: 'Accuracy', f: f3, none: 'unscored' }, { k: 'ms', l: 'Typical time', f: ms, r: 1, none: '—' }, { k: 'p95', l: 'Slowest 5%', f: ms, r: 1, none: '—' }, { k: 'cost', l: 'Per 1,000 calls', f: function (v) { return '$' + (v < .01 ? v.toFixed(4) : v.toFixed(2)); }, r: 1, none: '—' }, { k: 'at', l: 'Live since', f: at, r: 1, none: '—' }],
        detail: function (t) { return '<pre class=ds-log style="margin:0">' + e('curl ' + location.origin + '/api/engine/v1/chat/completions \\\n  -H "Authorization: Bearer $ALTHAIS_API_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d \'{"model": "' + t.name + '", "messages": [{"role": "user", "content": "Your text"}]}\'') + '</pre>'; },
        find: 'Search for text in deployments', empty: ['No model is live', 'A model that passes every check can be deployed from Models.' + trained],
        tabs: [['overview', 'Live now'], ['hist', 'History (' + dep.length + ')', function () { return dep.length ? OpsDash.table(['Model', 'Task', 'What happened', 'By', 'When'], dep.map(function (d) { return ['<b>' + e((E.M[d.model_id] || {}).public_id || 'Deleted') + '</b>', e(name(E, d.workload_id)), e({ deploy: 'Went live', undeploy: 'Taken out of use', rollback: 'Rolled back' }[d.action] || d.action), e(d.by || 'Althais'), at(d.at)]; })) : '<div class=empty>Nothing deployed yet.</div>'; }],
          ['keys', 'API keys (' + keys.length + ')', function () { return (keys.length ? OpsDash.table(['Key', 'Starts with', 'Made by', 'Last used'], keys.map(function (k) { return ['<b>' + e(k.name) + '</b>', '<code>' + e(k.prefix) + '</code>', e(k.by), k.last_used_at ? at(k.last_used_at) : 'never']; })) : '<div class=empty>No keys yet.</div>') + '<p><a class="btn ghost" href="/models/engine">Manage keys</a></p>'; }]] };
    },

    agents: async function () {
      var A = (await j('/api/agents/status')).agents, show = A.filter(function (a) { return !a.hidden; }), hid = A.length - show.length;
      return { lead: 'What each agent is doing right now' + (STAFF ? '.' : ', from its own records. Open one to see its work.'), first: 'Agent', unit: 'Agents',
        meta: [['agents', n0(show.length)], ['on', n0(show.filter(function (a) { return a.on; }).length)], ['working', n0(show.filter(function (a) { return a.state === 'working'; }).length)]].concat(hid ? [['billing agents', hid + ', once your clinic adds claim files']] : []),
        rows: show.map(function (a) { return row(a.key, a.name, '', { st: a.on ? 1 : 0, about: a.about }, { plain: true, icon: ORB.dot(a.key), href: a.where || null, text: a.text, on: a.on, group: a.on ? 'On' : 'Off' }); }),
        cols: [{ k: 'st', l: 'Status', f: function (v, t) { return ORB.text(t.id); } }, { k: 'about', l: 'What it does', f: e }], only: [['on', 'On']], groups: [['', 'Agents'], ['group', 'On or off']], find: 'Search for text in agents' };
    },

    apps: async function () {
      var A = {}; (await j('/api/agents/status').catch(function () { return { agents: [] }; })).agents.forEach(function (a) { A[a.key] = a; });
      var X = [['trials', 'Trial matching', 'Which patients may qualify for a trial or a medicine program. A person confirms every match.'], ['autofill', 'Autofill', 'Type a patient’s details once, and Althais fills them into your EHR, payer portals and spreadsheets.'], ['vbc', 'Value-based care', 'Conditions a note documents but the visit didn’t code. A coder accepts or rejects every one.'], ['taskmining', 'Task mining', 'The billing team’s own recorder, from before Watch your clinic.']].concat(ME.test_site ? [['start', 'Try the tools', 'A made-up clinic to click through. Nothing leaves this test site.']] : []);
      return { lead: 'The tools your staff can open and use.', first: 'App', unit: 'Apps', meta: [['apps', n0(X.length)]],
        rows: X.map(function (x) { return row(x[0], x[1], '', { st: A[x[0]] ? 1 : null, about: x[2] }, { plain: true, href: '#' + x[0], icon: A[x[0]] ? ORB.dot(x[0]) : '<span class=ds-ico>' + ico(x[0], 18) + '</span>', text: x[2] }); }),
        cols: [{ k: 'st', l: 'Status', f: function (v, t) { return ORB.text(t.id); }, none: 'Ready to use' }, { k: 'about', l: 'What it does', f: e }], find: 'Search for text in apps' };
    },

    reports: async function () {
      var H = await j('/api/program/home'), J = H.jobs, st = function (n, t) { return n ? [n + ' ' + t, 'wait'] : ['Nothing waiting', '']; };
      var X = [['findings', 'Findings', 'Where the clinic’s time goes, and what’s worth fixing.', st(H.findings_new, 'to look at'), H.findings], ['approvals', 'Approvals', 'Everything waiting for a yes or no.', st(H.approvals, 'waiting'), H.approvals], ['impact', 'Impact', 'What Althais changed, and what it was worth.', J.done ? [J.done + ' done', 'on'] : ['Nothing run yet', ''], null], ['workflows', 'Workflows', 'How work moves through your connected systems.', null, null], ['organization', 'Organization', 'What Althais knows about the clinic, and where it learned it.', null, null]];
      return { lead: 'What Althais found, what needs a decision, and what changed.', first: 'Report', unit: 'Reports', meta: [['findings', n0(H.findings)], ['to look at', n0(H.findings_new)], ['waiting for a yes', n0(H.approvals)], ['agent jobs done', n0(J.done)]],
        rows: X.map(function (x) { return row(x[0], x[1], '', { st: x[3], n: x[4], about: x[2] }, { plain: true, href: '#' + x[0], icon: '<span class=ds-ico>' + ico(x[0], 18) + '</span>', text: x[2] }); }),
        cols: [{ k: 'st', l: 'Status', f: pill, none: '—' }, { k: 'about', l: 'What’s in it', f: e }, { k: 'n', l: 'Items', f: n0, r: 1, none: '—' }], find: 'Search for text in reports' };
    }
  };
  async function show(k, key) { var d = await P[k](); return OpsDash.page(Object.assign({ id: 'page/' + k, title: TITLES[key || k] }, d)); }
  // Training opens on one run, the one picked in the top bar; every run is one click away (#runs)
  async function training() { return await OpsDash.load() ? OpsDash.html() : show('training'); }
  async function run(id) {
    var s = (await j('/api/engine/studio')).sessions, x = null; s.forEach(function (q) { q.runs.forEach(function (r) { if (r.id === +id) x = { id: r.id, sid: q.id, title: q.title, status: r.status }; }); });
    if (!x) throw new Error('That training isn’t here. It may have been deleted.');
    await OpsDash.run(x); return OpsDash.html();
  }
  window.OpsList = { engine: engine, show: show, run: run, training: training };
})();
