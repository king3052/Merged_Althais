/* Ask Althais (opsintel/chat.py). Left: this person's conversations. Middle: the one that is open. Right: what the answers used.
   A conversation is "<agent>~<id>" and exists on the server once something is asked in it; an agent's main thread ("<agent>") is where
   it reports by itself. Answers stream from POST /api/ops/chat/{thread} as NDJSON lines: question, delta..., done.
   Styles are in tabs.css, every class starts with ak-. */
(function () {
  'use strict';
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); };
  var orb = function (key, size) { return window.ORB ? ORB.dot(key, size) : ''; };

  // ── a little Markdown: paragraphs, - lists, **bold**, `code`, and links to pages inside this app (#...) ──
  function inline(s) {
    return esc(s).replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>').replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\[([^\]]+)\]\((#[\w\-\/]*)\)/g, '<a href="$2">$1</a>');
  }
  function md(text) {
    var out = [], list = null;
    String(text || '').split('\n').forEach(function (ln) {
      var li = /^\s*[-*]\s+(.*)$/.exec(ln);
      if (li) { (list = list || []).push('<li>' + inline(li[1]) + '</li>'); return; }
      if (list) { out.push('<ul>' + list.join('') + '</ul>'); list = null; }
      if (ln.trim()) out.push('<p>' + inline(ln) + '</p>');
    });
    if (list) out.push('<ul>' + list.join('') + '</ul>');
    return out.join('');
  }
  var midnight = function (d) { return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime(); };
  var daysAgo = function (iso) { return Math.round((midnight(new Date()) - midnight(new Date(iso))) / 864e5); };
  var hm = function (iso) { return new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }); };
  function when(iso) { var n = daysAgo(iso), d = new Date(iso); return n < 2 ? hm(iso) : n < 7 ? d.toLocaleDateString([], { weekday: 'short' }) : d.toLocaleDateString([], { month: 'short', day: 'numeric' }); }
  function group(iso) { var n = daysAgo(iso); return n < 1 ? 'Today' : n === 1 ? 'Yesterday' : n < 7 ? 'This week' : 'Earlier'; }

  function api(u, o) {
    return fetch(u, Object.assign({ credentials: 'same-origin', headers: { 'Content-Type': 'application/json' } }, o || {})).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (b) { if (!r.ok) throw new Error(b.error || ('HTTP ' + r.status)); return b; });
    });
  }
  var url = function (id) { return '/api/ops/chat/' + encodeURIComponent(id); };
  var ic = function (d, s) { return '<svg width=' + (s || 16) + ' height=' + (s || 16) + ' viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=1.8 stroke-linecap=round stroke-linejoin=round aria-hidden=true>' + d + '</svg>'; };
  var D = {
    chat: '<path d="M4.5 6.5a2 2 0 0 1 2-2h11a2 2 0 0 1 2 2V15a2 2 0 0 1-2 2H8.5l-4 3.5z"/>', plus: '<path d="M12 5v14M5 12h14"/>', dots: '<path d="M5.5 12h.01M12 12h.01M18.5 12h.01" stroke-width=3 />', up: '<path d="M12 19V5.5M6 11.500l6-6 6 6"/>',
    lib: '<path d="M5 4.500h4v15H5zM10.500 4.500h4v15h-4zM16 5.500l3.200-.8 2.300 14-3.200.8z"/>', tune: '<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx=16 cy=7 r=2 /><circle cx=10 cy=17 r=2 />', copy: '<rect x=8.500 y=8.500 width=11 height=11 rx=2 /><path d="M15.500 5.500v-.5a1.500 1.500 0 0 0-1.500-1.500H6A1.500 1.500 0 0 0 4.500 5v8A1.500 1.500 0 0 0 6 14.500h.5"/>',
    good: '<path d="M7 11v8.500H4.500V11zM7 11l4-7a2 2 0 0 1 2.300 2.400L12.800 10h5a1.800 1.800 0 0 1 1.800 2.200l-1.300 5.800a2 2 0 0 1-2 1.500H7"/>', bad: '<path d="M17 13V4.500h2.500V13zM17 13l-4 7a2 2 0 0 1-2.300-2.400l.5-3.600h-5a1.800 1.800 0 0 1-1.800-2.200l1.300-5.800a2 2 0 0 1 2-1.500H17"/>',
    again: '<path d="M20 11a8 8 0 0 0-14.500-3.500L4 9M4 4v5h5M4 13a8 8 0 0 0 14.500 3.500L20 15M20 20v-5h-5"/>', down: '<path d="M12 4v11M7.500 11l4.500 4.500 4.500-4.500M5 19.500h14"/>', file: '<path d="M14 3.500H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8.500zM14 3.500v5h5"/>', out: '<path d="M14 5h5v5M19 5l-8 8M17 14v4a1.500 1.500 0 0 1-1.500 1.500H6A1.500 1.500 0 0 1 4.500 18V8.500A1.500 1.500 0 0 1 6 7h4"/>',
    share: '<path d="M12 15V4M8 7.500 12 3.500l4 4M5 12v6.500a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V12"/>', code: '<path d="m8 8-4 4 4 4M16 8l4 4-4 4"/>', run: '<path d="M7 4.500 19 12 7 19.500z"/>', flow: '<circle cx=12 cy=5.500 r=2.500 /><circle cx=6 cy=18.500 r=2.500 /><circle cx=18 cy=18.500 r=2.500 /><path d="M12 8v4M6 16v-2.500a1.500 1.500 0 0 1 1.500-1.500h9a1.500 1.500 0 0 1 1.500 1.500V16"/>', test: '<circle cx=12 cy=12 r=8.500 /><circle cx=12 cy=12 r=4.500 /><path d="M12 12h.01"/>', data: '<ellipse cx=12 cy=6 rx=7.500 ry=2.800 /><path d="M4.500 6v12c0 1.500 3.400 2.800 7.500 2.800s7.500-1.300 7.500-2.800V6"/>', cube: '<path d="M12 3.500 20 8v8l-8 4.500L4 16V8zM4 8l8 4.500L20 8M12 12.500v8"/>', eye: '<path d="M2.500 12S6 5.500 12 5.500 21.500 12 21.500 12 18 18.500 12 18.500 2.500 12 2.500 12z"/><circle cx=12 cy=12 r=3 />'
  };
  var me = function () { return typeof ME !== 'undefined' ? ME : {}; };
  var initials = function () { return esc((me().name || '?').trim().split(/\s+/).map(function (w) { return w[0]; }).slice(0, 2).join('').toUpperCase()); };
  var newId = function (agent) { var a = new Uint8Array(10); crypto.getRandomValues(a); return agent + '~' + [].map.call(a, function (x) { return (x % 36).toString(36); }).join(''); };
  var agentOf = function (id) { return String(id || '').split('~')[0]; };
  var ib = function (act, icon, label, extra) { return '<button type=button class=ak-ib data-a=' + act + ' title="' + label + '" aria-label="' + label + '" ' + (extra || '') + '>' + ic(D[icon]) + '</button>'; };

  function Chat(el) {
    this.el = el; this.threads = []; this.convs = []; this.sel = null; this.hist = null; this.busy = false; this.suggestions = [];
    el.innerHTML = '<div class=ak-top><div><h1>Ask Althais</h1><p class=lead>Ask about your operations, data and models in plain words.</p></div><div class=ak-btns>' +
      '<button class="btn ghost ak-phone" data-a=list>' + ic(D.chat, 15) + 'Conversations</button><button class="btn ghost" data-a=new>' + ic(D.plus, 15) + 'New chat</button><a class="btn ghost" href="#inference">' + ic(D.code, 15) + 'API</a><button class="btn ghost" data-a=share>' + ic(D.share, 15) + 'Share</button></div></div>' +
      '<div class=ak-panes><aside class=ak-side aria-label="Conversations"><button class=ak-new data-a=new>' + ic(D.plus) + 'New conversation</button><div class=ak-list></div></aside>' +
      '<section class=ak-main><div class=ak-scroll><div class=ak-msgs></div></div><div class=ak-foot><div class=ak-sugg></div><form class=ak-comp><textarea rows=1 placeholder="Ask Althais anything…" aria-label="Message"></textarea>' +
      '<div>' + ib('attach', 'plus', 'Ask about a finding') + ib('prompts', 'lib', 'Use a saved prompt') + ib('who', 'tune', 'Choose who answers') + '<span class=ak-to></span><button type=submit class=ak-send title=Send aria-label=Send disabled>' + ic(D.up, 17) + '</button></div></form><div class=ak-note></div></div></section>' +
      '<aside class=ak-ctx aria-label="Context"></aside></div><div class=ak-menu hidden></div>';
    this.$ = function (s) { return el.querySelector(s); };
    this._wire();
  }
  var P = Chat.prototype;

  P._wire = function () {
    var self = this, ta = this.$('textarea'), send = this.$('.ak-send');
    this.el.addEventListener('click', function (ev) {
      var b = ev.target.closest('[data-a]');
      if (!b) { if (!ev.target.closest('.ak-menu')) self._menu(null); return; }
      var a = b.getAttribute('data-a'), id = b.getAttribute('data-id'), msg = id && self.hist && self.hist.messages.find(function (m) { return String(m.id) === id; });
      if (['more', 'attach', 'prompts', 'who'].indexOf(a) < 0) self._menu(null);
      if (a === 'new') self.fresh();
      else if (a === 'list') self.el.classList.toggle('listing');
      else if (a === 'open') self.open(b.getAttribute('data-k'));
      else if (a === 'more' || a === 'attach' || a === 'prompts' || a === 'who') self._menu(b, a);
      else if (a === 'talk') { var k = b.getAttribute('data-k'), main = self.sel && self.sel.indexOf('~') < 0 && self.hist && self.hist.messages.length; if (main || self.hist && self.hist.messages.length) self.fresh(k); else { self.sel = newId(k); self._to(); self.draw(); } }
      else if (a === 'rename') self.rename(b.getAttribute('data-k'));
      else if (a === 'delete') self.remove(b.getAttribute('data-k'));
      else if (a === 'fill') self.fill(b._text);
      else if (a === 'ref') self.fill((ta.value.replace(/\s*$/, '') + ' #' + b.getAttribute('data-f') + ' ').trimStart());
      else if (a === 'sugg') self.send(b.textContent);
      else if (a === 'decide') self.decide(b.getAttribute('data-f'), b.getAttribute('data-d'), b);
      else if (a === 'copy' && msg) self.copy(self._plain(msg));
      else if (a === 'csv' && msg) self.csv(msg.blocks.table);
      else if (a === 'mark' && msg) self.mark(msg, b.getAttribute('data-v'));
      else if (a === 'again' && msg) { var i = self.hist.messages.indexOf(msg); while (i >= 0 && self.hist.messages[i].role !== 'user') i--; if (i >= 0) self.send(self.hist.messages[i].text); }
      else if (a === 'share') { if (!self.hist || !self.hist.messages.length) return alert('There is nothing to share yet. Ask something first.'); self.copy(self.hist.messages.map(function (m) { return (m.role === 'user' ? 'You' : 'Althais') + ', ' + new Date(m.at).toLocaleString() + '\n' + self._plain(m); }).join('\n\n'), 'The conversation is copied. Paste it where you want to share it.'); }
    });
    ta.addEventListener('input', function () { ta.style.height = 'auto'; ta.style.height = Math.min(160, ta.scrollHeight) + 'px'; send.disabled = !ta.value.trim() || self.busy; });
    ta.addEventListener('keydown', function (ev) { if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); self.$('.ak-comp').requestSubmit(); } });
    this.$('.ak-comp').addEventListener('submit', function (ev) { ev.preventDefault(); if (ta.value.trim() && !self.busy) { var t = ta.value; self.fill('', true); self.send(t); } });
    document.addEventListener('keydown', this._esc = function (ev) { if (ev.key === 'Escape') { self._menu(null); self.el.classList.remove('listing'); } });
  };
  P.fill = function (t, quiet) { var ta = this.$('textarea'); ta.value = t; ta.dispatchEvent(new Event('input')); if (!quiet) ta.focus(); };
  P.copy = function (t, said) { navigator.clipboard.writeText(t).then(function () { alert(said || 'Copied.'); }, function () { alert('Your browser didn’t allow copying.'); }); };
  P._plain = function (m) {
    var b = m.blocks, out = String(m.text || '');
    if (b && b.table && m.role !== 'user') out += '\n\n' + [b.table.head].concat(b.table.rows).map(function (r) { return r.join('\t'); }).join('\n');
    return out;
  };
  P.csv = function (t) {
    var q = function (s) { s = String(s == null ? '' : s); if (/^[=+\-@]/.test(s)) s = "'" + s; return '"' + s.replace(/"/g, '""') + '"'; }, a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([[t.head].concat(t.rows).map(function (r) { return r.map(q).join(','); }).join('\r\n')], { type: 'text/csv' })); a.download = t.name + '.csv'; a.click(); setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
  };

  P._list = function (r) { this.threads = r.threads; this.convs = r.conversations || []; this.drawList(); };
  P.load = function (want) {
    var self = this, fill = ''; try { fill = sessionStorage.getItem('ask-fill') || ''; sessionStorage.removeItem('ask-fill'); } catch (x) {}
    return api('/api/ops/chat').then(function (r) {
      self.suggestions = r.suggestions;
      self.$('.ak-note').textContent = r.model_on ? 'Answers about your clinic come from its own records. Leave out patient names and numbers.' : 'Answers come from your clinic’s own records. Leave out patient names and numbers.';
      self._list(r);
      var un = r.threads.find(function (t) { return t.unread; }), known = want && (want.indexOf('~') > 0 || self.thread(want));
      if (fill) { self.fresh(); self.fill(fill); return; }
      if (known) return self.open(want);
      if (un) return self.open(un.key);
      if (self.convs.length) return self.open(self.convs[0].id);
      self.fresh();
    }).catch(function (x) { self.$('.ak-list').innerHTML = '<div class=ak-empty>' + esc(x.message) + '</div>'; });
  };
  P.thread = function (k) { return this.threads.find(function (t) { return t.key === agentOf(k); }); };
  P._to = function () { var t = this.thread(this.sel); this.$('.ak-to').textContent = t && t.key !== 'discovery' ? t.name + ' answers' : ''; };

  P.drawList = function () {
    var self = this, last = '', out = [];
    this.convs.forEach(function (c) {
      var g = group(c.at), t = c.main && self.threads.find(function (x) { return x.key === c.agent; });
      if (g !== last) out.push('<div class=ak-g>' + g + '</div>'); last = g;
      out.push('<div class="ak-c' + (c.id === self.sel ? ' on' : '') + '"><button data-a=open data-k="' + esc(c.id) + '"' + (c.id === self.sel ? ' aria-current=true' : '') + '>' + ic(c.main ? D.eye : D.chat) + '<span><b>' + esc(c.main ? c.title + ' reports' : c.title) + '</b><small>' + when(c.at) + (c.agent !== 'discovery' && !c.main ? ' · ' + esc(c.agent_name) : '') + '</small></span>' +
        (t && t.unread ? '<i class=ak-un title="' + t.unread + ' new"></i>' : '') + '</button>' + (c.main ? '' : ib('more', 'dots', 'Rename or delete', 'data-k="' + esc(c.id) + '"')) + '</div>');
    });
    this.$('.ak-list').innerHTML = out.join('') || '<div class=ak-empty>Your conversations are kept here. Only you can see them.</div>';
  };
  P._at = function (id) { this.sel = id; this.el.classList.remove('listing'); this._to(); this.drawList(); try { history.replaceState(null, '', '#ask' + (id && this.convs.some(function (c) { return c.id === id; }) ? '/' + id : '')); } catch (x) {} };
  P.fresh = function (agent) { if (this.busy) return; this._at(newId(agent || 'discovery')); this.hist = { messages: [], findings: {}, actions: {} }; this.draw(); this.$('textarea').focus({ preventScroll: true }); };
  P.open = function (id) {
    if (this.busy) return Promise.resolve();
    var self = this; this._at(id); this.hist = null;
    this.$('.ak-msgs').innerHTML = '<div class=ak-dots><i></i><i></i><i></i></div>'; this.$('.ak-sugg').innerHTML = '';
    return api(url(id)).then(function (h) {
      if (self.sel !== id) return; self.hist = h; var t = self.thread(id); if (t && id === t.key) t.unread = 0; self.drawList(); self.draw();
    }).catch(function (x) { if (self.sel === id) self.$('.ak-msgs').innerHTML = '<div class=ak-empty>' + esc(x.message) + '</div>'; });
  };
  P.rename = function (id) {
    var self = this, c = this.convs.find(function (x) { return x.id === id; }), row = [].find.call(this.el.querySelectorAll('.ak-c>[data-k]'), function (b) { return b.getAttribute('data-k') === id; }); if (!c || !row) return;
    var box = document.createElement('input'), done = false; box.value = c.title; box.maxLength = 80; box.setAttribute('aria-label', 'New name'); row.parentNode.replaceChildren(box); box.focus(); box.select();
    var end = function (save) { if (done) return; done = true; var t = box.value.trim(); if (!save || !t || t === c.title) return self.drawList(); api(url(id), { method: 'PUT', body: JSON.stringify({ title: t }) }).then(function () { c.title = t; }).catch(function (x) { alert(x.message); }).then(function () { self.drawList(); }); };
    box.onblur = function () { end(true); }; box.onkeydown = function (ev) { if (ev.key === 'Enter') end(true); else if (ev.key === 'Escape') end(false); };
  };
  P.remove = function (id) {
    var self = this; if (this.busy || !confirm('Delete this conversation? It can’t be brought back.')) return;
    api(url(id), { method: 'DELETE' }).then(function () { self.convs = self.convs.filter(function (c) { return c.id !== id; }); if (self.sel === id) self.fresh(); else self.drawList(); }).catch(function (x) { alert(x.message); });
  };

  P.draw = function () {
    var h = this.hist, self = this, day = '', t = this.thread(this.sel);
    if (!h.messages.length) {
      var d = !t || t.key === 'discovery';
      this.$('.ak-msgs').innerHTML = '<div class=ak-intro>' + (d ? '<i class=ak-logo></i>' : orb(t.key, 48)) + '<h2>' + (d ? 'What do you want to know?' : esc(t.name)) + '</h2><p>' + esc(d ? 'Ask what Althais found, how it knows, what it did and what it needs from you.' : t.purpose) + '</p></div>';
    } else this.$('.ak-msgs').innerHTML = h.messages.map(function (m) { var g = new Date(m.at).toDateString(), s = g !== day && daysAgo(m.at) ? '<div class=ak-day>' + new Date(m.at).toLocaleDateString([], { weekday: 'long', month: 'long', day: 'numeric' }) + '</div>' : ''; day = g; return s + self._msg(m); }).join('');
    this.$('.ak-sugg').innerHTML = h.messages.some(function (m) { return m.role === 'user'; }) ? '' : this.suggestions.map(function (s) { return '<button class=ak-chip data-a=sugg>' + esc(s) + '</button>'; }).join('');
    this.context(); this._bottom();
  };
  P._msg = function (m) {
    if (m.role === 'user') return '<div class="ak-m me" data-id="' + m.id + '"><div>' + esc(m.text).replace(/\n/g, '<br>') + '</div><i class=ak-av>' + initials() + '</i><time>' + hm(m.at) + '</time></div>';
    var tag = { finding: 'Found a problem', handoff: 'Discovery', exception: 'Exception', decision: 'Decision' }[m.kind], b = m.blocks || {}, id = 'data-id="' + m.id + '"', own = String(this.sel).indexOf('~') > 0 || m.kind === 'reply';
    var refs = (m.refs || []).map(function (r) { return r.finding || (r.action ? 'a' + r.action : null); }).filter(Boolean), text = md(m.text);
    if (b.table) { text = md(String(m.text || '').split('\n').filter(function (l) { return !/^\s*[-*]\s/.test(l); }).join('\n')); }        // the list is in the table below: say it once
    var T = b.table, rows = T ? T.rows : [], P_ = function (v) { return /^(To decide|Pattern to check)$/.test(v) ? 'wait' : /^(Confirmed|Verified|Being worked on)$/.test(v) ? 'on' : null; };
    return '<div class="ak-m' + (m.kind === 'exception' ? ' warn' : '') + '" ' + id + '><i class=ak-logo></i><div class=ak-b>' + (tag ? '<small class=ak-tag>' + tag + ' · ' + hm(m.at) + '</small>' : '') + '<div class=ak-t>' + text + '</div>' +
      (b.stats && b.stats.length ? '<div class=ak-st>' + b.stats.map(function (s) { return '<div class="' + (s.tone || '') + '"><b>' + esc(s.v) + '</b><span>' + esc(s.l) + '</span></div>'; }).join('') + '</div>' : '') +
      (T ? '<div class=ak-tb><table><thead><tr>' + T.head.map(function (x) { return '<th>' + esc(x) + '</th>'; }).join('') + '</tr></thead><tbody>' + rows.slice(0, 6).map(function (r) { return '<tr>' + r.map(function (c) { var p = P_(c); return '<td>' + (p ? '<span class="tp-p ' + p + '">' + esc(c) + '</span>' : esc(c)) + '</td>'; }).join('') + '</tr>'; }).join('') + '</tbody></table></div>' : '') +
      (b.next && b.next.length ? '<div class=ak-t><p><b>What you could do next:</b></p><ul>' + b.next.map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('') + '</ul></div>' : '') + (b.note ? '<small class=ak-src>' + esc(b.note) + '</small>' : '') +
      (T ? '<button class=ak-file data-a=csv ' + id + ' title="Download">' + ic(D.file, 20) + '<span><b>' + esc(T.name) + '.csv</b><small>' + rows.length + ' row' + (rows.length === 1 ? '' : 's') + '</small></span>' + ic(D.down) + '</button>' : '') +
      (refs.length ? '<div class=ak-refs>' + refs.map(this._ref, this).join('') + '</div>' : '') +
      (m.kind === 'reply' && m.source ? '<small class=ak-src>' + esc(m.source === 'model' ? (m.general ? 'General knowledge, not from your records' : 'Answered from your records') + ' · ' + (m.model || 'model') : 'From your records') + '</small>' : '') +
      '<div class=ak-acts>' + ib('copy', 'copy', 'Copy', id) + (own ? ib('mark', 'good', 'Good answer', id + ' data-v=up aria-pressed=' + (m.mark === 'up')) + ib('mark', 'bad', 'Bad answer', id + ' data-v=down aria-pressed=' + (m.mark === 'down')) + ib('again', 'again', 'Ask again', id) : '') + '<span></span>' + (T ? '<a class="btn ghost sm" href="#findings">' + ic(D.run, 14) + 'Run as agent</a>' : '') + '</div></div></div>';
  };
  var STAGE = { investigating: 'Investigating', developing: 'Developing', training: 'Training', validating: 'Validating', deploying: 'Deploying', active: 'Active', monitoring: 'Monitoring', improving: 'Improving', resolved: 'Resolved', requires_attention: 'Requires attention', paused: 'Paused' };
  P._ref = function (ref) {
    var can = ['biller', 'admin'].indexOf(me().role) >= 0, h = this.hist || {};
    if (typeof ref === 'string' && ref.charAt(0) === 'a') {      // an action waiting for a person's approval
      var a = (h.actions || {})[ref.slice(1)]; if (!a) return '';
      return '<div class=ak-ref><span>' + esc(a.label) + (a.simulated ? ' · SIMULATED' : '') + '</span>' + (a.status === 'awaiting_approval' && can
        ? '<button class="btn sm" data-a=decide data-f="' + a.id + '" data-d=approve>Approve</button><button class="btn sm ghost" data-a=decide data-f="' + a.id + '" data-d=decline>Decline</button>'
        : '<em>' + esc(a.status.replace(/_/g, ' ')) + (a.decided_by ? ' · ' + esc(a.decided_by.split('@')[0]) : '') + '</em>') + '</div>';
    }
    var f = (h.findings || {})[String(ref)]; if (!f) return '';
    var st = f.state === 'dismissed' ? 'Dismissed' : (STAGE[f.stage] || '');
    return '<div class=ak-ref><a href="#discovery/' + (f.case || '') + '" title="Open in Discovery">#' + f.id + '</a><span>' + esc(f.title) + '</span>' + (st ? '<em>' + esc(st) + '</em>' : '') + '</div>';
  };
  P._bottom = function () { var s = this.$('.ak-scroll'), l = s.querySelector('.ak-m:last-of-type'); s.scrollTop = l && l.offsetHeight > s.clientHeight && !this.busy ? Math.max(0, l.offsetTop - 90) : s.scrollHeight; };

  // Right: everything the answers in this conversation were read from
  P.context = function () {
    var used = {}, src = {}; (this.hist ? this.hist.messages : []).forEach(function (m) { (m.used || []).forEach(function (u) { used[u.kind + (u.kind === 'recording' ? '' : u.name)] = u; }); (m.sources || []).forEach(function (s) { src[s.title] = s; }); });
    used = Object.keys(used).map(function (k) { return used[k]; }); src = Object.keys(src).map(function (k) { return src[k]; });
    var icon = { model: 'cube', recording: 'eye' }, act = function (href, i, t, s) { return '<a class=ak-act href="' + href + '">' + ic(D[i], 17) + '<span><b>' + t + '</b><small>' + s + '</small></span></a>'; };
    this.$('.ak-ctx').innerHTML = '<h2>Context</h2><h3>Used (' + used.length + ')</h3>' + (used.map(function (u) { return '<div class=ak-u>' + ic(D[icon[u.kind] || 'data']) + '<span>' + esc(u.name) + '</span><small>' + esc(u.kind) + '</small></div>'; }).join('') || '<p>What an answer reads shows up here.</p>') +
      (src.length ? '<h3>Sources (' + src.length + ')' + (src.length > 5 ? '<a href="' + esc(src[0].href) + '">View all</a>' : '') + '</h3>' + src.slice(0, 5).map(function (s) { return '<a class=ak-u href="' + esc(s.href) + '" title="' + esc(s.title) + '">' + ic(D.file) + '<span>' + esc(s.title) + '</span>' + ic(D.out, 14) + '</a>'; }).join('') : '') +
      '<h3>Actions</h3>' + act('#findings', 'run', 'Run as agent', 'Approve a finding and an agent takes it on') + act('#program', 'flow', 'Create workflow', 'Show Althais a task once and it learns the steps') + act('#evals', 'test', 'Add to evaluation', 'Test a model on questions like yours');
  };

  P._menu = function (anchor, what) {
    var m = this.$('.ak-menu'), self = this;
    if (!anchor || (!m.hidden && m._for === anchor)) { m.hidden = true; return; }
    m._for = anchor;
    var show = function (h) { m.innerHTML = h; m.hidden = false; var r = anchor.getBoundingClientRect(), box = self.el.getBoundingClientRect(), below = r.bottom - box.top + 6, above = r.top - box.top - m.offsetHeight - 6; m.style.left = Math.min(Math.max(8, r.left - box.left), box.width - m.offsetWidth - 8) + 'px'; m.style.top = (below + m.offsetHeight < box.height - 8 || above < 8 ? below : above) + 'px'; };
    var none = function (t) { return '<p>' + esc(t) + '</p>'; };
    if (what === 'more') { var k = 'data-k="' + esc(anchor.getAttribute('data-k')) + '"'; show('<button data-a=rename ' + k + '>Rename</button><button data-a=delete ' + k + '>Delete</button>'); }
    else if (what === 'who') show('<small>Who answers</small>' + this.threads.map(function (t) { return '<button data-a=talk data-k="' + esc(t.key) + '"' + (t.key === agentOf(self.sel) ? ' class=on' : '') + '>' + orb(t.key, 22) + '<span>' + esc(t.name) + '</span></button>'; }).join(''));
    else if (what === 'prompts') {
      show(none('Loading…')); api('/api/ops/library').then(function (r) {
        var ps = r.items.filter(function (x) { return x.type === 'Prompt' && x.text && x.use !== '#modelengine'; }).slice(0, 30);
        show('<small>Saved prompts <a href="#library">Library</a></small>' + (ps.map(function (x) { return '<button data-a=fill><span>' + esc(x.name) + '</span></button>'; }).join('') || none('No saved prompts yet.')));
        m.querySelectorAll('[data-a=fill]').forEach(function (b, i) { b._text = ps[i].text; });
      }).catch(function (x) { show(none(x.message)); });
    } else {
      show(none('Loading…')); api('/api/ops/findings?state=open,accepted').then(function (r) {
        var key = agentOf(self.sel), fs = r.findings.filter(function (f) { return key === 'discovery' || f.agent_template === key; });
        show('<small>Ask about a finding</small>' + (fs.slice(0, 20).map(function (f) { return '<button data-a=ref data-f="' + f.id + '"><b>#' + f.id + '</b><span>' + esc(f.title) + '</span></button>'; }).join('') || none('No open findings from your connected systems.')));
      }).catch(function (x) { show(none(x.message)); });
    }
  };

  P.send = function (text) {
    var self = this, id = this.sel; if (!id || this.busy || !this.hist) return;
    this.busy = true; this.$('.ak-send').disabled = true; this.$('.ak-sugg').innerHTML = '';
    var box = this.$('.ak-msgs'), intro = box.querySelector('.ak-intro'); if (intro) intro.remove();
    box.insertAdjacentHTML('beforeend', this._msg({ id: 'pending', role: 'user', text: text, at: new Date().toISOString() }) + '<div class="ak-m live"><i class=ak-logo></i><div class=ak-b><div class=ak-t><div class=ak-dots><i></i><i></i><i></i></div></div></div></div>');
    this._bottom();
    var live = box.querySelector('.live .ak-t'), acc = '';
    fetch(url(id), { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: text }) })
      .then(function (r) {
        if (!r.ok) return r.json().catch(function () { return {}; }).then(function (b) { throw new Error(b.error || ('HTTP ' + r.status)); });
        var reader = r.body.getReader(), dec = new TextDecoder(), buf = '';
        function line(l) { if (!l.trim()) return; var ev = JSON.parse(l); if (ev.type === 'delta') { acc += ev.text; live.innerHTML = md(acc) + '<span class=ak-caret></span>'; self._bottom(); } }
        function pump() { return reader.read().then(function (x) { if (x.done) { line(buf); return; } buf += dec.decode(x.value, { stream: true }); var parts = buf.split('\n'); buf = parts.pop(); parts.forEach(line); return pump(); }); }
        return pump();
      })
      .then(function () { return Promise.all([api(url(id)), api('/api/ops/chat')]); })
      .then(function (r) { self.busy = false; self.hist = r[0]; self._list(r[1]); self._at(id); self.draw(); })
      .catch(function (x) { live.innerHTML = '<p class=err>' + esc(x.message) + '</p>'; if (!self.$('textarea').value) self.fill(text); })
      .then(function () { self.busy = false; self.$('.ak-send').disabled = !self.$('textarea').value.trim(); });
  };
  P.mark = function (m, v) {
    var self = this, old = m.mark, now = m.mark === v ? '' : v, paint = function () { self.el.querySelectorAll('[data-a=mark][data-id="' + m.id + '"]').forEach(function (b) { b.setAttribute('aria-pressed', m.mark === b.getAttribute('data-v')); }); };
    m.mark = now; paint(); api(url(this.sel) + '/mark', { method: 'POST', body: JSON.stringify({ id: m.id, mark: now }) }).catch(function (x) { m.mark = old; paint(); alert(x.message); });
  };
  P.decide = function (id, d, btn) {
    var self = this, at = this.sel; btn.disabled = true;
    api('/api/ops/actions/' + id + '/' + d, { method: 'POST', body: '{}' }).then(function () { return api(url(at)); })
      .then(function (h) { if (self.sel === at) { self.hist = h; self.draw(); } if (window.refreshChrome) refreshChrome('ask'); }).catch(function (x) { btn.disabled = false; alert(x.message); });
  };
  P.destroy = function () { document.removeEventListener('keydown', this._esc); clearInterval(this._poll); };

  var current = null;
  window.OpsChat = {
    mount: function (el, key) {
      if (current) current.destroy();
      var c = current = new Chat(el); c.load(key);
      c._poll = setInterval(function () {      // new unprompted messages show up without a reload
        if (!document.body.contains(el)) { c.destroy(); return; }
        if (!c.busy && !el.querySelector('.ak-c input')) api('/api/ops/chat').then(function (r) { if (!c.busy && !el.querySelector('.ak-c input')) c._list(r); }).catch(function () {});
      }, 45000);
      return c;
    }
  };
})();
