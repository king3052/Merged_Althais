/* The agent orbs in the console. althais-orb.js draws one; this file decides where they go and what they show.
 *
 *   ORB.who(key, nameHTML, size)   an orb, the agent's name and its status text
 *   ORB.dot(key, size)             just the orb: pair it with ORB.text(key), a status is never color alone
 *   ORB.list()                     every built agent (AI Employees page)
 *   key                            an agent ("denials"), a role ("role:claims"), or an agent's name as the activity feed writes it
 *
 * State comes only from GET /api/agents/status, which reads the rows each agent's work writes. An orb is mounted once.
 * When a page is redrawn its canvas moves to the new place; when its status changes, orb.set({ state }) is called on it;
 * when its place is gone, orb.destroy(). A key the server doesn't list (an agent that isn't built) gets no orb. */
(function () {
  'use strict';
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return '&#' + c.charCodeAt(0) + ';'; }); };
  var WORD = { watching: 'Watching', working: 'Working', needs: 'Needs you', done: 'Done' };
  var EVERY = 4000, D = null, stale = false, live = new Map(), busy = false, queued = false;

  function find(k) {
    if (!D) return null;
    if (k.indexOf('role:') === 0) return D.roles[k.slice(5)] || null;
    var key = D.teammates[k] || D.names[k.toLowerCase()] || k;
    return D.agents.filter(function (a) { return a.key === key; })[0] || null;
  }
  function dot(k, size) { return '<span class="orb-c' + (size === 190 ? ' big' : '') + '"' + (size && size !== 190 && size !== 40 ? ' style="width:' + size + 'px;height:' + size + 'px"' : '') + ' data-orb="' + esc(k) + '" aria-hidden=true></span>'; }
  function text(k, lead) { return '<span class="orb-t' + (lead ? ' in' : '') + '" data-orbt="' + esc(k) + '" data-lead="' + esc(lead || '') + '"></span>'; }
  function who(k, name, size) { return '<span class=orb-w>' + dot(k, size) + '<span class=orb-x><span>' + name + '</span>' + text(k) + '</span></span>'; }
  function words(a) {
    var w = a.staff ? 'Waiting' : a.rank === 'failed' ? 'Failed, needs you' : !a.on ? 'Off' : WORD[a.state];
    var idle = a.on && !a.staff && a.state === 'watching' && /^Ready\b/.test(a.text) && a.text.split('; ');       // "Ready; nothing to do yet": it isn't watching anything
    return (idle ? '<b>' + esc(idle[0]) + '</b>' + (idle[1] ? ' · ' + esc(idle.slice(1).join('; ')) : '') : '<b>' + w + '</b> · ' + esc(a.text)) + (stale ? ' (last known; can’t reach Althais)' : '') + (a.error ? '<span class=orb-e>' + esc(a.error) + '</span>' : '');
  }
  function brief(a) { return '<b>' + (a.rank === 'failed' ? 'failed, needs you' : !a.on ? 'off' : WORD[a.state].toLowerCase()) + '</b>'; }

  function card(a, mini) {
    var t = a.where ? 'a' : 'div';
    return '<' + t + ' class="tm-emp"' + (a.where ? ' href="' + esc(a.where) + '"' : '') + '>' + who(a.key, '<b>' + esc(a.name) + '</b>') + (mini ? '' : '<span class=small>' + esc(a.about) + '</span>') + '</' + t + '>';
  }
  function fillList(box) {
    if (!D) { if (stale) box.innerHTML = '<div class="empty err">Can’t load the agents’ status right now. Trying again.</div>'; return; }
    var mini = box.dataset.orblist === 'mini', show = D.agents.filter(function (a) { return !a.hidden; }), hid = D.agents.length - show.length, sig = show.map(function (a) { return a.key; }).join();
    if (box.dataset.sig === sig) return;
    box.dataset.sig = sig;
    box.innerHTML = '<div class=orb-list>' + show.map(function (a) { return card(a, mini); }).join('') + '</div>' + (hid && !mini ? '<p class="small muted" style="margin-top:10px">' + hid + ' billing agents appear once your clinic adds claim files.</p>' : '');
  }

  // Put every orb and status text on the page in step with the last answer from the server.
  function sync() {
    queued = false;
    document.querySelectorAll('[data-orblist]').forEach(fillList);
    if (!D) return;
    var n = {};
    document.querySelectorAll('.orb-c').forEach(function (box) {
      var k = box.dataset.orb, a = find(k), big = box.classList.contains('big');
      box.classList.toggle('none', !a);
      if (!a) return;
      var id = k + '|' + big + '|' + (n[k + big] = (n[k + big] || 0) + 1), o = live.get(id);
      if (!o) {
        var cv = document.createElement('canvas');
        box.appendChild(cv);                                        // in the page first, so it has a size
        o = { cv: cv, state: a.state, orb: AlthaisOrb.mount(cv, { tone: a.tone, state: a.state }) };
        live.set(id, o);
      } else {
        if (o.cv.parentNode !== box) box.appendChild(o.cv);
        if (o.state !== a.state) o.orb.set({ state: o.state = a.state });
      }
      box.classList.toggle('off', !a.on || stale);
    });
    live.forEach(function (o, id) { if (!o.cv.isConnected) { o.orb.destroy(); live.delete(id); } });
    document.querySelectorAll('.orb-t').forEach(function (el) {
      var a = find(el.dataset.orbt), h = a ? (el.dataset.lead ? esc(el.dataset.lead) + brief(a) : words(a)) : '';
      if (el._h === h) return;
      el._h = h; el.innerHTML = h;
      el.className = 'orb-t' + (el.dataset.lead ? ' in' : '') + (a ? ' ' + (a.rank === 'failed' ? 'failed' : a.on ? a.state : 'offed') : ' none');
    });
  }
  async function tick() {
    if (busy || document.hidden || !document.querySelector('.orb-c,[data-orblist]')) return;
    busy = true;
    try { D = await j('/api/agents/status'); stale = false; } catch (x) { stale = true; }
    busy = false; sync();
  }
  new MutationObserver(function () {
    if (queued) return;
    queued = true;
    queueMicrotask(function () { sync(); if (!D) tick(); });
  }).observe(document.documentElement, { childList: true, subtree: true });
  setInterval(tick, EVERY);
  document.addEventListener('visibilitychange', tick);

  window.ORB = { who: who, dot: dot, text: text, list: function (mini) { return '<div data-orblist="' + (mini || '') + '"><div class="muted small">Loading…</div></div>'; }, refresh: tick, _live: live };
})();
