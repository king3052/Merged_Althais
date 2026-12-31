/* Home's figures, Operations, Connections, Library and Agents. The server side is opsintel/tabs.py, which reads the rows the work
   itself writes; a number nobody recorded is shown as "—", never filled in. Styles are in tabs.css, every class starts with tp-.
   Uses the shell's helpers: $, e, j, post, ago, agoText, route, header, ico, ME, ADMIN, STAFF, TITLES, and ORB for agents' icons. */
(function () {
  'use strict';
  var svg = function (p, s) { return '<svg width=' + (s || 16) + ' height=' + (s || 16) + ' viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=1.8 stroke-linecap=round stroke-linejoin=round aria-hidden=true>' + p + '</svg>'; };
  var P = {
    look: '<circle cx=11 cy=11 r=6.5 /><path d="m20 20-4.2-4.2"/>', dn: '<path d="m7 10 5 5 5-5"/>', dots: '<path d="M5.5 12h.01M12 12h.01M18.5 12h.01" stroke-width=3 />', plus: '<path d="M12 5v14M5 12h14"/>', go: '<path d="M5 12h14M13.5 6.5 19 12l-5.5 5.5"/>',
    again: '<path d="M20 11a8 8 0 0 0-14.5-3.5L4 9M4 4v5h5M4 13a8 8 0 0 0 14.5 3.5L20 15M20 20v-5h-5"/>', layers: '<path d="m12 3.5 8.5 4.5-8.5 4.5L3.5 8zM3.5 12l8.5 4.5 8.5-4.5M3.5 16l8.5 4.5 8.5-4.5"/>', ok: '<circle cx=12 cy=12 r=8.5 /><path d="m8.5 12.2 2.4 2.4 4.6-5"/>',
    warn: '<path d="M12 4 2.8 19.5h18.4zM12 10v4M12 16.8h.01"/>', bad: '<circle cx=12 cy=12 r=8.5 /><path d="m9 9 6 6M15 9l-6 6"/>', clock: '<circle cx=12 cy=12 r=8.5 /><path d="M12 7v5l3 2"/>', cal: '<rect x=4 y=5 width=16 height=15 rx=2 /><path d="M4 10h16M8.5 3v4M15.5 3v4"/>',
    down: '<path d="M12 4v11M7.5 11l4.5 4.5 4.5-4.5M4.5 16v2.5a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V16"/>', up: '<path d="M12 16V5M7.5 9 12 4.500l4.500 4.500M4.500 16v2.500a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V16"/>', play: '<path d="M7 4.500 19 12 7 19.500z"/>', cube: '<path d="M12 3.500 20 8v8l-8 4.500L4 16V8zM4 8l8 4.500L20 8M12 12.500v8"/>',
    data: '<ellipse cx=12 cy=6 rx=7.5 ry=2.8 /><path d="M4.500 6v12c0 1.500 3.400 2.800 7.500 2.800s7.500-1.300 7.500-2.800V6M4.500 12c0 1.500 3.400 2.800 7.500 2.800s7.500-1.300 7.500-2.800"/>', key: '<circle cx=15.5 cy=8.5 r=5 /><path d="m12 12-8 8v-3.500M7 17l2 2"/>', grid: '<rect x=4 y=4.500 width=16 height=15 rx=2 /><path d="M12 4.500v15M4 12h16"/>',
    list: '<path d="M9 6.500h11M9 12h11M9 17.500h11M4.500 6.500h.01M4.500 12h.01M4.500 17.500h.01"/>', doc: '<path d="M14 3.500H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8.500zM14 3.500v5h5M8.500 13h7M8.500 16.500h5"/>', flow: '<circle cx=12 cy=5.500 r=2.500 /><circle cx=6 cy=18.500 r=2.500 /><circle cx=18 cy=18.500 r=2.500 /><path d="M12 8v4M6 16v-2.500a1.500 1.500 0 0 1 1.500-1.500h9a1.500 1.500 0 0 1 1.500 1.500V16"/>',
    fit: '<path d="M4 9V5a1 1 0 0 1 1-1h4M15 4h4a1 1 0 0 1 1 1v4M20 15v4a1 1 0 0 1-1 1h-4M9 20H5a1 1 0 0 1-1-1v-4"/>', less: '<path d="M5 12h14"/>', filt: '<path d="M4 5.500h16l-6 7.500v5l-4 2v-7z"/>', plug: '<path d="M9.500 14.500 14.500 9.500M11 6.500l1.500-1.500a4.200 4.200 0 0 1 6 6L17 12.500M13 17.500 11.500 19a4.200 4.200 0 0 1-6-6L7 11.500"/>',
    web: '<circle cx=12 cy=12 r=8.500 /><path d="M3.500 12h17M12 3.500c5 5 5 12 0 17M12 3.500c-5 5-5 12 0 17"/>', ask: '<path d="M4.500 6.500a2 2 0 0 1 2-2h11a2 2 0 0 1 2 2V15a2 2 0 0 1-2 2H8.500l-4 3.500z"/>', box: '<rect x=4 y=4.500 width=16 height=6.500 rx=1.700 /><rect x=4 y=13 width=16 height=6.500 rx=1.700 /><path d="M7.500 7.800h.01M7.500 16.300h.01"/>'
  };
  var n0 = function (v) { return Number(v).toLocaleString(undefined, { maximumFractionDigits: 1 }); }, plural = function (n, w) { return n0(n) + ' ' + w + (n === 1 ? '' : 's'); };
  var at = function (v) { return v ? new Date(v).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : '—'; };
  var soon = function (v) { return v && new Date(v).toDateString() === new Date().toDateString() ? new Date(v).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }) : at(v); };
  var took = function (s) { return s == null ? '—' : s < 1 ? n0(Math.max(s * 1000, .1)) + ' ms' : s < 90 ? n0(s) + ' s' : s < 5400 ? Math.floor(s / 60) + 'm ' + Math.round(s % 60) + 's' : n0(s / 3600) + ' h'; };
  var usd = function (v) { return v == null ? '—' : v === 0 ? '$0' : v < .01 ? '$' + Number(v).toPrecision(2) : '$' + Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: v < 1 ? 3 : 2 }); };
  var pill = function (t, k) { return '<span class="tp-p ' + (k || '') + '">' + e(t) + '</span>'; };
  var ST = { running: ['Running', 'blue'], queued: ['Queued', ''], approval: ['Needs a yes', 'wait'], done: ['Succeeded', 'on'], failed: ['Failed', 'bad'], handed: ['Handed over', 'wait'], cancelled: ['Stopped', ''] };
  var st = function (s) { var x = ST[s] || [s, '']; return pill(x[0], x[1]); };
  var more = function (href, t) { return '<a class=tp-more href="' + href + '">' + (t || 'View all') + svg(P.go, 14) + '</a>'; };
  var btn = function (t, call, c, icon) { return '<button class="btn ' + (c == null ? 'ghost' : c) + '" onclick="' + call + '">' + (icon ? svg(P[icon], 15) : '') + t + '</button>'; };
  var lnk = function (t, href, c, icon) { return '<a class="btn ' + (c == null ? 'ghost' : c) + '" href="' + href + '">' + (icon ? svg(P[icon], 15) : '') + t + '</a>'; };
  // a button that opens a small menu; items are [label, onclick or #link]
  var pop = function (label, items, cls, right) { return '<details class="tp-pop' + (right ? ' r' : '') + '"><summary class="' + (cls || 'tp-ib') + '"' + (label[0] === '<' ? ' aria-label="More"' : '') + '>' + label + '</summary><div>' + items.map(function (x) { return /^[#\/]/.test(x[1]) ? '<a href="' + x[1] + '">' + x[0] + '</a>' : '<button onclick="' + x[1] + '"' + (x[2] ? ' class=on' : '') + '>' + x[0] + '</button>'; }).join('') + '</div></details>'; };
  var dots = function (items) { return pop(svg(P.dots, 17), items, 'tp-ib', true); };
  var tabs = function (T, on, call) { return '<div class=tp-tabs role=group>' + T.map(function (t) { return '<button class="' + (t[0] === on ? 'on' : '') + '" aria-pressed=' + (t[0] === on) + ' onclick="' + call + "('" + t[0] + "')\">" + t[1] + '</button>'; }).join('') + '</div>'; };
  var seg = function (T, on, call) { return '<div class=tp-seg role=group>' + T.map(function (t) { return '<button class="' + (t[0] === on ? 'on' : '') + '" aria-pressed=' + (t[0] === on) + (t[2] ? ' title="' + t[2] + '" aria-label="' + t[2] + '"' : '') + ' onclick="' + call + '(\'' + t[0] + '\')">' + t[1] + '</button>'; }).join('') + '</div>'; };
  var table = function (h, rows, none) { return rows.length ? '<div class=tp-w><table class=tp-t><thead><tr>' + h.map(function (x) { return '<th>' + x + '</th>'; }).join('') + '</tr></thead><tbody>' + rows.map(function (r) { return '<tr>' + r.map(function (c) { return '<td>' + c + '</td>'; }).join('') + '</tr>'; }).join('') + '</tbody></table></div>' : '<div class=tp-none>' + none + '</div>'; };
  var card = function (t, body, right) { return '<section class=tp-c><div class=tp-ch><h2>' + t + '</h2><div>' + (right || '') + '</div></div>' + body + '</section>'; };
  var find = function (id, ph, v, call) { return '<label class=tp-find>' + svg(P.look, 15) + '<input type=search id=' + id + ' placeholder="' + ph + '" aria-label="' + ph + '" value="' + e(v) + '" oninput="' + call + '(this.value)"></label>'; };
  var has = function (q, t) { return !q || t.toLowerCase().indexOf(q.toLowerCase()) >= 0; };
  var RANGE = [['1', '1h'], ['6', '6h'], ['24', '24h'], ['168', '7d'], ['720', '30d']], LONG = { 1: 'Last hour', 6: 'Last 6 hours', 24: 'Last 24 hours', 168: 'Last 7 days', 720: 'Last 30 days' };
  // Put new HTML in, keeping the cursor in the box someone is typing in
  function put(id, h) { var b = $(id); if (!b) return; var a = document.activeElement, k = a && b.contains(a) && a.id, s = k && a.selectionStart; b.innerHTML = h; if (k && $(k)) { $(k).focus(); try { $(k).setSelectionRange(s, s); } catch (x) {} } if (window.ORB) ORB.refresh(); }
  function csv(name, rows) { var q = function (s) { s = String(s == null ? '' : s); if (/^[=+\-@]/.test(s) && isNaN(s)) s = "'" + s; return '"' + s.replace(/"/g, '""') + '"'; }, a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([rows.map(function (r) { return r.map(q).join(','); }).join('\r\n')], { type: 'text/csv' })); a.download = name; a.click(); setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000); }
  function copy(t) { return navigator.clipboard.writeText(t).then(function () { alert('Copied.'); }, function () { alert('Your browser didn’t allow copying.'); }); }

  // ══ Home ═════════════════════════════════════════════════════════════════════════════════════════════════
  var HM = { h: 720, a: 'actions', b: 'cost', d: null };
  var MET = { actions: ['Actions', n0], cost: ['Compute cost', usd] };
  function delta(k, d) { var v = d.change[k]; if (v == null) return ''; var good = k === 'cost' ? v <= 0 : v >= 0; return '<i class="' + (v === 0 ? '' : good ? 'g' : 'b') + '" title="Compared with the same length of time before">' + (v > 0 ? '↑ +' : v < 0 ? '↓ ' : '') + n0(v) + '%</i>'; }
  function pulseHTML() {
    var d = HM.d, sel = function (k) { return '<select aria-label="' + (k === 'a' ? 'First line' : 'Second line') + '" onchange="OpsTabs.home(\'' + k + '\',this.value)">' + Object.keys(MET).map(function (m) { return '<option value=' + m + (HM[k] === m ? ' selected' : '') + '>' + MET[m][0] + '</option>'; }).join('') + '</select>'; };
    return '<div class=tp-nums>' + [['actions', 'Actions'], ['cost', 'Compute cost']].map(function (x) { return '<div><b>' + (d[x[0]] == null ? '—' : MET[x[0]][1](d[x[0]])) + '</b><span>' + x[1] + delta(x[0], d) + '</span></div>'; }).join('') + (HM.extra || []).map(function (x) { return '<a href="' + x[3] + '" title="' + e(x[4]) + '"><b>' + x[1] + '</b><span>' + x[0] + '<i>' + e(x[2]) + '</i></span></a>'; }).join('') + '</div>' +
      '<section class="tp-c tp-chart"><div class=tp-ch><div>' + sel('a') + '<span class=muted>vs.</span>' + sel('b') + '</div><div>' + seg(RANGE, String(HM.h), 'OpsTabs.range') + '<button class=tp-ib onclick="OpsTabs.homeCsv()" title="Download these numbers" aria-label="Download these numbers">' + svg(P.down, 15) + '</button></div></div><div id=tp-plot class=tp-plot></div></section>';
  }
  // On a computer Home fits the window: the chart takes the room there is and each table shows as many rows as fit
  var one = function () { return matchMedia('(min-width:981px)').matches; };
  function trim() {
    var t = $('tp-htab'); if (!t) return;
    t.querySelectorAll('.tp-c').forEach(function (c) { var rows = [].slice.call(c.querySelectorAll('tbody tr')); rows.forEach(function (r) { r.hidden = false; }); if (one()) while (rows.length > 1 && c.scrollHeight > c.clientHeight) rows.pop().hidden = true; });
  }
  function plot() {
    trim();
    var box = $('tp-plot'); if (!box || !HM.d) return; var pts = HM.d.points, W = box.clientWidth, H = Math.max(80, one() ? box.clientHeight - 32 : 190), L = 58, R = 58, T = 12, B = 26, keys = HM.a === HM.b ? [HM.a] : [HM.a, HM.b];
    if (!HM.d.actions) { box.innerHTML = '<div class=tp-none><b>Nothing ran in this time</b>The lines start when an agent finishes a run, a model trains or a model answers a question.</div>'; return; }
    var x = function (i) { return L + (W - L - R) * (pts.length < 2 ? .5 : i / (pts.length - 1)); }, day = HM.h > 24;
    var lab = function (i, full) { var t = new Date(pts[i].at); return day ? t.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: full ? 'numeric' : undefined }) : t.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }); }, out = '';
    for (var g = 0; g < 5; g++) out += '<line class=tp-g x1=' + L + ' x2=' + (W - R) + ' y1=' + (T + (H - T - B) * g / 4) + ' y2=' + (T + (H - T - B) * g / 4) + ' />';
    var step = Math.max(1, Math.ceil(pts.length / Math.max(2, Math.floor((W - L - R) / 110))));
    pts.forEach(function (p, i) { if (i % step === 0) out += '<text x=' + x(i) + ' y=' + (H - 6) + ' text-anchor=middle>' + lab(i) + '</text>'; });
    keys.forEach(function (k, s) {
      var v = pts.map(function (p) { return p[k]; }), r = v.filter(function (q) { return q != null; }); if (!r.length) return;
      var lo = Math.min.apply(null, r), hi = Math.max.apply(null, r); lo = 0; hi = hi * 1.15 || 1; if (k === 'actions') hi = Math.ceil(hi / 4) * 4;
      var y = function (q) { return T + (H - T - B) * (1 - (q - lo) / (hi - lo || 1)); }, dt = '', on = false;
      for (var g = 0; g < 5; g++) out += '<text class=tp-k' + s + ' x=' + (s ? W - R + 10 : L - 10) + ' y=' + (T + (H - T - B) * g / 4 + 4) + ' text-anchor=' + (s ? 'start' : 'end') + '>' + MET[k][1](hi - (hi - lo) * g / 4) + '</text>';
      v.forEach(function (q, i) { if (q == null) { on = false; return; } dt += (on ? 'L' : 'M') + x(i) + ' ' + y(q); on = true; });
      out += '<path class="tp-l tp-l' + s + '" d="' + dt + '"/>' + v.map(function (q, i) { return q == null ? '' : '<circle class=tp-d' + s + ' cx=' + x(i) + ' cy=' + y(q) + ' r=3 />'; }).join('');
    });
    box.innerHTML = '<svg width=' + W + ' height=' + H + ' role=img aria-label="' + keys.map(function (k) { return MET[k][0]; }).join(' and ') + ' over time">' + out + '<line class=tp-x y1=' + T + ' y2=' + (H - B) + ' hidden /></svg><div class=tp-tip hidden></div><div class=tp-lg>' + keys.map(function (k, s) { return '<span><i class=k' + s + '></i>' + MET[k][0] + '</span>'; }).join('') + '</div>';
    var tip = box.querySelector('.tp-tip'), rule = box.querySelector('.tp-x');
    box.onpointermove = function (ev) { var i = Math.max(0, Math.min(pts.length - 1, Math.round((ev.clientX - box.getBoundingClientRect().left - L) / ((W - L - R) / Math.max(1, pts.length - 1))))), p = pts[i]; rule.removeAttribute('hidden'); rule.setAttribute('x1', x(i)); rule.setAttribute('x2', x(i)); tip.hidden = false;
      tip.innerHTML = '<b>' + lab(i, true) + '</b>' + keys.map(function (k, s) { return '<div><i class=k' + s + '></i>' + MET[k][0] + '<b>' + (p[k] == null ? 'nothing ran' : MET[k][1](p[k])) + '</b></div>'; }).join(''); tip.style.left = Math.min(W - tip.offsetWidth - 4, x(i) + 14) + 'px'; };
    box.onpointerleave = function () { tip.hidden = true; rule.setAttribute('hidden', ''); };
  }
  function agentState(a) { return a.rank === 'working' ? pill('Running', 'blue') : a.rank === 'failed' ? pill('Failed', 'bad') : a.rank === 'needs' ? pill('Needs you', 'wait') : a.on ? pill('On', 'on') : pill('Off', ''); }
  var EV = { Agent: 'play', Training: 'layers', Sync: 'plug', Model: 'cube', Data: 'data' };
  function homeTables() {
    var d = HM.d, on = d.agents.filter(function (a) { return a.on; }), today = new Date().toDateString();
    return '<div class=tp-two>' + card('Agents (' + on.length + ' on)', table(['Name', 'What it does', 'Status', 'Runs (30d)'], d.agents.slice(0, 8).map(function (a) {
      return ['<a class=tp-n href="#employees/' + a.key + '">' + ORB.dot(a.key, 26) + '<b>' + e(a.name) + '</b></a>', '<span class="tp-cut muted" title="' + e(a.about) + '">' + e(a.about) + '</span>', agentState(a), a.runs == null ? '<span class=muted title="Its runs aren’t recorded">—</span>' : n0(a.runs)]; }), 'No agents yet.'), more('#employees')) +
      card('Recent activity', table(['Time', 'Event', 'Details', 'Status'], d.activity.slice(0, 8).map(function (x) { var t = new Date(x.at);
        return ['<span class=tp-nw>' + (t.toDateString() === today ? t.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }) : t.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })) + '</span>', '<a class="tp-n s" href="' + (x.href || '#operations') + '">' + svg(P[x.status === 'failed' ? 'warn' : EV[x.icon] || 'play'], 16) + e(x.event) + '</a>', '<span class="tp-cut muted" title="' + e(x.detail) + '">' + e(x.detail) + '</span>', st(x.status)]; }), 'Nothing has run yet.'), more('#operations')) + '</div>';
  }
  // Home's page: OpsTeam.home passes what is waiting for the person and any extra sections
  async function home(waiting, extra) {
    HM.extra = extra;
    HM.d = await j('/api/ops/pulse?hours=' + HM.h);
    return '<div class="tm tp tp-home">' + header('Home', '', '<span class=tp-sel>' + svg(P.cal, 15) + '<select aria-label="How far back" id=tp-long onchange="OpsTabs.range(this.value)">' + RANGE.map(function (r) { return '<option value=' + r[0] + (+r[0] === HM.h ? ' selected' : '') + '>' + LONG[r[0]] + '</option>'; }).join('') + '</select></span>') +
      waiting + '<div id=tp-pulse>' + pulseHTML() + '</div><div id=tp-htab>' + homeTables() + '</div></div>';
  }

  // ══ Operations ═══════════════════════════════════════════════════════════════════════════════════════════
  var OP = { h: 24, t: 'jobs', q: '', d: null, k: '' }, timer;
  function chg(v, up) { return v == null ? '' : '<i class="' + (v === 0 ? '' : (v > 0) === up ? 'g' : 'b') + '" title="Compared with the same length of time before">' + (v > 0 ? '↑ +' : v < 0 ? '↓ ' : '') + n0(v) + '%</i>'; }
  function jobsTable(rows, none) {
    return table(['Job ID', 'Work', 'Type', 'Agent or model', 'Progress', 'Running for', 'Started', ''], rows.map(function (r) {
      var since = r.started || null; return ['<code>' + e(r.id) + '</code>', e(r.name), pill(r.kind, KIND[r.kind]), e(r.by || '—'), r.progress != null ? '<span class=tp-bar><i style="width:' + Math.round(r.progress * 100) + '%"></i></span> ' + Math.round(r.progress * 100) + '%' : r.status === 'running' ? '<span class=muted>' + e(r.sub || 'Working') + '</span>' : st(r.status),
        since && r.status === 'running' ? took((Date.now() - new Date(since)) / 1000) : '—', since ? soon(since) : '<span class=muted>not started</span>', rowMenu(r)]; }), none);
  }
  var KIND = { Agent: 'wait', Training: 'pur', 'Model call': 'blue', Sync: '', System: '' };
  function rowMenu(r) { return dots((r.href ? [['Open', r.href]] : []).concat([['Copy ID', "OpsTabs.copy('" + r.id + "')"]])); }
  function execTable(rows) {
    return table(['Run ID', 'Agent or work', 'Details', 'Status', 'Duration', 'Cost', 'Finished', ''], rows.map(function (r) {
      return ['<code>' + e(r.id) + '</code>', '<span class=tp-cut title="' + e(r.name) + '">' + e(r.name) + '</span>', '<span class="tp-cut muted" title="' + e(r.error || r.sub) + '">' + e(r.error || r.sub || r.by || '') + '</span>', st(r.status), took(r.seconds), usd(r.cost), soon(r.ended || r.at), rowMenu(r)]; }), OP.q || OP.k ? 'Nothing matches.' : 'Nothing finished in this time.');
  }
  function execs() { return OP.d.executions.filter(function (r) { return (!OP.k || r.kind === OP.k) && has(OP.q, [r.id, r.name, r.sub, r.by, r.error, r.status].join(' ')); }); }
  function alertsHTML(rows) { return rows.length ? '<div class=tp-al>' + rows.map(function (a) { var t = a.href ? 'a' : 'div'; return '<' + t + (a.href ? ' href="' + e(a.href) + '"' : '') + ' class="' + (a.bad ? 'bad' : '') + '">' + svg(P.warn, 17) + '<span><b>' + e(a.title) + '</b><small>' + e(a.detail) + '</small></span><time>' + (a.at ? agoText(a.at) : 'now') + '</time></' + t + '>'; }).join('') + '</div>' : '<div class=tp-none>Nothing went wrong in this time.</div>'; }
  function queuesHTML(full) { return table(['Queue', 'Pending', 'Running'].concat(full ? ['Waiting for a yes'] : []), OP.d.queues.map(function (q) { return ['<span class="tp-n s">' + svg(P.layers, 15) + e(q.name) + '</span>', n0(q.pending) + (!full && q.approval ? '<small class=muted>+' + q.approval + ' to approve</small>' : ''), n0(q.running)].concat(full ? [n0(q.approval)] : []); }), 'Nothing has been queued.'); }
  function healthHTML(all) {
    var h = OP.d.health, bad = h.filter(function (x) { return x.ok === false; }), line = function (x) { return '<div class=tp-hl><i class="' + (x.ok ? 'on' : x.ok === false ? 'bad' : '') + '"></i><b>' + e(x.name) + '</b><span>' + e(x.detail) + '</span></div>'; };
    var head = '<div class=tp-hl><i class="' + (bad.length ? 'bad' : 'on') + '"></i><b>' + (bad.length ? plural(bad.length, 'part') + ' need' + (bad.length === 1 ? 's' : '') + ' attention' : 'Everything that is set up is working') + '</b></div>';
    return all ? card('System health', head + h.map(line).join('')) : '<details class="tp-c tp-tr tp-sh"' + (bad.length ? ' open' : '') + '><summary class=tp-ch><h2>System health</h2>' + svg(P.dn, 16) + head + '</summary><div class=tp-hm>' + h.map(line).join('') + '</div></details>';
  }
  function opsBody() {
    var d = OP.d, t = d.tiles, tile = function (i, l, v, c) { return '<div class=tp-tile>' + svg(P[i], 26) + '<div><span>' + l + '</span><b>' + v + '</b>' + c + '</div></div>'; }, w = RANGE.filter(function (r) { return +r[0] === OP.h; })[0][1], bad = d.alerts.length;
    var search = find('op-q', 'Search executions…', OP.q, 'OpsTabs.opFind'), live = d.running.concat(d.waiting);
    var kinds = ['', 'Agent', 'Training', 'Model call', 'Sync', 'System'].map(function (k) { return [k || 'All', "OpsTabs.opKind('" + k + "')", OP.k === k]; });
    return '<div class=tp-tiles>' + tile('layers', 'Running jobs', n0(t.running), '') + tile('ok', 'Succeeded (' + w + ')', n0(t.done), chg(t.change.done, true)) + tile('warn', 'Failed (' + w + ')', n0(t.failed), chg(t.change.failed, false)) + tile('clock', 'Avg. runtime', took(t.avg), chg(t.change.avg, false)) + '</div>' +
      tabs([['jobs', 'Jobs'], ['exec', 'Executions'], ['queues', 'Queues'], ['alerts', 'Alerts' + (bad ? ' (' + bad + ')' : '')], ['infra', 'Infrastructure']], OP.t, 'OpsTabs.opTab') +
      (OP.t === 'jobs' ? '<div class=tp-side><div>' + card('Running jobs (' + d.running.length + ')', jobsTable(d.running.slice(0, 8), 'Nothing is running right now.' + (d.waiting.length ? ' ' + plural(d.waiting.length, 'job') + ' waiting.' : '')), d.waiting.length || d.running.length > 8 ? '<button class=tp-more onclick="OpsTabs.opTab(\'queues\')">View all' + svg(P.go, 14) + '</button>' : '') +
        card('Recent executions', '<div id=op-ex>' + execTable(execs().slice(0, 8)) + '</div>', search + '<button class=tp-more onclick="OpsTabs.opTab(\'exec\')">View all' + svg(P.go, 14) + '</button>') + '</div><div>' +
        card('Queues', queuesHTML(), '<button class=tp-more onclick="OpsTabs.opTab(\'queues\')">View all' + svg(P.go, 14) + '</button>') + card('Alerts' + (bad ? ' (' + bad + ')' : ''), alertsHTML(d.alerts.slice(0, 4)), bad > 4 ? '<button class=tp-more onclick="OpsTabs.opTab(\'alerts\')">View all' + svg(P.go, 14) + '</button>' : '') + healthHTML() + '</div></div>'
        : OP.t === 'exec' ? card('Executions (' + n0(execs().length) + ')', '<div id=op-ex>' + execTable(execs()) + '</div>' + (d.calls > 200 ? '<p class="small muted tp-ft">Model calls: the latest 200 of ' + n0(d.calls) + '.</p>' : ''), search + pop((OP.k || 'All types') + svg(P.dn, 14), kinds, 'btn ghost', true) + btn('CSV', 'OpsTabs.opCsv()', null, 'down'))
          : OP.t === 'queues' ? card('Queues', queuesHTML(true)) + card('Running and waiting (' + live.length + ')', jobsTable(live, 'Nothing is running or waiting.')) : OP.t === 'alerts' ? card('Alerts (' + bad + ')', alertsHTML(d.alerts)) : healthHTML(true));
  }
  async function operations() {
    OP.d = await j('/api/ops/operations?hours=' + OP.h);
    return '<div class=tp>' + header('Operations', 'What your agents, models and jobs are doing, from their own records.', '<div class=tp-act id=op-act>' + opAct() + '</div>') + '<div id=op>' + opsBody() + '</div>' + await OpsTeam.feeds().catch(function () { return ''; }) + '</div>';
  }
  function opAct() { return seg(RANGE, String(OP.h), 'OpsTabs.opRange') + '<button class=tp-ib onclick="OpsTabs.opLoad()" title="Refresh" aria-label="Refresh">' + svg(P.again, 15) + '</button>'; }
  async function opLoad(quiet) { try { var h = OP.h, d = await j('/api/ops/operations?hours=' + h); if (h !== OP.h || !$('op')) return; OP.d = d; var sh = document.querySelector('.tp-sh'), open = sh && sh.open; put('op', opsBody()); sh = document.querySelector('.tp-sh'); if (sh && open) sh.open = true; put('op-act', opAct()); } catch (x) { if (!quiet) alert(x.message); } }

  // ══ Connections ══════════════════════════════════════════════════════════════════════════════════════════
  var CN = { t: 'all', q: '', s: '', c: '', grid: false, sort: 1, rows: [], gov: null };
  var CI = { Files: 'doc', APIs: 'web', Databases: 'data', Healthcare: 'plus', Enterprise: 'box', 'AI models': 'cube', 'Your office': 'ask', Compute: 'box' };
  // Every system there is a record of, then the ones that could be connected; Connections and Network both show this list
  async function cnLoad() {
    var r = await Promise.all([j('/api/ops/integrations'), j('/api/ops/sensor').catch(function () { return null; }), j('/api/engine/state').catch(function () { return null; }), j('/api/program/home'), j('/api/ops/governance').catch(function () { return null; })]);
    var I = r[0], s = r[1], E = r[2], w = r[3].watching, rows = [], add = function (o) { rows.push(Object.assign({ perm: '', sync: null, note: '', menu: [] }, o)); };
    var cat = {}; I.catalog.forEach(function (c) { if (c.kind) cat[c.kind] = c.group; });
    I.connectors.forEach(function (c) { var h = c.history && c.history[0], can = ADMIN && ['webhook', 'extension'].indexOf(c.kind) < 0;
      add({ name: c.name, cat: cat[c.kind] || (/health/.test(c.kind) ? 'Healthcare' : 'Your office'), note: c.synthetic ? 'made-up data' : c.kind, st: c.health === 'ok' ? 'Connected' : c.health === 'new' ? 'Not read yet' : 'Needs attention', perm: c.permissions.map(function (p) { return p[0].toUpperCase() + p.slice(1); }).join(', '), sync: h && (h.finished_at || h.started_at), err: h && h.error, menu: (can ? [['Read it now', 'OpsTabs.sync(' + c.id + ')']] : []).concat([['Tables and history', '#integrations']]) }); });
    add({ name: 'Browser add-on', cat: 'Your office', note: 'watches the screens your staff agreed to', st: w.joined ? 'Connected' : 'Not connected', perm: 'Screens and timing, never names', sync: null, menu: [['Open', '#program']] });
    if (s) add({ name: 'Ops Agents sensor', cat: 'Your office', note: 'events and proposed actions', st: s.online ? 'Connected' : s.connected ? 'Needs attention' : 'Not connected', perm: 'Sends events; actions need a yes', sync: s.tokens.map(function (t) { return t.last_seen_at; }).filter(Boolean).sort().pop() || null, menu: [['Tokens', '#integrations']] });
    if (E) {
      Object.keys(E.connected || {}).forEach(function (k) { add({ name: k[0].toUpperCase() + k.slice(1), cat: 'AI models', note: E.connected[k].blocked || 'an outside AI model', st: E.connected[k].blocked ? 'Needs attention' : 'Connected', perm: 'Answers questions' + (E.connected[k].may_train ? ', may train your models' : ''), menu: [['Settings', '/models/engine']] }); });
      add({ name: E.cloud.name ? 'GPU cloud: ' + E.cloud.name : 'GPU cloud', cat: 'Compute', note: E.cloud.blocked || E.cloud.gpu || 'trains bigger models', st: E.cloud.blocked ? 'Not connected' : 'Connected', perm: E.cloud.blocked ? '' : 'Trains models', menu: [['Settings', '/models/engine']] });
    }
    var fact = I.connectors.some(function (x) { return x.industry && x.industry !== 'healthcare'; });
    I.catalog.forEach(function (c) { if (/manufactur/i.test(c.group) && !fact || I.connectors.some(function (x) { return x.kind === c.kind; })) return; var ok = c.status === 'available'; add({ name: c.name, cat: c.group, note: ok ? c.sync : c.why, st: ok ? 'Not connected' : 'Not built yet', menu: ok ? [['Connect', '#integrations']] : [] }); });
    CN.rows = rows; CN.gov = r[4]; CN.sensor = s; CN.engine = E; return rows;
  }
  async function connections() {
    var rows = await cnLoad();
    if (!rows.some(function (r) { return r.name === CN.pick; })) CN.pick = (rows.filter(function (r) { return r.st === 'Connected'; })[0] || rows[0]).name;
    return frame('Connections', 'The software and data your agents and models use.', pop(svg(P.key, 15) + 'Manage credentials', [['Sensor tokens', '#integrations'], ['Your model API keys', '#inference'], ['Outside AI and cloud keys', '/models/engine']], 'btn ghost', true) + (ADMIN ? lnk('Add connection', '#integrations', 'or', 'plus') : ''), '<div id=cn class=tp-grow>' + cnBody() + '</div>');
  }
  var CS = { Connected: 'on', 'Needs attention': 'bad', 'Not read yet': 'wait', 'Not connected': '', 'Not built yet': '' };
  function cnState(s) { return '<span class="tp-p dt ' + CS[s] + '">' + s + '</span>'; }
  function cnList() {
    var R = CN.rows.filter(function (r) { return (!CN.s || r.st === CN.s) && (!CN.c || r.cat === CN.c) && has(CN.q, [r.name, r.cat, r.note, r.st, r.perm].join(' ')); }), o = Object.keys(CS);
    R = R.slice().sort(function (a, b) { return CN.sort === 1 ? o.indexOf(a.st) - o.indexOf(b.st) : a.name.localeCompare(b.name) * (CN.sort === 2 ? 1 : -1); });
    var nm = function (r) { return name(CI[r.cat] || 'plug', '', r.name, r.err || r.note, 'OpsTabs.cnPick', CN.rows.indexOf(r)); }, sel = String(CN.rows.findIndex(function (r) { return r.name === CN.pick; }));
    if (CN.grid) return R.length ? '<div class="tp-grid tp-w">' + R.map(function (r) { return '<div class="tp-gc' + (r.name === CN.pick ? ' on' : '') + '">' + nm(r) + '<div class=tp-gf>' + cnState(r.st) + '<small>' + e(r.cat) + '</small></div></div>'; }).join('') + '</div>' : '<div class=tp-none>Nothing matches.</div>';
    return rows(['<button onclick="OpsTabs.cnSort()">Name <i>↕</i></button>', 'Category', 'Status', 'Last read', ''], R.map(function (r) { return { id: String(CN.rows.indexOf(r)), c: [nm(r), e(r.cat), cnState(r.st), at(r.sync), r.menu.length ? dots(r.menu) : ''] }; }), sel, 'OpsTabs.cnPick', 'Nothing matches.');
  }
  function cnPanel() {
    var r = CN.rows.filter(function (x) { return x.name === CN.pick; })[0]; if (!r) return panel();
    return panel({ icon: CI[r.cat] || 'plug', title: r.name, sub: r.cat, state: cnState(r.st), about: r.err || (r.st === 'Not built yet' ? 'Not available yet. It still needs: ' + r.note : r.note[0].toUpperCase() + r.note.slice(1)), kv: [['What it may do', e(r.perm || (r.st === 'Not connected' ? 'Nothing until you connect it' : ''))], ['Last read', r.sync ? at(r.sync) : 'Never'], ['Access', r.cat === 'AI models' || r.cat === 'Compute' ? '' : 'Read-only']],
      acts: r.menu.map(function (x, i) { return /^[#\/]/.test(x[1]) ? lnk(x[0], x[1], i ? 'ghost' : 'or') : btn(x[0], x[1], i ? 'ghost' : 'or'); }).join('') });
  }
  function opt(v, cur, l) { return '<option value="' + e(v) + '"' + (v === cur ? ' selected' : '') + '>' + e(l || v) + '</option>'; }
  function cnBody() {
    var cnt = function (x) { return CN.rows.filter(function (r) { return r.st === x; }).length; };
    var cats = CN.rows.map(function (r) { return r.cat; }).filter(function (c, i, a) { return a.indexOf(c) === i; }).sort(), g = CN.gov;
    var bar = '<div class=tp-tabs role=group><button class="' + (CN.t === 'all' ? 'on' : '') + '" aria-pressed=' + (CN.t === 'all') + ' onclick="OpsTabs.cn(\'t\',\'all\')">All connections (' + CN.rows.length + ')</button>' + pop((CN.c || 'Categories') + svg(P.dn, 14), [['All', "OpsTabs.cn('c','')", !CN.c]].concat(cats.map(function (c) { return [c, "OpsTabs.cn('c','" + c + "')", CN.c === c]; })), 'tp-tb') + '<button class="' + (CN.t === 'pol' ? 'on' : '') + '" aria-pressed=' + (CN.t === 'pol') + ' onclick="OpsTabs.cn(\'t\',\'pol\')">Access policies</button></div>';
    bar = strip([['plug', cnt('Connected'), 'Connected', 'g'], ['warn', cnt('Needs attention') + cnt('Not read yet'), 'Need attention', cnt('Needs attention') ? 'b' : ''], ['plus', cnt('Not connected'), 'Ready to connect'], ['clock', cnt('Not built yet'), 'Not built yet']]) + bar;
    if (CN.t === 'pol') return bar + (g ? card('What agents may do with these systems', '<div class=tp-pad><p><b>' + ({ observe: 'Read-only', supervised: 'Supervised', autonomous: 'Policy-authorized' }[g.policy.mode] || e(g.policy.mode)) + (g.policy.paused ? ', and everything is stopped' : '') + '.</b> ' + ({ observe: 'Althais reads and investigates. It changes nothing.', supervised: 'Changes to connected systems wait for a person.', autonomous: 'Changes inside the limits an admin set can run; the rest wait for a person.' }[g.policy.mode] || '') + '</p><ul>' + g.boundaries.map(function (b) { return '<li>' + e(b) + '</li>'; }).join('') + '</ul></div>', more('#governance', 'Permissions and safety')) : '<div class="tp-c tp-none">Couldn’t load the policy.</div>');
    return bar + split('<div class=tp-fl>' + find('cn-q', 'Search connections…', CN.q, 'OpsTabs.cnFind') + '<span class=tp-sp></span><label class=tp-sel>Status:<select onchange="OpsTabs.cn(\'s\',this.value)">' + opt('', CN.s, 'All') + Object.keys(CS).map(function (s) { return opt(s, CN.s); }).join('') + '</select></label><label class=tp-sel>Category:<select onchange="OpsTabs.cn(\'c\',this.value)">' + opt('', CN.c, 'All') + cats.map(function (c) { return opt(c, CN.c); }).join('') + '</select></label><button class="tp-ib" aria-pressed=' + CN.grid + ' title="Show as cards" aria-label="Show as cards" onclick="OpsTabs.cn(\'grid\',' + !CN.grid + ')">' + svg(CN.grid ? P.list : P.grid, 16) + '</button></div><div id=cn-l class=tp-grow>' + cnList() + '</div>', cnPanel());
  }

  // ══ Library ══════════════════════════════════════════════════════════════════════════════════════════════
  var LB = { t: '', q: '', c: '', o: '', g: '', grid: false, sort: '', dn: false, p: 1, items: [], pick: {}, admin: false }, PER = 8;
  var LT = { Prompt: ['wait', 'ask'], Workflow: ['pur', 'flow'], 'Agent template': ['blue', 'cube'], Document: ['', 'doc'] };
  async function library() {
    var r = await j('/api/ops/library'); LB.items = r.items; LB.admin = r.admin; LB.pick = {};
    if (!item(LB.sel)) LB.sel = LB.items[0] && LB.items[0].id;
    return frame('Library', 'Prompts, workflows, agent templates and documents your team can use again.', (LB.admin ? btn('Upload', "$('lb-file').click()", 'ghost', 'up') + '<input type=file id=lb-file multiple hidden accept=".pdf,.docx,.txt,.md,.csv" onchange="OpsTabs.lbUpload(this)">' : '') + pop(svg(P.plus, 15) + 'New resource', [['Prompt', 'OpsTabs.lbEdit()'], ['Workflow: show Althais a task', '#program'], ['Model', '#modelengine']], 'btn or', true), '<div id=lb class=tp-grow>' + lbBody() + '</div>');
  }
  function lbRows() {
    var R = LB.items.filter(function (x) { return (!LB.t || x.type === LB.t) && (!LB.c || x.category === LB.c) && (!LB.o || x.owner === LB.o) && (!LB.g || (LB.g === 'yours') === x.yours) && has(LB.q, [x.name, x.about, x.type, x.category, x.owner].join(' ')); });
    if (LB.sort) R = R.slice().sort(function (a, b) { return String(a[LB.sort] || '').localeCompare(String(b[LB.sort] || '')) * (LB.dn ? -1 : 1); });
    return R;
  }
  function who(o) { return o === 'Althais' || o === 'Your team' ? '<span class=tp-ow><i class=tp-av>' + o[0] + '</i>' + o + '</span>' : '<span class=tp-ow><i class=tp-av>' + e(o.slice(0, 2).toUpperCase()) + '</i>' + e(o) + '</span>'; }
  function lbMenu(x) { var a = "'" + x.id + "'"; return dots([['View', 'OpsTabs.lbView(' + a + ')']].concat(x.text ? [['Copy', 'OpsTabs.lbCopy(' + a + ')'], ['Use', 'OpsTabs.lbUse(' + a + ')']] : [], x.open ? [['Open', x.open]] : [], x.item && x.edit ? [['Edit', 'OpsTabs.lbEdit(' + a + ')']] : [], x.edit ? [['Delete', 'OpsTabs.lbDrop(' + a + ')']] : [])); }
  function lbList() {
    var R = lbRows(), pages = Math.max(1, Math.ceil(R.length / PER)); LB.p = Math.min(LB.p, pages); var from = (LB.p - 1) * PER, S = R.slice(from, from + PER), n = Object.keys(LB.pick).length;
    var nm = function (x) { return name(LT[x.type][1], LT[x.type][0], x.name, x.about, 'OpsTabs.lbView', x.id); }, ty = function (x) { return pill(x.type, LT[x.type][0]); };
    var th = function (k, l) { return '<button onclick="OpsTabs.lbSort(\'' + k + '\')">' + l + ' <i>' + (LB.sort === k ? LB.dn ? '↓' : '↑' : '↕') + '</i></button>'; }, all = S.length && S.every(function (x) { return LB.pick[x.id]; });
    var nums = []; for (var i = 1; i <= pages; i++) if (i === 1 || i === pages || Math.abs(i - LB.p) < 3) nums.push(i); else if (nums[nums.length - 1] !== 0) nums.push(0);
    var P_ = function (p, t, l, off) { return '<button' + (off ? ' disabled' : '') + ' class="' + (p === LB.p && l === undefined ? 'on' : '') + '" aria-label="' + (l || 'Page ' + p) + '" onclick="OpsTabs.lb(\'p\',' + p + ')">' + t + '</button>'; };
    return (n ? '<div class=tp-sl><b>' + n + ' selected</b>' + btn('Download list', 'OpsTabs.lbCsv()', 'ghost sm') + btn('Clear', "OpsTabs.lbPick('')", 'ghost sm') + '</div>' : '') + (!S.length ? '<div class=tp-none>' + (LB.t === 'Document' && !LB.q ? 'No documents yet.' + (LB.admin ? ' Upload one and the assistant can answer from it.' : '') : 'Nothing matches.') + '</div>' :
      LB.grid ? '<div class="tp-grid tp-w">' + S.map(function (x) { return '<div class="tp-gc' + (x.id === LB.sel ? ' on' : '') + '">' + nm(x) + lbMenu(x) + '<div class=tp-gf>' + ty(x) + '<small>' + e(x.category) + '</small></div></div>'; }).join('') + '</div>' :
        '<div class="chk tp-grow">' + rows(['<input type=checkbox aria-label="Select this page"' + (all ? ' checked' : '') + ' onchange="OpsTabs.lbPick(\'*\',this.checked)">', th('name', 'Name'), 'Type', 'Category', 'Owner', th('updated', 'Updated'), ''], S.map(function (x) { return { id: x.id, c: ['<input type=checkbox aria-label="Select ' + e(x.name) + '"' + (LB.pick[x.id] ? ' checked' : '') + ' onchange="OpsTabs.lbPick(\'' + x.id + '\',this.checked)">', nm(x), ty(x), e(x.category), who(x.owner), x.updated ? at(x.updated) : '<span class=muted>Built in</span>', lbMenu(x)] }; }), LB.sel, 'OpsTabs.lbView', '') + '</div>') +
      '<div class=tp-pg><span>' + (R.length ? from + 1 + '–' + (from + S.length) + ' of ' + R.length : '0 of 0') + '</span><div>' + P_(LB.p - 1, '‹', 'Previous page', LB.p < 2) + nums.map(function (p) { return p ? P_(p, p) : '<span>…</span>'; }).join('') + P_(LB.p + 1, '›', 'Next page', LB.p >= pages) + '</div></div>';
  }
  function lbBody() {
    var n = function (t) { return LB.items.filter(function (x) { return x.type === t; }).length; }, un = function (k) { return LB.items.map(function (x) { return x[k]; }).filter(function (v, i, a) { return a.indexOf(v) === i; }).sort(); }, sel = function (k, l, O) { return '<label class=tp-sel><select aria-label="' + l + '" onchange="OpsTabs.lb(\'' + k + '\',this.value)">' + opt('', LB[k], l) + O.map(function (o) { return Array.isArray(o) ? opt(o[0], LB[k], o[1]) : opt(o, LB[k]); }).join('') + '</select></label>'; };
    return tabs([['', 'All resources (' + LB.items.length + ')'], ['Prompt', 'Prompts (' + n('Prompt') + ')'], ['Workflow', 'Workflows (' + n('Workflow') + ')'], ['Agent template', 'Agent templates (' + n('Agent template') + ')'], ['Document', 'Documents (' + n('Document') + ')']], LB.t, 'OpsTabs.lbTab') +
      split('<div class=tp-fl>' + find('lb-q', 'Search library…', LB.q, 'OpsTabs.lbFind') + sel('t', 'Type', Object.keys(LT)) + sel('c', 'Category', un('category')) + sel('o', 'Owner', un('owner')) + sel('g', 'Made by', [['yours', 'Your team'], ['built', 'Althais']]) + '<span class=tp-sp></span>' + seg([['list', svg(P.list, 16), 'Rows'], ['grid', svg(P.grid, 16), 'Cards']], LB.grid ? 'grid' : 'list', 'OpsTabs.lbView2') + '</div><div id=lb-l class=tp-grow>' + lbList() + '</div>', lbPanel(item(LB.sel)));
  }
  function lbPanel(x) {
    if (!x) return panel(); var id = "'" + x.id + "'";
    return panel({ icon: LT[x.type][1], tone: LT[x.type][0], title: x.name, sub: x.type + ' · ' + x.category, about: x.text ? '' : x.about, kv: [['Owner', who(x.owner)], ['Updated', x.updated ? at(x.updated) : 'Built in'], ['Would need', x.needs ? e(x.needs.join(', ')) : ''], ['Steps', x.steps && x.steps.length ? String(x.steps.length) : '']],
      html: (x.text ? '<pre>' + e(x.text) + '</pre>' : '') + (x.steps && x.steps.length ? '<ol>' + x.steps.map(function (s) { return '<li>' + e(s) + '</li>'; }).join('') + '</ol>' : ''),
      acts: (x.text ? btn('Use', 'OpsTabs.lbUse(' + id + ')', 'or') + btn('Copy', 'OpsTabs.lbCopy(' + id + ')') : x.open ? lnk('Open', x.open, 'or') : '') + (x.item && x.edit ? btn('Edit', 'OpsTabs.lbEdit(' + id + ')') : '') });
  }
  function item(id) { return LB.items.filter(function (x) { return x.id === id; })[0]; }
  function dlg(h) { var d = $('lb-d'); d.innerHTML = h; if (!d.open) d.showModal(); d.onclick = function (ev) { if (ev.target === d) d.close(); }; }
  var shut = '<button class=tp-ib type=button aria-label=Close onclick="this.closest(\'dialog\').close()">' + svg('<path d="M6 6l12 12M18 6 6 18"/>', 16) + '</button>';

  // ══ Agents ═══════════════════════════════════════════════════════════════════════════════════════════════
  var AG = { list: [], hid: 0, k: '', q: '', f: '', t: 'flow', d: null, z: 1, open: '' };
  async function agents(key) {
    var L = (await j('/api/agents/status')).agents; if (key && !L.some(function (a) { return a.key === key; })) return null;
    var box = document.querySelector('.tp-as'); AG.top = box ? box.scrollTop : AG.top || 0; AG.list = L.filter(function (a) { return !a.hidden || a.key === key; }); AG.hid = L.length - AG.list.length;
    var k = key || AG.k; if (!AG.list.some(function (a) { return a.key === k; })) k = AG.list[0].key; if (k !== AG.k) { AG.t = 'flow'; AG.open = ''; }
    AG.d = await j('/api/ops/agent-view/' + k); AG.k = k;
    return '<div class="tp tp-ag"><div class=tp-al1><div class=tp-ah><h1>Agents</h1>' + pop(svg(P.plus, 15) + 'New agent', [['Show Althais a task once', '#program'], ['Start from a finding', '#findings'], ['Train a model', '#modelengine']], 'btn or', true) + '</div><div id=ag-l>' + agList() + '</div></div><div class=tp-am id=ag-m>' + agMain() + '</div><div class=tp-ar id=ag-r>' + agSide() + '</div></div>';
  }
  function agList() {
    var on = AG.list.filter(function (a) { return a.on; }).length, chip = function (k, l) { return '<button class="' + (AG.f === k ? 'on' : '') + '" aria-pressed=' + (AG.f === k) + ' onclick="OpsTabs.agF(\'' + k + '\')">' + l + '</button>'; };
    var R = AG.list.filter(function (a) { return (!AG.f || (AG.f === 'on') === !!a.on) && has(AG.q, a.name + ' ' + a.about + ' ' + a.text); });
    return '<div class=tp-fl>' + find('ag-q', 'Search agents…', AG.q, 'OpsTabs.agFind') + '</div><div class=tp-chips>' + chip('', 'All (' + AG.list.length + ')') + chip('on', 'On (' + on + ')') + chip('off', 'Off (' + (AG.list.length - on) + ')') + '</div><div class=tp-as>' + (R.map(function (a) {
      return '<a href="#employees/' + a.key + '" class="' + (a.key === AG.k ? 'on' : '') + '"' + (a.key === AG.k ? ' aria-current=true' : '') + '>' + ORB.dot(a.key, 28) + '<span title="' + e(a.about) + '"><span><b>' + e(a.name) + '</b>' + agentState(a) + '</span><small>' + e(a.about) + '</small></span></a>'; }).join('') || '<div class=tp-none>No agent matches.</div>') + '</div>' + (AG.hid ? '<p class="small muted">' + plural(AG.hid, 'billing agent') + ' appear once your clinic adds claim files.</p>' : '');
  }
  function agMain() {
    var d = AG.d, r = d.registry, act = lnk('Open', d.where, r && ADMIN ? 'ghost' : 'or', 'play');
    if (r && ADMIN) act += r.status === 'approval_required' ? btn('Turn off', "OpsTabs.agSet('disabled',this)", 'ghost') : r.can_turn_on ? btn('Turn on', "OpsTabs.agSet('approval_required',this)", 'or') : r.status === 'disabled' ? btn('Turn on suggestions', "OpsTabs.agSet('shadow',this)", 'or') : btn('Turn off', "OpsTabs.agSet('disabled',this)", 'ghost');
    var T = [['flow', 'Workflow'], ['runs', 'Executions' + (d.runs.length ? ' (' + d.runs.length + ')' : '')], ['trace', 'Traces'], ['appr', 'Approvals' + (d.waiting.length ? ' (' + d.waiting.length + ')' : '')], ['ver', 'Versions' + (d.versions.length ? ' (' + d.versions.length + ')' : '')]], none = d.tracked === 'none' ? 'This agent’s runs aren’t recorded yet, so there is nothing to list.' : 'It hasn’t run in the last 90 days.';
    var B = { flow: flowHTML, runs: function () { return '<div class="tp-c tall">' + table(['Run ID', 'Work', 'Details', 'Status', 'Duration', 'Finished'], d.runs.map(function (x) { return ['<code>' + e(x.id) + '</code>', e(x.name), '<span class="tp-cut muted" title="' + e(x.error || x.sub) + '">' + e(x.error || x.sub) + '</span>', st(x.status), took(x.seconds), at(x.ended || x.at)]; }), none) + '</div>'; },
      trace: function () { return d.traces.length ? d.traces.map(function (t) { return '<details class="tp-c tp-tr"><summary class=tp-ch><span><code>' + e(t.id) + '</code> ' + e(t.sub) + '</span><div>' + st(t.status === 'stopped' ? 'handed' : t.status) + '<span class=muted>' + at(t.at) + '</span>' + svg(P.dn, 15) + '</div></summary><ol>' + t.steps.map(function (s) { return '<li class="' + (s.ok ? '' : 'bad') + '">' + svg(s.ok ? P.ok : P.bad, 15) + '<span>' + e(s.n + '. ' + s.say) + (s.outcome && s.outcome !== 'ok' && s.outcome !== 'done' ? ' <small class=muted>' + e(s.outcome) + '</small>' : '') + '</span><time>' + new Date(s.at).toLocaleTimeString() + '</time></li>'; }).join('') + '</ol>' + (t.note ? '<p class=tp-pad>' + e(t.note) + '</p>' : '') + '</details>'; }).join('') : '<div class="tp-c tp-none"><b>No traces yet</b>' + (d.steps.length ? 'Each run is logged step by step here.' : 'This agent doesn’t log its runs step by step.') + '</div>'; },
      appr: function () { return '<div class="tp-c tall">' + table(['ID', 'Work', 'Details', 'Status', 'Since'], d.waiting.map(function (x) { return ['<code>' + e(x.id) + '</code>', '<a class=tp-n href="' + e(x.href) + '"><b>' + e(x.name) + '</b></a>', e(x.sub || '—'), st(x.status), agoText(x.at)]; }), 'Nothing of this agent’s is waiting for a yes.') + '</div>'; },
      ver: function () { return '<div class="tp-c tall">' + table(['Change', 'By', 'When'], d.versions.map(function (x) { return [e(x.what), e(x.by), at(x.at)]; }), 'Nothing about this agent has been changed yet.') + '</div>'; } };
    return '<div class=tp-ah2><div>' + ORB.dot(d.key, 44) + '<div><h2>' + e(d.name) + ' ' + agentState(d) + '</h2><p title="' + e(d.about) + '">' + e(d.about) + '</p></div></div><div class=tp-act>' + act + '</div></div>' + tabs(T, AG.t, 'OpsTabs.agTab') + '<div id=ag-b class=' + AG.t + '>' + B[AG.t]() + (/runs|appr/.test(AG.t) && /insurance_check|visit_fix/.test(d.key) ? '<div id=pg-ehr data-title="Latest work"></div>' : '') + '</div>';
  }
  function flowHTML() {
    var f = AG.d.flow; if (!f.trigger) return '';
    var node = function (x, c, i) { return '<div class="tp-nd ' + (c || '') + '">' + svg(P[i || 'doc'], 18) + '<span><b>' + e(x[0]) + '</b>' + (x[1] ? '<small>' + e(x[1]) + '</small>' : '') + '</span>' + (x[2] ? '<em>' + e(x[2]) + '</em>' : '') + '</div>'; }, arrow = '<i class=tp-ar1></i>';
    var side = function (rows, l, c) { return '<div class=tp-br><span class="tp-yn ' + c + '">' + l + '</span>' + rows.map(function (x) { return arrow + node(x, c === 'y' ? '' : 'warn', c === 'y' ? 'ok' : 'warn'); }).join('') + '<i class=tp-dn></i></div>'; };
    return '<div class=tp-cv>' + (AG.d.steps.length ? '<details class="tp-pop tp-all"><summary class="btn ghost sm">All ' + AG.d.steps.length + ' steps' + svg(P.dn, 14) + '</summary><div><ol>' + AG.d.steps.map(function (s) { return '<li>' + e(s) + '</li>'; }).join('') + '</ol><p class="small muted">It stops and asks a person at ' + e(AG.d.stops.join(', ')) + '.</p></div></details>' : '') + '<div class=tp-zm><button class=tp-ib title="Fit to the window" aria-label="Fit to the window" onclick="OpsTabs.zoom(0)">' + svg(P.fit, 15) + '</button><span><button aria-label="Zoom out" onclick="OpsTabs.zoom(-1)">' + svg(P.less, 14) + '</button><b id=tp-z>' + Math.round(AG.z * 100) + '%</b><button aria-label="Zoom in" onclick="OpsTabs.zoom(1)">' + svg(P.plus, 14) + '</button></span></div><div class=tp-fw id=tp-fw style="zoom:' + AG.z + '">' +
      node(f.trigger, 'go', 'play') + f.steps.map(function (s) { return arrow + node(s, '', s[2] === 'Browser extension' ? 'web' : s[2] ? 'data' : 'doc'); }).join('') + arrow + '<div class=tp-ask><span>' + e(f.ask) + '</span></div><i class=tp-fork></i><div class=tp-brs>' + side(f.yes, 'Yes', 'y') + side(f.no, 'No', 'n') + '</div><i class=tp-join></i>' + arrow + node([f.end, ''], 'end', 'ok') + '</div></div>';
  }
  function zoomed() { $('tp-fw').style.zoom = AG.z; $('tp-z').textContent = Math.round(AG.z * 100) + '%'; }
  // The diagram takes the size of the space it has, so the page never needs scrolling (on a phone it keeps a readable size instead)
  function perPage() {
    var w = document.querySelector('#lb-l .tp-w'), t = w && w.querySelector('tbody tr'); if (!t || !one()) return;
    var n = Math.max(3, Math.floor((w.parentNode.parentNode.clientHeight - 46 - w.querySelector('thead').offsetHeight) / t.offsetHeight)); if (n !== PER) { PER = n; put('lb-l', lbList()); }
  }
  function fit() {
    perPage();
    var f = $('tp-fw'); if (!f || !f.offsetWidth) return; var c = f.parentNode, s = getComputedStyle(c); f.style.zoom = 1;
    var w = (c.clientWidth - 20) / f.offsetWidth, small = matchMedia('(max-width:980px)').matches, h = small ? 1 : (c.clientHeight - parseFloat(s.paddingTop) - parseFloat(s.paddingBottom)) / f.offsetHeight;
    AG.z = Math.max(small ? .7 : .4, Math.min(1, Math.floor(Math.min(w, h) * 100) / 100)); zoomed();
    while (!small && AG.z > .4 && (c.scrollHeight > c.clientHeight || c.scrollWidth > c.clientWidth)) { AG.z = Math.round(AG.z * 100 - 2) / 100; zoomed(); }      // small text wraps a little differently
    var side = $('ag-r'), rows = [].slice.call(side.querySelectorAll('.tp-rr>div')); rows.forEach(function (x) { x.hidden = false; });      // as many recent runs as there is room for
    if (!small) while (rows.length > 1 && side.scrollHeight > side.clientHeight) rows.pop().hidden = true;
  }
  function agSide() {
    var d = AG.d, r = d.registry, kv = [['Status', '<span class="tp-p dt ' + (d.on ? 'on' : '') + '">' + (d.on ? 'On' : 'Off') + '</span>'], ['Now', e(d.text)]];
    if (r) kv.push(['Mode', { approval_required: 'A person approves', shadow: 'Suggestions only', disabled: 'Turned off' }[r.status]]);
    if (r && r.eval_score != null) kv.push(['Test score', r.eval_score ? Math.round(r.eval_score * 100) + '%, needs ' + Math.round(r.min_eval * 100) + '%' : r.min_eval ? 'Not scored yet' : 'Scripted check']);
    if (r) { kv.push(['Runs in', e(String(r.runs_on).replace(/\s*\(\w+\.py\)/g, ''))]); if (r.by && r.by !== 'system') kv.push(['Changed by', e(r.by)]); }
    kv.push(['Last activity', d.at ? at(d.at) : d.runs[0] ? at(d.runs[0].at) : 'None recorded']);
    var sc = { Connected: 'on', Test: 'blue', 'Needs attention': 'bad', Public: '' };
    return card('Agent details', '<dl class=tp-kv>' + kv.map(function (x) { return '<dt>' + x[0] + '</dt><dd' + (x[1][0] === '<' ? '' : ' title="' + x[1] + '"') + '>' + x[1] + '</dd>'; }).join('') + '</dl>' + (d.gap ? '<p class="small muted tp-pad tp-gap" title="' + e(d.gap) + '">' + e(d.gap) + '</p>' : '') + (d.error ? '<p class="small err tp-pad tp-gap" title="' + e(d.error) + '">' + e(d.error) + '</p>' : '')) +
      card('Connected systems (' + d.systems.length + ')', d.systems.length ? '<div class=tp-sy>' + d.systems.map(function (s) { return '<div><span class=tp-ico>' + svg(P[/extension/i.test(s.name) ? 'web' : /file/i.test(s.name) ? 'doc' : 'data'], 15) + '</span><span><b>' + e(s.name) + '</b><small title="' + e(s.sub) + '">' + e(s.sub) + '</small></span>' + pill(s.status, sc[s.status] || '') + '</div>'; }).join('') + '</div>' : '<div class=tp-none>It works inside Althais only.</div>', '<a class=tp-ib href="#connections" title="Connections" aria-label="Connections">' + svg(P.plus, 15) + '</a>') +
      card('Recent runs', d.runs.length ? '<div class=tp-rr>' + d.runs.slice(0, 5).map(function (x) { return '<div class="' + x.status + '">' + svg(P[x.status === 'done' ? 'ok' : x.status === 'failed' ? 'bad' : x.status === 'running' ? 'clock' : 'warn'], 15) + '<code>' + e(x.id) + '</code><span>' + took(x.seconds) + '</span><time>' + agoText(x.at) + '</time></div>'; }).join('') + '</div>' : '<div class=tp-none>' + (d.tracked === 'none' ? 'Its runs aren’t recorded.' : 'No runs yet.') + '</div>', d.runs.length ? '<button class=tp-more onclick="OpsTabs.agTab(\'runs\')">View all' + svg(P.go, 14) + '</button>' : '');
  }

  // ── the frame Environments, Datasets, Library and Connections share: figures, a table that fills the page, and the picked row's details ──
  function strip(T) { return '<div class=tp-strip>' + T.map(function (t) { return '<div class="' + (t[3] || '') + '"><span class=tp-ico>' + svg(P[t[0]], 17) + '</span><span><b>' + t[1] + '</b><small>' + t[2] + '</small></span></div>'; }).join('') + '</div>'; }
  function rows(h, R, sel, call, none) {
    return R.length ? '<div class=tp-w><table class="tp-t pick"><thead><tr>' + h.map(function (x) { return '<th>' + x + '</th>'; }).join('') + '</tr></thead><tbody>' + R.map(function (r) {
      return '<tr class="' + (r.id === sel ? 'on' : '') + '" aria-selected=' + (r.id === sel) + ' onclick="if(!event.target.closest(\'a,input,details,.tp-n\'))' + call + "('" + r.id + "')\">" + r.c.map(function (c) { return '<td>' + c + '</td>'; }).join('') + '</tr>'; }).join('') + '</tbody></table></div>' : '<div class=tp-none>' + none + '</div>';
  }
  function name(icon, tone, title, sub, call, id) { return '<button class=tp-n onclick="' + call + "('" + id + "')\"><span class=\"tp-ic " + (tone || '') + '">' + svg(P[icon] || P.doc, 17) + '</span><span><b>' + e(title) + '</b><small title="' + e(sub) + '">' + e(sub) + '</small></span></button>'; }
  // The panel on the right: {icon, tone, title, sub, state, about, kv, html, acts}
  function panel(x) {
    if (!x) return '<div class=tp-none>Pick a row to see its details.</div>';
    return '<div class=tp-ph><span class="tp-ic ' + (x.tone || '') + '">' + svg(P[x.icon] || P.doc, 20) + '</span><div><h2>' + e(x.title) + '</h2><small>' + e(x.sub || '') + '</small></div></div><div class=tp-pb>' + (x.state ? '<p>' + x.state + '</p>' : '') + (x.about ? '<p>' + e(x.about) + '</p>' : '') +
      '<dl class=tp-kv>' + (x.kv || []).filter(function (k) { return k && k[1] != null && k[1] !== ''; }).map(function (k) { return '<dt>' + k[0] + '</dt><dd>' + k[1] + '</dd>'; }).join('') + '</dl>' + (x.html || '') + '</div>' + (x.acts ? '<div class=tp-pf>' + x.acts + '</div>' : '');
  }
  function frame(title, lead, act, inner) { return '<div class="tp tp-full">' + header(title, lead, '<div class=tp-act>' + act + '</div>') + inner + '<dialog id=lb-d class=tp-dlg></dialog></div>'; }
  var split = function (list, side) { return '<div class=tp-sp2><section class="tp-c tp-fill">' + list + '</section><aside class="tp-c tp-insp" id=tp-insp aria-label="Details">' + side + '</aside></div>'; };
  // picking a row: the panel beside it, or a sheet over the page on a phone
  function show(html) { if (one() && $('tp-insp')) put('tp-insp', html); else dlg('<div class=tp-sheet>' + shut + html + '</div>'); }

  // ── wiring ──
  document.addEventListener('click', function (ev) { document.querySelectorAll('details.tp-pop[open]').forEach(function (d) { if (!d.contains(ev.target) || ev.target.closest('.tp-pop>div')) d.open = false; }); });
  document.addEventListener('keydown', function (ev) { if (ev.key === 'Escape') document.querySelectorAll('details.tp-pop[open]').forEach(function (d) { d.open = false; }); });
  // a menu at the right end of a scrolling table would be cut off by it: place it on the screen instead
  document.addEventListener('toggle', function (ev) { var d = ev.target; if (!d.classList || !d.classList.contains('tp-pop') || !d.open || !d.closest('.tp-w')) return; var m = d.lastElementChild, r = d.getBoundingClientRect(); m.style.position = 'fixed'; m.style.right = innerWidth - r.right + 'px'; m.style.left = 'auto'; m.style.top = (r.bottom + m.offsetHeight + 8 > innerHeight ? r.top - m.offsetHeight - 4 : r.bottom + 4) + 'px'; }, true);
  document.addEventListener('scroll', function () { document.querySelectorAll('.tp-w details.tp-pop[open]').forEach(function (d) { d.open = false; }); }, true);
  var slow; window.addEventListener('resize', function () { clearTimeout(slow); slow = setTimeout(function () { plot(); fit(); }, 80); });
  document.addEventListener('DOMContentLoaded', function () { new MutationObserver(function () { setTimeout(function () { plot(); fit(); }, 180); }).observe($('app'), { attributes: true, attributeFilter: ['class'] }); });

  window.OpsTabs = {
    kit: { svg: svg, P: P, strip: strip, rows: rows, name: name, panel: panel, frame: frame, split: split, show: show, put: put, find: find, tabs: tabs, opt: opt, pill: pill, lnk: lnk, btn: btn, at: at, soon: soon, n0: n0, plural: plural, has: has, one: one, csv: csv, pop: pop, took: took, dots: dots, st: st, card: card, more: more, table: table, CN: CN, CI: CI, cnLoad: cnLoad, cnState: cnState, LONG: LONG },
    home: function (k, v) { HM[k] = v; put('tp-pulse', pulseHTML()); plot(); }, homePage: home, copy: copy,
    range: async function (h) { HM.h = +h; try { HM.d = await j('/api/ops/pulse?hours=' + h); } catch (x) { return alert(x.message); } put('tp-pulse', pulseHTML()); if ($('tp-long')) $('tp-long').value = h; plot(); },
    homeCsv: function () { csv('home.csv', [['From', 'Actions', 'Compute cost ($)']].concat(HM.d.points.map(function (p) { return [p.at, p.actions, p.cost]; }))); },
    operations: operations,  opTab: function (t) { OP.t = t; put('op', opsBody()); }, opRange: function (h) { OP.h = +h; put('op-act', opAct()); opLoad(); }, opLoad: function () { opLoad(); }, opFind: function (v) { OP.q = v; put('op-ex', execTable(OP.t === 'exec' ? execs() : execs().slice(0, 8))); }, opKind: function (k) { OP.k = k; put('op', opsBody()); },
    opCsv: function () { csv('executions.csv', [['ID', 'Type', 'Work', 'By', 'Status', 'Seconds', 'Cost', 'Finished', 'Details']].concat(execs().map(function (r) { return [r.id, r.kind, r.name, r.by, (ST[r.status] || [r.status])[0], r.seconds, r.cost, r.ended || r.at, r.error || r.sub]; }))); },
    connections: connections, cn: function (k, v) { CN[k] = v; if (k === 'c') CN.t = 'all'; put('cn', cnBody()); }, cnFind: function (v) { CN.q = v; put('cn-l', cnList()); }, cnPick: function (i) { CN.pick = CN.rows[i].name; put('cn-l', cnList()); show(cnPanel()); }, cnSort: function () { CN.sort = CN.sort === 2 ? 3 : 2; put('cn-l', cnList()); },
    sync: async function (id) { try { await post('/api/ops/connectors/' + id + '/sync'); } catch (x) { alert(x.message); } route(); },
    library: library, lbTab: function (t) { LB.t = t; LB.p = 1; put('lb', lbBody()); }, lb: function (k, v) { LB[k] = v; if (k === 'p') put('lb-l', lbList()); else { LB.p = 1; put('lb', lbBody()); } }, lbFind: function (v) { LB.q = v; LB.p = 1; put('lb-l', lbList()); }, lbView2: function (v) { LB.grid = v === 'grid'; put('lb', lbBody()); },
    lbSort: function (k) { LB.dn = LB.sort === k ? !LB.dn : k === 'updated'; LB.sort = k; put('lb-l', lbList()); },
    lbPick: function (id, on) { if (!id) LB.pick = {}; else (id === '*' ? lbRows().slice((LB.p - 1) * PER, LB.p * PER) : [{ id: id }]).forEach(function (x) { if (on) LB.pick[x.id] = 1; else delete LB.pick[x.id]; }); put('lb-l', lbList()); },
    lbCsv: function () { csv('library.csv', [['Name', 'Type', 'Category', 'Owner', 'Updated', 'About']].concat(LB.items.filter(function (x) { return LB.pick[x.id]; }).map(function (x) { return [x.name, x.type, x.category, x.owner, x.updated, x.about]; }))); },
    lbCopy: function (id) { copy(item(id).text); }, lbUse: function (id) { var x = item(id); try { sessionStorage.setItem('ask-fill', x.text); } catch (y) {} if (x.use === '#modelengine') copy(x.text).then(function () { location.hash = 'modelengine'; }); else location.hash = 'ask'; },
    lbView: function (id) { LB.sel = id; put('lb-l', lbList()); show(lbPanel(item(id))); },
    lbEdit: function (id) { var x = id ? item(id) : { name: '', category: '', text: '' }; dlg('<form method=dialog onsubmit="OpsTabs.lbSave(event,' + (x.item || 0) + ')"><div class=tp-dh><h2>' + (id ? 'Edit prompt' : 'New prompt') + '</h2>' + shut + '</div><label>Name<input id=lb-n required maxlength=120 value="' + e(x.name) + '"></label><label>Category<input id=lb-c maxlength=40 placeholder="Billing, front desk…" value="' + e(x.category) + '"></label><label>Prompt<textarea id=lb-x required rows=7 maxlength=8000>' + e(x.text) + '</textarea></label><p class="small muted">Everyone in billing and every admin can see it. Leave out patient names.</p><div class=tp-act><button class="btn or">Save</button></div></form>'); },
    lbSave: async function (ev, id) { ev.preventDefault(); try { await j('/api/ops/library' + (id ? '/' + id : ''), { method: id ? 'PUT' : 'POST', body: JSON.stringify({ name: $('lb-n').value, category: $('lb-c').value, text: $('lb-x').value }) }); $('lb-d').close(); route(); } catch (x) { alert(x.message); } },
    lbDrop: async function (id) { var x = item(id); if (!confirm('Delete “' + x.name + '”?')) return; try { await j(x.doc ? '/api/engine/docs/' + x.doc : '/api/ops/library/' + x.item, { method: 'DELETE' }); route(); } catch (y) { alert(y.message); } },
    lbUpload: async function (f) { var b = new FormData(); [].forEach.call(f.files, function (x) { b.append('files', x); }); b.append('who', 'biller'); try { var r = await fetch('/api/engine/docs', { method: 'POST', body: b, credentials: 'same-origin' }), d = await r.json().catch(function () { return {}; }); if (!r.ok) throw new Error(d.error || d.detail || 'The upload failed.'); LB.t = 'Document'; alert('Added. Billing and admins can get answers from it.'); route(); } catch (x) { alert(x.message); f.value = ''; } },
    agents: agents, agF: function (k) { AG.f = k; put('ag-l', agList()); }, agFind: function (v) { AG.q = v; put('ag-l', agList()); }, agTab: function (t) { AG.t = t; put('ag-m', agMain()); fit(); if ($('pg-ehr')) OpsProgram.ehr(); },
    agSet: async function (s, b) { b.disabled = true; try { await j('/api/program/registry/' + AG.d.registry.id, { method: 'PUT', body: JSON.stringify({ status: s }) }); route(); } catch (x) { alert(x.message); b.disabled = false; } },
    zoom: function (n) { if (!n) return fit(); AG.z = Math.max(.4, Math.min(1.5, Math.round((AG.z + n * .1) * 10) / 10)); zoomed(); },
    mount: function (key) { plot(); fit(); var box = document.querySelector('.tp-as'); if (box) box.scrollTop = AG.top; clearInterval(timer); if (key === 'operations') timer = setInterval(function () { if (!$('op')) return clearInterval(timer); var a = document.activeElement; if (!document.hidden && !document.querySelector('.tp-pop[open]') && !(a && a.id === 'op-q')) opLoad(true); }, 8000); }
  };
})();
