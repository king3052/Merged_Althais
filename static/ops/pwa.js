/* Althais as an installable app (opsintel/pwa.py): service worker, "Install Althais", Web Push opt-in, the phone
   layout's tab bar and drawer, and emptying the app caches on sign-out. Loaded by the /ops shell after its main script. */
(function () {
  'use strict';
  var standalone = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  var ua = navigator.userAgent, isIOS = /iPhone|iPad|iPod/.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  var deferred = null;

  // ── service worker ──
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(function () { /* the app still works without it */ });
  }
  // Sign-out (the menu link, or the idle sign-out going to /logout): empty the app caches first.
  function wipe() {
    var jobs = [];
    if (window.caches) jobs.push(caches.keys().then(function (ks) { return Promise.all(ks.map(function (k) { return caches.delete(k); })); }));
    if (navigator.serviceWorker && navigator.serviceWorker.controller) navigator.serviceWorker.controller.postMessage('logout');
    return Promise.all(jobs).catch(function () {});
  }
  document.addEventListener('click', function (ev) {
    var a = ev.target.closest && ev.target.closest('a[href^="/logout"]');
    if (!a) return;
    ev.preventDefault();
    wipe().then(function () { location.href = a.getAttribute('href'); });
  }, true);

  // ── install ──
  window.addEventListener('beforeinstallprompt', function (ev) { ev.preventDefault(); deferred = ev; paintInstall(); });
  window.addEventListener('appinstalled', function () { deferred = null; standalone = true; paintInstall(); });
  function canInstall() { return !standalone && (deferred || isIOS); }
  function install() {
    if (deferred) {
      deferred.prompt();
      deferred.userChoice.finally(function () { deferred = null; paintInstall(); });
      return;
    }
    if (isIOS) iosHelp();
  }
  function iosHelp() {
    var d = document.createElement('div');
    d.className = 'pwa-sheet';
    d.innerHTML = '<div class=pwa-card role=dialog aria-label="Install Althais"><b>Install Althais on this iPhone or iPad</b><ol>' +
      '<li>Open this page in <b>Safari</b>.</li><li>Tap <b>Share</b> <span aria-hidden=true>↑</span> at the bottom of the screen.</li>' +
      '<li>Tap <b>Add to Home Screen</b>, then <b>Add</b>.</li></ol><p class="small muted">Then open Althais from its icon. Notifications on iPhone need iOS 16.4 or later and the installed app.</p>' +
      '<button class=btn>Done</button></div>';
    d.addEventListener('click', function (ev) { if (ev.target === d || ev.target.tagName === 'BUTTON') d.remove(); });
    document.body.appendChild(d);
  }
  function installButton(cls) {
    return canInstall() ? '<button class="' + cls + '" onclick="AlthaisApp.install()" title="Install Althais">' + ico('install', 17) + '<span>Install Althais</span></button>' : '';
  }
  function paintInstall() {
    var f = $('pwa-install'); if (f) f.innerHTML = installButton('pwa-ib');
    var t = $('mtop-install'); if (t) t.innerHTML = installButton('icon-btn');
    var s = $('pwa-install-set'); if (s) s.innerHTML = canInstall() ? '<button class=btn onclick="AlthaisApp.install()">Install Althais</button>' :
      '<span class="small muted">' + (standalone ? 'You’re using the installed app.' : 'Your browser doesn’t offer installation here. In Chrome or Edge, use the install icon in the address bar.') + '</span>';
  }

  // ── push ──
  function b64(s) { var p = '='.repeat((4 - s.length % 4) % 4), r = atob((s + p).replace(/-/g, '+').replace(/_/g, '/')), o = new Uint8Array(r.length); for (var i = 0; i < r.length; i++) o[i] = r.charCodeAt(i); return o; }
  async function reg() { return navigator.serviceWorker ? navigator.serviceWorker.ready : null; }
  async function pushState() {
    if (!('PushManager' in window) || !('Notification' in window) || !navigator.serviceWorker) return { supported: false };
    var r = await reg(), sub = r ? await r.pushManager.getSubscription() : null;
    return { supported: true, on: !!sub && Notification.permission === 'granted', permission: Notification.permission, sub: sub };
  }
  async function pushOn() {
    var cfg = await j('/api/ops/push/config');
    if (!cfg.enabled) throw new Error('Notifications aren’t set up on this server yet.');
    if ((await Notification.requestPermission()) !== 'granted') throw new Error('Notifications are blocked for Althais in this browser’s settings.');
    var r = await reg(), sub = await r.pushManager.getSubscription();
    if (!sub) sub = await r.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64(cfg.public_key) });
    await post('/api/ops/push/subscribe', sub.toJSON());
  }
  async function pushOff() {
    var r = await reg(), sub = r && await r.pushManager.getSubscription();
    if (sub) { await post('/api/ops/push/unsubscribe', { endpoint: sub.endpoint }); await sub.unsubscribe(); }
  }

  // ── Settings: App & notifications ──
  NAV.forEach(function (g) { if (g[0] === 'Configuration') g[1].push(['app', 'App & notifications']); });
  TITLES.app = 'App & notifications';
  I.app = '<rect x=7 y=2.5 width=10 height=19 rx=2.5 /><path d="M11 18.5h2"/>';
  I.install = '<path d="M12 3.5v11M7.5 10l4.5 4.5 4.5-4.5M5 19.5h14"/>';
  I.menu = '<path d="M4 7h16M4 12h16M4 17h16"/>';
  VIEWS.app = async function () {
    var cfg = await j('/api/ops/push/config').catch(function () { return { enabled: false, devices: 0 }; }), st = await pushState();
    setTimeout(paintInstall, 0);
    var push = !st.supported ? '<span class="small muted">This browser can’t receive notifications' + (isIOS && !standalone ? '. On iPhone, install Althais first (iOS 16.4+), then turn them on from the installed app.' : '.') + '</span>'
      : !cfg.enabled ? '<span class="small muted">Not set up on this server yet (an administrator adds VAPID keys).</span>'
      : '<label class=pwa-switch><input type=checkbox id=pwa-push' + (st.on ? ' checked' : '') + ' onchange="AlthaisApp.togglePush(this)"> <b>Approval notifications on this device</b></label>' +
        (st.permission === 'denied' ? '<div class="small err">Blocked in this browser’s settings. Allow notifications for this site, then try again.</div>' : '') +
        '<div class=row style="margin-top:12px"><button class="btn ghost sm" onclick="AlthaisApp.testPush(this)"' + (st.on ? '' : ' disabled') + '>Send a test</button><span class="small muted" id=pwa-msg>' +
        (cfg.devices ? cfg.devices + ' device' + (cfg.devices > 1 ? 's' : '') + ' on for you' : '') + '</span></div>';
    return header('App & notifications', 'Use Althais as an app on your phone or computer, and get told when something needs your approval.', '') +
      '<section class=pf-sec><h2>Install</h2><div class=panel style="padding:16px"><p class=small>Installed, Althais opens in its own window from your home screen, dock or Start menu. It keeps no clinic data on the device.</p><div id=pwa-install-set></div></div></section>' +
      '<section class=pf-sec><h2>Notifications</h2><div class=panel style="padding:16px">' + push +
      '<p class="small muted" style="margin-top:12px">You’ll be told when a high- or medium-risk action needs approval, and when an Ops Agents sensor goes offline. ' +
      'Notifications never include clinic or patient details, only a link that opens the item here after you sign in.</p></div></section>' +
      '<section class=pf-sec><h2>Sign-out</h2><div class=panel style="padding:16px"><p class=small>For a lost or shared device: Althais signs you out after a period without activity (your clinic’s setting, 15 minutes by default) and empties the app’s caches when you sign out.</p></div></section>';
  };

  // ── phone layout: top bar, drawer, bottom tabs ──
  var TABS = [['command', 'Home'], ['approvals', 'Approvals'], ['integrations', 'Sensors'], ['governance', 'Governance']];
  function drawer(on) { $('app').classList.toggle('drawer', on); }
  function tabs(active, badge) {
    var t = $('mtabs'); if (!t) return;
    t.innerHTML = TABS.map(function (x) {
      return '<a href="#' + x[0] + '" class="' + (x[0] === active ? 'on' : '') + '">' + ico(x[0], 20) + '<span>' + x[1] + '</span>' +
        (x[0] === 'approvals' && badge ? '<i class=badge>' + badge + '</i>' : '') + '</a>';
    }).join('') + '<button onclick="AlthaisApp.drawer(true)">' + ico('menu', 20) + '<span>More</span></button>';
  }
  var nav0 = window.navHTML;
  window.navHTML = function (active, badge) { nav0(active, badge); tabs(active, badge); };
  window.addEventListener('hashchange', function () { drawer(false); });
  document.addEventListener('DOMContentLoaded', function () {
    var top = document.createElement('header');
    top.className = 'mtop';
    top.innerHTML = '<button class=icon-btn aria-label="Menu" onclick="AlthaisApp.drawer(true)">' + ico('menu', 20) + '</button>' +
      '<a class=logo href="#command" aria-label="Althais"><i aria-hidden=true></i><span>ALTHAIS</span></a><span id=mtop-install></span>';
    var app = $('app'); app.insertBefore(top, app.firstChild);
    var bar = document.createElement('nav'); bar.className = 'mtabs'; bar.id = 'mtabs'; app.appendChild(bar);
    var shade = document.createElement('div'); shade.className = 'mshade'; shade.onclick = function () { drawer(false); }; app.appendChild(shade);
    var slot = document.createElement('div'); slot.id = 'pwa-install'; var foot = $('foot'); foot.parentNode.insertBefore(slot, foot);
    tabs((location.hash.slice(1) || 'command').split('/')[0], 0);
    paintInstall();
  });

  window.AlthaisApp = {
    install: install, drawer: drawer, wipe: wipe,
    togglePush: async function (box) {
      box.disabled = true;
      try { if (box.checked) await pushOn(); else await pushOff(); route(); }
      catch (x) { box.checked = !box.checked; var m = $('pwa-msg'); if (m) m.textContent = x.message; else alert(x.message); }
      box.disabled = false;
    },
    testPush: async function (b) {
      b.disabled = true;
      try { var r = await post('/api/ops/push/test'); $('pwa-msg').textContent = r.sent ? 'Sent. It should arrive in a few seconds.' : 'Nothing was sent: turn notifications off and on again.'; }
      catch (x) { $('pwa-msg').textContent = x.message; }
      b.disabled = false;
    }
  };
})();
