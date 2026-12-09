/* ═══════════════════════════════════════════════════════════════════════════════════════════════════════════
   TEMPORARY: remove when Ops views are fully ported.
   Ops Console (beta): the Ops Agents dashboard in an iframe. The /ops page includes this file only for admins
   when OPS_CONSOLE_ENABLED=1 (opsintel/ops_console.py). It adds one nav entry and one view; nothing else uses it.
   ═══════════════════════════════════════════════════════════════════════════════════════════════════════════ */
(function () {
  if (typeof NAV === 'undefined' || typeof VIEWS === 'undefined') return;
  NAV.push(['Operations', [['opsconsole', 'Ops Console (beta)']]]);
  I.opsconsole = '<rect x=3 y=4 width=18 height=14 rx=2 /><path d="m7 9 3 3-3 3M12 15h5"/>';
  TITLES.opsconsole = 'Ops Console (beta)';

  var READY = false;
  window.addEventListener('message', function (ev) {
    var f = $('oc-frame');
    if (f && ev.source === f.contentWindow && ev.data && ev.data.type === 'ops-agents:ready') READY = true;
  });

  function unreachable(url) {
    var box = $('oc-box');
    if (!box) return;
    box.innerHTML = '<div class="empty err" style="padding:28px">Ops Agents dashboard isn’t reachable at ' + e(url) + '. Make sure it’s running.' +
      '<div style="margin-top:14px"><a class=btn href="' + e(url) + '" target=_blank rel=noopener>Open in new tab</a></div></div>';
  }

  VIEWS.opsconsole = async function () {
    var r = await j('/api/ops/console'), url = r.url;
    READY = false;
    setTimeout(async function () {
      try { await fetch(url, { mode: 'no-cors', cache: 'no-store' }); }     // nothing listening: rejects
      catch (x) { unreachable(url); return; }
      setTimeout(function () { if (!READY) unreachable(url); }, 6000);      // blocked by frame-ancestors, or not Ops Agents
    }, 0);
    return header('Ops Console (beta)', 'The Ops Agents dashboard, shown here while its views are being ported into Althais. Admins only.',
      '<a class="btn ghost" href="' + e(url) + '" target=_blank rel=noopener>Open in new tab</a>') +
      '<div id=oc-box class=panel style="padding:0;overflow:hidden;height:calc(100vh - 190px);min-height:480px">' +
      '<iframe id=oc-frame src="' + e(url) + '" title="Ops Agents dashboard" style="border:0;width:100%;height:100%" ' +
      'sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-modals"></iframe></div>';
  };
})();
