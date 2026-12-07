/* Althais Intelligence workspace (opsintel): five views (the Intelligence Architecture first) over one org's operational graph, a search, kind filters, and
   the intelligence panel for whatever node is selected. Data: /api/ops/views/*, /api/ops/expand, /api/ops/node,
   /api/ops/card, /api/ops/search. The same component serves every industry adapter. */
(function () {
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function money(v) { v = Number(v || 0); if (!v) return '$0'; return Math.abs(v) >= 1000 ? '$' + (v / 1000).toFixed(1).replace(/\.0$/, '') + 'K' : '$' + v.toLocaleString(undefined, { maximumFractionDigits: v >= 100 ? 0 : 2 }); }
  function j(u) { return fetch(u, { credentials: 'same-origin' }).then(function (r) { return r.json().then(function (b) { if (!r.ok) throw new Error(b.error || ('HTTP ' + r.status)); return b; }); }); }
  var S = function (p) { return '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' + p + '</svg>'; };
  var ICONS = {
    system: S('<ellipse cx="12" cy="6" rx="7" ry="2.6"/><path d="M5 6v6c0 1.4 3.1 2.6 7 2.6s7-1.2 7-2.6V6M5 12v6c0 1.4 3.1 2.6 7 2.6s7-1.2 7-2.6v-6"/>'),
    entity: S('<path d="M12 3.5 19.5 7.7v8.6L12 20.5 4.5 16.3V7.7z"/><path d="M4.5 7.7 12 12l7.5-4.3M12 12v8.5"/>'),
    record: S('<path d="M7 3.5h7l4 4V20a.5.5 0 0 1-.5.5h-10.5a.5.5 0 0 1-.5-.5V4a.5.5 0 0 1 .5-.5z"/><path d="M14 3.5V8h4M9 12.5h6M9 16h4"/>'),
    workflow: S('<circle cx="6" cy="6.5" r="2"/><circle cx="18" cy="17.5" r="2"/><path d="M8 6.5h6.5a3 3 0 0 1 0 6h-5a3 3 0 0 0 0 6H16"/>'),
    inefficiency: S('<path d="M12 4 21 19.5H3z"/><path d="M12 10v4.2M12 17h.01"/>'),
    agent: S('<rect x="4.5" y="8" width="15" height="11" rx="3"/><path d="M12 4.5V8M9.5 13h.01M14.5 13h.01M9.5 16h5"/>'),
    intel: S('<circle cx="12" cy="12" r="2.4"/><circle cx="5" cy="6" r="1.8"/><circle cx="19" cy="6" r="1.8"/><circle cx="5" cy="18" r="1.8"/><circle cx="19" cy="18" r="1.8"/><path d="M6.5 7.2 10.2 10.5M17.5 7.2l-3.7 3.3M6.5 16.8l3.7-3.3M17.5 16.8l-3.7-3.3"/>'),
    model: S('<path d="M12 3.5 20 8v8l-8 4.5L4 16V8z"/><path d="M4 8l8 4.5L20 8M12 12.5V20.5"/><circle cx="12" cy="12.5" r="1.2"/>'),
    exec: S('<path d="M13 3.5 5.5 13.5H11l-1 7 7.5-10H12z"/>'),
    guard: S('<path d="M12 3.5 19 6.5v5.2c0 4.2-2.9 7.4-7 8.8-4.1-1.4-7-4.6-7-8.8V6.5z"/><path d="m9 12 2.2 2.2L15.5 10"/>'),
    learn: S('<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4.5v4h-4"/>')
  };
  var KINDS = [['system', 'Systems'], ['entity', 'Entities'], ['record', 'Records'], ['workflow', 'Process'], ['inefficiency', 'Inefficiencies'], ['agent', 'Agents']];
  var VIEWS = [['architecture', 'Intelligence Architecture', 'How Althais connects, understands, discovers, models, executes, governs and improves. Live from this workspace.'],
               ['knowledge', 'Knowledge Graph', 'Systems, entities and how their records connect.'],
               ['process', 'Process Map', 'How work flows, computed from record timestamps.'],
               ['inefficiency', 'Inefficiency Map', 'Discovered problems and what they affect.'],
               ['agents', 'Agent Map', 'Agents, the problems they address, where they act.']];
  var REL_KIND = { verified: 'Verified', inferred: 'Inferred' };

  function Intel(root) {
    this.root = root; this.view = 'architecture'; this.source = 'live'; this.snap = null; this.industry = ''; this.hidden = new Set(); this.trail = [];
    root.innerHTML =
      '<div class="iw-bar"><div class="seg iw-views">' + VIEWS.map(function (v) { return '<button data-v="' + v[0] + '">' + v[1] + '</button>'; }).join('') + '</div>' +
      '<div class="seg iw-src" title="Live: this workspace now. Snapshot: a filled-in demo workspace captured from the engine, read-only."><button data-s="live">Live</button><button data-s="snapshot">Snapshot</button></div>' +
      '<select class="iw-ind" aria-label="Industry"></select><span class="syn iw-snapnote" style="display:none"></span><span class="syn iw-syn" style="display:none" title="This industry holds synthetic demo data: findings and dollars are illustrative">SYNTHETIC DATA</span><span class="iw-desc"></span>' +
      '<div class="iw-right"><div class="iw-search"><input type="text" placeholder="Search nodes and records" aria-label="Search"><div class="iw-res"></div></div></div></div>' +
      '<div class="iw-filters"><span class="iw-chips"></span>' +
      '<span class="iw-legend"><span class="iw-ln ln-verified"></span>Verified<span class="iw-ln ln-inferred"></span>Inferred<span class="iw-ln ln-recommendation"></span>Recommended<span class="iw-ln ln-loop iw-arch-only"></span><span class="iw-arch-only">Feedback loop</span></span></div>' +
      '<div class="iw-body"><div class="iw-wrap"><div class="iw-canvas"></div><div class="iw-hint"></div></div><aside class="iw-panel" aria-label="Intelligence panel"></aside></div>';
    var self = this;
    this.$ = function (s) { return root.querySelector(s); };
    this.g = new window.OpsGraph(this.$('.iw-canvas'), {
      icons: ICONS,
      onSelect: function (id) { if (id) self.open(id, true); else self.close(); },
      onExpand: function (id) { if (self.snapshot()) return Promise.resolve(null); return j('/api/ops/expand?industry=' + encodeURIComponent(self.industry) + '&node=' + encodeURIComponent(id)).then(function (d) {
        self.hint(d.total > d.shown ? 'Showing ' + d.shown + ' of ' + d.total.toLocaleString() + ' (records cited by findings first). Search to find others.' : ''); return d; }); }
    });
    this.$('.iw-views').addEventListener('click', function (e) { var b = e.target.closest('button'); if (b) { self.view = b.dataset.v; self.load(); } });
    this.$('.iw-src').addEventListener('click', function (e) { var b = e.target.closest('button'); if (b && b.dataset.s !== self.source) { self.source = b.dataset.s; self.load(); } });
    this.$('.iw-ind').addEventListener('change', function (e) { self.industry = e.target.value; self.load(); });
    this.$('.iw-filters').addEventListener('click', function (e) {
      var b = e.target.closest('.iw-chip'); if (!b) return;
      b.classList.toggle('on'); if (b.classList.contains('on')) self.hidden.delete(b.dataset.k); else self.hidden.add(b.dataset.k);
      self.g.setHidden(new Set(self.hidden));
    });
    var inp = this.$('.iw-search input'), res = this.$('.iw-res'), timer;
    inp.addEventListener('input', function () {
      var q = inp.value; var on = self.g.search(q);
      clearTimeout(timer);
      if (q.trim().length < 2) { res.innerHTML = ''; res.classList.remove('open'); return; }
      timer = setTimeout(function () {
        j('/api/ops/search?industry=' + encodeURIComponent(self.industry) + '&q=' + encodeURIComponent(q)).then(function (d) {
          var canvas = on.slice(0, 6).map(function (id) { var n = self.g.nodes.get(id); return { id: id, label: n.label, sub: 'On canvas · ' + (n.sub || n.kind) }; });
          var more = d.results.filter(function (r) { return on.indexOf(r.id) < 0; }).slice(0, 10);
          var all = canvas.concat(more);
          res.innerHTML = all.length ? all.map(function (r) { return '<button data-id="' + esc(r.id) + '"><b>' + esc(r.label) + '</b><span>' + esc(r.sub) + '</span></button>'; }).join('') : '<div class="iw-none">No matches</div>';
          res.classList.add('open');
        });
      }, 160);
    });
    inp.addEventListener('keydown', function (e) { if (e.key === 'Enter') { var b = res.querySelector('button'); if (b) b.click(); } if (e.key === 'Escape') { inp.value = ''; self.g.search(''); res.classList.remove('open'); } });
    res.addEventListener('click', function (e) { var b = e.target.closest('button'); if (!b) return; res.classList.remove('open'); self.go(b.dataset.id); });
    document.addEventListener('click', function (e) { if (!e.target.closest('.iw-search')) res.classList.remove('open'); });
    this.$('.iw-panel').addEventListener('click', function (e) {
      var a = e.target.closest('[data-go]'); if (a) { e.preventDefault(); self.go(a.dataset.go, a.dataset.rel, a.dataset.relkind); return; }
      if (e.target.closest('.ip-close')) { self.g.select(null, true); }
      if (e.target.closest('.ip-back')) { self.trail.pop(); var prev = self.trail.pop(); if (prev) self.go(prev); }
      var act = e.target.closest('[data-act]'); if (act) self.decide(act.dataset.fid, act.dataset.act);
    });
  }
  var P = Intel.prototype;
  P.chips = function (bands) {
    var hidden = this.hidden, items = bands ? bands.map(function (b, i) { return ['band:' + i, (i + 1) + ' · ' + b.title, b.kind]; }) : KINDS.map(function (k) { return [k[0], k[1], k[0]]; });
    this.$('.iw-chips').innerHTML = items.map(function (k) { return '<button class="iw-chip' + (hidden.has(k[0]) ? '' : ' on') + '" data-k="' + esc(k[0]) + '"><span class="iw-kd k-' + esc(k[2]) + '"></span>' + esc(k[1]) + '</button>'; }).join('');
    this.root.classList.toggle('iw-arch', !!bands);
  };
  P.hint = function (t) { var el = this.$('.iw-hint'); el.textContent = t; el.classList.toggle('on', !!t); };

  P.load = function () {
    var self = this;
    this.root.querySelectorAll('.iw-views button').forEach(function (b) { b.classList.toggle('on', b.dataset.v === self.view); });
    this.$('.iw-desc').textContent = VIEWS.filter(function (v) { return v[0] === self.view; })[0][2];
    this.close(); this.hint('');
    var arch = this.view === 'architecture';
    this.$('.iw-src').style.display = arch ? '' : 'none';
    this.root.querySelectorAll('.iw-src button').forEach(function (b) { b.classList.toggle('on', b.dataset.s === (arch ? self.source : 'live')); });
    this.root.classList.toggle('iw-snap', this.snapshot());
    var src = this.snapshot() ? this.fromSnap() : j('/api/ops/views/' + this.view + '?industry=' + encodeURIComponent(this.industry));
    return src.then(function (d) {
      if (arch && !self.snapshot() && !d.nodes.length && !self._autoSnap) { self._autoSnap = true; self.source = 'snapshot'; return self.load(); }   // nothing live yet: show the filled-in one
      var note = self.$('.iw-snapnote');
      note.style.display = self.snapshot() ? '' : 'none';
      if (self.snapshot()) self.$('.iw-desc').textContent = 'The engine filled in on a demo workspace: every number as the engine computed it at capture time. Read-only.';
      if (self.snapshot()) { note.textContent = 'SNAPSHOT · ' + d.captured_at; note.title = 'Captured from a synthetic demo workspace. Read-only: switch to Live for this workspace.'; }
      self.industry = d.industry;
      var sel = self.$('.iw-ind'), inds = Object.keys(d.industries);
      sel.innerHTML = inds.map(function (k) { return '<option value="' + esc(k) + '"' + (k === d.industry ? ' selected' : '') + '>' + esc(d.industries[k]) + '</option>'; }).join('');
      sel.style.display = inds.length > 1 ? '' : 'none';
      if (!d.nodes.length) {
        self.$('.iw-wrap').classList.add('empty');
        self.hint(inds.length ? 'Nothing to show in this view yet. Run discovery to find problems and agents.' : 'No systems connected yet. Add one under Integrations.');
      } else self.$('.iw-wrap').classList.remove('empty');
      self.chips(d.bands || null);
      self.g.hidden = new Set(self.hidden);
      self.g.setData(d);
      self.$('.iw-syn').style.display = d.synthetic ? '' : 'none';
    }).catch(function (e) { self.hint(e.message); });
  };

  P.snapshot = function () { return this.view === 'architecture' && this.source === 'snapshot'; };
  P.fromSnap = function () {
    var self = this;
    var p = this.snap ? Promise.resolve(this.snap) : fetch('/static/ops/arch-snapshot.json', { credentials: 'same-origin' }).then(function (r) { if (!r.ok) throw new Error('No snapshot on this server.'); return r.json(); });
    return p.then(function (snap) {
      self.snap = snap;
      var ind = snap.data[self.industry] ? self.industry : Object.keys(snap.data).indexOf('healthcare') >= 0 ? 'healthcare' : Object.keys(snap.data)[0];
      var v = snap.data[ind].view;
      return { industries: snap.industries, industry: ind, nodes: JSON.parse(JSON.stringify(v.nodes)), edges: JSON.parse(JSON.stringify(v.edges)), bands: v.bands, synthetic: true, captured_at: snap.captured_at };
    });
  };

  // navigate to a node: select it if it's on the canvas, otherwise add it next to the current one
  P.go = function (id, rel, relkind) {
    var self = this;
    if (this.g.has(id)) { this.g.focus(id); return; }
    if (this.snapshot()) { this.open(id, true); return; }
    j('/api/ops/card?industry=' + encodeURIComponent(this.industry) + '&id=' + encodeURIComponent(id)).then(function (n) {
      var from = self.g.sel, edges = [];
      if (from && rel) edges.push({ id: from + '>' + id + '>' + rel, source: from, target: id, label: rel, kind: relkind || 'verified' });
      self.g.merge({ nodes: [n], edges: edges }, from || null);
      self.g.focus(id);
    }).catch(function () { self.open(id, true); });
  };

  P.close = function () { this.root.classList.remove('panel-open'); this.$('.iw-panel').innerHTML = ''; };
  P.open = function (id, push) {
    var self = this, panel = this.$('.iw-panel');
    if (push && this.trail[this.trail.length - 1] !== id) this.trail.push(id);
    this.root.classList.add('panel-open');
    panel.innerHTML = '<div class="ip-load">Loading…</div>';
    if (this.snapshot()) {
      var d = this.snap && this.snap.data[this.industry] && this.snap.data[this.industry].details[id];
      panel.innerHTML = d ? this.panel(d) + '<p class="ip-note ip-snapfoot">Snapshot captured ' + esc(this.snap.captured_at) + ' from a synthetic demo workspace. Switch to Live for this workspace.</p>'
        : '<div class="ip-load">Not in the snapshot. Switch to Live to open it.</div>';
      panel.scrollTop = 0; return;
    }
    j('/api/ops/node?industry=' + encodeURIComponent(this.industry) + '&id=' + encodeURIComponent(id)).then(function (d) { panel.innerHTML = self.panel(d); panel.scrollTop = 0; })
      .catch(function (e) { panel.innerHTML = '<div class="ip-load err">' + esc(e.message) + '</div>'; });
  };
  P.decide = function (fid, act) {
    var self = this;
    fetch('/api/ops/findings/' + fid + '/' + act, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: '{}' })
      .then(function (r) { return r.json(); }).then(function () { self.open('find:' + fid, false); });
  };

  function sec(title, body, extra) { return body ? '<section class="ip-sec"><h4>' + title + (extra || '') + '</h4>' + body + '</section>' : ''; }
  function go(id, inner, rel, relkind) { return '<a href="#" class="ip-go" data-go="' + esc(id) + '"' + (rel ? ' data-rel="' + esc(rel) + '" data-relkind="' + esc(relkind || 'verified') + '"' : '') + '>' + inner + '</a>'; }
  function statusPill(s) { return s === 'verified' ? '<span class="pill green">Verified</span>' : s === 'hypothesis' ? '<span class="pill blue">Hypothesis</span>' : s === 'proposed' ? '<span class="pill purple">Proposed</span>' : s === 'available' ? '<span class="pill gray">Available</span>' : ''; }
  function list(xs) { return xs && xs.length ? '<ul class="ip-ul">' + xs.map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('') + '</ul>' : ''; }

  P.panel = function (d) {
    var kindIcon = ICONS[d.kind === 'entity' ? 'entity' : d.kind] || ICONS.record;
    var h = '<div class="ip-head"><div class="ip-top"><span class="ip-kind k-' + esc(d.kind) + '">' + kindIcon + esc(d.type || d.kind) + '</span>' +
      (this.trail.length > 1 ? '<button class="ip-back" title="Back">←</button>' : '') + '<button class="ip-close" title="Close" aria-label="Close panel">×</button></div>' +
      '<h3>' + esc(d.title) + '</h3>' + (d.status ? '<div>' + statusPill(d.status) + (d.synthetic ? ' <span class="syn">SYNTHETIC</span>' : '') + '</div>' : (d.synthetic || (d.provenance && d.provenance.synthetic) ? '<span class="syn">SYNTHETIC</span>' : '')) +
      (d.summary ? '<p class="ip-sum">' + esc(d.summary) + '</p>' : '') + '</div>';
    if (d.metrics && d.metrics.length) h += '<div class="ip-metrics">' + d.metrics.map(function (m) { return '<div><span>' + esc(m.label) + '</span><b>' + esc(m.value) + '</b></div>'; }).join('') + '</div>';
    if (d.impact && (d.impact.dollars || d.impact.hours)) {
      var im = d.impact, inputs = Object.keys(im.inputs || {}).map(function (k) { var v = im.inputs[k]; return '<span>' + esc(k.replace(/_/g, ' ')) + ' <b>' + esc(typeof v === 'object' ? JSON.stringify(v) : v) + '</b></span>'; }).join('');
      h += sec('Estimated impact', '<div class="ip-impact"><b>' + (im.dollars ? money(im.dollars) : '') + (im.hours ? (im.dollars ? ' · ' : '') + Math.round(im.hours) + ' hours' : '') + '</b><span class="pill ' + (im.basis === 'observed' ? 'green' : 'gray') + '">' + (im.basis === 'observed' ? 'Observed in records' : 'Estimated') + '</span></div>' +
        '<p class="ip-note">' + esc(im.method) + '</p>' + (inputs ? '<div class="ip-inputs">' + inputs + '</div>' : '') + (im.assumptions || []).map(function (a) { return '<p class="ip-note">Assumes: ' + esc(a) + '</p>'; }).join(''));
    } else if (d.findings && d.findings.length) {
      h += sec('Estimated impact', '<p class="ip-note">No dollar figure: none of the findings here has the payment or cost data to support one.</p>');
    }
    if (d.findings && d.findings.length) h += sec('Discovered inefficiencies', d.findings.map(function (f) {
      return go(f.id, '<span class="ip-row">' + statusPill(f.status) + '<span class="ip-rl">' + esc(f.label) + '</span><span class="ip-rv">' + (f.dollars ? money(f.dollars) : f.frequency + '×') + '</span></span>');
    }).join(''), ' <span class="ip-n">' + d.findings.length + '</span>');
    if (d.interventions && d.interventions.filter(Boolean).length) h += sec('Recommended interventions', list(d.interventions.filter(Boolean)));
    if (d.agents && d.agents.length) h += sec('Associated agents', d.agents.map(function (a) { return go(a.id, '<span class="ip-row"><span class="ip-ic k-agent">' + ICONS.agent + '</span><span class="ip-rl">' + esc(a.label) + '</span>' + statusPill(a.state) + '</span>', 'resolved by', 'recommendation'); }).join(''));
    if (d.agent) {
      var a = d.agent;
      h += sec('Agent definition', '<div class="ip-def">' + [['Instructions', a.instructions], ['Tools', a.tools], ['Permissions', a.permissions], ['Triggers', a.triggers], ['Validation', a.validation], ['Success metrics', a.success_metrics]]
        .map(function (x) { return x[1] && x[1].length ? '<div><span>' + x[0] + '</span>' + list(x[1]) + '</div>' : ''; }).join('') + (a.existing_module ? '<div><span>Runs today in</span><p class="ip-note">' + esc(a.existing_module) + '</p></div>' : '') + '</div>' +
        '<div class="ip-actions"><button class="btn sm" disabled title="The agent engine (Phase 2) adds replay, sandbox tests and approval">Approve for testing</button></div><p class="ip-note">Human approval required. No write access or deployment without explicit authorization.</p>');
    }
    if (d.kind === 'inefficiency' && d.finding_id) {
      h += sec('Decision', '<div class="ip-actions">' + (d.state !== 'accepted' ? '<button class="btn sm" data-act="accept" data-fid="' + d.finding_id + '">Accept</button>' : '') +
        (d.state !== 'dismissed' ? '<button class="btn sm ghost" data-act="dismiss" data-fid="' + d.finding_id + '">Dismiss</button>' : '') + '<span class="ip-note">Now ' + esc(d.state) + '</span></div>');
    }
    (d.sections || []).forEach(function (s) {
      var body = s.rows ? '<div class="ip-kv">' + s.rows.map(function (r) { return '<span>' + esc(r[0]) + '</span><b>' + esc(r[1]) + '</b>'; }).join('') + '</div>'
        : s.items ? list(s.items)
        : s.links ? s.links.map(function (l) { return go(l.id, '<span class="ip-row"><span class="ip-rl">' + esc(l.label) + '</span><span class="ip-rv">' + esc(l.sub || '') + '</span></span>'); }).join('') : '';
      h += sec(esc(s.title), body);
    });
    if (d.systems && d.systems.length) h += sec('Connected systems', d.systems.map(function (s) { return go(s.id, '<span class="ip-row"><span class="ip-ic k-system">' + ICONS.system + '</span><span class="ip-rl">' + esc(s.label) + '</span><span class="ip-rv">' + esc(s.sub || '') + '</span></span>', 'syncs', 'verified'); }).join(''));
    if (d.related && d.related.length) h += sec('Relationships', d.related.map(function (r) {
      var kind = r.verified ? 'verified' : 'inferred';
      return go(r.id, '<span class="ip-row"><span class="ip-dir">' + (r.dir === 'out' ? '→' : '←') + '</span><span class="ip-rel">' + esc(r.rel) + '</span><span class="ip-rl">' + esc(r.label) + (r.sub ? ' <span class="ip-dim">' + esc(r.sub) + '</span>' : '') + '</span>' +
        (r.count ? '<span class="ip-rv">' + Number(r.count).toLocaleString() + '</span>' : '') + '<span class="ip-tag t-' + kind + '" title="' + esc(r.how || (r.verified ? 'Key match between records' : 'Computed from timestamps or patterns')) + '">' + REL_KIND[kind] + '</span></span>', r.rel, kind);
    }).join(''), ' <span class="ip-n">' + d.related.length + '</span>');
    if (d.evidence && d.evidence.length) h += sec('Supporting evidence', d.evidence.map(function (e) { return go(e.id, '<span class="ip-row"><span class="ip-ic k-record">' + ICONS.record + '</span><span class="ip-rl">' + esc(e.label) + ' <span class="ip-dim">' + esc(e.sub || '') + '</span></span></span>', 'evidence', d.status === 'hypothesis' ? 'inferred' : 'verified'); }).join('') +
      (d.evidence_total > d.evidence.length ? '<p class="ip-note">+ ' + (d.evidence_total - d.evidence.length) + ' more records</p>' : ''), ' <span class="ip-n">' + (d.evidence_total || d.evidence.length) + '</span>');
    if (d.finding_rows && d.finding_rows.length) h += sec('Why this record is cited', d.finding_rows.map(function (r) { return '<div class="ip-kv">' + Object.keys(r.row).map(function (k) { return '<span>' + esc(k) + '</span><b>' + esc(r.row[k]) + '</b>'; }).join('') + '</div>'; }).join(''));
    if (d.attributes && d.attributes.length) h += sec('Record', '<div class="ip-kv">' + d.attributes.map(function (a) { return '<span>' + esc(a.k) + '</span><b>' + esc(a.v) + '</b>'; }).join('') + '</div>');
    if (d.events && d.events.length) h += sec('Events', '<div class="ip-events">' + d.events.map(function (ev) { return '<div>' + Object.keys(ev).filter(function (k) { return ev[k] !== '' && ev[k] !== '0.0'; }).map(function (k) { return '<span>' + esc(k) + ' <b>' + esc(ev[k]) + '</b></span>'; }).join('') + '</div>'; }).join('') + '</div>');
    if (d.provenance && d.provenance.system) h += sec('Provenance', '<div class="ip-kv"><span>Source system</span><b>' + go(d.provenance.system_id, esc(d.provenance.system)) + '</b><span>Sync run</span><b>#' + esc(d.provenance.sync_run) + '</b><span>Record hash</span><b class="mono">' + esc(d.provenance.hash) + '…</b></div>');
    return h;
  };

  window.OpsIntel = { mount: function (el, ws) { var w = new Intel(el); if (ws) w.industry = ws; w.load(); return w; } };
})();
