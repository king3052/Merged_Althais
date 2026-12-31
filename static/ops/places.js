/* Environments, Datasets and Network (its Map tab is drawn from the same records). They share the frame in tabs.js (OpsTabs.kit): figures, a table that fills the page, and the picked
   row's details. Everything comes from the server's records; what nobody recorded is left out or shown as "—". Styles: tabs.css, tp-. */
(function () {
  'use strict';
  var K; function kit() { return K = K || OpsTabs.kit; }
  var state = function (s) { return '<span class="tp-p dt ' + s[1] + '">' + e(s[0]) + '</span>'; }, sum = function (o) { return Object.keys(o || {}).reduce(function (a, k) { return a + o[k]; }, 0); }, pad = function (n) { return String(n).padStart(4, '0'); };

  // ══ Environments ═════════════════════════════════════════════════════════════════════════════════════════
  var EN = { rows: [], sel: 'office', q: '', t: '' }, EI = { Office: 'box', 'Connected system': 'data', Sensor: 'web', Training: 'cube' }, ET = { Office: 'wait', 'Connected system': 'blue', Sensor: '', Training: 'pur' };
  async function environments() {
    kit(); var none = function () { return null; };
    var r = await Promise.all([j('/api/program/home'), j('/api/ops/integrations').catch(none), j('/api/ops/sensor').catch(none), OpsList.engine().catch(none)]), w = r[0].watching, E = r[3], s = r[2], R = [], add = function (id, name, sub, type, st, d, kv, acts) { R.push({ id: id, name: name, sub: sub, type: type, st: st, d: d, kv: kv, acts: acts }); };
    add('office', 'Your office', 'The screens your staff agreed to have watched', 'Office', w.on ? ['Watching', 'on'] : w.status === 'paused' ? ['Paused', 'wait'] : w.status === 'complete' ? ['Finished', 'on'] : ['Not started', ''], w.progress ? 'Day ' + w.progress.day + ' of ' + w.progress.of + ', ' + K.n0(w.steps) + ' steps' : 'Setup takes about ten minutes',
      [['People taking part', w.joined == null ? '' : K.n0(w.joined)], ['Steps recorded', K.n0(w.steps || 0)], ['Records', 'Kind of screen and timing'], ['Never records', 'Names, typing or pictures']], ADMIN ? [[w.on || w.status === 'complete' ? 'Open' : 'Start setup', '#program']] : []);
    ((r[1] || {}).connectors || []).forEach(function (c) { var h = c.history && c.history[0]; add('c' + c.id, c.name, c.kind + (c.synthetic ? ', made-up data' : ''), 'Connected system', c.health === 'ok' ? ['Connected', 'on'] : c.health === 'new' ? ['Not read yet', 'wait'] : ['Needs attention', 'bad'], K.plural(c.schema.length, 'table'),
      [['Tables', c.schema.length], ['Last read', h ? K.at(h.finished_at || h.started_at) : 'Never'], ['Problem', h && h.error ? e(h.error) : ''], ['Access', 'Read-only']], [['Open', '#integrations']]); });
    if (s) add('sensor', 'Ops Agents sensor', 'Sends events and proposed actions', 'Sensor', s.online ? ['Online', 'on'] : s.connected ? ['Offline', 'bad'] : ['Not connected', ''], K.plural(s.tokens.length, 'token'), [['Tokens', s.tokens.length], ['Last heard from', s.last_heartbeat_at ? K.at(s.last_heartbeat_at) : 'Never'], ['Actions', 'Wait for a person']], [[s.connected ? 'Open' : 'Connect', '#integrations']]);
    if (E) {
      var done = E.runs.filter(function (x) { return x.status === 'done'; }).length, going = E.runs.filter(function (x) { return x.status === 'running'; }).length, on = E.models.filter(function (m) { return m.active; }).length;
      add('server', 'This server', 'Where models train and answer', 'Training', E.ready ? ['Not ready', 'bad'] : ['Ready', 'on'], E.ready || K.plural(E.runs.length, 'training') , [['Trainings finished', done], ['Training now', going], ['Live models', on], ['Spent this month', '$' + Number(E.month_spent || 0).toFixed(2)]], [['See trainings', '#runs'], ['Settings', '/models/engine']]);
      add('cloud', E.cloud.name ? 'GPU cloud: ' + E.cloud.name : 'GPU cloud', 'For models too big for this server', 'Training', E.cloud.blocked ? ['Off', ''] : ['Ready', 'on'], E.cloud.blocked || E.cloud.gpu || '', [['Machine', e(E.cloud.gpu || 'None picked')], ['Key', E.cloud.key_set ? 'Saved' : 'Not added'], ['Note', e(E.cloud.blocked || '')]], [['Set up', '/models/engine']]);
    }
    EN.rows = R; if (!R.some(function (x) { return x.id === EN.sel; })) EN.sel = R[0].id;
    return K.frame('Environments', 'Where Althais works: your office, the systems it reads, and the machines that train models.', K.lnk('Connect a system', '#integrations', 'or', 'plus'), '<div id=en class=tp-grow>' + enBody() + '</div>');
  }
  function enList() {
    var R = EN.rows.filter(function (r) { return (!EN.t || r.type === EN.t) && K.has(EN.q, r.name + ' ' + r.sub + ' ' + r.type + ' ' + r.st[0] + ' ' + r.d); });
    return K.rows(['Environment', 'Type', 'Status', 'Details'], R.map(function (r) { return { id: r.id, c: [K.name(EI[r.type], ET[r.type], r.name, r.sub, 'OpsPlaces.enPick', r.id), r.type, state(r.st), '<span class=muted>' + e(r.d) + '</span>'] }; }), EN.sel, 'OpsPlaces.enPick', 'Nothing matches.');
  }
  function enPanel() { var r = EN.rows.filter(function (x) { return x.id === EN.sel; })[0]; return K.panel(r && { icon: EI[r.type], tone: ET[r.type], title: r.name, sub: r.type, state: state(r.st), about: r.sub + '.', kv: r.kv, acts: r.acts.map(function (a, i) { return K.lnk(a[0], a[1], i ? 'ghost' : 'or'); }).join('') }); }
  function enBody() {
    var n = function (f) { return EN.rows.filter(f).length; }, T = ['Office', 'Connected system', 'Sensor', 'Training'], bad = n(function (r) { return r.st[1] === 'bad'; });
    return K.strip([['box', EN.rows.length, 'Environments'], ['ok', n(function (r) { return r.st[1] === 'on'; }), 'Working', 'g'], ['warn', bad, 'Need attention', bad ? 'b' : ''], ['plus', n(function (r) { return !r.st[1]; }), 'Not set up']]) + K.tabs([['', 'All (' + EN.rows.length + ')']].concat(T.map(function (t) { return [t, { Office: 'Office', 'Connected system': 'Connected systems', Sensor: 'Sensors', Training: 'Training machines' }[t]]; })), EN.t, 'OpsPlaces.enTab') +
      K.split('<div class=tp-fl>' + K.find('en-q', 'Search environments…', EN.q, 'OpsPlaces.enFind') + '</div><div id=en-l class=tp-grow>' + enList() + '</div>', enPanel());
  }

  // ══ Datasets ═════════════════════════════════════════════════════════════════════════════════════════════
  var DS = { E: null, t: 'data', sel: '', q: '' }, KIND = { classification: 'Sorts text', extraction: 'Pulls out fields', generation: 'Writes text' };
  function bar(c) { var n = c.train + c.val + c.test; return n ? '<span class=tp-split title="' + K.n0(c.train) + ' to learn from, ' + K.n0(c.val) + ' to tune, ' + K.n0(c.test) + ' to test"><i style="flex:' + c.train + '"></i><i style="flex:' + c.val + '"></i><i style="flex:' + c.test + '"></i></span>' : '<span class=muted>Not split yet</span>'; }
  function versions(w) { return DS.E.datasets.filter(function (d) { return d.workload_id === w; }).sort(function (a, b) { return b.id - a.id; }); }
  async function datasets() {
    kit(); DS.E = await OpsList.engine(); var W = DS.E.workloads; if (DS.t === 'data' && !W.some(function (w) { return 'w' + w.id === DS.sel; })) DS.sel = W[0] ? 'w' + W[0].id : '';
    return K.frame('Datasets', 'The examples your models learn from. Every training keeps its own version, so a result can be traced to its data.', K.lnk('Add data', '#modelengine', 'or', 'plus'), '<div id=ds class=tp-grow>' + dsBody() + '</div>');
  }
  function run(id) { return !id ? '—' : DS.E.S[id] ? '<a class=tp-a href="#run/' + id + '">run_' + pad(id) + '</a>' : 'run_' + pad(id); }
  function dsList() {
    var E = DS.E, nm = function (w) { return E.W[w] ? E.W[w].name : 'Deleted'; }, add = '<b>No data yet</b>Attach a file of examples with the right answers and Althais trains a model on it.<br><br>' + K.lnk('Add data', '#modelengine', 'or', 'plus'), q = function (R) { return R.filter(function (r) { return K.has(DS.q, r.t); }); };
    if (DS.t === 'files') return K.rows(['File', 'Rows', 'Kept', 'Added by', 'Added'], q(E.sources.map(function (s) { return { id: 'f' + s.id, t: s.name + ' ' + s.by, c: [K.name('doc', 'blue', s.name, 'Added by your team', 'OpsPlaces.dsPick', 'f' + s.id), K.n0(s.counts.rows || 0), K.n0(s.counts.kept || 0), e(s.by), K.at(s.created_at)] }; })), DS.sel, 'OpsPlaces.dsPick', DS.q ? 'Nothing matches.' : add);
    if (DS.t === 'ver') return K.rows(['Version', 'Learn, tune, test', 'Examples', 'Set aside', 'Used by', 'Created'], q(E.datasets.slice().sort(function (a, b) { return b.id - a.id; }).map(function (d) { var c = d.counts, v = String(d.version).slice(0, 7); return { id: 'v' + d.id, t: v + ' ' + nm(d.workload_id), c: [K.name('layers', 'pur', nm(d.workload_id), 'Version ' + v, 'OpsPlaces.dsPick', 'v' + d.id), bar(c), K.n0(c.train + c.val + c.test), K.n0(sum(c.set_aside)), run(d.run_id), K.at(d.created_at)] }; })), DS.sel, 'OpsPlaces.dsPick', DS.q ? 'Nothing matches.' : '<b>No versions yet</b>A version is saved each time a model trains.');
    return K.rows(['Dataset', 'Learn, tune, test', 'Examples', 'Checked by a person', 'Versions', 'Last trained'], q(E.workloads.map(function (w) { var v = versions(w.id); return { id: 'w' + w.id, t: w.name + ' ' + w.kind, c: [K.name('data', 'wait', w.name, KIND[w.kind] || w.kind, 'OpsPlaces.dsPick', 'w' + w.id), v[0] ? bar(v[0].counts) : '<span class=muted>Not trained yet</span>', K.n0(w.examples || 0), K.n0(w.checked || 0), v.length, v[0] ? K.at(v[0].created_at) : '—'] }; })), DS.sel, 'OpsPlaces.dsPick', DS.q ? 'Nothing matches.' : add);
  }
  function split3(c) { var L = [['Learn', c.train], ['Tune', c.val], ['Test', c.test]]; return '<h3>How it is split</h3>' + bar(c) + '<div class=tp-key>' + L.map(function (x) { return '<span><i></i>' + x[0] + ' <b>' + K.n0(x[1]) + '</b></span>'; }).join('') + '</div><p class="small muted">Test examples are never used to learn.</p>'; }
  function aside(c) { var k = Object.keys(c.set_aside || {}).filter(function (x) { return c.set_aside[x]; }), dup = c.near_duplicates_dropped; return k.length || dup ? '<h3>Left out</h3><dl class=tp-kv>' + (dup ? '<dt>Duplicates</dt><dd>' + K.n0(dup) + '</dd>' : '') + k.map(function (x) { return '<dt>' + e(x) + '</dt><dd>' + K.n0(c.set_aside[x]) + '</dd>'; }).join('') + '</dl>' : ''; }
  function dsPanel() {
    var E = DS.E, k = DS.sel[0], id = +DS.sel.slice(1), find = function (a) { return a.filter(function (x) { return x.id === id; })[0]; }, x;
    if (k === 'f' && (x = find(E.sources))) return K.panel({ icon: 'doc', tone: 'blue', title: x.name, sub: 'File', kv: [['Rows', K.n0(x.counts.rows || 0)], ['Kept', K.n0(x.counts.kept || 0)], ['Added by', e(x.by)], ['Added', K.at(x.created_at)]], acts: K.lnk('Manage files', '/models/engine') });
    if (k === 'v' && (x = find(E.datasets))) return K.panel({ icon: 'layers', tone: 'pur', title: (E.W[x.workload_id] || { name: 'Deleted' }).name, sub: 'Version ' + String(x.version).slice(0, 7), kv: [['Created', K.at(x.created_at)], ['Used by', run(x.run_id)], ['Answers from', e(x.counts.answers || '')]], html: split3(x.counts) + aside(x.counts), acts: E.S[x.run_id] ? K.lnk('See the training', '#run/' + x.run_id, 'or') : '' });
    if (k !== 'w' || !(x = find(E.workloads))) return K.panel();
    var v = versions(x.id), M = E.models.filter(function (m) { return m.workload_id === x.id; }), live = M.filter(function (m) { return m.active; })[0];
    return K.panel({ icon: 'data', tone: 'wait', title: x.name, sub: KIND[x.kind] || x.kind, state: live ? state(['Its model is live', 'on']) : M.length ? state(['Trained, not live', 'wait']) : state(['Not trained yet', '']), kv: [['Examples', K.n0(x.examples || 0)], ['Checked', K.n0(x.checked || 0) + ' by a person'], ['Next', e(x.next || '')]],
      html: (v[0] ? split3(v[0].counts) + aside(v[0].counts) + '<h3>Versions</h3><div class=tp-vs>' + v.slice(0, 5).map(function (d) { return '<div><code>' + e(String(d.version).slice(0, 7)) + '</code><span>' + run(d.run_id) + '</span><time>' + agoText(d.created_at) + '</time></div>'; }).join('') + '</div>' : '') + ((x.known || []).length ? '<h3>Answers it learns</h3><div class=tp-tags>' + x.known.slice(0, 14).map(function (t) { return '<span>' + e(t) + '</span>'; }).join('') + (x.known.length > 14 ? '<span>+' + (x.known.length - 14) + '</span>' : '') + '</div>' : ''), acts: K.lnk('Train on it', '#modelengine', 'or') });
  }
  function dsBody() {
    var E = DS.E, ex = E.workloads.reduce(function (a, w) { return a + (w.examples || 0); }, 0);
    return K.strip([['data', E.workloads.length, 'Datasets'], ['list', K.n0(ex), 'Examples'], ['ok', K.n0(E.workloads.reduce(function (a, w) { return a + (w.checked || 0); }, 0)), 'Checked by a person', 'g'], ['layers', E.datasets.length, 'Versions kept'], ['doc', E.sources.length, 'Files']]) + K.tabs([['data', 'Datasets (' + E.workloads.length + ')'], ['ver', 'Versions (' + E.datasets.length + ')'], ['files', 'Files (' + E.sources.length + ')']], DS.t, 'OpsPlaces.dsTab') +
      K.split('<div class=tp-fl>' + K.find('ds-q', 'Search datasets…', DS.q, 'OpsPlaces.dsFind') + '<span class=tp-sp></span>' + K.btn('CSV', 'OpsPlaces.dsCsv()', 'ghost', 'down') + '</div><div id=ds-l class=tp-grow>' + dsList() + '</div>', dsPanel());
  }

  // ══ Network ══════════════════════════════════════════════════════════════════════════════════════════════
  var NW = { d: null, sel: '', q: '', live: false }, COL = ['Systems and files', 'Datasets', 'Agents and models', 'Who gets the result'];
  var NI = { System: ['plug', ''], File: ['doc', 'blue'], Dataset: ['data', 'wait'], Agent: ['play', ''], Model: ['cube', 'pur'], People: ['ask', 'on'], Programs: ['web', 'on'] };
  var NV = { t: 'con', q: '', c: '', h: 720, p: null, ops: null, aq: '' };
  async function network() {
    kit(); var none = function () { return null; };
    var r = await Promise.all([j('/api/ops/network'), K.cnLoad(), j('/api/ops/pulse?hours=' + NV.h), j('/api/ops/operations?hours=720').catch(none)]); NW.d = r[0]; NV.p = r[2]; NV.ops = r[3];
    if (!NW.d.nodes.some(function (n) { return n.id === NW.sel; })) NW.sel = '';
    return K.frame('Network', 'Connect your software and systems to run operations across your organization.', K.lnk('API keys', '#inference', 'ghost', 'key') + (ADMIN ? K.lnk('Add connection', '#integrations', 'or', 'plus') : ''), '<div id=nw class="tp-grow nv">' + nvBody() + '</div>');
  }
  function nvBody() {
    var bar = K.tabs([['con', 'Connections'], ['act', 'Actions'], ['log', 'Activity'], ['acc', 'Access'], ['map', 'Map']], NV.t, 'OpsPlaces.nvTab');
    if (NV.t === 'map') return bar + nwBody();
    var t = { con: ['Connections', K.CN.rows.length, 'Search connections…'], act: ['Actions', NW.d.actions.length, 'Search actions…'], log: ['Activity', logs().length, 'Search activity…'] }[NV.t];
    var list = t ? '<div class=tp-ch><h2>' + t[0] + ' (' + (NV.t === 'log' && t[1] >= 300 ? 'latest ' : '') + K.n0(t[1]) + ')</h2><div>' + K.find('nv-q', t[2], NV.q, 'OpsPlaces.nvFind') + (NV.t === 'con' ? '<select class=nv-s aria-label="Type" onchange="OpsPlaces.nvType(this.value)">' + K.opt('', NV.c, 'All types') + K.CN.rows.map(function (r) { return r.cat; }).filter(function (c, i, a) { return a.indexOf(c) === i; }).sort().map(function (c) { return K.opt(c, NV.c); }).join('') + '</select>' : '') + '</div></div><div id=nv-l class=tp-grow>' + nvList() + '</div>' : access();
    return bar + '<div class=tp-sp2><section class="tp-c tp-fill">' + list + '</section><aside class=nv-side>' + usage() + quick() + recent() + '</aside></div>';
  }
  function logs() { return ((NV.ops || {}).executions || []).filter(function (r) { return r.kind !== 'System'; }); }
  var none = function (t) { return NV.q || NV.c ? 'Nothing matches.' : t; };
  function nvList() {
    if (NV.t === 'act') return K.table(['Name', 'Where', 'Approval', 'Last 30 days'], NW.d.actions.filter(function (a) { return K.has(NV.q, a.name + ' ' + a.about + ' ' + a.system); }).map(function (a) { return ['<span class=tp-n><span class="tp-ic ' + (a.external ? '' : 'blue') + '">' + K.svg(K.P[a.external ? 'plug' : 'doc'], 17) + '</span><span><b title="' + e(a.name) + '">' + e(a.name) + '</b><small title="' + e(a.about) + '">' + e(a.about) + '</small></span></span>', e(a.system), !a.ready ? K.pill('Test systems only', '') : a.always ? K.pill('A person, every time', 'wait') : K.pill('Follows your safety setting', 'blue'), K.plural(a.runs, 'run')]; }), none('No actions yet.'));
    if (NV.t === 'log') return K.table(['What ran', 'By', 'Status', 'Finished'], logs().filter(function (r) { return K.has(NV.q, [r.name, r.sub, r.by, r.error, r.kind].join(' ')); }).map(function (r) { return ['<span class=tp-n><span><b>' + e(r.name) + '</b><small title="' + e(r.error || r.sub) + '">' + e(r.error || r.sub || r.kind) + '</small></span></span>', e(r.by || r.kind), K.st(r.status), K.at(r.ended || r.at)]; }), none('<b>Nothing ran in the last 30 days</b>Agent runs, trainings and syncs show here when they finish.'));
    var R = K.CN.rows.filter(function (r) { return (!NV.c || r.cat === NV.c) && K.has(NV.q, [r.name, r.cat, r.note, r.st].join(' ')); }), o = ['Connected', 'Needs attention', 'Not read yet', 'Not connected', 'Not built yet'];
    R = R.slice().sort(function (a, b) { return o.indexOf(a.st) - o.indexOf(b.st); });
    return K.table(['Name', 'Type', 'Status', 'Last sync', ''], R.map(function (r) { return ['<span class=tp-n><span class=tp-ic>' + K.svg(K.P[K.CI[r.cat] || 'plug'], 17) + '</span><span><b title="' + e(r.err || r.note) + '">' + e(r.name) + '</b></span></span>', e(r.cat), K.cnState(r.st), K.at(r.sync), r.menu.length ? K.dots(r.menu) : '']; }), none('Nothing connected yet.'));
  }
  function usage() {
    var p = NV.p, top = Math.max.apply(null, p.points.map(function (x) { return x.actions; }).concat(1)), ch = p.change.actions, day = NV.h > 24;
    return '<section class="tp-c nv-u" id=nv-u><div class=tp-ch><h2>Network usage</h2><select class=nv-s aria-label="Time range" onchange="OpsPlaces.nvRange(this.value)">' + ['24', '168', '720'].map(function (h) { return K.opt(h, String(NV.h), K.LONG[h]); }).join('') + '</select></div><div class=nv-n><div><b>' + K.n0(p.actions) + '</b><span title="Finished agent runs, trainings, syncs and questions a model answered">Actions</span></div>' + (ch == null ? '' : '<i class="' + (ch >= 0 ? 'g' : 'b') + '" title="Compared with the same length of time before">' + (ch >= 0 ? '↗ +' : '↘ ') + K.n0(ch) + '%</i>') + '</div>' +
      '<div class=nv-b role=img aria-label="Actions over time, ' + K.n0(p.actions) + ' in all">' + p.points.map(function (x) { var d = new Date(x.at); return '<span title="' + (day ? d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })) + ': ' + K.plural(x.actions, 'action') + '"><i style="height:' + (x.actions ? Math.max(5, x.actions / top * 100) : 0) + '%"></i></span>'; }).join('') + '</div></section>';
  }
  function quick() {
    return '<section class="tp-c nv-q"><h2>Quick access</h2><a href="#inference"><code>&lt;/&gt;</code><span><b>API</b><small>Call your models from code</small></span>' + K.svg(K.P.go, 15) + '</a><div>' + K.svg(K.P.layers, 18) + '<span><b>MCP</b><small>For outside agents</small></span>' + K.pill('Not built yet', '') + '</div></section>';
  }
  function recent() {
    var A = NV.p.activity.slice(0, 6);
    return '<section class="tp-c nv-r"><div class=tp-ch><h2>Recent activity</h2><button class=tp-more onclick="OpsPlaces.nvTab(\'log\')">View all' + K.svg(K.P.go, 14) + '</button></div>' + (A.length ? '<div class=nv-a>' + A.map(function (x) { return '<a href="' + e(x.href || '#operations') + '"><i class="' + ({ done: 'on', failed: 'bad', handed: 'wait' }[x.status] || '') + '"></i><span title="' + e(x.event + ' · ' + x.detail) + '"><b>' + e(x.event) + '</b>' + (x.detail ? ' — ' + e(x.detail) : '') + '</span><time>' + agoText(x.at) + '</time></a>'; }).join('') + '</div>' : '<div class=tp-none>Nothing yet.</div>') + '</section>';
  }
  function access() {
    var g = K.CN.gov, E = K.CN.engine, s = K.CN.sensor, keys = ((E || {}).keys || []).filter(function (k) { return !k.revoked; }), M = { observe: ['Read-only', 'Althais reads and investigates. It changes nothing.'], supervised: ['Supervised', 'Changes to connected systems wait for a person.'], autonomous: ['Policy-authorized', 'Changes inside the limits an admin set can run; the rest wait for a person.'] }, m = g && (M[g.policy.mode] || [g.policy.mode, '']);
    var row = function (n, sub, kind, at_, href) { return ['<span class=tp-n><span class=tp-ic>' + K.svg(K.P.key, 17) + '</span><span><b>' + e(n) + '</b><small>' + e(sub) + '</small></span></span>', kind, at_ ? K.at(at_) : 'Never', '<a class=tp-a href="' + href + '">Manage</a>']; };
    var R = keys.map(function (k) { return row(k.name, k.prefix + '…', 'API key', k.last_used_at, '#inference'); }).concat(((s || {}).tokens || []).map(function (t) { return row(t.label || t.name || 'Sensor token', 'Sends events and proposed actions', 'Sensor token', t.last_seen_at, '#integrations'); }));
    return '<div class=tp-ch><h2>Access</h2>' + K.more('#governance', 'Permissions and safety') + '</div><div class="tp-w nv-ac">' + (g ? '<div class=tp-pad><h3>What agents may do</h3><p><b>' + e(m[0]) + (g.policy.paused ? ', and everything is stopped' : '') + '.</b> ' + m[1] + '</p><ul>' + g.boundaries.map(function (b) { return '<li>' + e(b) + '</li>'; }).join('') + '</ul></div>' : '') + '<div class=tp-pad><h3>Keys that can reach Althais (' + R.length + ')</h3></div>' + (R.length ? K.table(['Name', 'Kind', 'Last used', ''], R, '') : '<p class="muted tp-pad">No keys yet. ' + '<a class=tp-a href="#inference">Make an API key</a></p>') + '</div>';
  }
  // the activity card shows the rows that fit
  function trim() { var c = document.querySelector('.nv-r'); if (!c) return; var A = [].slice.call(c.querySelectorAll('.nv-a a')); A.forEach(function (x) { x.hidden = false; }); if (K.one()) while (A.length > 1 && c.scrollHeight > c.clientHeight) A.pop().hidden = true; }
  function nvDraw() { K.put('nw', nvBody()); draw(); }
  function nwBody() {
    var N = NW.d.nodes, L = NW.d.links, n = function (k) { return N.filter(function (x) { return k.indexOf(x.kind) >= 0; }).length; }, on = L.filter(function (l) { return l.live; }).length;
    return K.strip([['plug', n(['System', 'File']), 'Systems and files'], ['data', n(['Dataset']), 'Datasets'], ['play', n(['Agent']), 'Agents'], ['cube', n(['Model']), 'Models'], ['flow', on + ' of ' + L.length, 'Links working', 'g']]) +
      K.split('<div class=tp-fl>' + K.find('nw-q', 'Find a part…', NW.q, 'OpsPlaces.nwFind') + '<label class=tp-ck><input type=checkbox' + (NW.live ? ' checked' : '') + ' onchange="OpsPlaces.nwLive(this.checked)"> Only what is working</label><span class=tp-sp></span><span class=tp-lgd><i></i>Working <i class=off></i>Not connected</span></div><div class="tp-net tp-w" id=nw-c></div>', nwPanel());
  }
  function near(id) { return NW.d.links.filter(function (l) { return l.a === id || l.b === id; }); }
  function nwPanel() {
    var x = NW.d.nodes.filter(function (n) { return n.id === NW.sel; })[0], by = {}; NW.d.nodes.forEach(function (n) { by[n.id] = n; });
    if (!x) { var off = NW.d.links.filter(function (l) { return !l.live; }), miss = NW.d.nodes.filter(function (n) { return !n.live; }); return K.panel({ icon: 'flow', title: 'The whole network', sub: K.plural(NW.d.nodes.length, 'part') + ', ' + K.plural(NW.d.links.length, 'link'), about: 'Pick any part to see what it is connected to. Thicker lines carried more.', html: miss.length ? '<h3>Not working yet (' + miss.length + ')</h3><div class=tp-nb>' + miss.slice(0, 9).map(function (n) { return nb(n, n.status); }).join('') + '</div>' : off.length ? '' : '<p class=muted>Every part is working.</p>' }); }
    var L = near(x.id), list = function (t, R) { return R.length ? '<h3>' + t + ' (' + R.length + ')</h3><div class=tp-nb>' + R.map(function (r) { return nb(r[0], r[1].n != null ? K.n0(r[1].n) + ' ' + r[1].unit : r[1].live ? 'Working' : 'Not connected'); }).join('') + '</div>' : ''; };
    return K.panel({ icon: NI[x.kind][0], tone: NI[x.kind][1], title: x.name, sub: x.kind, state: state([x.status, x.live ? 'on' : '']), about: x.sub, kv: x.facts.map(function (f) { return [e(f[0]), /^\d{4}-\d\d-\d\dT/.test(f[1]) ? K.at(f[1]) : e(f[1])]; }),
      html: list('Gets from', L.filter(function (l) { return l.b === x.id; }).map(function (l) { return [by[l.a], l]; })) + list('Gives to', L.filter(function (l) { return l.a === x.id; }).map(function (l) { return [by[l.b], l]; })), acts: (x.href ? K.lnk('Open', x.href, 'or') : '') + K.btn('Show all', "OpsPlaces.nwPick('')") });
  }
  function nb(n, t) { return '<button onclick="OpsPlaces.nwPick(\'' + e(n.id) + '\')">' + K.svg(K.P[NI[n.kind][0]], 15) + '<span>' + e(n.name) + '</span><small>' + e(t) + '</small></button>'; }
  function draw() {
    trim(); var box = $('nw-c'); if (!box) return;
    var N = NW.d.nodes.filter(function (n) { return !NW.live || n.live; }), ids = {}; N.forEach(function (n) { ids[n.id] = n; });
    var L = NW.d.links.filter(function (l) { return ids[l.a] && ids[l.b] && (!NW.live || l.live); }), cols = [0, 1, 2, 3].map(function (c) { return N.filter(function (n) { return n.col === c; }); }), used = cols.map(function (c, i) { return c.length ? i : -1; }).filter(function (i) { return i >= 0; });
    if (!N.length) { box.innerHTML = '<div class=tp-none>Nothing is working yet.</div>'; return; }
    // order each column by where its neighbours are, so lines cross less
    var pos = {}, place = function () { cols.forEach(function (c) { c.forEach(function (n, i) { pos[n.id] = (i + .5) / c.length; }); }); }; place();
    for (var k = 0; k < 6; k++) { cols.forEach(function (c) { var key = {}; c.forEach(function (n) { var m = L.filter(function (l) { return l.a === n.id || l.b === n.id; }).map(function (l) { return pos[l.a === n.id ? l.b : l.a]; }); key[n.id] = m.length ? m.reduce(function (a, b) { return a + b; }, 0) / m.length : pos[n.id]; }); c.sort(function (a, b) { return key[a.id] - key[b.id]; }); }); place(); }
    var W = K.one() ? box.clientWidth : 760, slim = W < 640, most = Math.max.apply(null, cols.map(function (c) { return c.length; })), top = 38, H = Math.max(box.clientHeight, top + most * 40 + 8, 300), row = Math.min(76, (H - top - 8) / most), h = Math.min(54, row - 8), small = h < 42, cw = W / used.length, w = Math.min(230, cw - (slim ? 24 : 42)), at = {};
    used.forEach(function (c, i) { var x = used.length < 2 ? (W - w) / 2 : (slim ? 8 : 16) + i * (W - (slim ? 16 : 32) - w) / (used.length - 1), n = cols[c].length, gap = Math.min((H - top - 8) / n, 96); cols[c].forEach(function (q, m) { at[q.id] = { x: x, y: top + (H - top - 8 - n * gap) / 2 + m * gap + (gap - h) / 2, w: w }; }); });
    var tied = {}; if (NW.sel) { tied[NW.sel] = 1; near(NW.sel).forEach(function (l) { tied[l.a] = tied[l.b] = 1; }); }
    var dim = function (n) { return NW.q ? !K.has(NW.q, n.name + ' ' + n.kind + ' ' + n.sub) : NW.sel && !tied[n.id]; };
    box.innerHTML = '<div class="tp-nt' + (slim ? ' slim' : '') + '" style="width:' + W + 'px;height:' + H + 'px"><svg width=' + W + ' height=' + H + ' aria-hidden=true>' + L.map(function (l) { var a = at[l.a], b = at[l.b], x1 = a.x + a.w, y1 = a.y + h / 2, x2 = b.x, y2 = b.y + h / 2, m = (x1 + x2) / 2, hot = NW.sel && (l.a === NW.sel || l.b === NW.sel);
      return '<path class="' + (l.live ? 'on' : 'off') + (hot ? ' hot' : NW.sel || NW.q ? ' dim' : '') + '" stroke-width="' + (1.3 + (l.n ? Math.min(3, Math.log10(l.n + 1)) * .9 : 0)).toFixed(1) + '" d="M' + x1 + ' ' + y1 + 'C' + m + ' ' + y1 + ' ' + m + ' ' + y2 + ' ' + x2 + ' ' + y2 + '"/>'; }).join('') + '</svg>' +
      used.map(function (c) { return '<h3 style="left:' + at[cols[c][0].id].x + 'px;width:' + w + 'px">' + COL[c] + '</h3>'; }).join('') + N.map(function (n) { var p = at[n.id], i = NI[n.kind];
        return '<button class="tp-nn' + (n.id === NW.sel ? ' sel' : '') + (dim(n) ? ' dim' : '') + (n.live ? '' : ' off') + (small ? ' sm' : '') + '" style="left:' + p.x + 'px;top:' + p.y + 'px;width:' + w + 'px;height:' + h + 'px" title="' + e(n.name + ' · ' + n.status) + '" aria-pressed=' + (n.id === NW.sel) + ' onclick="OpsPlaces.nwPick(\'' + e(n.id) + '\')"><span class="tp-ic ' + i[1] + '">' + K.svg(K.P[i[0]], 15) + '</span><span><b>' + e(n.name) + '</b>' + (h < 52 ? '' : '<small>' + e(n.sub || n.status) + '</small>') + '</span><i class="' + (n.live ? 'on' : '') + '"></i></button>'; }).join('') + '</div>';
  }
  var slow; window.addEventListener('resize', function () { clearTimeout(slow); slow = setTimeout(draw, 90); });

  window.OpsPlaces = {
    environments: environments, enTab: function (t) { EN.t = t; K.put('en', enBody()); }, enFind: function (v) { EN.q = v; K.put('en-l', enList()); }, enPick: function (id) { EN.sel = id; K.put('en-l', enList()); K.show(enPanel()); },
    datasets: datasets, dsTab: function (t) { DS.t = t; var E = DS.E, x = t === 'data' ? E.workloads[0] : t === 'ver' ? E.datasets.slice().sort(function (a, b) { return b.id - a.id; })[0] : E.sources[0]; DS.sel = x ? { data: 'w', ver: 'v', files: 'f' }[t] + x.id : ''; K.put('ds', dsBody()); }, dsFind: function (v) { DS.q = v; K.put('ds-l', dsList()); }, dsPick: function (id) { DS.sel = id; K.put('ds-l', dsList()); K.show(dsPanel()); },
    dsCsv: function () { K.csv('datasets.csv', [['Dataset', 'Version', 'Learn', 'Tune', 'Test', 'Set aside', 'Created']].concat(DS.E.datasets.map(function (d) { var c = d.counts; return [(DS.E.W[d.workload_id] || { name: 'Deleted' }).name, d.version, c.train, c.val, c.test, sum(c.set_aside), d.created_at]; }))); },
    network: network, draw: draw, nvTab: function (t) { NV.t = t; NV.q = NV.c = ''; nvDraw(); }, nvFind: function (v) { NV.q = v; K.put('nv-l', nvList()); }, nvType: function (v) { NV.c = v; K.put('nv-l', nvList()); }, nvRange: async function (h) { NV.h = +h; try { NV.p = await j('/api/ops/pulse?hours=' + h); } catch (x) { alert(x.message); return; } if ($('nv-u')) { $('nv-u').outerHTML = usage(); trim(); } }, nwFind: function (v) { NW.q = v; draw(); }, nwLive: function (v) { NW.live = v; if (NW.sel && v && !NW.d.nodes.some(function (n) { return n.id === NW.sel && n.live; })) { NW.sel = ''; K.show(nwPanel()); } draw(); }, nwPick: function (id) { NW.sel = NW.sel === id ? '' : id; draw(); if (NW.sel || K.one()) K.show(nwPanel()); else if ($('lb-d').open) $('lb-d').close(); }
  };
})();
