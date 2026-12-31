/* The Training dashboard. It shows one thing at a time, picked in the top bar: the clinic's watched work (GET /api/program/map) or one
   training run (GET /api/engine/studio/...). Either becomes the same shape, D, and everything below draws D: title, details, score,
   tabs, chart, table. All numbers are what was recorded; what wasn't is shown as missing, never filled in.
   Uses the shell's helpers: $, e, j, post, ago, route, ADMIN, STAFF. */
(function () {
  'use strict';
  var MINI = window.DASH_MINI, D = null, LIST = [], KEY = 'althais-training', timer, AT = null;
  var V = { tab: 'overview', big: '', metric: '', smooth: 30, fit: true, kind: 'line', sort: '', down: false, group: '', only: '', q: '', open: {}, hide: {}, scores: true, full: false, rows: 25, page: 1 };
  var svg = function (p, s) { return '<svg width=' + (s || 16) + ' height=' + (s || 16) + ' viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=1.8 stroke-linecap=round stroke-linejoin=round aria-hidden=true>' + p + '</svg>'; };
  var P = { look: '<circle cx=11 cy=11 r=6.5 /><path d="m20 20-4.2-4.2"/>', again: '<path d="M20 11a8 8 0 0 0-14.5-3.5L4 9M4 4v5h5M4 13a8 8 0 0 0 14.5 3.5L20 15M20 20v-5h-5"/>', down: '<path d="M12 4v11M7.5 11l4.5 4.5 4.5-4.5M4.5 16v2.5a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V16"/>',
    ask: '<path d="M10 5l1.6 4.4L16 11l-4.4 1.6L10 17l-1.6-4.4L4 11l4.4-1.6zM18 4v4M16 6h4M18 16v4M16 18h4"/>', line: '<path d="M4 4v16h16M7.5 14.5l4-4 3 2.5 5-6"/>', bars: '<path d="M5 20v-6M12 20V5M19 20v-10" stroke-width=3 />', area: '<path d="M3 20h18V15l-4-2-3-6-4 4-3 1-4 5z" fill=currentColor stroke=none />', chev: '<path d="m9 6 6 6-6 6"/>', dn: '<path d="m7 10 5 5 5-5"/>',
    folder: '<path d="M3.5 7a2 2 0 0 1 2-2h4l2 2.5h7a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>', pen: '<path d="M4 20l1-4L16.5 4.5a2.1 2.1 0 0 1 3 3L8 19z"/>', file: '<path d="M14 3.5H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8.5zM14 3.5v5h5M10.5 12.5 8.5 14.5l2 2M13.5 12.5l2 2-2 2"/>', data: '<ellipse cx=12 cy=6 rx=7.5 ry=2.8 /><path d="M4.5 6v12c0 1.5 3.4 2.8 7.5 2.8s7.5-1.3 7.5-2.8V6M4.5 12c0 1.5 3.4 2.8 7.5 2.8s7.5-1.3 7.5-2.8"/>', lock: '<rect x=5.5 y=10.5 width=13 height=9 rx=2 /><path d="M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5"/>',
    filt: '<path d="M4 7h16M7 12h10M10 17h4"/>', sort: '<path d="M8 5v14M4.5 15.5 8 19l3.5-3.5M16 19V5M12.5 8.5 16 5l3.5 3.5"/>', cols: '<rect x=4 y=5 width=16 height=14 rx=2 /><path d="M9.5 5v14M14.5 5v14"/>', fit: '<path d="M12 4v16M8.5 7.5 12 4l3.5 3.5M8.5 16.5 12 20l3.5-3.5"/>' };
  function num(n, d) { return Number(n || 0).toLocaleString(undefined, { maximumFractionDigits: d == null ? 1 : d }); }
  function f3(n) { return Number(n).toFixed(3); }
  function day(s, long) { var p = String(s).split('-'); return new Date(+p[0], +p[1] - 1, +p[2]).toLocaleDateString(undefined, long ? { weekday: 'long', month: 'short', day: 'numeric' } : { month: 'short', day: 'numeric' }); }
  function at(iso) { return iso ? new Date(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }) : '—'; }
  function took(s) { return s == null ? '—' : s < 60 ? num(s) + 's' : s < 3600 ? Math.floor(s / 60) + 'm ' + Math.round(s % 60) + 's' : Math.floor(s / 3600) + 'h ' + Math.round(s % 3600 / 60) + 'm'; }
  function slug(s) { return String(s).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, ''); }
  function mean(a) { return a.length ? a.reduce(function (x, y) { return x + y; }, 0) / a.length : null; }

  // ── one training run ──
  var SETTING = { algo: 'Algorithm', word_ngrams: 'Word run', chars: 'Letters', C: 'C', alpha: 'Alpha', balanced: 'Balanced' }, ALGO = { logreg: 'logistic', nb: 'bayes' };
  function short(what) { return /word/.test(what) ? 'words' : /embed/.test(what) ? 'embed' : /distil/.test(what) ? 'distill' : 'train'; }
  async function runData(x) {
    var got = await Promise.all([j('/api/engine/studio/' + x.sid), j('/api/engine/studio/' + x.sid + '/runs/' + x.id)]), s = got[0], r = s.runs[x.id], T = got[1].traces || {}, texts = got[1].texts || {};
    var R = r.report || {}, ds = R.dataset || {}, mods = Object.keys(s.models).map(function (k) { return s.models[k]; }).filter(function (m) { return m.run_id === x.id; });
    var tried = [].concat.apply([], (R.rounds || []).map(function (q) { return q.tried; })), keys = Object.keys(T);
    if (!keys.length && R.losses) Object.keys(R.losses).forEach(function (k) { var l = R.losses[k]; if (l.points && l.points.length) { T[k] = { steps: l.points, frames: [], what: l.what }; keys.push(k); } });
    var used = {}, runs = keys.map(function (k, i) {
      var t = T[k], what = t.what || (tried[i] || {}).what || (mods[i] || {}).what || 'model', n = short(what); used[n] = (used[n] || 0) + 1;
      return { key: k, t: t, what: what, tag: n + (used[n] > 1 ? used[n] : ''), k: 'abcd'[i] || 'z', tries: t.kind === 'tries' };
    });
    var tries = runs.length > 0 && runs.every(function (q) { return q.tries; }), rows = [], word = tries ? 'Score' : 'Loss', set = {};
    runs.forEach(function (q) {
      var best = null, fr = {}; (q.t.frames || []).forEach(function (f) { fr[f.step] = f; });
      (q.tries ? q.t.frames.map(function (f) { return [f.step, f.score]; }) : q.t.steps).forEach(function (p) {
        var f = fr[p[0]] || {}, ex = texts[q.t.val]; best = best == null ? p[1] : q.tries ? Math.max(best, p[1]) : Math.min(best, p[1]);
        var c = { v: p[1], best: best };
        if (q.tries) { Object.keys(f.params || {}).forEach(function (k) { if (SETTING[k]) { set[k] = 1; c['p_' + k] = f.params[k]; } }); if (f.probs && f.probs.length) { c.sure = f.probs[0][1]; if (ex) c.right = f.probs[0][0] === ex.y; } }
        else { if (f.moved && f.moved.length) c.moved = mean(f.moved); if (f.o != null && ex) c.right = f.o.trim() === ex.y.trim(); }
        rows.push({ id: q.key + '@' + p[0], step: p[0], name: q.tag + '@' + p[0], k: q.k, grp: q.what, sub: num((q.t.frames.length && ds.train) || ds.train || 0) + ' examples / ' + q.what, c: c, f: f, ex: ex, text: q.tag + '@' + p[0] + ' ' + q.what + ' ' + JSON.stringify(f.params || '') });
      });
    });
    rows.sort(function (a, b) { return a.step - b.step; });
    var xs = Array.from(new Set(rows.map(function (q) { return q.step; }))), by = {}; rows.forEach(function (q) { by[q.id] = q; });
    var ser = function (f) { return runs.map(function (q) { return { name: q.tag + ' ' + word.toLowerCase(), k: q.k, v: xs.map(function (s) { var z = by[q.key + '@' + s]; return z ? z.c[f] : null; }) }; }); };
    var cols = [{ k: 'v', l: tries ? 'Cross-val score' : 'Loss', f: f3, best: true }].concat(Object.keys(SETTING).filter(function (k) { return set[k]; }).map(function (k) {
      return { k: 'p_' + k, l: SETTING[k], f: function (v) { return typeof v === 'boolean' ? (v ? 'yes' : 'no') : typeof v === 'number' ? num(v, 3) : e(ALGO[v] || v); }, none: 'not used' }; }));
    if (tries && rows.some(function (q) { return q.c.sure != null; })) cols.push({ k: 'sure', l: 'Confidence', f: f3, none: 'not kept' });
    if (!tries && rows.some(function (q) { return q.c.moved != null; })) cols.push({ k: 'moved', l: 'Weights moved', f: function (v) { return num(v, 3) + '%'; }, none: 'not sampled' });
    if (rows.some(function (q) { return q.c.right != null; })) cols.push({ k: 'right', l: 'Example', f: function (v) { return v ? 'right' : 'wrong'; }, none: 'not sampled' });
    var m = mods.filter(function (q) { return q.active; })[0] || mods.filter(function (q) { return q.chosen; })[0] || mods[mods.length - 1], M = m ? m.metrics : {}, big = {};
    [['accuracy', 'Accuracy'], ['f1', 'F1'], ['precision', 'Precision'], ['recall', 'Recall'], ['coverage', 'Coverage'], ['covered_accuracy', 'CoveredAccuracy']].forEach(function (q) { if (M[q[0]] != null) big[q[1]] = M[q[0]]; });
    var live = r.status === 'running' || r.status === 'queued', cfg = r.config || {}, gates = m ? m.gates : [];
    var charts = {}; charts[word] = { l: tries ? 'Cross-val score' : 'Loss', s: ser('v') }; charts.Best = { l: tries ? 'Best score so far' : 'Lowest loss so far', s: ser('best') };
    var table = plainTable;
    var pct = function (v) { return v == null ? '<span class=muted>—</span>' : f3(v); };
    return { id: 'run/' + x.id, up: ['Training', '#runs'], name: slug(x.title) + '-' + String(x.id).padStart(2, '0'), wid: r.workload_id, title: x.title, pill: { done: ['Succeeded', 'on'], running: ['Running', 'wait'], queued: ['Queued', 'wait'], failed: ['Failed', 'bad'], cancelled: ['Stopped', ''] }[r.status] || [r.status, ''], live: live,
      lead: r.error || (live ? r.stage : m && m.active ? m.public_id + ' is the live model.' : r.outcome) || '', meta: [['train id', 'run_' + String(x.id).padStart(4, '0'), 1], ['examples', num((ds.train || 0) + (ds.val || 0) + (ds.test || 0)) + ' / ' + num(ds.checked)], ['steps', num(rows.length)], ['duration', took(R.seconds)], ['started', at(r.started_at || r.created_at)]].concat(m ? [['model', m.public_id, 1], ['deploy status', m.active ? ['Live', 'on'] : m.status === 'qualified' ? ['Ready', 'on'] : ['Not deployed', '']]] : []),
      links: (ds.version ? '<span>' + svg(P.file, 15) + 'Data version <code>' + e(String(ds.version).slice(0, 7)) + '</code>' + svg(P.lock, 13) + '</span>' : '') + '<span>' + svg(P.data, 15) + 'Dataset <a href="#datasets">' + e(slug(x.title)) + '-train</a></span>',
      big: big, bigf: f3, unit: 'Steps', xs: xs, xl: function (i) { return String(xs[i]); }, tip: function (i) { return 'Step ' + xs[i]; }, vf: f3, charts: charts, rows: rows, cols: cols, first: 'Step', bar: function () { return 100; }, barl: 'Status', groups: [['', 'Steps'], ['grp', 'Model']], only: runs.map(function (q) { return [q.k, q.tag]; }),
      find: 'Search for text in steps', detail: runDetail, empty: live ? ['Training has started', 'The first step will show up here.'] : ['No steps were kept for this run', 'Runs from before steps were recorded only kept their final score.'],
      tabs: [['overview', 'Overview'], ['adv', 'Advanced metrics', function () { return mods.length ? table(['Model', 'Accuracy', 'F1', 'Precision', 'Recall', 'Coverage', 'Typical time', 'Train time', 'Tested on'], mods.map(function (q) { var z = q.metrics; return ['<b>' + e(q.what) + '</b><small>' + e(q.public_id) + (q.active ? ' · live' : '') + '</small>', pct(z.accuracy), pct(z.f1), pct(z.precision), pct(z.recall), pct(z.coverage), z.p50_ms == null ? '—' : num(z.p50_ms, 2) + ' ms', took(z.train_seconds), num(z.n)]; })) : '<div class=empty>No model came out of this run.</div>'; }],
        ['logs', 'Logs', function () { return '<div class=ds-log>' + ((R.log || []).map(function (q) { return '<div><time>' + num(q.at).padStart(6) + 's</time>' + e(q.what) + '</div>'; }).join('') || 'Nothing logged.') + '</div>'; }],
        ['config', 'Config', function () { var o = [['Why', cfg.why], ['Target accuracy', cfg.target], ['Time limit', cfg.minutes && cfg.minutes + ' minutes'], ['Outside models allowed', cfg.external_ok ? 'yes' : 'no'], ['Cloud training allowed', cfg.cloud_ok ? 'yes' : 'no'], ['Training / validation / test rows', [ds.train, ds.val, ds.test].map(function (q) { return num(q); }).join(' / ')], ['Stopped because', R.stopped]].concat((cfg.start || []).map(function (q) { return [q.base || (q.kind === 'linear' ? 'Word patterns' : q.kind), [q.trials && q.trials + ' tries', q.seconds && 'up to ' + q.seconds + 's', q.license].filter(Boolean).join(' · ')]; })); return table(['Setting', 'Value'], o.filter(function (q) { return q[1] != null && q[1] !== ''; }).map(function (q) { return [e(q[0]), e(q[1])]; })); }],
        ['checks', 'Checks (' + gates.length + ')', function () { return gates.length ? table(['Check', 'Detail', 'Result'], gates.map(function (g) { return [e(g.name), e(g.detail), '<span class="pill ' + (g.ok ? 'green' : 'red') + '">' + (g.ok ? 'PASSED' : 'FAILED') + '</span>']; })) : '<div class=empty>No checks ran.</div>'; }]] };
  }
  // a table to read, with no controls
  function plainTable(h, rs) { return '<div class="ds-w' + (h.length < 4 ? ' words' : '') + '"><table><thead><tr>' + h.map(function (q, i) { return '<th class="' + (i ? '' : 'l') + '"><span>' + q + '</span></th>'; }).join('') + '</tr></thead><tbody>' + rs.map(function (q) { return '<tr>' + q.map(function (c, i) { return '<td class="' + (i ? '' : 'l') + '">' + c + '</td>'; }).join('') + '</tr>'; }).join('') + '</tbody></table></div>'; }
  function runDetail(r) {
    var f = r.f || {}, o = '';
    if (r.ex) o += '<div class=ds-ex><small>Example it was checked on</small><p>' + e(r.ex.i) + '</p><small>Right answer</small><p>' + e(r.ex.y) + '</p></div>';
    if (f.o != null) o += '<div class=ds-ex><small>What the model answered at this step</small><p>' + e(f.o || '(nothing)') + '</p></div>';
    if (f.probs && f.probs.length) o += '<div class=ds-ex><small>What it thought at this step</small>' + f.probs.map(function (p) { return '<div class=ds-pr><span>' + e(p[0]) + '</span><span class=ds-s><i style="width:' + Math.max(1, p[1] * 100) + '%"></i></span><b>' + f3(p[1]) + '</b></div>'; }).join('') + '</div>';
    if (f.words && f.words.length) o += '<div class=ds-ex><small>Words that counted most</small><div class=ds-p>' + f.words.map(function (w) { return '<span>' + e(w[0]) + '<small>' + num(w[1], 2) + '</small></span>'; }).join('') + '</div></div>';
    return o ? '<div class=ds-dt>' + o + '</div>' : '<span class=muted>Only the ' + (r.c.best != null && r.c.v > 1 ? 'loss' : 'score') + ' was kept for this step.</span>';
  }

  // ── the clinic's watched work ──
  function officeData(M, H) {
    var w = H.watching, ts = M.tasks || [], d = M.by_day || [], all = ts.reduce(function (a, t) { return a + t.hours_month; }, 0), stage = {}, big = {};
    (M.stages || []).forEach(function (s) { stage[s.id] = s.label; }); if (ts.length) big['Hours a month'] = all;
    (M.stages || []).forEach(function (s) { if (s.tasks) big[s.label] = ts.filter(function (t) { return t.stage === s.id; }).reduce(function (a, t) { return a + t.hours_month; }, 0); });
    var charts = {}, one = function (f) { return [{ name: 'All work', k: 'a', v: d.map(f) }]; };
    if (d.length) { charts.Hours = { l: 'Hours of work', s: one(function (q) { return q.hours; }).concat(ts.length ? [{ name: ts[0].name, k: 'b', v: d.map(function (q) { return q.tasks[0]; }) }] : []) }; charts.Work = { l: 'Pieces of work', s: one(function (q) { return q.runs; }) }; charts.Steps = { l: 'Steps watched', s: one(function (q) { return q.steps; }) };
      ts.slice(1).forEach(function (t, i) { charts[t.name] = { l: t.name + ', hours', s: one(function (q) { return q.hours; }).concat([{ name: t.name, k: 'b', v: d.map(function (q) { return q.tasks[i + 1]; }) }]) }; }); }
    var n1 = function (v) { return num(v); };
    return { id: 'office', up: ['Training', '#runs'], name: 'office-work', title: 'Office work', live: false, pill: w.on ? ['Watching', 'wait'] : w.status === 'paused' ? ['Paused', 'wait'] : w.status === 'complete' ? ['Finished', 'on'] : ['Not started', ''],
      lead: w.on && w.progress ? 'Althais is watching how the office works.' : 'What Althais sees when it watches how the office works.',
      meta: (w.progress ? [['day', w.progress.day + ' / ' + w.progress.of]] : []).concat([['steps', num(M.steps)], ['pieces of work', num(M.runs)], ['days', num(M.days)], ['people', num(M.people)], ['findings', num(H.findings)], ['approvals', num(H.approvals)]]),
      links: '<span>' + svg(P.data, 15) + 'Apps ' + (M.apps && M.apps.length ? '<a href="#program">' + e(M.apps.join(', ')) + '</a>' : '<a href="#program">none yet</a>') + '</span>',
      big: big, bigf: n1, unit: 'Tasks', xs: d.map(function (q) { return q.day; }), xl: function (i) { return day(d[i].day); }, tip: function (i) { return day(d[i].day, true); }, vf: function (v) { return num(v, 2); }, charts: charts, first: 'Task', groups: [['', 'Tasks'], ['grp', 'Stage'], ['role', 'Role']], only: [['found', 'With findings']],
      rows: ts.map(function (t, i) { return { id: t.key, step: i, name: t.name, k: 'a', plain: true, grp: stage[t.stage] || 'Other work', role: t.role, found: t.flags.length > 0, sub: num(t.runs) + ' times seen / ' + num(t.people) + ' people', text: [t.name, t.role, stage[t.stage]].concat(t.apps, t.path.map(function (p) { return p.screen; })).join(' '), share: t.hours_month / (all || 1) * 100,
        c: { runs: t.runs_month, min: t.median_min, h: t.hours_month, same: t.same_path, ways: t.ways, apps: t.apps.join(', '), found: t.flags.map(function (f) { return f.label; }).join(', ') || null }, t: t }; }),
      cols: [{ k: 'runs', l: 'Times a month', f: n1, r: 1 }, { k: 'min', l: 'Minutes each', f: n1, r: 1 }, { k: 'h', l: 'Hours a month', f: n1, r: 1 }, { k: 'same', l: 'Same way', f: f3, r: 1 }, { k: 'ways', l: 'Ways', f: n1, r: 1 }, { k: 'apps', l: 'Apps', f: e }, { k: 'found', l: 'Found', f: function (v) { return '<a href="#findings">' + e(v) + '</a>'; }, none: 'nothing' }],
      bar: function (r) { return r.share; }, barl: 'Share of hours', find: 'Search for text in tasks', detail: function (r) { return '<div class=ds-p>' + r.t.path.map(function (p) { return '<span>' + e(p.screen) + '<small>' + took(p.seconds) + '</small></span>'; }).join('→') + '</div>'; },
      empty: ['No work watched yet', 'The chart starts after Althais has watched a day of work.' + (H.setup && H.setup.can ? '<br><a class="btn sm" style="margin-top:14px" href="#program">Start setup</a>' : '')],
      tabs: [['overview', 'Overview'], ['#findings', 'Findings (' + (H.findings || 0) + ')'], ['#approvals', 'Approvals (' + (H.approvals || 0) + ')'], ['#employees', 'Agents'], ['#program', 'Config']] };
  }

  // ── what to show ──
  async function list() { if (STAFF) return []; try { var r = await j('/api/engine/studio'), o = []; r.sessions.forEach(function (s) { s.runs.forEach(function (q) { o.push({ id: q.id, sid: s.id, title: s.title, status: q.status }); }); }); LIST = o.sort(function (a, b) { return b.id - a.id; }); } catch (x) { LIST = []; } return LIST; }
  function saved() { try { return localStorage.getItem(KEY) || ''; } catch (x) { return ''; } }
  // What the Training page shows: what was picked in the top bar, else the newest run. False when there is nothing to show yet.
  function chosen() { var k = saved(); return k === 'office' ? { id: 'office', name: 'office-work' } : LIST.filter(function (q) { return 'run/' + q.id === k; })[0] || LIST.filter(function (q) { return q.status !== 'failed'; })[0] || LIST[0]; }
  async function load() {
    await list();
    var x = chosen(), old = D && D.id; if (!x) { AT = null; picker(); return false; }
    if (x.id === 'office') { var got = await Promise.all([j('/api/program/map').catch(function () { return {}; }), window.HOMEP || j('/api/program/home')]); D = officeData(got[0], got[1]); } else D = await runData(x);
    fresh(old); AT = null; picker(); return true;
  }
  // Another thing to show starts with its own metrics and no filters
  function fresh(old) {
    if (old !== D.id) Object.assign(V, { tab: 'overview', big: '', metric: '', sort: '', down: false, group: '', only: '', q: '', open: {}, hide: {}, page: 1 });
    if (!D.charts[V.metric]) V.metric = Object.keys(D.charts)[0] || ''; if (D.big[V.big] == null) V.big = Object.keys(D.big)[0] || '';
  }
  function runName(q) { return slug(q.title) + '-' + String(q.id).padStart(2, '0'); }
  function picker() {
    var b = $('tbpg'); if (!b) return; if (STAFF) { b.hidden = true; return; }
    var c = chosen(), now = AT || (D && !D.page ? D : c && c.title ? { id: 'run/' + c.id, name: runName(c) } : c) || { id: '', name: 'No runs yet' };
    b.innerHTML = '<button class=tb-pk id=tbpk aria-haspopup=true aria-expanded=false onclick="OpsDash.menu()">' + svg(P.folder, 15) + '<span>' + e(now.name) + '</span>' + svg(P.dn, 14) + '</button><code>' + (now.wid ? 'prj_' + String(now.wid).padStart(4, '0') : '') + '</code>' +
      '<div class="wsm tb-ls" id=tbls hidden>' + [{ k: 'office', n: 'office-work', s: 'How the office works' }].concat(LIST.map(function (q) { return { k: 'run/' + q.id, n: runName(q), s: 'Training run · ' + (q.status === 'done' ? 'succeeded' : q.status) }; })).map(function (q) { return '<button class="' + (now.id === q.k ? 'on' : '') + '" onclick="OpsDash.pick(\'' + q.k + '\')"><b>' + e(q.n) + '</b><span>' + e(q.s) + '</span></button>'; }).join('') + '<a href="#modelengine" onclick="OpsDash.menu(false)">Train a new model…</a></div>';
  }
  document.addEventListener('click', function (ev) { if (!ev.target.closest('#tbpg')) menu(false); if (!ev.target.closest('.ds-pop')) document.querySelectorAll('details.ds-pop[open]').forEach(function (d) { d.open = false; }); });
  document.addEventListener('keydown', function (ev) { if (ev.key === 'Escape') menu(false); });
  function menu(on) { var m = $('tbls'); if (!m) return; m.hidden = on === undefined ? !m.hidden : !on; $('tbpk').setAttribute('aria-expanded', !m.hidden); }

  // ── drawing it ──
  var ACTS = '<span class=ds-ic><button onclick="route()" title="Refresh" aria-label="Refresh">' + svg(P.again) + '</button><button onclick="OpsDash.csv()" title="Download the table" aria-label="Download the table">' + svg(P.down) + '</button></span>';
  function meta(m) { return '<div class=ds-m>' + m.map(function (x) { return '<span>' + x[0] + (Array.isArray(x[1]) ? pill(x[1]) : '<b' + (x[2] ? ' class=id' : '') + '>' + e(x[1]) + '</b>') + '</span>'; }).join('') + '</div>'; }
  function pill(p) { return '<span class="ds-st ' + p[1] + '">' + e(p[0]) + '</span>'; }
  // One of the menu's table pages (lists.js): the same dashboard, with the page's own title and no single number on top
  function page(d) {
    var old = D && D.id; D = Object.assign({ page: true, name: d.id.slice(5), tabs: [['overview', 'Overview']], big: {}, bigf: String, xs: [], charts: {}, only: [], groups: [], meta: [], empty: ['Nothing here yet', ''] }, d);
    fresh(old); if (old !== D.id) V.kind = 'bars'; return html();
  }
  function html(mini) {
    if (mini) return '<div id=dash class=mini><div class=ds-tabs id=ds-tabs>' + tabsHTML() + '</div><div id=ds-body>' + bodyHTML() + '</div></div>';
    if (D.page) return '<div id=dash><div class=head><div><h1>' + e(D.title) + '</h1><p class=lead>' + e(D.lead) + '</p></div><div class=ds-act>' + (D.act || '') + ACTS + '</div></div>' + meta(D.meta) + '<div class=ds-gap></div>' +
      (D.tabs.length > 1 ? '<div class=ds-tabs id=ds-tabs>' + tabsHTML() + '</div>' : '') + '<div id=ds-body>' + bodyHTML() + '</div></div>';
    return '<div id=dash><nav class=crumb aria-label="Where you are"><a href="' + D.up[1] + '">' + D.up[0] + '</a><i aria-hidden=true>›</i><b>' + e(D.name) + '</b></nav>' +
      '<div class=head><div><div class=ds-t><h1>' + e(D.name) + '</h1>' + (D.wid && ADMIN ? '<button class=ds-pen onclick="OpsDash.rename()" title="Rename" aria-label="Rename">' + svg(P.pen, 15) + '</button>' : '') + pill(D.pill) + '</div><p class=ds-lead>' + e(D.lead) + '</p></div>' +
      '<div class=ds-act><a class="btn ghost" href="#runs">All runs</a><a class="btn ghost" href="#ask">' + svg(P.ask) + 'Analyze</a>' + ACTS + '</div></div>' +
      meta(D.meta) + '<div class=ds-ln>' + D.links + '</div>' +
      '<div id=ds-big>' + bigHTML() + '</div><h2 class=ds-h>' + D.unit + '</h2><div class="ds-m ds-m2"><span>' + D.unit.toLowerCase() + '<b>' + num(D.rows.length) + '</b></span></div>' +
      '<div class=ds-tabs id=ds-tabs>' + tabsHTML() + '</div><div id=ds-body>' + bodyHTML() + '</div></div>';
  }
  function bigHTML() { var k = Object.keys(D.big); return k.length ? '<div class=ds-big><b>' + D.bigf(D.big[V.big]) + '</b><span><select aria-label="Which number to show" onchange="OpsDash.set(\'big\',this.value)">' + k.map(function (q) { return '<option' + (q === V.big ? ' selected' : '') + '>' + e(q) + '</option>'; }).join('') + '</select></span></div>' : ''; }
  function tabsHTML() { return D.tabs.map(function (t) { return t[0][0] === '#' ? '<a href="' + t[0] + '">' + e(t[1]) + '</a>' : '<button class="' + (t[0] === V.tab ? 'on' : '') + '" aria-pressed=' + (t[0] === V.tab) + ' onclick="OpsDash.set(\'tab\',\'' + t[0] + '\')">' + e(t[1]) + '</button>'; }).join(''); }
  function bodyHTML() {
    var t = D.tabs.filter(function (q) { return q[0] === V.tab; })[0]; if (t && t[2]) return t[2]();
    return (MINI ? '' : '<form class=ds-find onsubmit="OpsDash.find($(\'ds-q\').value);return false">' + '<span>' + svg(P.look) + '<input type=search id=ds-q placeholder="' + D.find + '" aria-label="' + D.find + '" value="' + e(V.q) + '" oninput="OpsDash.find(this.value)"></span><button class="btn ghost" aria-label=Search>' + svg(P.look, 17) + '</button></form>') + '<div id=ds-chart>' + chartHTML() + '</div><div id=ds-table>' + tableHTML() + '</div>';
  }

  // ── the chart ──
  function chartHTML() {
    var C = D.charts[V.metric], ks = Object.keys(D.charts);
    if (D.page && (D.xs.length < 2 || !C) && D.rows.length) return '';
    if (!C || !D.xs.length) return '<div class=ds-card><div class=ds-ch><b>' + D.unit + (D.page ? '' : ' over time') + '</b></div><div class=ds-none><b>' + D.empty[0] + '</b>' + D.empty[1] + '</div></div>';
    return '<div class=ds-card><div class=ds-ch><b>' + e(C.l) + ' by ' + (D.by || (D.id === 'office' ? 'day' : 'step')) + '</b><div><select aria-label="What to show" onchange="OpsDash.set(\'metric\',this.value)">' + ks.map(function (k) { return '<option value="' + e(k) + '"' + (k === V.metric ? ' selected' : '') + '>' + e(D.charts[k].l) + '</option>'; }).join('') + '</select>' +
      (V.kind === 'bars' ? '' : '<button class="ds-b on" onclick="OpsDash.set(\'smooth\',' + ({ 0: 30, 30: 60, 60: 0 })[V.smooth] + ')" title="How much the lines are smoothed. The dots are the real values.">' + svg(P.line, 15) + V.smooth + '%</button>') +
      (V.kind === 'bars' ? '' : '<button class=ds-b aria-pressed=' + !V.fit + ' onclick="OpsDash.set(\'fit\',' + !V.fit + ')" title="' + (V.fit ? 'Fitted to the values. Click to start at zero.' : 'Starts at zero. Click to fit the values.') + '">' + svg(P.fit, 15) + '<span>' + (V.fit ? '—' : '0') + '</span></button>') +
      '<span class=ds-seg role=group aria-label="Kind of chart">' + [['area', 'Areas'], ['bars', 'Bars'], ['line', 'Lines']].map(function (k) { return '<button class="' + (V.kind === k[0] ? 'on' : '') + '" aria-pressed=' + (V.kind === k[0]) + ' title="' + k[1] + '" aria-label="' + k[1] + '" onclick="OpsDash.set(\'kind\',\'' + k[0] + '\')">' + svg(P[k[0]], 15) + '</button>'; }).join('') + '</span></div></div>' +
      '<div class=ds-plot id=ds-plot></div><div class=ds-lg>' + C.s.map(function (s) { return '<span><i class="ds-k ' + s.k + '"></i>' + e(s.name) + '</span>'; }).join('') + '</div></div>';
  }
  // A smooth line through its points that never rises above or falls below the points it joins
  function curve(p) {
    if (p.length < 3) return 'M' + p.map(function (q) { return q.join(' '); }).join('L');
    var n = p.length, s = [], t = [], i;
    for (i = 0; i < n - 1; i++) s.push((p[i + 1][1] - p[i][1]) / (p[i + 1][0] - p[i][0]));
    t[0] = s[0]; t[n - 1] = s[n - 2];
    for (i = 1; i < n - 1; i++) t[i] = s[i - 1] * s[i] <= 0 ? 0 : 2 * s[i - 1] * s[i] / (s[i - 1] + s[i]);
    var o = 'M' + p[0].join(' ');
    for (i = 0; i < n - 1; i++) { var h = (p[i + 1][0] - p[i][0]) / 3; o += 'C' + [p[i][0] + h, p[i][1] + t[i] * h, p[i + 1][0] - h, p[i + 1][1] - t[i + 1] * h, p[i + 1][0], p[i + 1][1]].map(function (x) { return x.toFixed(1); }).join(' '); }
    return o;
  }
  function draw() {
    var box = $('ds-plot'); if (!box || !D) return;
    var S = D.charts[V.metric].s, W = box.clientWidth - 20, H = box.clientHeight - 14, L = 52, R = 26, T = 8, B = 26, n = D.xs.length, bars = V.kind === 'bars';
    if (W < 80) return;
    var vs = [].concat.apply([], S.map(function (s) { return s.v; })).filter(function (v) { return v != null; }), hi = Math.max.apply(null, vs), lo = V.fit && !bars ? Math.min.apply(null, vs) : 0, pad = (hi - lo) * .06 || Math.abs(hi) * .05 || 1;
    hi = hi <= 1 && hi + pad > 1 ? 1 : hi + pad; if (V.fit && !bars) lo = Math.max(lo >= 0 ? 0 : -Infinity, lo - pad);
    var bw = (W - L - R) / n, x = function (i) { return bars || n === 1 ? L + bw * (i + .5) : L + 10 + (W - L - R - 10) * i / (n - 1); }, y = function (v) { return T + (H - T - B) * (1 - (v - lo) / (hi - lo)); }, dec = hi - lo < 4 ? 3 : hi - lo < 40 ? 1 : 0, o = '';
    for (var g = 0; g < 5; g++) { var v = lo + (hi - lo) * g / 4; o += '<line class=ds-g x1=' + L + ' x2=' + (W - R) + ' y1=' + y(v) + ' y2=' + y(v) + ' /><text x=' + (L - 10) + ' y=' + (y(v) + 4) + ' text-anchor=end>' + v.toFixed(dec) + '</text>'; }
    var most = Math.max(2, Math.floor(W / (D.id === 'office' ? 90 : 60))), every = [1, 2, 3, 5, 10, 15, 20, 25, 50, 100, 200, 500, 1000].filter(function (q) { return n / q <= most; })[0] || n;
    for (var i = 0; i < n; i++) if (i % every === 0 && (i === n - 1 || n - 1 - i >= every / 2) || i === n - 1) o += '<text x=' + x(i) + ' y=' + (H - 5) + ' text-anchor=middle>' + e(D.xl(i)) + '</text>';
    o += '<line class=ds-x id=ds-x y1=' + T + ' y2=' + (H - B) + ' visibility=hidden />';
    var rad = n > 90 ? 1.8 : 3;
    S.forEach(function (s, k) {
      if (bars) { var w = Math.max(1, Math.min(30, bw * .72 / S.length)); s.v.forEach(function (v, i) { if (v != null) o += '<rect class=ds-f' + s.k + ' rx=' + Math.min(3, w / 3) + ' x=' + (x(i) + (k - S.length / 2) * (w + 1)) + ' y=' + y(v) + ' width=' + w + ' height=' + Math.max(0, y(lo) - y(v)) + ' />'; }); return; }
      var a = V.smooth / 100, last = null, dots = [], ln = [];
      s.v.forEach(function (v, i) { if (v == null) return; last = last == null ? v : last * a + v * (1 - a); dots.push([x(i), y(v)]); ln.push([x(i), y(last)]); });
      if (!ln.length) return;
      if (V.kind === 'area') o += '<path class="ds-ar ds-f' + s.k + '" d="' + curve(ln) + 'L' + ln[ln.length - 1][0] + ' ' + y(lo) + 'L' + ln[0][0] + ' ' + y(lo) + 'Z"/>';
      o += '<path class="ds-l ds-' + s.k + '" d="' + curve(ln) + '"/>' + dots.map(function (q) { return '<circle class="ds-f' + s.k + '" r=' + rad + ' cx=' + q[0].toFixed(1) + ' cy=' + q[1].toFixed(1) + ' />'; }).join('');
    });
    box.innerHTML = '<svg viewBox="0 0 ' + W + ' ' + H + '" tabindex=0 role=img aria-label="' + e(D.charts[V.metric].l + '. ' + S.map(function (s) { var q = s.v.filter(function (v) { return v != null; }); return s.name + ' goes from ' + D.vf(q[0]) + ' to ' + D.vf(q[q.length - 1]); }).join('. ') + '. Every value is in the table below.') + '">' + o + '</svg><div class=ds-tip hidden></div>';
    var el = box.firstChild, tip = box.lastChild, now = -1;
    function show(i) {
      now = i; tip.hidden = i < 0; var l = el.querySelector('#ds-x'); l.setAttribute('visibility', i < 0 ? 'hidden' : 'visible'); if (i < 0) return;
      l.setAttribute('x1', x(i)); l.setAttribute('x2', x(i));
      tip.innerHTML = '<b>' + e(D.tip(i)) + '</b>' + S.filter(function (s) { return s.v[i] != null; }).map(function (s) { var q = s.v.slice(0, i + 1).filter(function (v) { return v != null; }); return '<em class="ds-t' + s.k + '">' + e(s.name.split(' ')[0].length < 9 && D.id !== 'office' ? s.name.split(' ')[0] : s.name) + '</em><div><i class="ds-k ' + s.k + '"></i>' + e(D.charts[V.metric].l) + '<b>' + D.vf(s.v[i]) + '</b></div><small>High: ' + D.vf(Math.max.apply(null, q)) + ' · Low: ' + D.vf(Math.min.apply(null, q)) + '</small>'; }).join('');
      var px = x(i) + 10; tip.style.left = Math.max(4, px + 26 + tip.offsetWidth > box.clientWidth ? px - 26 - tip.offsetWidth : px + 26) + 'px';
    }
    el.onpointermove = el.onpointerdown = function (ev) { var r = el.getBoundingClientRect(), mx = ev.clientX - r.left, b = 0; for (var i = 1; i < n; i++) if (Math.abs(x(i) - mx) < Math.abs(x(b) - mx)) b = i; if (b !== now) show(b); };
    el.onpointerleave = el.onblur = function () { show(-1); };
    el.onkeydown = function (ev) { var k = { ArrowLeft: -1, ArrowRight: 1 }[ev.key]; if (k) { ev.preventDefault(); show(Math.min(n - 1, Math.max(0, now < 0 ? (k > 0 ? 0 : n - 1) : now + k))); } else if (ev.key === 'Escape') show(-1); };
  }

  // ── the table ──
  function rows() {
    var q = V.q.trim().toLowerCase(), k = V.sort;
    var r = D.rows.filter(function (t) { return (!V.only || (D.page ? t[V.only] : D.id === 'office' ? t.found : t.k === V.only)) && (!q || (t.name + ' ' + t.sub + ' ' + t.text).toLowerCase().indexOf(q) >= 0); });
    var val = function (t) { return k === 'name' ? (t.plain || D.page ? t.name : t.step) : k === 'bar' ? D.bar(t) : t.c[k]; };
    if (k) r.sort(function (a, b) { var x = val(a), y = val(b); if (x == null || y == null) return x == null ? (y == null ? 0 : 1) : -1; var c = typeof x === 'string' && typeof y === 'string' ? x.localeCompare(y) : x - y; return V.down ? -c : c; }); else if (V.down) r.reverse();
    return r;
  }
  function tableHTML() {
    if (!D.rows.length) return '';
    var r = rows(), cs = D.cols.filter(function (c) { return !V.hide[c.k] && !(V.full && D.rows.some(function (t) { return t.c[c.k] == null; })); }), span = cs.length + (D.bar ? 2 : 1), total = r.length, pages = Math.max(1, Math.ceil(total / V.rows)), from;
    V.page = Math.min(pages, Math.max(1, V.page)); from = (V.page - 1) * V.rows; if (V.group) r.sort(function (a, b) { return a[V.group].localeCompare(b[V.group]); }); r = r.slice(from, from + V.rows);
    var row = function (t) {
      var open = !!V.open[t.id], w = D.bar ? D.bar(t) : 0, nm = '<span><b class=ds-t' + t.k + '>' + e(t.name) + '</b>' + (t.sub ? '<small>' + e(t.sub) + '</small>' : '') + '</span>';
      return '<tr class=r onclick="OpsDash.open(' + D.rows.indexOf(t) + ',event)"><td class=l>' + (t.href ? '<a class="ds-n' + (t.plain ? ' plain' : '') + '" href="' + e(t.href) + '">' + (t.icon || svg(P.chev, 14)) + nm + '</a>' : D.detail ? '<button class="ds-n' + (t.plain ? ' plain' : '') + '" aria-expanded=' + open + '>' + svg(P.chev, 14) + nm + '</button>' : '<span class="ds-n' + (t.plain ? ' plain' : '') + '">' + (t.icon || '<i class=ds-nx></i>') + nm + '</span>') + '</td>' +
        cs.map(function (c) { var v = t.c[c.k]; return '<td class="' + (c.r ? '' : 'l') + (c.best ? ' hl' : '') + '">' + (v == null ? '<span class=ds-no>' + (c.none || 'none') + '</span>' : c.f(v, t) + (!D.page && c.best && V.scores && t.c.best != null ? '<small>best ' + D.vf(t.c.best) + '</small>' : '')) + '</td>'; }).join('') +
        (!D.bar ? '' : '<td class=l title="' + (D.id === 'office' ? Math.round(w) + '% of the hours' : 'Finished') + '"><span class=ds-s><i style="width:' + Math.max(2, w) + '%"></i></span></td>') + '</tr>' + (open ? '<tr class=x><td colspan=' + span + '>' + D.detail(t) + '</td></tr>' : '');
    }, body;
    if (V.group) { var g = {}, order = []; r.forEach(function (t) { var k = t[V.group]; if (!g[k]) { g[k] = []; order.push(k); } g[k].push(t); }); body = order.map(function (k) { return '<tr class=g><td class=l colspan=' + span + '>' + e(k.charAt(0).toUpperCase() + k.slice(1)) + ' <span class=muted>' + g[k].length + '</span></td></tr>' + g[k].map(row).join(''); }).join(''); } else body = r.map(row).join('');
    var th = function (k, l, left) { var on = V.sort === k; return '<th scope=col class="' + (left ? 'l' : '') + '"' + (on ? ' aria-sort=' + (V.down ? 'descending' : 'ascending') : '') + '><button onclick="OpsDash.sort(\'' + k + '\')">' + l + '<i>' + (on ? V.down ? '↓' : '↑' : '↕') + '</i></button></th>'; };
    return '<div class=ds-bar><div>' + (!D.only.length ? '' : '<details class=ds-pop><summary class="ds-b' + (V.only ? ' on' : '') + '" title="Filter" aria-label="Filter">' + svg(P.filt, 15) + '</summary><div>' + [['', 'Everything']].concat(D.only).map(function (o) { return '<button class="' + (V.only === o[0] ? 'on' : '') + '" onclick="OpsDash.set(\'only\',\'' + o[0] + '\')">' + e(o[1]) + '</button>'; }).join('') + '</div></details>') +
      '<button class=ds-b onclick="OpsDash.set(\'down\',' + !V.down + ')" title="Turn the order around" aria-label="Turn the order around">' + svg(P.sort, 15) + '</button>' +
      '<details class=ds-pop><summary class=ds-b>' + svg(P.cols, 15) + 'Columns</summary><div>' + D.cols.map(function (c) { return '<label><input type=checkbox' + (V.hide[c.k] ? '' : ' checked') + ' onchange="OpsDash.col(\'' + c.k + '\',this.checked)">' + e(c.l) + '</label>'; }).join('') + '</div></details>' +
      (!D.page && D.cols.some(function (c) { return c.best; }) ? '<button class="ds-b" aria-pressed=' + V.scores + ' onclick="OpsDash.set(\'scores\',' + !V.scores + ')" title="Show the best so far under each value">' + svg(P.bars, 15) + 'Scores</button>' : '') + '</div>' +
      '<div><button class=ds-sw role=switch aria-checked=' + V.full + ' onclick="OpsDash.set(\'full\',' + !V.full + ')" title="Hide columns that have missing values">Hide gaps<i></i></button>' + (D.groups.length < 2 ? '' : '<label>Group by <select onchange="OpsDash.set(\'group\',this.value)">' + D.groups.map(function (o) { return '<option value="' + o[0] + '"' + (V.group === o[0] ? ' selected' : '') + '>' + o[1] + '</option>'; }).join('') + '</select></label>') + '</div></div>' +
      '<div class=ds-w tabindex=0 role=region aria-label="' + D.unit + '"><table><thead><tr>' + th('name', D.first, true) + cs.map(function (c) { return th(c.k, c.l, !c.r); }).join('') + (D.bar ? th('bar', D.barl, true) : '') + '</tr></thead><tbody>' +
      (body || '<tr><td class=l colspan=' + span + '><span class=muted>Nothing matches. </span><button class="btn sm ghost" onclick="OpsDash.clear()">Clear the filters</button></td></tr>') + '</tbody></table></div>' + pager(total, from, pages);
  }

  function pager(n, from, pages) {
    if (D.page && n <= 10) return '';
    var b = function (to, t, l, off) { return '<button onclick="OpsDash.set(\'page\',' + to + ')" aria-label="' + l + ' page"' + (off ? ' disabled' : '') + '>' + t + '</button>'; }, p = V.page;
    return '<div class=ds-pg><div><label>Rows <select onchange="OpsDash.set(\'rows\',+this.value)">' + [10, 25, 50, 100].map(function (q) { return '<option' + (q === V.rows ? ' selected' : '') + '>' + q + '</option>'; }).join('') + '</select></label></div><div><span>' + (n ? num(from + 1) + '–' + num(Math.min(n, from + V.rows)) : 0) + ' of ' + num(n) + '</span>' +
      b(1, '«', 'First', p < 2) + b(p - 1, '‹', 'Previous', p < 2) + '<input inputmode=numeric aria-label=Page value=' + p + ' onchange="OpsDash.set(\'page\',+this.value||1)"><span>/ ' + pages + '</span>' + b(p + 1, '›', 'Next', p >= pages) + b(pages, '»', 'Last', p >= pages) + '</div></div>';
  }

  // Redraw one part, and put the keyboard back on the control that was used
  function put(id, h) { var b = $(id); if (!b) return; var a = document.activeElement, q = 'button,select,summary,input', k = a && b.contains(a) ? [].indexOf.call(b.querySelectorAll(q), a) : -1, op = [].map.call(b.querySelectorAll('details.ds-pop'), function (d) { return d.open; }); b.innerHTML = h; b.querySelectorAll('details.ds-pop').forEach(function (d, i) { d.open = !!op[i]; }); if (k >= 0) { var n = b.querySelectorAll(q)[k]; if (n) n.focus({ preventScroll: true }); } }
  function chart() { put('ds-chart', chartHTML()); draw(); }
  function table() { var w = document.querySelector('#ds-table .ds-w'), x = w ? w.scrollLeft : 0; put('ds-table', tableHTML()); w = document.querySelector('#ds-table .ds-w'); if (w) w.scrollLeft = x; }
  function mount() { if (!D) return; draw(); clearTimeout(timer); if (D.live) timer = setTimeout(function () { var a = document.activeElement; if ($('dash') && !(a && a.id === 'ds-q') && !document.querySelector('.ds-pop[open]')) route(); else mount(); }, 3000); }
  var wait; window.addEventListener('resize', function () { clearTimeout(wait); wait = setTimeout(draw, 80); });
  new MutationObserver(function () { setTimeout(draw, 180); }).observe($('app'), { attributes: true, attributeFilter: ['class'] });    // the menu was folded or opened
  document.addEventListener('DOMContentLoaded', function () { list().then(picker); });

  window.OpsDash = {
    run: async function (x) { var old = D && D.id, d = await runData(x); D = d; fresh(old); return { name: d.name, wid: d.wid, live: d.live }; },
    at: function (x) { AT = x; list().then(picker); },      // the Models page says which run it shows
    page: page, table: plainTable, load: load, html: html, mount: mount, menu: menu,
    pick: function (k, home) { var f = $('toolframe'), x = LIST.filter(function (q) { return 'run/' + q.id === k; })[0]; if (!home && AT && x && f && f.contentWindow.MODELS) { menu(false); return f.contentWindow.MODELS.show(x.sid, x.id); } try { localStorage.setItem(KEY, k); } catch (x) {} menu(false); PAGES = {}; if ((location.hash.slice(1) || 'command') === 'training') route(true); else location.hash = 'training'; },
    set: function (k, v) { V[k] = v; if (k === 'tab') { put('ds-tabs', tabsHTML()); $('ds-body').innerHTML = bodyHTML(); draw(); } else if (k === 'big') put('ds-big', bigHTML()); else if (/^(metric|smooth|fit|kind)$/.test(k)) chart(); else { if (k === 'only' || k === 'rows' || k === 'group') V.page = 1; if (k === 'only') document.querySelectorAll('.ds-pop').forEach(function (d) { d.open = false; }); table(); } },
    find: function (v) { V.q = v; V.page = 1; table(); },
    clear: function () { V.q = V.only = ''; if ($('ds-q')) $('ds-q').value = ''; table(); },
    sort: function (k) { if (V.sort === k) V.down = !V.down; else { V.sort = k; V.down = k !== 'name'; } table(); },
    col: function (k, on) { V.hide[k] = !on; table(); },
    open: function (i, ev) { if (ev.target.closest('a')) return; var k = D.rows[i].id; if (D.rows[i].href) { location.href = D.rows[i].href; return; } if (!D.detail) return; V.open[k] = !V.open[k]; table(); },
    rename: async function () { var n = prompt('Name', D.title); if (!n || n === D.title) return; try { await post('/api/engine/workloads/' + D.wid + '/name', { name: n }); route(); } catch (x) { alert(x.message); } },
    csv: function () {
      var q = function (s) { s = String(s == null ? '' : s); if (/^[=+\-@]/.test(s) && isNaN(s)) s = "'" + s; return '"' + s.replace(/"/g, '""') + '"'; };
      var out = [[D.first, 'About'].concat(D.cols.map(function (c) { return c.l; }))].concat(rows().map(function (t) { return [t.name, t.sub].concat(D.cols.map(function (c) { return t.c[c.k]; })); }));
      var a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([out.map(function (r) { return r.map(q).join(','); }).join('\r\n')], { type: 'text/csv' })); a.download = D.name + '.csv'; a.click(); setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
    }
  };
})();
