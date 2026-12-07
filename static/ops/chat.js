/* Althais Chat: one conversation per agent (opsintel/chat.py). No dependencies.
   Left: agents (search, new conversation, three pinned, the rest as a list). Right: the selected conversation.
   Answers stream from POST /api/ops/chat/{agent} as NDJSON lines: question, delta..., done. */
(function () {
  'use strict';
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); };

  // ── avatars: original blob characters, picked from the agent's key so each keeps its look ───────────────
  var SHAPES = [
    'M32 6c13 0 25 9 25 25s-10 27-25 27S7 48 7 32 19 6 32 6z',
    'M15 11c9-6 27-7 36 0s8 29 1 38-28 9-37 1-9-33 0-39z',
    'M33 7c12 1 24 10 23 24-1 9-5 13-4 20 1 6-6 9-14 8-11-1-14-6-22-8C8 49 6 39 8 29 10 16 21 6 33 7z',
    'M32 8c6 0 10 4 11 8 5-1 11 2 12 8s-2 9-5 11c3 3 4 9 0 13s-10 4-13 2c-2 4-6 7-10 6-5 0-8-4-9-7-4 2-10 1-12-4s0-9 3-11c-3-3-4-8-1-12s8-5 12-3c1-6 6-11 12-11z',
    'M32 9c15 0 26 8 26 22 0 15-11 25-26 25S6 46 6 31 17 9 32 9z',
    'M30 7c9-1 14 5 20 8s9 10 8 18-4 15-11 20-17 6-24 2-13-11-13-20 3-15 8-20 7-7 12-8z'
  ];
  var COLORS = ['#5fbfa6', '#8b6cf0', '#e4589a', '#5b8def', '#6cc78a', '#ef8a4b', '#d6bf55', '#4fb3d9'];
  function hash(s) { var h = 2166136261; for (var i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return h >>> 0; }
  var ORDER = [];    // every agent's key, sorted: agents take colors and shapes in turn, so none in one org look alike
  function look(key) {
    if (key === 'discovery') return { shape: 0, color: COLORS[2], tilt: 0 };
    var i = ORDER.indexOf(key), h = hash(key);
    if (i < 0) return { shape: h % SHAPES.length, color: COLORS[(h >>> 3) % COLORS.length], tilt: ((h >>> 7) % 15) - 7 };
    var pal = COLORS.filter(function (c, k) { return k !== 2; });
    return { shape: (i + 1) % SHAPES.length, color: pal[i % pal.length], tilt: ((h >>> 7) % 15) - 7 };
  }
  function blob(key, size) {
    var L = look(key);
    return '<svg class="cb-blob" width="' + size + '" height="' + size + '" viewBox="0 0 64 64" aria-hidden="true">' +
      '<g transform="rotate(' + L.tilt + ' 32 32)"><path d="' + SHAPES[L.shape] + '" fill="' + L.color + '"/>' +
      '<ellipse cx="26" cy="31" rx="2.6" ry="4.4" fill="#1d1c1a" opacity=".82" transform="rotate(8 26 31)"/>' +
      '<ellipse cx="38" cy="30" rx="2.6" ry="4.4" fill="#1d1c1a" opacity=".82" transform="rotate(8 38 30)"/></g></svg>';
  }

  // ── a little Markdown: paragraphs, - lists, **bold**, `code`, and links to pages inside this app (#...) ──
  function inline(s) {
    return esc(s).replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>').replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\[([^\]]+)\]\((#[\w\-\/]*)\)/g, '<a href="$2">$1</a>');
  }
  function md(text) {
    var out = [], list = null;
    String(text || '').split('\n').forEach(function (ln) {
      var li = /^\s*[-*]\s+(.*)$/.exec(ln);
      if (li) { if (!list) { list = []; } list.push('<li>' + inline(li[1]) + '</li>'); return; }
      if (list) { out.push('<ul>' + list.join('') + '</ul>'); list = null; }
      if (ln.trim()) out.push('<p>' + inline(ln) + '</p>');
    });
    if (list) out.push('<ul>' + list.join('') + '</ul>');
    return out.join('');
  }

  // ── time ─────────────────────────────────────────────────────────────────────────────────────────────
  function stamp(iso) {
    var d = new Date(iso), now = new Date(), t = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
    var day = function (x) { return new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime(); };
    var diff = Math.round((day(now) - day(d)) / 864e5);
    if (diff === 0) return 'Today, ' + t;
    if (diff === 1) return 'Yesterday, ' + t;
    return d.toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric', year: d.getFullYear() === now.getFullYear() ? undefined : 'numeric' }) + ', ' + t;
  }
  function short(iso) {
    if (!iso) return ''; var s = (Date.now() - new Date(iso)) / 1000;
    return s < 60 ? 'now' : s < 3600 ? Math.round(s / 60) + 'm' : s < 86400 ? Math.round(s / 3600) + 'h' : s < 604800 ? Math.round(s / 86400) + 'd' : new Date(iso).toLocaleDateString([], { month: 'short', day: 'numeric' });
  }

  function api(u, o) {
    return fetch(u, Object.assign({ credentials: 'same-origin', headers: { 'Content-Type': 'application/json' } }, o || {})).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (b) { if (!r.ok) throw new Error(b.error || ('HTTP ' + r.status)); return b; });
    });
  }
  var SVG = function (d, s) { return '<svg width="' + (s || 18) + '" height="' + (s || 18) + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' + d + '</svg>'; };
  var IC = {
    search: SVG('<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/>'), plus: SVG('<path d="M12 5v14M5 12h14"/>'),
    chev: SVG('<path d="m7 10 5 5 5-5"/>', 16), attach: SVG('<circle cx="12" cy="12" r="8.5"/><path d="M12 8.5v7M8.5 12h7"/>', 20),
    send: SVG('<circle cx="12" cy="12" r="9"/><path d="M12 16V8.5M8.8 11.5 12 8.3l3.2 3.2"/>', 24), ws: SVG('<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="10" r="3"/><path d="M6.5 18c1.5-2.2 3.4-3.2 5.5-3.2s4 1 5.5 3.2"/>', 18),
    x: SVG('<path d="M6 6l12 12M18 6 6 18"/>', 16)
  };

  function Chat(el) {
    this.el = el; this.threads = []; this.pinned = []; this.sel = null; this.hist = null; this.q = ''; this.busy = false; this.suggestions = [];
    el.innerHTML =
      '<aside class="cb-side"><div class="cb-top"><b>Agents</b><span class="cb-tools">' +
      '<button class="cb-ib" data-a="search" title="Search agents" aria-label="Search agents">' + IC.search + '</button>' +
      '<button class="cb-ib" data-a="new" title="New conversation" aria-label="New conversation">' + IC.plus + '</button></span></div>' +
      '<div class="cb-search" hidden><input type="search" placeholder="Search agents and messages" aria-label="Search agents and messages"></div>' +
      '<div class="cb-pins"></div><div class="cb-list" role="list"></div>' +
      '<div class="cb-ws">' + IC.ws + '<span>' + esc((typeof ME !== 'undefined' && ME.org) || 'Althais') + ' workspace</span></div></aside>' +
      '<section class="cb-main"><header class="cb-head"></header><div class="cb-scroll"><div class="cb-msgs"></div></div>' +
      '<div class="cb-foot"><div class="cb-sugg"></div><form class="cb-comp">' +
      '<button type="button" class="cb-ib cb-att" data-a="attach" title="Reference a finding" aria-label="Reference a finding">' + IC.attach + '</button>' +
      '<textarea rows="1" placeholder="Message…" aria-label="Message"></textarea>' +
      '<button type="submit" class="cb-send" title="Send" aria-label="Send" disabled>' + IC.send + '</button></form>' +
      '<div class="cb-note"></div></div></section>' +
      '<div class="cb-menu" hidden></div>';
    this.$ = function (s) { return el.querySelector(s); };
    this._wire();
  }
  var P = Chat.prototype;

  P._wire = function () {
    var self = this, ta = this.$('textarea'), send = this.$('.cb-send');
    this.el.addEventListener('click', function (ev) {
      var b = ev.target.closest('[data-a]');
      if (!b) { if (!ev.target.closest('.cb-menu')) self._menu(null); return; }
      var a = b.getAttribute('data-a');
      if (a === 'search') { var s = self.$('.cb-search'); s.hidden = !s.hidden; if (!s.hidden) s.querySelector('input').focus(); else { self.q = ''; s.querySelector('input').value = ''; self.drawList(); } }
      else if (a === 'new' || a === 'switch') { ev.stopPropagation(); self._menu(b, 'agents'); }
      else if (a === 'attach') { ev.stopPropagation(); self._menu(b, 'findings'); }
      else if (a === 'open') { self._menu(null); self.open(b.getAttribute('data-k')); }
      else if (a === 'ref') { self._menu(null); ta.value = (ta.value.replace(/\s*$/, '') + ' #' + b.getAttribute('data-f') + ' ').trimStart(); ta.dispatchEvent(new Event('input')); ta.focus(); }
      else if (a === 'sugg') { self.send(b.textContent); }
      else if (a === 'decide') { self.decide(b.getAttribute('data-f'), b.getAttribute('data-d'), b); }
    });
    this.$('.cb-search input').addEventListener('input', function () { self.q = this.value.toLowerCase(); self.drawList(); });
    ta.addEventListener('input', function () { ta.style.height = 'auto'; ta.style.height = Math.min(160, ta.scrollHeight) + 'px'; send.disabled = !ta.value.trim() || self.busy; });
    ta.addEventListener('keydown', function (ev) { if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); self.$('.cb-comp').requestSubmit(); } });
    this.$('.cb-comp').addEventListener('submit', function (ev) { ev.preventDefault(); if (ta.value.trim() && !self.busy) { var t = ta.value; ta.value = ''; ta.dispatchEvent(new Event('input')); self.send(t); } });
    document.addEventListener('keydown', this._esc = function (ev) { if (ev.key === 'Escape') self._menu(null); });
  };

  P.load = function (want) {
    var self = this;
    return api('/api/ops/chat').then(function (r) {
      self.threads = r.threads; self.pinned = r.pinned; self.suggestions = r.suggestions;
      self.$('.cb-note').textContent = (r.model_on
        ? 'Ask anything. Answers about your organization come from your records; leave out patient names and numbers. '
        : 'Answers come from your connected records; free-form questions need a language model' + (r.model_missing ? ', and ' + r.model_missing : '.') + ' ') +
        'Agents act only within the permissions your admin set.';
      ORDER = r.threads.map(function (t) { return t.key; }).filter(function (k) { return k !== 'discovery'; }).sort();
      self.drawPins(); self.drawList();
      var key = want || self.sel || (r.threads.find(function (t) { return t.unread; }) || r.threads[0] || {}).key;
      if (key && key !== self.sel) return self.open(key);
    }).catch(function (x) { self.$('.cb-list').innerHTML = '<div class="cb-empty">' + esc(x.message) + '</div>'; });
  };
  P.thread = function (k) { return this.threads.find(function (t) { return t.key === k; }); };
  P._short = function (t) { return t.key === 'discovery' ? 'Althais' : t.name.replace(/\s+agent$/i, ''); };

  P.drawPins = function () {
    var self = this;
    this.$('.cb-pins').innerHTML = this.pinned.map(function (k) {
      var t = self.thread(k); if (!t) return '';
      return '<button class="cb-pin' + (k === self.sel ? ' on' : '') + '" data-a="open" data-k="' + esc(k) + '" title="' + esc(t.name) + '">' +
        '<span class="cb-pin-av">' + blob(k, 58) + (t.unread ? '<i class="cb-unread"></i>' : '') + '</span><span class="cb-pin-nm">' + esc(self._short(t)) + '</span></button>';
    }).join('');
  };
  P.drawList = function () {
    var self = this, q = this.q;
    var rows = this.threads.filter(function (t) {
      if (q) return (t.name + ' ' + (t.last ? t.last.text : '') + ' ' + t.purpose).toLowerCase().indexOf(q) >= 0;
      return self.pinned.indexOf(t.key) < 0;
    });
    this.$('.cb-list').innerHTML = rows.length ? rows.map(function (t) {
      var prev = t.last ? (t.last.role === 'user' ? 'You: ' : '') + t.last.text : (t.state === 'available' ? 'Available · no problems for me yet' : t.purpose);
      return '<button class="cb-row' + (t.key === self.sel ? ' on' : '') + '" role="listitem" data-a="open" data-k="' + esc(t.key) + '">' + blob(t.key, 38) +
        '<span class="cb-row-tx"><span class="cb-row-top"><b>' + esc(t.name) + '</b><span class="cb-row-tm">' + esc(t.last ? short(t.last.at) : '') + '</span></span>' +
        '<span class="cb-row-pv' + (t.unread ? ' un' : '') + '">' + esc(prev) + '</span></span>' + (t.unread ? '<i class="cb-unread" title="' + t.unread + ' unread"></i>' : '') + '</button>';
    }).join('') : '<div class="cb-empty">' + (q ? 'No agent matches.' : '') + '</div>';
  };

  P.open = function (key) {
    var self = this; this.sel = key; this.drawPins(); this.drawList();
    var t = this.thread(key);
    this._head(t);
    this.$('textarea').placeholder = 'Message ' + (t ? t.name : 'agent') + '…';
    this.$('.cb-msgs').innerHTML = '<div class="cb-loading"><span></span><span></span><span></span></div>';
    return api('/api/ops/chat/' + encodeURIComponent(key)).then(function (h) {
      if (self.sel !== key) return;
      self.hist = h; if (t) t.unread = 0; self.drawPins(); self.drawList(); self.draw(); self._sugg();
      self.$('textarea').focus({ preventScroll: true });
    }).catch(function (x) { self.$('.cb-msgs').innerHTML = '<div class="cb-empty">' + esc(x.message) + '</div>'; });
  };
  P._head = function (t) {
    if (!t) { this.$('.cb-head').innerHTML = ''; return; }
    var st = { engine: ['Watching your systems', 'green'], proposed: ['Recommended · not developed yet', 'purple'], available: ['Available', 'gray'],
      active: ['Active', 'green'], improving: ['Improving', 'purple'], developing: ['Developing', 'purple'], training: ['Training', 'purple'], validating: ['Validating', 'purple'],
      ready: ['Validated', 'purple'], paused: ['Paused', 'gray'], suspended: ['Suspended · needs an admin', 'red'], failed: ['Failed', 'red'] }[t.state] || [t.state, 'gray'];
    this.$('.cb-head').innerHTML = '<button class="cb-who" data-a="switch" aria-haspopup="menu">' + blob(t.key, 26) + '<b>' + esc(t.name) + '</b>' + IC.chev + '</button>' +
      '<div class="cb-sub"><i class="cb-st ' + st[1] + '"></i>' + esc(st[0]) + (t.industry_label ? ' · ' + esc(t.industry_label) : '') + '</div>';
  };

  P.draw = function () {
    var h = this.hist, self = this, out = [], prev = null;
    if (!h.messages.length) {
      out.push('<div class="cb-intro">' + blob(h.agent.key, 72) + '<b>' + esc(h.agent.name) + '</b><p>' + esc(h.agent.purpose) + '</p></div>');
    }
    h.messages.forEach(function (msg) {
      var t = new Date(msg.at);
      if (!prev || t - prev > 30 * 60e3 || t.toDateString() !== prev.toDateString()) out.push('<div class="cb-time">' + esc(stamp(msg.at)) + '</div>');
      prev = t; out.push(self._bubble(msg));
    });
    this.$('.cb-msgs').innerHTML = out.join('');
    this._bottom();
  };
  P._bubble = function (msg) {
    var tag = { finding: 'Found a problem', handoff: 'Discovery', exception: 'Exception', decision: 'Decision' }[msg.kind];
    var refs = (msg.refs || []).map(function (r) { return r.finding || (r.action ? 'a' + r.action : null); }).filter(Boolean);
    return '<div class="cb-msg ' + (msg.role === 'user' ? 'me' : 'them') + (msg.kind === 'exception' ? ' warn' : '') + '" data-id="' + msg.id + '">' +
      (tag && msg.role === 'agent' ? '<div class="cb-tag">' + esc(tag) + '</div>' : '') +
      '<div class="cb-bub">' + (msg.role === 'user' ? '<p>' + esc(msg.text).replace(/\n/g, '<br>') + '</p>' : md(msg.text)) + '</div>' +
      (msg.role !== 'user' && msg.kind === 'reply' && msg.source ? '<div class="cb-src">' + esc(msg.source === 'model'
        ? (msg.general ? 'General knowledge, not from your records' : 'Answered from your records') + ' \u00b7 ' + (msg.model || 'model')
        : 'From your records') + '</div>' : '') +
      (refs.length ? '<div class="cb-refs">' + refs.map(this._ref, this).join('') + '</div>' : '') + '</div>';
  };
  var STAGE = { investigating: 'Investigating', developing: 'Developing', training: 'Training', validating: 'Validating', deploying: 'Deploying', active: 'Active',
    monitoring: 'Monitoring', improving: 'Improving', resolved: 'Resolved', requires_attention: 'Requires Attention', paused: 'Paused' };
  P._ref = function (ref) {
    var canDecide = typeof ME !== 'undefined' && ['biller', 'admin'].indexOf(ME.role) >= 0;
    if (typeof ref === 'string' && ref.charAt(0) === 'a') {      // an action waiting for a person's approval
      var a = (this.hist && this.hist.actions && this.hist.actions[ref.slice(1)]) || null;
      if (!a) return '';
      var btns = a.status === 'awaiting_approval' && canDecide
        ? '<button class="cb-chip ok" data-a="decide" data-f="' + a.id + '" data-d="approve">Approve</button><button class="cb-chip" data-a="decide" data-f="' + a.id + '" data-d="decline">Decline</button>'
        : '<span class="cb-state s-' + esc(a.status) + '">' + esc(a.status.replace(/_/g, ' ')) + (a.decided_by ? ' · ' + esc(a.decided_by.split('@')[0]) : '') + '</span>';
      return '<div class="cb-ref"><span class="cb-ref-t">' + esc(a.label) + (a.simulated ? ' · SIMULATED' : '') + '</span>' + btns + '</div>';
    }
    var f = (this.hist && this.hist.findings[String(ref)]) || null;
    if (!f) return '';
    var st = f.state === 'dismissed' ? 'Dismissed' : (STAGE[f.stage] || '');
    return '<div class="cb-ref"><a href="#discovery/' + (f.case || '') + '" title="Open in Discovery">#' + f.id + '</a><span class="cb-ref-t">' + esc(f.title) + '</span>' +
      (st ? '<span class="cb-state s-' + esc(f.stage || f.state) + '">' + esc(st) + '</span>' : '') + '</div>';
  };
  P._bottom = function () { var s = this.$('.cb-scroll'); s.scrollTop = s.scrollHeight; };
  P._sugg = function () {
    var asked = this.hist && this.hist.messages.some(function (m) { return m.role === 'user'; });
    this.$('.cb-sugg').innerHTML = asked ? '' : this.suggestions.map(function (s) { return '<button class="cb-chip" data-a="sugg">' + esc(s) + '</button>'; }).join('');
  };

  P._menu = function (anchor, what) {
    var m = this.$('.cb-menu'), self = this;
    if (!anchor) { m.hidden = true; return; }
    if (!m.hidden && m._for === anchor) { m.hidden = true; return; }
    m._for = anchor;
    if (what === 'agents') {
      m.innerHTML = '<div class="cb-menu-h">Talk to</div>' + this.threads.map(function (t) {
        return '<button data-a="open" data-k="' + esc(t.key) + '">' + blob(t.key, 22) + '<span>' + esc(t.name) + '</span><em>' + esc(t.state === 'engine' ? '' : t.state) + '</em></button>';
      }).join('');
      this._place(m, anchor);
    } else {
      m.innerHTML = '<div class="cb-menu-h">Ask about a finding</div><div class="cb-menu-l">Loading…</div>'; this._place(m, anchor);
      api('/api/ops/findings?state=open,accepted').then(function (r) {
        var key = self.sel, fs = r.findings.filter(function (f) { return key === 'discovery' || f.agent_template === key; });
        m.innerHTML = '<div class="cb-menu-h">Ask about a finding</div>' + (fs.length ? fs.slice(0, 20).map(function (f) {
          return '<button data-a="ref" data-f="' + f.id + '"><b>#' + f.id + '</b><span>' + esc(f.title) + '</span></button>';
        }).join('') : '<div class="cb-menu-l">No open findings for this agent.</div>');
        self._place(m, anchor);
      }).catch(function (x) { m.innerHTML = '<div class="cb-menu-l">' + esc(x.message) + '</div>'; });
    }
  };
  P._place = function (m, anchor) {
    m.hidden = false;
    var r = anchor.getBoundingClientRect(), box = this.el.getBoundingClientRect(), w = m.offsetWidth, hgt = m.offsetHeight;
    var x = Math.min(Math.max(8, r.left - box.left + r.width / 2 - w / 2), box.width - w - 8);
    var below = r.bottom - box.top + 6, above = r.top - box.top - hgt - 6;
    m.style.left = x + 'px'; m.style.top = (below + hgt < box.height - 8 || above < 8 ? below : above) + 'px';
  };

  P.send = function (text) {
    var self = this, key = this.sel; if (!key || this.busy) return;
    this.busy = true; this.$('.cb-send').disabled = true; this.$('.cb-sugg').innerHTML = '';
    var box = this.$('.cb-msgs'), intro = box.querySelector('.cb-intro'); if (intro) intro.remove();
    box.insertAdjacentHTML('beforeend', this._bubble({ id: 'pending', role: 'user', text: text, refs: [] }) +
      '<div class="cb-msg them streaming"><div class="cb-bub"><div class="cb-loading"><span></span><span></span><span></span></div></div></div>');
    this._bottom();
    var live = box.querySelector('.streaming .cb-bub'), acc = '', done = null;
    fetch('/api/ops/chat/' + encodeURIComponent(key), { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: text }) })
      .then(function (r) {
        if (!r.ok) return r.json().catch(function () { return {}; }).then(function (b) { throw new Error(b.error || ('HTTP ' + r.status)); });
        var reader = r.body.getReader(), dec = new TextDecoder(), buf = '';
        function line(l) {
          if (!l.trim()) return; var ev = JSON.parse(l);
          if (ev.type === 'delta') { acc += ev.text; live.innerHTML = md(acc) + '<span class="cb-caret"></span>'; self._bottom(); }
          else if (ev.type === 'done') done = ev.message;
        }
        function pump() {
          return reader.read().then(function (x) {
            if (x.done) { line(buf); return; }
            buf += dec.decode(x.value, { stream: true }); var parts = buf.split('\n'); buf = parts.pop(); parts.forEach(line); return pump();
          });
        }
        return pump();
      })
      .then(function () { return self.sel === key ? api('/api/ops/chat/' + encodeURIComponent(key)) : null; })
      .then(function (h) { if (h && self.sel === key) { self.hist = h; self.draw(); } return api('/api/ops/chat'); })
      .then(function (r) { self.threads = r.threads; self.drawList(); self.drawPins(); })
      .catch(function (x) { live.innerHTML = '<p class="cb-err">' + esc(x.message) + '</p>'; live.parentNode.classList.remove('streaming'); })
      .then(function () { self.busy = false; var ta = self.$('textarea'); self.$('.cb-send').disabled = !ta.value.trim(); });
  };

  P.decide = function (fid, d, btn) {
    var self = this; btn.disabled = true;
    api('/api/ops/actions/' + fid + '/' + d, { method: 'POST', body: '{}' })
      .then(function () { return self.load(self.sel); })
      .then(function () { return api('/api/ops/chat/' + encodeURIComponent(self.sel)); })
      .then(function (h) { self.hist = h; self.draw(); if (window.refreshChrome) refreshChrome('chat'); })
      .catch(function (x) { btn.disabled = false; alert(x.message); });
  };

  P.destroy = function () { document.removeEventListener('keydown', this._esc); clearInterval(this._poll); };

  var current = null;
  window.OpsChat = {
    mount: function (el, key) {
      if (current) current.destroy();
      current = new Chat(el); current.load(key);
      current._poll = setInterval(function () {      // new unprompted messages show up without a reload
        if (!document.body.contains(el)) { current.destroy(); return; }
        if (!current.busy) api('/api/ops/chat').then(function (r) { current.threads = r.threads; current.drawList(); current.drawPins(); }).catch(function () {});
      }, 45000);
      return current;
    }
  };
})();
