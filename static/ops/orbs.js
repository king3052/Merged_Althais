/* The agents' icons and live status in the console.
 *
 *   ORB.who(key, nameHTML, size)   an icon, the agent's name and its status text
 *   ORB.dot(key, size)             just the icon: pair it with ORB.text(key), a status is never color alone
 *   ORB.list()                     every built agent (AI Employees page)
 *   key                            an agent ("denials"), a role ("role:claims"), or an agent's name as the activity feed writes it
 *
 * State comes only from GET /api/agents/status, which reads the rows each agent's work writes. A key the server doesn't list (an agent
 * that isn't built) gets no icon. The animated orbs from before are in saved_versions/dashboard_before/orbs.js. */
(function () {
  'use strict';
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return '&#' + c.charCodeAt(0) + ';'; }); };
  var WORD = { watching: 'Watching', working: 'Working', needs: 'Needs you', done: 'Done' };
  var EVERY = 4000, D = null, stale = false, busy = false, queued = false;

  // one plain line icon per agent
  var SHIELD = '<path d="M12 3.5 19 6v5.5c0 4.3-3 7.5-7 9-4-1.5-7-4.7-7-9V6z"/><path d="m9 12 2.2 2.2L15.2 10"/>', DOC = '<path d="M14 3.5H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8.5zM14 3.5v5h5"/>';
  var ICON = {
    discovery: '<circle cx=11 cy=11 r=6.5 /><path d="m20 20-4.2-4.2"/>', insurance_check: SHIELD, insurance_verification: SHIELD,
    record_repeat: '<path d="M4.5 11V9.5a3 3 0 0 1 3-3H19M16 3.5l3 3-3 3M19.5 13v1.5a3 3 0 0 1-3 3H5M8 20.5l-3-3 3-3"/>',
    autofill: '<rect x=3.5 y=5.5 width=17 height=13 rx=2 /><path d="M7 10h6M7 14h10"/>',
    trials: '<path d="M9.5 3.5h5M10.5 3.5v5.2L5.3 18a1.8 1.8 0 0 0 1.6 2.5h10.2a1.8 1.8 0 0 0 1.6-2.5l-5.2-9.3V3.5M7.5 14.5h9"/>',
    vbc: '<path d="M12 20s-7.5-4.5-7.5-10A4 4 0 0 1 12 7.7 4 4 0 0 1 19.5 10c0 5.5-7.5 10-7.5 10z"/>',
    denials: DOC + '<path d="m9.5 12 5 5M14.5 12l-5 5"/>', denial_management: DOC + '<path d="m9.5 12 5 5M14.5 12l-5 5"/>', appeals: DOC + '<path d="M8.5 12.5h7M8.5 16h5"/>', claims: DOC + '<path d="M8.5 12.5h7M8.5 16h5"/>',
    pre_send: '<rect x=4 y=4.5 width=16 height=16 rx=2.5 /><path d="m8.5 12.5 2.5 2.5 4.5-5"/>', coding_feedback: '<path d="m8 8-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14"/>', medical_coding: '<path d="m8 8-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14"/>',
    claim_follow_up: '<circle cx=12 cy=12 r=8.5 /><path d="M12 7.5V12l3 2"/>', visit_fix: '<rect x=4 y=5.5 width=16 height=15 rx=2 /><path d="M4 10h16M8.5 3.5v4M15.5 3.5v4"/>'
  }, BOT = '<rect x=4.5 y=9 width=15 height=10.5 rx=2.5 /><path d="M12 9V5h-3M9.5 13v2.5M14.5 13v2.5"/>';
  function icon(k) { return '<svg viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=1.7 stroke-linecap=round stroke-linejoin=round>' + (ICON[k] || BOT) + '</svg>'; }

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
    document.querySelectorAll('.orb-c').forEach(function (box) {
      var a = find(box.dataset.orb), k = a ? a.key : '';
      if (box.dataset.is !== k) { box.dataset.is = k; box.innerHTML = a ? icon(k) : ''; }
      box.classList.toggle('none', !a);
      box.classList.toggle('off', !!a && (!a.on || stale));
    });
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

  window.ORB = { who: who, dot: dot, text: text, list: function (mini) { return '<div data-orblist="' + (mini || '') + '"><div class="muted small">Loading…</div></div>'; }, refresh: tick };
})();
