/* OpsGraph: the interactive graph behind Althais Intelligence (opsintel). No dependencies.

   new OpsGraph(el, {onSelect(id), onExpand(id) -> Promise<{nodes, edges}>, icons, kinds})
     .setData({nodes, edges})          replace everything, lay out, fit
     .merge(data, parentId)            add an expansion under a node (collapse() removes it again)
     .select(id) / .focus(id)          highlight a node and its edges / also pan to it
     .search(q) -> [ids]               dim everything that doesn't match
     .setHidden(Set(kinds))            filter node kinds out
     .fit() / .zoomBy(f) / .fullscreen() / .relayout()

   Node: {id, kind, label, sub, metric, metricLabel, status, badges:[{text,tone}], expandable}
   Edge: {id, source, target, label, kind: verified|inferred|recommendation|instance|flow}
   Layout: layered left to right (longest-path ranks, barycenter ordering), recomputed on every change.
   Everything put in the page is escaped. */
(function () {
  var NW = 224, NH = 64, GX = 104, GY = 24, IND = 26, SH = 50, SG = 8, QUIET = 12;
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function W(n) { return n && n._sat ? NW - IND : NW; }
  function H(n) { return n && n._sat ? SH : (n && n.kind === 'record' ? 56 : NH); }
  function hid(set, n) { return !!n && (set.has(n.kind) || (n.band != null && set.has('band:' + n.band))); }
  function h(tag, cls, html) { var d = document.createElement(tag); if (cls) d.className = cls; if (html != null) d.innerHTML = html; return d; }

  function OpsGraph(el, opts) {
    this.el = el; this.o = opts || {};
    this.nodes = new Map(); this.edges = new Map(); this.pos = new Map();
    this.addedBy = new Map(); this.expanded = new Set(); this.hidden = new Set();
    this.view = { x: 40, y: 40, k: 1 }; this.sel = null; this.matches = null; this.sats = new Map();
    this._build();
  }
  var P = OpsGraph.prototype;

  P._build = function () {
    var self = this, el = this.el;
    el.classList.add('og');
    el.innerHTML = '';
    this.world = h('div', 'og-world');
    this.svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    this.svg.setAttribute('class', 'og-edges');
    this.svg.innerHTML = '<defs>' + ['verified', 'inferred', 'recommendation', 'instance', 'flow', 'provenance', 'loop', 'on'].map(function (k) {
      return '<marker id="og-ar-' + k + '" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M1,1.5 L9,5 L1,8.5" fill="none" class="og-ar og-ar-' + k + '" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></marker>';
    }).join('') + '</defs><g class="og-paths"></g>';
    this.paths = this.svg.querySelector('.og-paths');
    this.lanes = h('div', 'og-lanes');
    this.labels = h('div', 'og-labels');
    this.layer = h('div', 'og-nodes');
    this.world.appendChild(this.lanes); this.world.appendChild(this.svg); this.world.appendChild(this.labels); this.world.appendChild(this.layer);
    el.appendChild(this.world);
    var ctl = h('div', 'og-ctl', [['zin', '+', 'Zoom in'], ['zout', '−', 'Zoom out'], ['fit', '⤢', 'Fit to screen'], ['full', '⛶', 'Fullscreen']].map(function (b) {
      return '<button type="button" data-a="' + b[0] + '" title="' + b[2] + '" aria-label="' + b[2] + '">' + b[1] + '</button>';
    }).join(''));
    ctl.addEventListener('click', function (e) {
      var a = e.target.closest('button'); if (!a) return;
      ({ zin: function () { self.zoomBy(1.25); }, zout: function () { self.zoomBy(0.8); }, fit: function () { self.fit(true); }, full: function () { self.fullscreen(); } })[a.dataset.a]();
    });
    el.appendChild(ctl);
    this.mini = h('div', 'og-mini'); this.mini.innerHTML = '<svg></svg>'; el.appendChild(this.mini);
    this._wire();
  };

  // ── interaction ──────────────────────────────────────────────────────────────────────────────────────────
  P._wire = function () {
    var self = this, el = this.el, drag = null;
    el.addEventListener('wheel', function (e) {
      e.preventDefault();
      var r = el.getBoundingClientRect();
      self._zoomAt(Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0018)), e.clientX - r.left, e.clientY - r.top);
    }, { passive: false });
    el.addEventListener('pointerdown', function (e) {
      if (e.button !== 0 || e.target.closest('.og-ctl,.og-mini,.og-x')) return;
      var card = e.target.closest('.og-node');
      drag = { id: card ? card.dataset.id : null, sx: e.clientX, sy: e.clientY, vx: self.view.x, vy: self.view.y, moved: false };
      if (drag.id) { var p = self.pos.get(drag.id); drag.px = p.x; drag.py = p.y; }
      el.setPointerCapture(e.pointerId);
    });
    el.addEventListener('pointermove', function (e) {
      if (!drag) return;
      var dx = e.clientX - drag.sx, dy = e.clientY - drag.sy;
      if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 4) return;
      drag.moved = true; el.classList.add('og-dragging');
      if (drag.id) {
        var np = { x: drag.px + dx / self.view.k, y: drag.py + dy / self.view.k }, op = self.pos.get(drag.id);
        self.pos.set(drag.id, np); self._place(drag.id);
        (self.sats.get(drag.id) || []).forEach(function (sid) { var sp = self.pos.get(sid); self.pos.set(sid, { x: sp.x + np.x - op.x, y: sp.y + np.y - op.y }); self._place(sid); });
        self._drawEdges(); self._drawMini();
      }
      else { self.view.x = drag.vx + dx; self.view.y = drag.vy + dy; self._apply(); }
    });
    el.addEventListener('pointerup', function (e) {
      if (!drag) return;
      var d = drag; drag = null; el.classList.remove('og-dragging');
      if (d.moved) return;
      if (e.target.closest('.og-x')) return;
      if (d.id) self.select(d.id, true); else self.select(null, true);
    });
    el.addEventListener('click', function (e) {
      var x = e.target.closest('.og-x'); if (!x) return;
      e.stopPropagation(); self.toggle(x.parentNode.dataset.id);
    });
    el.addEventListener('dblclick', function (e) {
      var card = e.target.closest('.og-node'); if (card && self.nodes.get(card.dataset.id).expandable) self.toggle(card.dataset.id);
    });
    this.mini.addEventListener('pointerdown', function (e) { self._miniJump(e); self.mini.setPointerCapture(e.pointerId); self._miniDrag = true; });
    this.mini.addEventListener('pointermove', function (e) { if (self._miniDrag) self._miniJump(e); });
    this.mini.addEventListener('pointerup', function () { self._miniDrag = false; });
    document.addEventListener('fullscreenchange', function () { setTimeout(function () { self.fit(true); }, 60); });
    el.tabIndex = 0;
    el.addEventListener('keydown', function (e) {
      if (e.target !== el) return;
      if (e.key === '+' || e.key === '=') self.zoomBy(1.2); else if (e.key === '-') self.zoomBy(0.83); else if (e.key === '0') self.fit(true);
      else if (e.key === 'Escape') self.select(null, true);
    });
  };

  P._zoomAt = function (f, cx, cy) {
    var v = this.view, k = Math.max(0.15, Math.min(2.2, v.k * f));
    v.x = cx - (cx - v.x) * (k / v.k); v.y = cy - (cy - v.y) * (k / v.k); v.k = k; this._apply();
  };
  P.zoomBy = function (f) { var r = this.el.getBoundingClientRect(); this._animate(); this._zoomAt(f, r.width / 2, r.height / 2); };
  P._animate = function () { var w = this.world; w.classList.add('og-anim'); clearTimeout(this._at); this._at = setTimeout(function () { w.classList.remove('og-anim'); }, 380); };
  P._apply = function () {
    var v = this.view;
    this.world.style.transform = 'translate(' + v.x + 'px,' + v.y + 'px) scale(' + v.k + ')';
    var g = 22 * v.k;
    this.el.style.backgroundSize = g + 'px ' + g + 'px';
    this.el.style.backgroundPosition = v.x + 'px ' + v.y + 'px';
    this.el.classList.toggle('og-far', v.k < 0.55);
    this._drawMini();
  };
  P.fullscreen = function () {
    if (document.fullscreenElement) document.exitFullscreen(); else if (this.el.parentNode.requestFullscreen) this.el.parentNode.requestFullscreen();
  };

  // ── data ─────────────────────────────────────────────────────────────────────────────────────────────────
  P.setData = function (d) {
    this.nodes.clear(); this.edges.clear(); this.addedBy.clear(); this.expanded.clear(); this.sel = null; this.matches = null;
    this.bands = d.bands || null;
    (d.nodes || []).forEach(function (n) { this.nodes.set(n.id, n); }, this);
    (d.edges || []).forEach(function (e) { this.edges.set(e.id, e); }, this);
    this.relayout(); this.fit(false, true);
  };
  P.merge = function (d, parent) {
    var added = [];
    (d.nodes || []).forEach(function (n) {
      if (!this.nodes.has(n.id)) {
        var pn = parent && this.nodes.get(parent);
        if (this.bands && n.band == null && pn) { n.band = pn.band; n.col = (pn.col || 0) + 1; }
        this.nodes.set(n.id, n); if (parent) this.addedBy.set(n.id, parent); added.push(n.id);
      }
    }, this);
    (d.edges || []).forEach(function (e) { if (!this.edges.has(e.id)) { if (parent) e._by = parent; this.edges.set(e.id, e); } }, this);
    if (parent) this.expanded.add(parent);
    this.relayout();
    if (parent) this.focus(parent, false);
    return added;
  };
  P.collapse = function (parent) {
    var self = this, gone = new Set();
    (function drop(p) {
      self.addedBy.forEach(function (by, id) { if (by === p && !gone.has(id)) { gone.add(id); drop(id); } });
    })(parent);
    gone.forEach(function (id) { self.nodes.delete(id); self.addedBy.delete(id); self.expanded.delete(id); self.pos.delete(id); });
    this.edges.forEach(function (e, id) { if (gone.has(e.source) || gone.has(e.target) || e._by === parent) self.edges.delete(id); });
    this.expanded.delete(parent);
    if (this.sel && gone.has(this.sel)) this.sel = null;
    this.relayout(); this.focus(parent, false);
  };
  P.toggle = function (id) {
    var self = this;
    if (this.expanded.has(id)) { this.collapse(id); return; }
    if (!this.o.onExpand) return;
    var card = this.layer.querySelector('[data-id="' + CSS.escape(id) + '"]'); if (card) card.classList.add('og-loading');
    Promise.resolve(this.o.onExpand(id)).then(function (d) { if (d) self.merge(d, id); }).catch(function () { if (card) card.classList.remove('og-loading'); });
  };
  P.has = function (id) { return this.nodes.has(id); };

  // ── layout ───────────────────────────────────────────────────────────────────────────────────────────────
  P.relayout = function () {
    var self0 = this, sats = new Map();
    this.nodes.forEach(function (n, id) {
      var a = n.attach && self0.nodes.get(n.attach);
      n._sat = !!(a && !hid(self0.hidden, a) && !hid(self0.hidden, n));
      if (n._sat) { if (!sats.has(n.attach)) sats.set(n.attach, []); sats.get(n.attach).push(id); }
    });
    this.sats = sats;
    var ids = Array.from(this.nodes.keys()).filter(function (id) { var n = this.nodes.get(id); return !hid(this.hidden, n) && !n._sat; }, this);
    if (this.bands) { this._bandLayout(ids, sats); return; }
    this.lanes.innerHTML = '';
    var set = new Set(ids), out = {}, inn = {};
    ids.forEach(function (id) { out[id] = []; inn[id] = []; });
    this.edges.forEach(function (e) { if (set.has(e.source) && set.has(e.target) && e.source !== e.target) { out[e.source].push(e.target); inn[e.target].push(e.source); } });
    // break cycles: DFS, drop back edges for ranking
    var state = {}, dag = {};
    ids.forEach(function (id) { dag[id] = []; });
    function dfs(v) { state[v] = 1; out[v].forEach(function (w) { if (state[w] === 1) return; dag[v].push(w); if (!state[w]) dfs(w); }); state[v] = 2; }
    ids.filter(function (id) { return !inn[id].length; }).concat(ids).forEach(function (id) { if (!state[id]) dfs(id); });
    var indeg = {}, rank = {};
    ids.forEach(function (id) { indeg[id] = 0; rank[id] = 0; });
    ids.forEach(function (v) { dag[v].forEach(function (w) { indeg[w]++; }); });
    var q = ids.filter(function (id) { return !indeg[id]; });
    while (q.length) { var v = q.shift(); dag[v].forEach(function (w) { rank[w] = Math.max(rank[w], rank[v] + 1); if (!--indeg[w]) q.push(w); }); }
    // pull sources right next to their first child (keeps systems beside what they feed)
    ids.forEach(function (v) { if (!inn[v].length && dag[v].length) rank[v] = Math.max(rank[v], Math.min.apply(null, dag[v].map(function (w) { return rank[w]; })) - 1); });
    var layers = [];
    ids.forEach(function (id) { (layers[rank[id]] = layers[rank[id]] || []).push(id); });
    layers = layers.filter(Boolean);
    var order = {};
    layers.forEach(function (L) { L.forEach(function (id, i) { order[id] = i; }); });
    function bary(L, nb) {
      var b = {}; L.forEach(function (id) { var ns = nb[id].filter(function (x) { return x in order; }); b[id] = ns.length ? ns.reduce(function (s, x) { return s + order[x]; }, 0) / ns.length : order[id]; });
      L.sort(function (a, c) { return b[a] - b[c]; }); L.forEach(function (id, i) { order[id] = i; });
    }
    for (var it = 0; it < 4; it++) {
      for (var i = 1; i < layers.length; i++) bary(layers[i], inn);
      for (var j = layers.length - 2; j >= 0; j--) bary(layers[j], out);
    }
    var self = this;
    function block(id) { var k = (sats.get(id) || []).length; return H(self.nodes.get(id)) + (k ? SG + k * (SH + SG) - SG : 0); }
    layers.forEach(function (L, li) {
      var hgt = L.reduce(function (t, id) { return t + block(id) + GY; }, -GY), y = -hgt / 2;
      L.forEach(function (id) {
        var x = li * (NW + GX);
        self.pos.set(id, { x: x, y: y });
        (sats.get(id) || []).forEach(function (sid, i) { self.pos.set(sid, { x: x + IND, y: y + H(self.nodes.get(id)) + SG + i * (SH + SG) }); });
        y += block(id) + GY;
      });
    });
    this.el.classList.toggle('og-quiet', this.edges.size > QUIET);
    this._render();
  };


  // banded layout (architecture view): each node names its band (a layer) and a column inside it. Bands are horizontal
  // lanes stacked top to bottom; inside a lane work flows left to right by column, and each column is ordered by its
  // neighbours (barycenter) to cut crossings. Edges between lanes run downward; feedback loops run up the left gutter.
  var LANE_HEAD = 58, LANE_PAD = 30, LANE_GAP = 46;
  P._bandLayout = function (ids, sats) {
    var self = this, cols = {}, inn = {}, out = {}, set = new Set(ids);
    ids.forEach(function (id) { inn[id] = []; out[id] = []; });
    this.edges.forEach(function (e) { if (set.has(e.source) && set.has(e.target) && e.kind !== 'loop') { out[e.source].push(e.target); inn[e.target].push(e.source); } });
    function colKey(id) { var n = self.nodes.get(id); return (n.band || 0) * 100 + (n.col || 0); }
    ids.forEach(function (id) { var k = colKey(id); (cols[k] = cols[k] || []).push(id); });
    var keys = Object.keys(cols).map(Number).sort(function (a, b) { return a - b; }), order = {};
    keys.forEach(function (k) { cols[k].forEach(function (id, i) { order[id] = i; }); });
    function bary(L, nb) {
      var b = {}; L.forEach(function (id) {
        var ns = nb[id].filter(function (x) { return x in order && colKey(x) !== colKey(id); });
        b[id] = ns.length ? ns.reduce(function (s, x) { return s + (order[x] + 0.5) / cols[colKey(x)].length; }, 0) / ns.length : (order[id] + 0.5) / L.length;
      });
      L.sort(function (a, c) { return b[a] - b[c]; }); L.forEach(function (id, i) { order[id] = i; });
    }
    for (var it = 0; it < 4; it++) { keys.forEach(function (k) { bary(cols[k], inn); }); keys.slice().reverse().forEach(function (k) { bary(cols[k], out); }); }
    function block(id) { var k = (sats.get(id) || []).length; return H(self.nodes.get(id)) + (k ? SG + k * (SH + SG) - SG : 0); }
    var bands = {}, gy = GY;
    keys.forEach(function (k) {
      var b = Math.floor(k / 100), hgt = cols[k].reduce(function (t, id) { return t + block(id) + gy; }, -gy);
      bands[b] = bands[b] || { cols: 0, h: 0 }; bands[b].cols = Math.max(bands[b].cols, k % 100 + 1); bands[b].h = Math.max(bands[b].h, hgt);
    });
    var used = Object.keys(bands).map(Number).sort(function (a, b) { return a - b; });
    var maxW = Math.max.apply(null, used.map(function (b) { return bands[b].cols * (NW + GX) - GX; }));
    var y = 0;
    used.forEach(function (b) { var B = bands[b]; B.y = y; B.x = 0; y += LANE_HEAD + B.h + LANE_PAD + LANE_GAP; });
    keys.forEach(function (k) {
      var B = bands[Math.floor(k / 100)], L = cols[k], hgt = L.reduce(function (t, id) { return t + block(id) + gy; }, -gy);
      var yy = B.y + LANE_HEAD + (B.h - hgt) / 2, xx = B.x + (k % 100) * (NW + GX);
      L.forEach(function (id) {
        self.pos.set(id, { x: xx, y: yy });
        (sats.get(id) || []).forEach(function (sid, i) { self.pos.set(sid, { x: xx + IND, y: yy + H(self.nodes.get(id)) + SG + i * (SH + SG) }); });
        yy += block(id) + gy;
      });
    });
    var pad = 40, lanes = [];
    used.forEach(function (b) {
      var meta = self.bands[b] || { title: 'Layer ' + (b + 1) }, B = bands[b];
      lanes.push('<div class="og-lane ln-' + esc(meta.kind || '') + '" style="transform:translate(' + (-pad) + 'px,' + (B.y - 6) + 'px);width:' + (maxW + pad * 2) + 'px;height:' + (LANE_HEAD + B.h + LANE_PAD + 6) + 'px">' +
        '<div class="og-lane-h"><span class="og-lane-n">' + (b + 1) + '</span>' + esc(meta.title) + '</div></div>');
    });
    this._laneBox = { x0: -pad, x1: maxW + pad, y0: -6, y1: y - LANE_GAP };
    this.lanes.innerHTML = lanes.join('');
    this.el.classList.toggle('og-quiet', false);
    this._render();
  };
  function vbez(a, b, wa, ha, wb) {   // top-down: from a's bottom to b's top
    var x1 = a.x + wa / 2, y1 = a.y + ha, x2 = b.x + wb / 2, y2 = b.y, dy = Math.max(40, (y2 - y1) * 0.5);
    return [x1, y1, x1, y1 + dy, x2, y2 - dy, x2, y2];
  }

  // ── drawing ──────────────────────────────────────────────────────────────────────────────────────────────
  var KIND_LABEL = { intel: 'Organizational intelligence', model: 'Model intelligence', exec: 'Execution', guard: 'Governance', learn: 'Optimization', system: 'System', entity: 'Entity', record: 'Record', workflow: 'Process step', inefficiency: 'Inefficiency', agent: 'Agent' };
  P._card = function (n) {
    var ic = (this.o.icons || {})[n.kind] || '';
    var st = n.status ? ' s-' + n.status : '';
    var badges = (n.badges || []).map(function (b) { return '<span class="og-b t-' + esc(b.tone) + '">' + esc(b.text) + '</span>'; }).join('');
    return '<div class="og-node k-' + esc(n.kind) + st + (n.missing ? ' og-missing' : '') + (n._sat ? ' og-sat' : '') + '" data-id="' + esc(n.id) + '" role="button" tabindex="-1" aria-label="' + esc((KIND_LABEL[n.kind] || '') + ': ' + n.label) + '">' +
      '<div class="og-ic">' + ic + '</div><div class="og-tx"><div class="og-l" title="' + esc(n.label) + '">' + esc(n.label) + '</div><div class="og-s">' +
      esc(n.kind === 'record' && n.type ? n.type + (n.sub ? ' · ' + n.sub : '') : n.sub) + '</div></div>' +
      (n.metric ? '<div class="og-m"><b>' + esc(n.metric) + '</b><span>' + esc(n.metricLabel || '') + '</span></div>' : '') +
      (badges ? '<div class="og-bs">' + badges + '</div>' : '') +
      (n.expandable && !n._sat ? '<button type="button" class="og-x" title="' + (this.expanded.has(n.id) ? 'Collapse' : 'Expand related records') + '">' + (this.expanded.has(n.id) ? '−' : '+') + '</button>' : '') + '</div>';
  };
  P._render = function () {
    var self = this, html = [];
    this.nodes.forEach(function (n) { if (!hid(self.hidden, n)) html.push(self._card(n)); });
    this.layer.innerHTML = html.join('');
    this.nodes.forEach(function (n, id) { if (!hid(self.hidden, n)) self._place(id); });
    this._drawEdges(); this._classes(); this._drawMini();
  };
  P._place = function (id) {
    var p = this.pos.get(id), c = this.layer.querySelector('[data-id="' + CSS.escape(id) + '"]');
    if (p && c) { c.style.transform = 'translate(' + p.x + 'px,' + p.y + 'px)'; }
  };
  function bez(a, b, wa, ha, wb, hb) {
    var x1 = a.x + wa, y1 = a.y + ha / 2, x2 = b.x, y2 = b.y + hb / 2, dx;
    if (x2 > x1 + 10) { dx = Math.max(40, (x2 - x1) * 0.5); return [x1, y1, x1 + dx, y1, x2 - dx, y2, x2, y2]; }
    if (Math.abs(a.x - b.x) < 40) { x1 = a.x + wa; x2 = b.x + wb; dx = 60 + Math.abs(y2 - y1) * 0.12; return [x1, y1, x1 + dx, y1, x2 + dx, y2, x2, y2]; }
    x1 = a.x; x2 = b.x + wb; dx = Math.max(60, (x1 - x2) * 0.4); return [x1, y1, x1 - dx, y1 - 40, x2 + dx, y2 - 40, x2, y2];
  }
  function at(c, t) {
    var u = 1 - t;
    return { x: u * u * u * c[0] + 3 * u * u * t * c[2] + 3 * u * t * t * c[4] + t * t * t * c[6], y: u * u * u * c[1] + 3 * u * u * t * c[3] + 3 * u * t * t * c[5] + t * t * t * c[7] };
  }
  P._drawEdges = function () {
    var self = this, ps = [], ls = [];
    this._loopI = 0;
    this.edges.forEach(function (e, id) {
      var a = self.pos.get(e.source), b = self.pos.get(e.target);
      var na = self.nodes.get(e.source), nb = self.nodes.get(e.target);
      if (!a || !b || !na || !nb || hid(self.hidden, na) || hid(self.hidden, nb)) return;
      var k = e.kind || 'verified', sat = na._sat && na.attach === e.target ? [na, a, b] : nb._sat && nb.attach === e.source ? [nb, b, a] : null;
      if (sat) {   // a rail from the anchor down to the satellite: no arrow, no label (the nesting says it)
        var sp = sat[1], ap = sat[2], rx = ap.x + 13;
        ps.push('<path class="og-e og-rail e-' + k + '" data-e="' + esc(id) + '" data-s="' + esc(e.source) + '" data-t="' + esc(e.target) + '" d="M' + rx + ',' + (ap.y + H(self.nodes.get(sat[0].attach))) + ' L' + rx + ',' + (sp.y + SH / 2 - 6) + ' Q' + rx + ',' + (sp.y + SH / 2) + ' ' + (rx + 6) + ',' + (sp.y + SH / 2) + ' L' + sp.x + ',' + (sp.y + SH / 2) + '"/>');
        return;
      }
      if (k === 'loop' && self._laneBox && self.bands) {   // feedback loop: down out of its lane, up the left gutter, into the target's left side
        var li = (self._loopI = (self._loopI || 0) + 1), r = 12, sx = a.x + W(na) / 2, sy = a.y + H(na), by = self._laneBox.y1 + 18 + li * 16;
        var gx = self._laneBox.x0 - 22 - li * 18, ty = b.y + H(nb) / 2, tx = b.x;
        ps.push('<path class="og-e e-loop" data-e="' + esc(id) + '" data-s="' + esc(e.source) + '" data-t="' + esc(e.target) + '" d="M' + sx + ',' + sy + ' L' + sx + ',' + (by - r) + ' Q' + sx + ',' + by + ' ' + (sx - r) + ',' + by +
          ' L' + (gx + r) + ',' + by + ' Q' + gx + ',' + by + ' ' + gx + ',' + (by - r) + ' L' + gx + ',' + (ty + r) + ' Q' + gx + ',' + ty + ' ' + (gx + r) + ',' + ty + ' L' + tx + ',' + ty + '" marker-end="url(#og-ar-loop)"/>');
        if (e.label) ls.push('<div class="og-el e-loop" data-s="' + esc(e.source) + '" data-t="' + esc(e.target) + '" style="transform:translate(' + gx + 'px,' + ((ty + by) / 2 + li * 14) + 'px) translate(-50%,-50%)">' + esc(e.label) + '</div>');
        return;
      }
      if (self.bands && na.band !== nb.band) {
        var cv = vbez(a, b, W(na), H(na), W(nb));
        ps.push('<path class="og-e e-' + k + '" data-e="' + esc(id) + '" data-s="' + esc(e.source) + '" data-t="' + esc(e.target) + '" d="M' + cv[0] + ',' + cv[1] + ' C' + cv[2] + ',' + cv[3] + ' ' + cv[4] + ',' + cv[5] + ' ' + cv[6] + ',' + cv[7] + '" marker-end="url(#og-ar-' + k + ')"/>');
        if (e.label) { var mv = at(cv, 0.5); ls.push('<div class="og-el e-' + k + '" data-s="' + esc(e.source) + '" data-t="' + esc(e.target) + '" style="transform:translate(' + mv.x + 'px,' + mv.y + 'px) translate(-50%,-50%)">' + esc(e.label) + '</div>'); }
        return;
      }
      var c = bez(a, b, W(na), H(na), W(nb), H(nb));
      ps.push('<path class="og-e e-' + k + '" data-e="' + esc(id) + '" data-s="' + esc(e.source) + '" data-t="' + esc(e.target) + '" d="M' + c[0] + ',' + c[1] + ' C' + c[2] + ',' + c[3] + ' ' + c[4] + ',' + c[5] + ' ' + c[6] + ',' + c[7] + '" marker-end="url(#og-ar-' + k + ')"/>');
      if (e.label) { var m = at(c, 0.5); ls.push('<div class="og-el e-' + k + '" data-s="' + esc(e.source) + '" data-t="' + esc(e.target) + '" style="transform:translate(' + m.x + 'px,' + m.y + 'px) translate(-50%,-50%)">' + esc(e.label) + '</div>'); }
    });
    this.paths.innerHTML = ps.join(''); this.labels.innerHTML = ls.join('');
    this._classes();
  };
  P._classes = function () {
    var sel = this.sel, m = this.matches, near = new Set();
    if (sel) { near.add(sel); this.edges.forEach(function (e) { if (e.source === sel) near.add(e.target); if (e.target === sel) near.add(e.source); }); }
    this.layer.querySelectorAll('.og-node').forEach(function (c) {
      var id = c.dataset.id;
      c.classList.toggle('og-sel', id === sel);
      c.classList.toggle('og-dim', (sel && !near.has(id)) || (m && !m.has(id)));
      c.classList.toggle('og-match', !!(m && m.has(id)));
    });
    this.el.querySelectorAll('.og-e,.og-el').forEach(function (p) {
      var on = sel && (p.dataset.s === sel || p.dataset.t === sel);
      p.classList.toggle('og-on', !!on); p.classList.toggle('og-dim', !!(sel && !on) || !!(m && !(m.has(p.dataset.s) && m.has(p.dataset.t))));
    });
    this.paths.querySelectorAll('.og-e:not(.og-rail)').forEach(function (p) {
      if (p.classList.contains('og-on')) p.setAttribute('marker-end', 'url(#og-ar-on)');
      else p.setAttribute('marker-end', 'url(#og-ar-' + p.getAttribute('class').match(/e-(\w+)/)[1] + ')');
    });
  };
  P._bounds = function () {
    var x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity, self = this;
    this.pos.forEach(function (p, id) { var n = self.nodes.get(id); if (!n || hid(self.hidden, n)) return; x0 = Math.min(x0, p.x); y0 = Math.min(y0, p.y); x1 = Math.max(x1, p.x + W(n)); y1 = Math.max(y1, p.y + H(n)); });
    if (this.bands && this._laneBox && x0 !== Infinity) { y0 = Math.min(y0, this._laneBox.y0); y1 = Math.max(y1, this._laneBox.y1 + 70); x0 = Math.min(x0, this._laneBox.x0 - 90); x1 = Math.max(x1, this._laneBox.x1); }
    return x0 === Infinity ? { x0: 0, y0: 0, x1: NW, y1: NH } : { x0: x0, y0: y0, x1: x1, y1: y1 };
  };
  // readable: on first load never smaller than 0.72 (wide graphs start at their left edge; the minimap shows the rest)
  P.fit = function (anim, readable) {
    var b = this._bounds(), r = this.el.getBoundingClientRect(), pad = 56;
    var k = Math.min(1.05, Math.max(0.15, Math.min((r.width - pad * 2) / (b.x1 - b.x0), (r.height - pad * 2) / (b.y1 - b.y0))));
    if (readable) k = this.bands ? Math.max(Math.min(1.05, (r.width - pad * 2) / (b.x1 - b.x0)), 0.62) : Math.max(k, Math.min(0.72, 1.05));
    if (anim) this._animate();
    var w = (b.x1 - b.x0) * k, x = w > r.width - pad * 2 ? pad - b.x0 * k : (r.width - w) / 2 - b.x0 * k;
    var hh = (b.y1 - b.y0) * k, yv = hh > r.height - pad * 2 && this.bands ? pad * 0.5 - b.y0 * k : (r.height - hh) / 2 - b.y0 * k;
    this.view = { k: k, x: x, y: yv };
    this._apply();
  };
  P.focus = function (id, select) {
    var p = this.pos.get(id); if (!p) return;
    var r = this.el.getBoundingClientRect(), k = Math.max(this.view.k, 0.75);
    this._animate();
    var n = this.nodes.get(id);
    this.view = { k: k, x: r.width / 2 - (p.x + W(n) / 2) * k, y: r.height / 2 - (p.y + H(n) / 2) * k };
    this._apply();
    if (select !== false) this.select(id, true);
  };
  P.select = function (id, notify) {
    this.sel = id && this.nodes.has(id) ? id : null; this._classes();
    if (notify && this.o.onSelect) this.o.onSelect(this.sel, this.sel && this.nodes.get(this.sel));
  };
  P.search = function (q) {
    q = (q || '').trim().toLowerCase();
    if (!q) { this.matches = null; this._classes(); return []; }
    var m = new Set();
    this.nodes.forEach(function (n, id) { if ((n.label + ' ' + (n.sub || '') + ' ' + (n.type || '')).toLowerCase().indexOf(q) >= 0) m.add(id); });
    this.matches = m; this._classes();
    return Array.from(m);
  };
  P.setHidden = function (set) { this.hidden = set; if (this.sel && hid(this.hidden, this.nodes.get(this.sel))) this.sel = null; this.relayout(); };

  // ── minimap ──────────────────────────────────────────────────────────────────────────────────────────────
  P._drawMini = function () {
    var b = this._bounds(), MW = 180, MH = 112, pad = 8, self = this;
    var s = Math.min((MW - pad * 2) / (b.x1 - b.x0 || 1), (MH - pad * 2) / (b.y1 - b.y0 || 1));
    var ox = pad + ((MW - pad * 2) - (b.x1 - b.x0) * s) / 2 - b.x0 * s, oy = pad + ((MH - pad * 2) - (b.y1 - b.y0) * s) / 2 - b.y0 * s;
    this._mini = { s: s, ox: ox, oy: oy };
    var rects = [];
    this.pos.forEach(function (p, id) {
      var n = self.nodes.get(id); if (!n || hid(self.hidden, n)) return;
      rects.push('<rect class="m-' + esc(n.kind) + (id === self.sel ? ' m-sel' : '') + '" x="' + (ox + p.x * s) + '" y="' + (oy + p.y * s) + '" width="' + Math.max(2, W(n) * s) + '" height="' + Math.max(2, H(n) * s) + '" rx="1.5"/>');
    });
    var r = this.el.getBoundingClientRect(), v = this.view;
    var vx = (-v.x / v.k) * s + ox, vy = (-v.y / v.k) * s + oy, vw = (r.width / v.k) * s, vh = (r.height / v.k) * s;
    this.mini.firstChild.setAttribute('viewBox', '0 0 ' + MW + ' ' + MH);
    this.mini.firstChild.innerHTML = rects.join('') + '<rect class="m-view" x="' + vx + '" y="' + vy + '" width="' + vw + '" height="' + vh + '" rx="3"/>';
  };
  P._miniJump = function (e) {
    var r = this.mini.getBoundingClientRect(), m = this._mini, er = this.el.getBoundingClientRect();
    var wx = ((e.clientX - r.left) * (180 / r.width) - m.ox) / m.s, wy = ((e.clientY - r.top) * (112 / r.height) - m.oy) / m.s;
    this.view.x = er.width / 2 - wx * this.view.k; this.view.y = er.height / 2 - wy * this.view.k; this._apply();
  };

  window.OpsGraph = OpsGraph;
})();
