"""The /ops app: Althais Operational Intelligence, its own product with its own shell (sidebar + views).

Pages: Command Center, Discovery, Ask Althais, Engineering, Models, AI Workforce, Intelligence, Workflows, Impact,
Integrations, Governance, scoped to a workspace (one per connected industry). Everything shown
comes from /api/ops/...; all text is escaped before it goes in the page. States are shown as they are: an agent that
hasn't been approved and run is "Proposed", never "Active" or "Executing"; an estimate is never shown as savings.
"""

PAGE = r"""<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Althais · Operational Intelligence</title><link rel=icon href="/static/favicon/favicon.ico">
<link rel=manifest href="/manifest.webmanifest"><meta name=theme-color content="#1b1b1a"><meta name=mobile-web-app-capable content=yes>
<meta name=apple-mobile-web-app-capable content=yes><meta name=apple-mobile-web-app-status-bar-style content=default><meta name=apple-mobile-web-app-title content=Althais>
<link rel=apple-touch-icon href="/static/favicon/apple-touch-icon.png">
<link rel=preconnect href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&display=swap" rel=stylesheet>
<script>try{var t=localStorage.getItem('althais-ops-theme');if(t==='light'||t==='dark')document.documentElement.setAttribute('data-theme',t)}catch(e){}</script>
<style>
:root{--bg:#f5f4f0;--panel:#fff;--card:#fbfaf7;--line:#e6e3dc;--line2:#efede9;--ink:#1b1b1a;--ink2:#4f4c47;--muted:#8a867f;--hover:#ebe9e4;--active:#e8e6e1;
--green:#2f7d4a;--green-bg:#e8f3eb;--orange:#9a5a12;--orange-bg:#fbefdc;--purple:#6553b8;--purple-bg:#f0edfb;--blue:#2d5bb4;--blue-bg:#e9effb;--red:#b4322a;--red-bg:#fbeceb;--gray-bg:#f0efec;
--btn:#1b1b1a;--btn-ink:#fff;--shadow:0 1px 2px rgba(20,20,15,.04)}
:root[data-theme=dark]{color-scheme:dark;--bg:#121211;--panel:#1a1a19;--card:#1f1f1d;--line:#2e2d2a;--line2:#272624;--ink:#ecebe8;--ink2:#bdbab3;--muted:#8d8981;--hover:#262523;--active:#2b2a27;
--green:#6fcf8e;--green-bg:#17271c;--orange:#e8ad62;--orange-bg:#2b2112;--purple:#a99bff;--purple-bg:#221d3a;--blue:#8fb2f5;--blue-bg:#17213a;--red:#f08b82;--red-bg:#2d1715;--gray-bg:#252422;--btn:#ecebe8;--btn-ink:#121211}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){color-scheme:dark;--bg:#121211;--panel:#1a1a19;--card:#1f1f1d;--line:#2e2d2a;--line2:#272624;--ink:#ecebe8;--ink2:#bdbab3;--muted:#8d8981;--hover:#262523;--active:#2b2a27;
--green:#6fcf8e;--green-bg:#17271c;--orange:#e8ad62;--orange-bg:#2b2112;--purple:#a99bff;--purple-bg:#221d3a;--blue:#8fb2f5;--blue-bg:#17213a;--red:#f08b82;--red-bg:#2d1715;--gray-bg:#252422;--btn:#ecebe8;--btn-ink:#121211}}
:root[data-theme=light]{color-scheme:light}
*{box-sizing:border-box}html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 Inter,system-ui,-apple-system,"Segoe UI",sans-serif;-webkit-font-smoothing:antialiased;font-feature-settings:"cv11","ss01"}
a{color:inherit;text-decoration:none}button{font:inherit;cursor:pointer}
.app{display:flex;height:100vh}
.side{width:252px;flex:none;padding:22px 14px 16px;display:flex;flex-direction:column;gap:4px;transition:width .15s}
.brand{display:flex;align-items:center;justify-content:space-between;padding:0 8px 18px}
.logo{display:flex;align-items:center;gap:12px;font-size:14px;letter-spacing:.32em;font-weight:500}
.logo i{flex:none;width:26px;height:26px;background:var(--ink);-webkit-mask:url(/static/landing/img/althais-mark-ink.png) center/contain no-repeat;mask:url(/static/landing/img/althais-mark-ink.png) center/contain no-repeat}
.icon-btn{background:none;border:0;color:var(--ink2);padding:4px;border-radius:6px;display:grid;place-items:center}.icon-btn:hover{background:var(--hover)}
.nav a{display:flex;align-items:center;gap:12px;padding:8px 10px;border-radius:8px;color:var(--ink);font-size:15px}
.nav a:hover{background:var(--hover)}.nav a.on{background:var(--active)}.nav a svg{flex:none;color:var(--ink2)}
.nav .badge{margin-left:auto;font-size:12px;border:1px solid var(--line);background:var(--panel);border-radius:6px;padding:0 7px;line-height:20px;color:var(--orange)}
.sec{margin:26px 10px 8px;font-size:13px;color:var(--muted)}
.alist a{display:flex;align-items:center;gap:10px;padding:7px 10px;border-radius:8px;font-size:14.5px}.alist .nm{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.alist a:hover{background:var(--hover)}
.dot{width:8px;height:8px;border-radius:50%;flex:none;background:var(--muted)}.dot.green{background:#3f8f5a}.dot.purple{background:#7c6ae0}.dot.orange{background:#d08a2e}
.alist .n{margin-left:auto;color:var(--muted);font-size:13px;flex:none}.alist .n.new{color:var(--purple)}
.theme{display:flex;border:1px solid var(--line);border-radius:9px;padding:3px;background:var(--panel);margin:auto 0 10px}.theme button{flex:1;display:flex;align-items:center;justify-content:center;gap:6px;border:0;background:none;border-radius:6px;padding:5px 0;color:var(--muted);font-size:12.5px}.theme button:hover{color:var(--ink)}.theme button.on{background:var(--active);color:var(--ink)}.app.collapsed .theme{display:none}
.side .foot{padding:10px;border-top:1px solid var(--line);font-size:12.5px;color:var(--muted)}.side .foot b{color:var(--ink);font-weight:500;display:block}
.side .foot a{color:var(--ink2);text-decoration:underline;text-underline-offset:2px}
.app.collapsed .side{width:64px}.app.collapsed .side .lbl,.app.collapsed .side .sec,.app.collapsed .side .alist,.app.collapsed .side .foot,.app.collapsed .logo span,.app.collapsed .nav .badge{display:none}
.main{flex:1;min-width:0;margin:10px 10px 10px 0;background:var(--panel);border:1px solid var(--line);border-radius:14px;overflow:auto;box-shadow:var(--shadow)}
.view{padding:38px 32px 60px;max-width:1240px}.view.tool{padding:0;max-width:none;height:100%}#view .toolframe.whole{width:100%;height:100%;margin:0}
.toolframe{display:block;width:100%;height:100%;border:0;border-radius:14px;background:var(--panel)}
.head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;margin-bottom:26px}
h1{font-size:33px;font-weight:400;letter-spacing:-.02em;margin:0 0 8px}.lead{color:var(--ink2);font-size:15.5px;margin:0}
.btn{display:inline-flex;align-items:center;gap:9px;background:var(--btn);color:var(--btn-ink);border:1px solid var(--btn);border-radius:8px;height:38px;padding:0 16px;font-size:15px;font-weight:500;white-space:nowrap}
.btn:hover{opacity:.9}.btn.ghost{background:var(--panel);color:var(--ink);border-color:var(--line)}.btn.ghost:hover{background:var(--hover);opacity:1}.btn.sm{height:30px;padding:0 11px;font-size:13px}
.btn:disabled{opacity:.5;cursor:default}
.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;margin-bottom:24px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px}
.stat .k{color:var(--ink2);font-size:13.5px}.stat .v{font-size:25px;font-weight:500;margin:6px 0 4px;letter-spacing:-.01em}.stat .s{color:var(--muted);font-size:12.5px}.stat .s.up{color:var(--green)}
.grid2{display:grid;grid-template-columns:minmax(0,1.12fr) minmax(0,1fr);gap:18px}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:6px 20px 8px;margin-bottom:18px}
.panel-h{display:flex;align-items:center;justify-content:space-between;padding:14px 0 13px;border-bottom:1px solid var(--line2);font-size:15px;font-weight:500}
.live{color:var(--green);font-size:13px;font-weight:400;display:flex;align-items:center;gap:6px}.live:before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor}
.item{display:flex;align-items:center;gap:14px;padding:13px 0;border-bottom:1px solid var(--line2)}.item:last-child{border-bottom:0}
.ic{width:30px;height:30px;border-radius:8px;display:grid;place-items:center;flex:none}
.item .tx{flex:1;min-width:0}.item .t{font-weight:500;font-size:14.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.item .sb{color:var(--muted);font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.item .tm{color:var(--muted);font-size:13px;width:34px;text-align:right;flex:none}
.pill{display:inline-flex;align-items:center;gap:6px;font-size:12.5px;line-height:22px;padding:0 9px;border-radius:7px;white-space:nowrap;flex:none}
.pill.green{background:var(--green-bg);color:var(--green)}.pill.orange{background:var(--orange-bg);color:var(--orange)}.pill.purple{background:var(--purple-bg);color:var(--purple)}
.pill.blue{background:var(--blue-bg);color:var(--blue)}.pill.red{background:var(--red-bg);color:var(--red)}.pill.gray{background:var(--gray-bg);color:var(--ink2)}
.pill.lg{line-height:28px;padding:0 12px;border-radius:14px;font-size:13.5px}.pill .pd{width:7px;height:7px;border-radius:50%;background:currentColor;opacity:.7}
.ic.green{background:var(--green-bg);color:var(--green)}.ic.orange{background:var(--orange-bg);color:var(--orange)}.ic.purple{background:var(--purple-bg);color:var(--purple)}
.ic.blue{background:var(--blue-bg);color:var(--blue)}.ic.red{background:var(--red-bg);color:var(--red)}.ic.gray{background:var(--gray-bg);color:var(--ink2)}
.empty{border:1px dashed var(--line);border-radius:12px;padding:26px;text-align:center;color:var(--muted);margin:6px 0 14px}
.empty .btn{margin-top:12px}
h2{font-size:17px;font-weight:500;margin:30px 0 12px}
.note{color:var(--muted);font-size:12.5px;margin-top:14px;line-height:1.55}
.tbl{width:100%;border-collapse:collapse;font-size:14px}.tbl th{text-align:left;font-weight:500;color:var(--muted);font-size:12.5px;padding:10px 12px;border-bottom:1px solid var(--line)}
.tbl td{padding:12px;border-bottom:1px solid var(--line2);vertical-align:top}.tbl tr:last-child td{border-bottom:0}.tbl .r{text-align:right;white-space:nowrap}
.muted{color:var(--muted)}.small{font-size:12.5px}.mono{font:12px ui-monospace,"SF Mono",Menlo,monospace;color:var(--ink2);word-break:break-all}
.find{border:1px solid var(--line);border-radius:12px;margin-bottom:12px;background:var(--panel)}
.find-h{display:flex;align-items:center;gap:12px;padding:15px 18px;cursor:pointer}.find-h .t{flex:1;font-weight:500;font-size:15px}.find-h .d{font-weight:500;white-space:nowrap}
.find-b{display:none;border-top:1px solid var(--line2);padding:16px 18px}.find.open .find-b{display:block}
.kv{display:grid;grid-template-columns:170px 1fr;gap:9px 16px;font-size:14px}.kv>div:nth-child(odd){color:var(--muted)}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.toolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:18px}
select,input[type=text]{font:inherit;font-size:14px;border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--ink);height:36px;padding:0 10px}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:9px;padding:3px;background:var(--card)}.seg button{border:0;background:none;border-radius:6px;padding:5px 12px;color:var(--ink2);font-size:13.5px}
.seg button.on{background:var(--panel);color:var(--ink);box-shadow:0 1px 2px rgba(0,0,0,.08)}
.lanes{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin-bottom:22px}
.agent{border:1px solid var(--line);border-radius:12px;padding:18px 20px;margin-bottom:14px}
.agent h3{font-size:16px;font-weight:500;margin:0;display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px 24px;margin-top:14px;font-size:13.5px}
.cols b{font-weight:500;display:block;margin-bottom:4px}.cols ul{margin:0;padding-left:17px;color:var(--ink2)}.cols li{margin:2px 0}
.steps{display:flex;gap:0;margin-top:16px;flex-wrap:wrap}
.step{flex:1;min-width:130px;position:relative;padding-top:20px;font-size:13px;color:var(--ink2)}
.step:before{content:"";position:absolute;top:6px;left:0;right:0;height:2px;background:var(--line)}
.step i{position:absolute;top:0;left:0;width:14px;height:14px;border-radius:50%;background:var(--panel);border:2px solid var(--line)}
.step.done i{background:var(--green);border-color:var(--green)}.step.done:before{background:var(--green)}
.step.next i{border-color:var(--purple);background:var(--purple-bg)}.step b{display:block;font-weight:500;color:var(--ink);font-size:13.5px}
.syn{display:inline-block;font-size:11px;font-weight:600;letter-spacing:.05em;padding:0 7px;line-height:19px;border-radius:5px;background:var(--orange-bg);color:var(--orange)}
.banner{display:flex;gap:10px;align-items:center;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;font-size:13.5px;color:var(--ink2);margin-bottom:22px}
.err{color:var(--red)}
svg.graph{width:100%;background:var(--card);border:1px solid var(--line);border-radius:12px}
svg.graph text{fill:var(--ink);font:12px Inter,system-ui,sans-serif}svg.graph .lbl{fill:var(--muted);font-size:11px}

/* ── Intelligence workspace (static/ops/graph.js, static/ops/intelligence.js) ── */
:root{--dot:#d8d5ce;--edge:#c4c0b7;--node-shadow:0 1px 2px rgba(20,20,15,.05),0 4px 14px -6px rgba(20,20,15,.08)}
:root[data-theme=dark]{--dot:#34332f;--edge:#4c4a45;--node-shadow:0 1px 2px rgba(0,0,0,.4)}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--dot:#34332f;--edge:#4c4a45;--node-shadow:0 1px 2px rgba(0,0,0,.4)}}
.view.wide{max-width:none;height:100%;display:flex;flex-direction:column;padding:30px 28px 22px}
.view.wide .head{margin-bottom:18px}
.iw{flex:1;min-height:0;display:flex;flex-direction:column}
.iw-bar{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.iw-desc{color:var(--muted);font-size:13px}
.iw-right{margin-left:auto}.iw-search{position:relative}.iw-search input{width:270px}
.iw-res{display:none;position:absolute;right:0;top:40px;width:340px;max-height:360px;overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:10px;box-shadow:0 10px 30px -10px rgba(0,0,0,.25);z-index:20;padding:4px}
.iw-res.open{display:block}.iw-res button{display:block;width:100%;text-align:left;border:0;background:none;border-radius:7px;padding:7px 10px;color:var(--ink)}
.iw-res button:hover{background:var(--hover)}.iw-res b{font-weight:500;display:block;font-size:13.5px}.iw-res span{color:var(--muted);font-size:12px}.iw-none{padding:10px;color:var(--muted);font-size:13px}
.iw-filters{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin:12px 0}
.iw-chip{display:inline-flex;align-items:center;gap:7px;border:1px solid var(--line);background:var(--panel);color:var(--muted);border-radius:7px;height:28px;padding:0 10px;font-size:12.5px}
.iw-chip.on{color:var(--ink)}.iw-chip:not(.on) .iw-kd{opacity:.3}.iw-chip:hover{background:var(--hover)}
.iw-kd{width:8px;height:8px;border-radius:2px}
.iw-kd.k-system{background:var(--ink2)}.iw-kd.k-entity{background:var(--blue)}.iw-kd.k-record{border:1.5px solid var(--blue)}.iw-kd.k-workflow{background:var(--green)}.iw-kd.k-inefficiency{background:var(--orange)}.iw-kd.k-agent{background:var(--purple)}
.iw-legend{margin-left:auto;display:flex;align-items:center;gap:7px;color:var(--muted);font-size:12px}
.iw-ln{display:inline-block;width:22px;height:0;border-top:1.5px solid var(--edge);margin-left:8px}.iw-ln.ln-inferred{border-top-style:dashed}.iw-ln.ln-recommendation{border-top:1.5px dashed var(--purple)}
.iw-body{flex:1;min-height:420px;display:flex;border:1px solid var(--line);border-radius:12px;overflow:hidden;background:var(--card)}
.iw-wrap{flex:1;position:relative;min-width:0}.iw-canvas{position:absolute;inset:0}
.iw-hint{position:absolute;left:50%;top:12px;transform:translateX(-50%);background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:6px 12px;font-size:12.5px;color:var(--ink2);display:none;max-width:80%;text-align:center;box-shadow:var(--node-shadow)}
.iw-hint.on{display:block}
.iw-panel{width:0;flex:none;overflow:auto;background:var(--panel);border-left:1px solid transparent;transition:width .18s ease}
.panel-open .iw-panel{width:392px;border-left-color:var(--line)}
:fullscreen.iw{background:var(--panel);padding:16px}:fullscreen .iw-body{border-radius:10px}
/* graph */
.og{overflow:hidden;cursor:grab;outline:none;background-color:var(--card);background-image:radial-gradient(var(--dot) 1.1px,transparent 1.3px);touch-action:none}
.og.og-dragging{cursor:grabbing}
.og-world{position:absolute;left:0;top:0;transform-origin:0 0;will-change:transform}.og-world.og-anim{transition:transform .35s cubic-bezier(.2,.7,.2,1)}
.og-edges{position:absolute;left:0;top:0;width:1px;height:1px;overflow:visible}
.og-e{fill:none;stroke:var(--edge);stroke-width:1.4;transition:opacity .15s}
.og-e.e-inferred{stroke-dasharray:5 4}.og-e.e-recommendation{stroke:var(--purple);stroke-dasharray:5 4;opacity:.75}
.og-e.e-instance,.og-e.e-provenance{stroke:var(--line);stroke-dasharray:1.5 4;stroke-linecap:round}.og-e.e-flow{stroke:var(--line);stroke-width:1.6}
.og-e.og-on{stroke:var(--ink2);stroke-width:1.9;opacity:1}.og-e.e-recommendation.og-on{stroke:var(--purple)}
.og-ar{stroke:var(--edge)}.og-ar-recommendation{stroke:var(--purple)}.og-ar-instance,.og-ar-flow,.og-ar-provenance{stroke:var(--line)}.og-ar-on{stroke:var(--ink2)}
.og-e.og-dim,.og-el.og-dim{opacity:.18}
.og-labels{position:absolute;left:0;top:0}
.og-el{position:absolute;left:0;top:0;white-space:nowrap;font-size:11px;line-height:18px;padding:0 7px;border-radius:6px;background:var(--panel);border:1px solid var(--line2);color:var(--muted);pointer-events:none}
.og-el.e-recommendation{color:var(--purple)}.og-el.og-on{color:var(--ink);border-color:var(--line)}
.og-far .og-el,.og-far .og-s,.og-far .og-m span{display:none}
.og-nodes{position:absolute;left:0;top:0}
.og-node{position:absolute;left:0;top:0;width:236px;height:64px;display:flex;align-items:center;gap:11px;padding:0 14px 0 12px;background:var(--panel);border:1px solid var(--line);border-radius:11px;box-shadow:var(--node-shadow);cursor:pointer;transition:transform .32s cubic-bezier(.2,.7,.2,1),opacity .15s,border-color .12s,box-shadow .12s}
.og-dragging .og-node{transition:opacity .15s}
.og-node:hover{border-color:var(--muted)}
.og-node.og-sel{border-color:var(--ink);box-shadow:0 0 0 3px var(--active),var(--node-shadow)}
.og-node.og-match{box-shadow:0 0 0 3px var(--purple-bg),var(--node-shadow);border-color:var(--purple)}
.og-node.og-dim{opacity:.32}.og-node.og-loading{opacity:.6}
.og-ic{width:32px;height:32px;border-radius:8px;display:grid;place-items:center;flex:none}
.k-system .og-ic{background:var(--gray-bg);color:var(--ink2)}.k-entity .og-ic{background:var(--blue-bg);color:var(--blue)}
.k-record .og-ic{background:var(--panel);color:var(--blue);border:1px solid var(--line)}.k-workflow .og-ic{background:var(--green-bg);color:var(--green)}
.k-inefficiency .og-ic{background:var(--orange-bg);color:var(--orange)}.k-agent .og-ic{background:var(--purple-bg);color:var(--purple)}
.og-node.k-record{height:56px;border-radius:9px}.og-node.s-hypothesis,.og-node.s-proposed{border-style:dashed}
.og-node.s-hypothesis .og-ic{background:var(--blue-bg);color:var(--blue)}.og-node.og-missing{opacity:.6}
.og-tx{flex:1;min-width:0}.og-l{font-size:13.5px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;letter-spacing:-.005em}
.og-s{font-size:11.5px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:1px}
.og-m{text-align:right;flex:none;line-height:1.15}.og-m b{display:block;font-size:13.5px;font-weight:500}.og-m span{font-size:10.5px;color:var(--muted)}
.og-bs{position:absolute;top:-9px;right:10px;display:flex;gap:4px}.og-b{font-size:10.5px;line-height:17px;padding:0 6px;border-radius:5px;border:1px solid var(--panel)}
.og-b.t-orange{background:var(--orange-bg);color:var(--orange)}.og-b.t-green{background:var(--green-bg);color:var(--green)}.og-b.t-red{background:var(--red-bg);color:var(--red)}.og-b.t-gray{background:var(--gray-bg);color:var(--ink2)}
.og-x{position:absolute;right:-11px;top:50%;margin-top:-11px;width:22px;height:22px;border-radius:50%;border:1px solid var(--line);background:var(--panel);color:var(--ink2);font-size:14px;line-height:18px;padding:0;display:grid;place-items:center;box-shadow:var(--node-shadow)}
.og-x:hover{background:var(--ink);color:var(--panel);border-color:var(--ink)}
.og-ctl{position:absolute;left:14px;bottom:14px;display:flex;flex-direction:column;background:var(--panel);border:1px solid var(--line);border-radius:9px;overflow:hidden;box-shadow:var(--node-shadow)}
.og-ctl button{width:32px;height:30px;border:0;border-bottom:1px solid var(--line2);background:none;color:var(--ink2);font-size:15px}.og-ctl button:last-child{border-bottom:0}.og-ctl button:hover{background:var(--hover);color:var(--ink)}
.og-mini{position:absolute;right:14px;bottom:14px;width:180px;height:112px;background:var(--panel);border:1px solid var(--line);border-radius:9px;box-shadow:var(--node-shadow);cursor:pointer;overflow:hidden}
.og-mini svg{width:100%;height:100%;display:block}.og-mini rect{fill:var(--line)}
.og-mini .m-entity{fill:var(--blue);opacity:.45}.og-mini .m-record{fill:var(--blue);opacity:.25}.og-mini .m-workflow{fill:var(--green);opacity:.5}.og-mini .m-inefficiency{fill:var(--orange);opacity:.55}.og-mini .m-agent{fill:var(--purple);opacity:.5}.og-mini .m-system{fill:var(--ink2);opacity:.4}
.og-mini .m-sel{opacity:1}.og-mini .m-view{fill:var(--ink);fill-opacity:.04;stroke:var(--ink2);stroke-width:1}
/* intelligence architecture: seven layers in lanes */
:root{--teal:#1f7a78;--teal-bg:#e3f2f1}:root[data-theme=dark]{--teal:#6fd0cb;--teal-bg:#142a29}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--teal:#6fd0cb;--teal-bg:#142a29}}
.og-lanes{position:absolute;left:0;top:0}
.og-lane{position:absolute;left:0;top:0;border-radius:16px;border:1px solid var(--line2);pointer-events:none}
.og-lane::before{content:"";position:absolute;inset:0;border-radius:inherit;background:var(--panel);opacity:.6}
:root[data-theme=dark] .og-lane::before{opacity:.45}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]) .og-lane::before{opacity:.45}}
.og-lane-h{position:absolute;left:22px;top:16px;display:flex;align-items:center;gap:10px;font-size:15px;font-weight:500;color:var(--ink);letter-spacing:-.005em;white-space:nowrap}
.og-lane-n{width:24px;height:24px;border-radius:7px;display:grid;place-items:center;font-size:12px;background:var(--gray-bg);color:var(--ink2)}
.ln-intel .og-lane-n{background:var(--blue-bg);color:var(--blue)}.ln-inefficiency .og-lane-n{background:var(--orange-bg);color:var(--orange)}.ln-model .og-lane-n{background:var(--teal-bg);color:var(--teal)}
.ln-exec .og-lane-n{background:var(--purple-bg);color:var(--purple)}.ln-guard .og-lane-n{background:var(--red-bg);color:var(--red)}.ln-learn .og-lane-n{background:var(--green-bg);color:var(--green)}
.og-far .og-lane-h{font-size:24px}.og-far .og-lane-n{width:34px;height:34px;font-size:17px}
.k-intel .og-ic{background:var(--blue-bg);color:var(--blue)}.k-model .og-ic{background:var(--teal-bg);color:var(--teal)}.k-exec .og-ic{background:var(--purple-bg);color:var(--purple)}
.k-guard .og-ic{background:var(--red-bg);color:var(--red)}.k-learn .og-ic{background:var(--green-bg);color:var(--green)}
.og-node.s-available{border-style:dashed}.og-node.s-available .og-l{color:var(--ink2)}.og-node.s-available .og-ic{opacity:.7}
.og-e.e-loop{stroke:var(--green);stroke-dasharray:6 5;opacity:.7}.og-ar-loop{stroke:var(--green)}.og-el.e-loop{color:var(--green)}.og-e.e-loop.og-on{stroke:var(--green);opacity:1}
.og-mini .m-intel{fill:var(--blue);opacity:.45}.og-mini .m-model{fill:var(--teal);opacity:.5}.og-mini .m-exec{fill:var(--purple);opacity:.5}.og-mini .m-guard{fill:var(--red);opacity:.45}.og-mini .m-learn{fill:var(--green);opacity:.5}
.iw-kd.k-intel{background:var(--blue)}.iw-kd.k-model{background:var(--teal)}.iw-kd.k-exec{background:var(--purple)}.iw-kd.k-guard{background:var(--red)}.iw-kd.k-learn{background:var(--green)}
.iw-ln.ln-loop{border-top:1.5px dashed var(--green)}.iw-arch-only{display:none}.iw-arch .iw-arch-only{display:inline-block}
.iw-chips{display:contents}.iw-src button{min-width:64px}.iw-snap .og-x{display:none}.ip-snapfoot{padding:0 22px 22px}.iw-arch .iw-body{min-height:max(620px,calc(100vh - 330px))}
.ip-kind.k-intel{color:var(--blue)}.ip-kind.k-model{color:var(--teal)}.ip-kind.k-exec{color:var(--purple)}.ip-kind.k-guard{color:var(--red)}.ip-kind.k-learn{color:var(--green)}
/* intelligence panel */
.ip-load{padding:24px;color:var(--muted)}
.ip-head{padding:18px 20px 14px;border-bottom:1px solid var(--line2)}
.ip-top{display:flex;align-items:center;gap:6px;margin-bottom:10px}
.ip-kind{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.05em;margin-right:auto}
.ip-kind svg{width:14px;height:14px}.ip-kind.k-entity,.ip-kind.k-record{color:var(--blue)}.ip-kind.k-workflow{color:var(--green)}.ip-kind.k-inefficiency{color:var(--orange)}.ip-kind.k-agent{color:var(--purple)}
.ip-close,.ip-back{border:0;background:none;color:var(--muted);font-size:18px;width:28px;height:28px;border-radius:7px}.ip-close:hover,.ip-back:hover{background:var(--hover);color:var(--ink)}
.ip-head h3{font-size:18px;font-weight:500;margin:0 0 8px;letter-spacing:-.01em;line-height:1.3}.ip-sum{color:var(--ink2);font-size:13.5px;margin:8px 0 0}
.ip-metrics{display:grid;grid-template-columns:1fr 1fr;border-bottom:1px solid var(--line2)}
.ip-metrics div{padding:11px 20px;border-right:1px solid var(--line2);border-bottom:1px solid var(--line2)}.ip-metrics div:nth-child(2n){border-right:0}
.ip-metrics span{display:block;font-size:12px;color:var(--muted)}.ip-metrics b{font-size:15px;font-weight:500}
.ip-sec{padding:14px 20px;border-bottom:1px solid var(--line2)}.ip-sec h4{margin:0 0 9px;font-size:12px;font-weight:500;color:var(--muted);text-transform:uppercase;letter-spacing:.05em}
.ip-n{color:var(--ink2);margin-left:4px}
.ip-go{display:block;border-radius:8px;margin:0 -8px;padding:6px 8px;color:var(--ink)}.ip-go:hover{background:var(--hover)}
.ip-row{display:flex;align-items:center;gap:8px;font-size:13.5px;min-width:0}.ip-rl{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.ip-rv{color:var(--muted);font-size:12.5px;white-space:nowrap}
.ip-dim{color:var(--muted);font-size:12px}.ip-dir{color:var(--muted);width:12px}.ip-rel{color:var(--muted);font-size:12px;white-space:nowrap}
.ip-ic{width:22px;height:22px;border-radius:6px;display:grid;place-items:center;flex:none}.ip-ic svg{width:13px;height:13px}
.ip-ic.k-agent{background:var(--purple-bg);color:var(--purple)}.ip-ic.k-system{background:var(--gray-bg);color:var(--ink2)}.ip-ic.k-record{color:var(--blue);border:1px solid var(--line)}
.ip-tag{font-size:10.5px;padding:0 6px;line-height:17px;border-radius:5px;white-space:nowrap}.ip-tag.t-verified{background:var(--green-bg);color:var(--green)}.ip-tag.t-inferred{background:var(--gray-bg);color:var(--ink2);border:1px dashed var(--line)}
.ip-impact{display:flex;align-items:center;gap:10px;margin-bottom:6px}.ip-impact b{font-size:22px;font-weight:500;letter-spacing:-.01em}
.ip-note{color:var(--muted);font-size:12.5px;margin:4px 0;line-height:1.5}.ip-inputs{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:12px;color:var(--muted);margin:6px 0}.ip-inputs b{color:var(--ink);font-weight:500}
.ip-ul{margin:0;padding-left:17px;font-size:13.5px;color:var(--ink2)}.ip-ul li{margin:3px 0}
.ip-kv{display:grid;grid-template-columns:120px 1fr;gap:6px 12px;font-size:13px;margin:4px 0}.ip-kv span{color:var(--muted)}.ip-kv b{font-weight:400;word-break:break-word}
.ip-events div{display:flex;flex-wrap:wrap;gap:3px 12px;font-size:12px;color:var(--muted);padding:6px 0;border-bottom:1px solid var(--line2)}.ip-events div:last-child{border-bottom:0}.ip-events b{color:var(--ink);font-weight:500}
.ip-def>div{margin-bottom:10px}.ip-def span{font-size:12px;color:var(--muted)}.ip-actions{display:flex;gap:8px;align-items:center;margin-top:6px}
@media (max-width:980px){.panel-open .iw-panel{width:100%}.stats,.grid2,.lanes{grid-template-columns:1fr}.side{display:none}.main{margin:0;border-radius:0}.view{padding:26px 18px}}
/* ── autonomous workforce (static/ops/workforce.js) ── */
.wf-strip{display:flex;align-items:center;gap:12px;flex-wrap:wrap;border:1px solid var(--line);background:var(--card);border-radius:11px;padding:9px 12px 9px 14px;margin-bottom:18px;font-size:13.5px;color:var(--ink2)}
.wf-strip b{font-weight:500;color:var(--ink)}.wf-sep{width:1px;height:16px;background:var(--line)}
.wf-live{display:inline-flex;align-items:center;gap:7px;color:var(--green);font-weight:500}.wf-live:before{content:"";width:8px;height:8px;border-radius:50%;background:currentColor;box-shadow:0 0 0 0 currentColor;animation:wfpulse 2s infinite}
.wf-live.off{color:var(--muted)}.wf-live.off:before{animation:none}.wf-live.red{color:var(--red)}
@keyframes wfpulse{0%{box-shadow:0 0 0 0 rgba(63,143,90,.45)}70%{box-shadow:0 0 0 7px rgba(63,143,90,0)}100%{box-shadow:0 0 0 0 rgba(63,143,90,0)}}
.wf-seg{flex-wrap:wrap}
.wf-case .find-h{padding-bottom:6px}.wf-sub{display:flex;align-items:center;gap:12px;padding:0 18px 12px;flex-wrap:wrap}
.wf-crumbs{display:flex;align-items:center;gap:6px;font-size:12.5px;color:var(--muted);flex-wrap:wrap}.wf-crumbs span.on{color:var(--ink);font-weight:500}.wf-crumbs i{font-style:normal;opacity:.6}
.wf-wait{margin:0 18px 12px;padding:8px 12px;border-radius:9px;background:var(--gray-bg);color:var(--ink2);font-size:13px}
.wf-approve{display:flex;align-items:center;gap:10px;margin:0 18px 12px;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:var(--card);font-size:13.5px}.wf-approve>div{flex:1;min-width:0}
.wf-ul{margin:6px 0 0;padding-left:18px;font-size:13.5px}.wf-ul li{margin:2px 0}
.wf-stats{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}.wf-stats>div{border:1px solid var(--line2);background:var(--card);border-radius:9px;padding:7px 11px;font-size:12px;color:var(--muted);min-width:96px}.wf-stats b{display:block;font-size:16px;font-weight:500;color:var(--ink)}
.lanes{display:grid;grid-template-columns:repeat(6,1fr);gap:12px;margin-bottom:20px}.lanes .stat{padding:12px 14px}.lanes .v{font-size:20px}
.wf-board{display:flex;gap:12px;overflow-x:auto;padding-bottom:8px;align-items:flex-start}
.wf-col{flex:0 0 250px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px}.wf-col-h{display:flex;align-items:center;justify-content:space-between;margin-bottom:8px}
.wf-tile{display:flex;flex-direction:column;gap:4px;background:var(--panel);border:1px solid var(--line2);border-radius:9px;padding:9px 10px;margin-top:8px;font-size:13px}.wf-tile:hover{border-color:var(--ink2)}.wf-tile b{font-weight:500}
.wf-modes{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.wf-mode{display:flex;flex-direction:column;gap:4px;border:1px solid var(--line);border-radius:12px;padding:14px 16px;cursor:pointer;background:var(--panel)}.wf-mode.on,.wf-mode:has(input:checked){border-color:var(--ink);box-shadow:inset 0 0 0 1px var(--ink)}
.wf-mode input{display:none}.wf-mode b{font-weight:500;font-size:15px}.wf-mode span{font-size:13px;color:var(--muted)}
.wf-stop{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:14px 18px}.wf-stop.on{border-color:var(--red);background:var(--red-bg)}
.wf-num{width:90px;height:30px;border:1px solid var(--line);border-radius:7px;background:var(--panel);color:var(--ink);padding:0 8px;font:inherit;text-align:right}
.wf-scrim{position:fixed;inset:0;background:rgba(0,0,0,.18);opacity:0;pointer-events:none;transition:opacity .15s;z-index:40}
.wf-drawer{position:fixed;top:10px;right:10px;bottom:10px;width:min(520px,calc(100vw - 20px));background:var(--panel);border:1px solid var(--line);border-radius:14px;box-shadow:0 20px 50px -20px rgba(0,0,0,.35);transform:translateX(110%);transition:transform .18s;z-index:41;display:flex;flex-direction:column}
body.wf-open .wf-scrim{opacity:1;pointer-events:auto}body.wf-open .wf-drawer{transform:none}
.wf-dh{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:16px 18px;border-bottom:1px solid var(--line2);font-size:16px}.wf-dh b{font-weight:500}
.wf-db{flex:1;overflow:auto;padding:16px 18px 24px;font-size:14px}.wf-db h4{font-size:13px;font-weight:500;color:var(--muted);margin:18px 0 6px}.wf-db .wf-wait{margin:10px 0}.wf-db .kv{grid-template-columns:130px 1fr}
.wf-tl>div{position:relative;padding:0 0 12px 20px;border-left:1px solid var(--line);margin-left:5px}.wf-tl>div:last-child{border-left-color:transparent}
.wf-tl i{position:absolute;left:-5px;top:4px;width:9px;height:9px;border-radius:50%;background:var(--muted)}.wf-tl i.green{background:#3f8f5a}.wf-tl i.purple{background:#7c6ae0}.wf-tl i.blue{background:#4a7bd6}.wf-tl i.red{background:var(--red)}
.wf-tl b{font-weight:500;text-transform:capitalize}.wf-act{border:1px solid var(--line2);border-radius:10px;padding:10px 12px;margin-bottom:8px}
.wf-mt td,.wf-mt th{padding:7px 8px;font-size:12.5px}
@media (max-width:980px){.lanes,.wf-modes{grid-template-columns:1fr 1fr}}
/* ── Chat ── */
.view.full{max-width:none;height:100%;padding:0}
.cb{position:relative;display:grid;grid-template-columns:minmax(260px,25%) minmax(0,1fr);height:100%;min-height:0}
.cb.solo{grid-template-columns:minmax(0,1fr)}.cb.solo .cb-side{display:none}.cb-side{display:flex;flex-direction:column;min-height:0;border-right:1px solid var(--line);background:var(--card)}
.cb-top{display:flex;align-items:center;justify-content:space-between;padding:20px 18px 6px}.cb-top b{font-size:19px;font-weight:600;letter-spacing:-.01em}
.cb-tools{display:flex;gap:2px}.cb-ib{background:none;border:0;color:var(--ink);width:32px;height:32px;border-radius:8px;display:grid;place-items:center;padding:0}.cb-ib:hover{background:var(--hover)}
.cb-search{padding:6px 14px 2px}.cb-search input{width:100%;height:34px;border:1px solid var(--line);border-radius:9px;background:var(--panel);color:var(--ink);padding:0 11px;font:inherit;font-size:13.5px;outline:none}.cb-search input:focus{border-color:var(--ink2)}
.cb-pins{display:grid;grid-template-columns:repeat(3,1fr);gap:4px;padding:14px 10px 10px}
.cb-pin{display:flex;flex-direction:column;align-items:center;gap:7px;background:none;border:0;border-radius:12px;padding:8px 2px;color:var(--ink);min-width:0}
.cb-pin:hover{background:var(--hover)}.cb-pin.on{background:var(--active)}
.cb-pin-av{position:relative;display:block;line-height:0;transition:transform .15s}.cb-pin:hover .cb-pin-av{transform:translateY(-2px) rotate(-3deg)}
.cb-pin-av .cb-unread{position:absolute;top:2px;right:0;border:2px solid var(--card)}
.cb-pin-nm{font-size:13.5px;max-width:100%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cb-list{flex:1;min-height:0;overflow:auto;padding:2px 8px 10px}
.cb-row{display:flex;align-items:center;gap:12px;width:100%;text-align:left;background:none;border:0;border-radius:11px;padding:9px 10px;color:var(--ink)}
.cb-row:hover{background:var(--hover)}.cb-row.on{background:var(--active)}.cb-row .cb-blob{flex:none}
.cb-row-tx{flex:1;min-width:0;display:flex;flex-direction:column;gap:1px}
.cb-row-top{display:flex;align-items:baseline;gap:8px}.cb-row-top b{font-weight:600;font-size:14.5px;flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cb-row-tm{font-size:12px;color:var(--muted);flex:none}
.cb-row-pv{font-size:13.5px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.cb-row-pv.un{color:var(--ink2)}
.cb-unread{width:9px;height:9px;border-radius:50%;background:#3d7bf0;flex:none;display:block}
.cb-ws{display:flex;align-items:center;gap:10px;padding:14px 20px;border-top:1px solid var(--line2);color:var(--ink2);font-size:14px}.cb-ws span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cb-empty{color:var(--muted);font-size:13px;padding:14px 10px}
.cb-main{display:flex;flex-direction:column;min-height:0;min-width:0}
.cb-head{display:flex;flex-direction:column;align-items:center;padding:16px 20px 8px;gap:2px}
.cb-who{display:flex;align-items:center;gap:9px;background:none;border:0;border-radius:10px;padding:5px 10px;color:var(--ink)}.cb-who:hover{background:var(--hover)}.cb-who b{font-size:17px;font-weight:600}.cb-who svg:last-child{color:var(--muted)}
.cb-sub{display:flex;align-items:center;gap:6px;font-size:12.5px;color:var(--muted)}
.cb-st{width:7px;height:7px;border-radius:50%;background:var(--muted)}.cb-st.green{background:#3f8f5a}.cb-st.purple{background:#7c6ae0}.cb-st.red{background:var(--red)}
.cb-scroll{flex:1;min-height:0;overflow:auto}
.cb-msgs{max-width:760px;margin:0 auto;padding:8px 28px 18px;display:flex;flex-direction:column}
.cb-time{align-self:center;color:var(--muted);font-size:13px;margin:18px 0 10px}
.cb-msg{display:flex;flex-direction:column;max-width:82%;margin:4px 0}
.cb-msg.them{align-self:flex-start;align-items:flex-start}.cb-msg.me{align-self:flex-end;align-items:flex-end}
.cb-tag{font-size:11.5px;color:var(--muted);margin:6px 4px 3px;letter-spacing:.01em}
.cb-bub{background:var(--hover);border-radius:18px;padding:11px 16px;font-size:14.5px;line-height:1.5;overflow-wrap:anywhere}
.cb-msg.me .cb-bub{background:var(--active);border:1px solid var(--line)}
.cb-msg.warn .cb-bub{background:var(--red-bg)}
.cb-bub p{margin:0}.cb-bub p+p,.cb-bub ul+p,.cb-bub p+ul{margin-top:8px}.cb-bub ul{margin:0;padding-left:18px}.cb-bub li{margin:3px 0}
.cb-bub b{font-weight:600}.cb-bub code{font:12.5px ui-monospace,Menlo,monospace;background:var(--panel);padding:1px 5px;border-radius:5px}
.cb-bub a{color:var(--blue);text-decoration:underline;text-underline-offset:2px}
.cb-caret{display:inline-block;width:7px;height:15px;margin-left:2px;vertical-align:-2px;background:var(--ink2);border-radius:1px;animation:cbblink 1s steps(2) infinite}
@keyframes cbblink{50%{opacity:0}}
.cb-loading{display:flex;gap:5px;padding:5px 2px}.cb-loading span{width:7px;height:7px;border-radius:50%;background:var(--muted);animation:cbdot 1.2s infinite ease-in-out}
.cb-loading span:nth-child(2){animation-delay:.15s}.cb-loading span:nth-child(3){animation-delay:.3s}
.cb-msgs>.cb-loading{align-self:center;margin-top:40px}
@keyframes cbdot{0%,80%,100%{opacity:.25;transform:translateY(0)}40%{opacity:1;transform:translateY(-3px)}}
.cb-refs{display:flex;flex-direction:column;gap:6px;margin:7px 0 2px;width:100%}
.cb-src{font-size:11.5px;color:var(--muted);margin:4px 4px 0}
.cb-ref{display:flex;align-items:center;gap:9px;border:1px solid var(--line);border-radius:12px;padding:6px 7px 6px 12px;background:var(--panel);font-size:13px;max-width:560px}
.cb-ref a{color:var(--muted);flex:none}.cb-ref a:hover{color:var(--ink)}
.cb-ref-t{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cb-chip{border:1px solid var(--line);background:var(--panel);color:var(--ink);border-radius:999px;padding:4px 12px;font-size:13px;white-space:nowrap}.cb-chip:hover{background:var(--hover)}
.cb-chip.ok{background:var(--btn);color:var(--btn-ink);border-color:var(--btn)}.cb-chip.ok:hover{opacity:.9}.cb-chip:disabled{opacity:.5}
.cb-state{font-size:12px;border-radius:999px;padding:2px 10px;background:var(--gray-bg);color:var(--muted)}.cb-state.s-accepted,.cb-state.s-resolved,.cb-state.s-active,.cb-state.s-monitoring,.cb-state.s-done,.cb-state.s-approved{background:var(--green-bg);color:var(--green)}.cb-state.s-requires_attention,.cb-state.s-awaiting_approval{background:var(--red-bg);color:var(--red)}.cb-state.s-developing,.cb-state.s-validating,.cb-state.s-training,.cb-state.s-deploying,.cb-state.s-improving{background:var(--purple-bg);color:var(--purple)}.cb-state.s-investigating{background:var(--blue-bg);color:var(--blue)}
.cb-intro{display:flex;flex-direction:column;align-items:center;text-align:center;gap:8px;margin:12vh auto 0;max-width:420px}.cb-intro b{font-size:18px;font-weight:600}.cb-intro p{margin:0;color:var(--muted);font-size:14px}
.cb-foot{padding:6px 28px 14px;max-width:816px;width:100%;margin:0 auto}
.cb-sugg{display:flex;flex-wrap:wrap;gap:6px;justify-content:center;margin-bottom:10px}
.cb-comp{display:flex;align-items:flex-end;gap:6px;border:1px solid var(--line);border-radius:26px;background:var(--panel);padding:7px 8px 7px 8px;box-shadow:0 1px 2px rgba(0,0,0,.04),0 6px 20px -12px rgba(0,0,0,.18)}
.cb-comp:focus-within{border-color:var(--ink2)}
.cb-comp textarea{flex:1;border:0;outline:0;resize:none;background:none;color:var(--ink);font:inherit;font-size:15px;line-height:22px;padding:5px 2px;max-height:160px}
.cb-comp textarea::placeholder{color:var(--muted)}
.cb-att{color:var(--ink2);flex:none}.cb-send{flex:none;width:34px;height:34px;border:0;border-radius:50%;background:none;color:var(--ink);display:grid;place-items:center;padding:0}.cb-send:disabled{color:var(--muted);cursor:default}.cb-send:not(:disabled):hover{background:var(--hover)}
.cb-note{text-align:center;color:var(--muted);font-size:11.5px;margin-top:8px}
.cb-err{color:var(--red)}
.cb-menu{position:absolute;z-index:20;min-width:240px;max-width:360px;max-height:360px;overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:6px;box-shadow:0 12px 32px -12px rgba(0,0,0,.28)}
.cb-menu-h{font-size:12px;color:var(--muted);padding:6px 9px 4px}.cb-menu-l{font-size:13px;color:var(--muted);padding:8px 9px}
.cb-menu button{display:flex;align-items:center;gap:9px;width:100%;background:none;border:0;border-radius:8px;padding:6px 9px;text-align:left;color:var(--ink);font-size:13.5px}
.cb-menu button:hover{background:var(--hover)}.cb-menu button span{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.cb-menu button em{font-style:normal;color:var(--muted);font-size:12px}.cb-menu button b{font-weight:500;color:var(--muted)}
@media (max-width:980px){.cb{grid-template-columns:1fr}.cb-side{display:none}.cb-msgs,.cb-foot{padding-left:14px;padding-right:14px}}

/* ── platform ───────────────────────────────────────────── */
.crumb{display:inline-block;color:var(--muted);font-size:13.5px;margin:-8px 0 14px}.crumb:hover{color:var(--ink)}
.toast{position:fixed;left:50%;bottom:26px;transform:translateX(-50%);z-index:90;max-width:min(560px,calc(100vw - 32px));background:var(--btn);color:var(--btn-ink);padding:11px 18px;border-radius:10px;font-size:14px;box-shadow:0 8px 28px rgba(0,0,0,.2)}
@media(min-width:700px){.head{align-items:flex-start}.head>.row,.head>.tm-btns{flex:none;flex-wrap:nowrap;justify-content:flex-end}}
.wsw.one{pointer-events:none}.wsw.one>button{border-color:transparent;background:none;padding:0 10px}.wsw.one .w,.wsw.one svg{display:none}.wsw.one .o{font-size:14px;font-weight:500;color:var(--ink)}
.hm-sec{margin:0 0 30px}.hm-h{display:flex;align-items:baseline;justify-content:space-between;gap:14px;margin:0 0 12px}.hm-h h2{font-size:17px;font-weight:500;margin:0}.hm-h a{color:var(--ink2);font-size:13.5px}.hm-h a:hover{text-decoration:underline}
.hm-list{border:1px solid var(--line);border-radius:12px;overflow:hidden;background:var(--panel)}.hm-r{display:flex;align-items:center;gap:16px;padding:14px 18px;border-top:1px solid var(--line2);color:var(--ink)}.hm-r:first-child{border-top:0}a.hm-r:hover{background:var(--card)}
.hm-r .n{flex:none;min-width:34px;height:34px;padding:0 8px;border-radius:9px;background:var(--orange-bg);color:var(--orange);display:grid;place-items:center;font-weight:600;font-variant-numeric:tabular-nums}.hm-r .n.time{min-width:86px}.hm-r .x{flex:1;min-width:0}.hm-r .x b{font-weight:500;display:block}.hm-r .x span{color:var(--muted);font-size:13.5px}.hm-r .go{color:var(--muted);flex:none}
.hm-ok{display:flex;gap:12px;align-items:center;padding:16px 18px;color:var(--ink2)}.hm-ok i{width:9px;height:9px;border-radius:50%;background:var(--green);flex:none}
.hm-t{display:grid;grid-template-columns:minmax(0,1fr) minmax(90px,240px) 92px;gap:18px;align-items:center;padding:14px 18px;border-top:1px solid var(--line2);color:var(--ink)}.hm-t:first-child{border-top:0}.hm-t:hover{background:var(--card)}.hm-t b{font-weight:500}.hm-t small{display:block;color:var(--muted);font-size:13px}.hm-t .b{height:7px;border-radius:9px;background:var(--gray-bg);overflow:hidden}.hm-t .b i{display:block;height:100%;background:var(--purple)}.hm-t .h{text-align:right;font-weight:600;font-variant-numeric:tabular-nums;white-space:nowrap}
.hm-start{display:flex;align-items:center;gap:18px;justify-content:space-between;border:1px solid var(--line);border-radius:12px;background:var(--card);padding:20px 22px;margin:0 0 30px;flex-wrap:wrap}.hm-start b{font-size:17px;font-weight:500;display:block;margin:0 0 4px}.hm-start span{color:var(--ink2)}
.pg-f>details{margin:10px 0 0}.pg-f>details>summary{cursor:pointer;color:var(--ink2);font-size:13.5px}.pg-no{display:flex;gap:8px;margin-top:10px;flex-wrap:wrap}.pg-no input{flex:1 1 260px}
.pg-fix{margin:8px 0 0;font-size:14px;color:var(--ink2)}.pg-more{margin-top:26px}.pg-more>summary{cursor:pointer;color:var(--ink2);margin-bottom:12px}
@media(max-width:700px){.hm-t{grid-template-columns:minmax(0,1fr) auto}.hm-t .b{display:none}.hm-r{padding:13px 14px;gap:12px}.hm-start .btn{width:100%;justify-content:center}}
.wsw{position:relative;margin:0 0 14px}.wsw>button{width:100%;display:grid;grid-template-columns:1fr auto;text-align:left;gap:0 6px;border:1px solid var(--line);background:var(--panel);border-radius:9px;padding:7px 10px;color:var(--ink)}
.wsw .o{font-size:11.5px;color:var(--muted);grid-column:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.wsw .w{font-weight:500;grid-column:1}.wsw svg{grid-column:2;grid-row:1/3;align-self:center;color:var(--muted)}
.wsm{position:absolute;z-index:20;top:calc(100% + 4px);left:0;right:0;background:var(--panel);border:1px solid var(--line);border-radius:10px;box-shadow:0 8px 24px rgba(20,20,15,.1);padding:4px}
.wsm button{display:block;width:100%;text-align:left;border:0;background:none;border-radius:7px;padding:7px 9px;color:var(--ink)}.wsm button:hover:not(:disabled),.wsm button.on{background:var(--hover)}.wsm button:disabled{opacity:.45;cursor:default}
.wsm button span{display:block;font-size:12px;color:var(--muted)}.wsm a{display:block;padding:7px 9px;font-size:12.5px;color:var(--muted);border-top:1px solid var(--line2);margin-top:4px}
.nav .ng .sec{margin:14px 10px 4px;font-size:11.5px;letter-spacing:.04em;text-transform:uppercase;color:var(--muted)}.nav .ng:first-child .sec{margin-top:0}.nav a{font-size:14px;padding:6px 10px}
.app.collapsed .wsw,.app.collapsed .nav .sec{display:none}
.app.collapsed .side{width:68px;padding:18px 10px 14px;align-items:center}
.app.collapsed .brand{flex-direction:column;gap:14px;padding:0 0 14px;margin-bottom:6px;border-bottom:1px solid var(--line);width:100%}
.app.collapsed .logo{gap:0}.app.collapsed .logo i{width:28px;height:28px}
.app.collapsed .icon-btn{padding:7px}.app.collapsed #collapse svg{transform:scaleX(-1)}
.app.collapsed .nav{width:100%;overflow-y:auto}
.app.collapsed .nav a{position:relative;justify-content:center;width:44px;height:38px;padding:0;margin:2px auto;gap:0}
.app.collapsed .nav a svg{width:19px;height:19px}
.app.collapsed .nav .ng+.ng{border-top:1px solid var(--line);margin-top:8px;padding-top:8px}
.app.collapsed .nav .badge{display:block;position:absolute;top:1px;right:-2px;min-width:16px;height:16px;padding:0 4px;line-height:14px;font-size:10px;border-radius:8px;text-align:center}
.side .mini{display:none}.app.collapsed .side .mini{display:flex;flex-direction:column;align-items:center;gap:6px;margin-top:auto;padding-top:10px;border-top:1px solid var(--line);width:100%}
.mini a,.mini button{display:grid;place-items:center;width:40px;height:36px;border-radius:8px;color:var(--ink2);border:0;background:none}.mini a:hover,.mini button:hover{background:var(--hover);color:var(--ink)}
.mini .av{width:30px;height:30px;border-radius:50%;background:var(--active);color:var(--ink);font-size:12px;font-weight:500;display:grid;place-items:center}
.tag{display:inline-block;font-size:11.5px;line-height:18px;padding:0 6px;border-radius:5px;background:var(--gray-bg);color:var(--ink2);white-space:nowrap}
.tag.t-green{background:var(--green-bg);color:var(--green)}.tag.t-orange{background:var(--orange-bg);color:var(--orange)}.tag.t-red{background:var(--red-bg);color:var(--red)}.tag.t-blue{background:var(--blue-bg);color:var(--blue)}.tag.t-purple{background:var(--purple-bg);color:var(--purple)}.tag.t-gray{background:var(--gray-bg);color:var(--muted)}
.lp{display:inline-flex;align-items:center;gap:6px;font-size:12px;white-space:nowrap;color:var(--ink2)}.lp i{width:7px;height:7px;border-radius:50%;background:var(--muted)}
.lp.t-green i{background:var(--green)}.lp.t-purple i{background:var(--purple)}.lp.t-blue i{background:var(--blue)}.lp.t-orange i{background:var(--orange)}
.pd{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--muted);margin-right:7px;flex:none}.pd.ok{background:var(--green)}.pd.warn{background:#d08a2e}.pd.bad{background:var(--red)}
.warn{color:var(--orange)}.err{color:var(--red)}.mono{font-family:ui-monospace,Menlo,monospace;font-size:12px}
.pf-strip{display:flex;flex-wrap:wrap;gap:6px 22px;font-size:13px;color:var(--ink2);padding:9px 14px;border:1px solid var(--line);border-radius:10px;background:var(--panel);margin:0 0 14px}.pf-strip>div{display:flex;align-items:center}
.pf-nums{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));border:1px solid var(--line);border-radius:10px;background:var(--panel);margin:0 0 14px;overflow:hidden}
.pf-num{display:flex;flex-direction:column;padding:12px 16px;border-right:1px solid var(--line2);gap:2px}.pf-num:last-child{border-right:0}.pf-num:hover{background:var(--card)}
.pf-num .k{font-size:12px;color:var(--muted)}.pf-num .v{font-size:22px;font-weight:500;letter-spacing:-.01em;font-variant-numeric:tabular-nums}.pf-num .s{font-size:12px;color:var(--ink2)}
.pf-num.purple .v{color:var(--purple)}.pf-num.green .v{color:var(--green)}
.pf-grid2{display:grid;grid-template-columns:minmax(0,1fr) 330px;gap:14px;margin-bottom:14px;align-items:start}.pf-grid3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}
.pf-grid2b{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(0,1fr);gap:22px}
@media (max-width:1200px){.pf-grid2,.pf-grid3,.pf-grid2b{grid-template-columns:1fr}}
.panel{border-radius:10px}.pf-ph{display:flex;align-items:baseline;justify-content:space-between;gap:10px;padding:11px 14px;border-bottom:1px solid var(--line2)}.pf-ph b{font-weight:500}
.pf-grid3 .panel>:not(.pf-ph){margin:0}.pf-grid3 .panel{padding-bottom:8px}.pf-grid3 .muted.small{padding:10px 14px}
.pf-map{padding:6px 10px 12px;overflow-x:auto}.pf-map svg{width:100%;min-width:820px;height:auto;display:block}
.pf-mh{font-size:11px;fill:var(--muted);text-transform:uppercase;letter-spacing:.05em}
.pf-mn{cursor:pointer}.pf-mn rect{fill:var(--card);stroke:var(--line);stroke-width:1}.pf-mn .l{font-size:12px;fill:var(--ink);font-weight:500}.pf-mn .s{font-size:10.5px;fill:var(--muted)}
.pf-mn.n-system rect{fill:var(--panel)}.pf-mn.n-process rect{fill:var(--gray-bg)}.pf-mn.n-discovery rect{fill:var(--orange-bg);stroke:color-mix(in srgb,var(--orange) 30%,transparent)}
.pf-mn.n-discovery.hyp rect{stroke-dasharray:3 2}.pf-mn.n-solution rect{fill:var(--purple-bg);stroke:color-mix(in srgb,var(--purple) 30%,transparent)}.pf-mn.n-agent rect{fill:var(--green-bg);stroke:color-mix(in srgb,var(--green) 30%,transparent)}
.pf-mn.off rect{fill:var(--panel);stroke-dasharray:3 2}.pf-mn:hover rect{stroke:var(--ink2)}
.pf-me{fill:none;stroke:var(--line);stroke-width:1.2}.pf-me.verified{stroke:color-mix(in srgb,var(--ink2) 45%,transparent)}.pf-me.inferred,.pf-me.recommended{stroke-dasharray:4 3}
svg.focus .pf-mn:not(.on){opacity:.28}svg.focus .pf-me:not(.on){opacity:.08}svg.focus .pf-me.on{stroke:var(--ink);stroke-width:1.6}.pf-mn,.pf-me{transition:opacity .15s}
.pf-feed{max-height:520px;display:flex;flex-direction:column}.pf-fl{overflow:auto;padding:4px 0}
.pf-fi{display:flex;gap:10px;padding:8px 14px}.pf-fi:hover{background:var(--card)}.pf-fi i{flex:none;width:7px;height:7px;border-radius:50%;background:var(--muted);margin-top:6px}
.pf-fi.ok i{background:var(--green)}.pf-fi.model i{background:var(--purple)}.pf-fi.warn i{background:#d08a2e}.pf-fi.bad i{background:var(--red)}.pf-fi b{font-weight:500;font-size:13px}.pf-fi .small{overflow-wrap:anywhere}
.pf-att{display:flex;align-items:flex-start;padding:7px 14px;font-size:13px}.pf-att:hover{background:var(--card)}.pf-att .pd{margin-top:6px}
.pf-opp{display:grid;grid-template-columns:1fr auto auto;gap:10px;align-items:center;padding:7px 14px;font-size:13px}.pf-opp:hover{background:var(--card)}.pf-opp .t{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.pf-opp .v{font-variant-numeric:tabular-nums}
.pf-bars{display:flex;flex-direction:column;gap:5px;padding:6px 0}.pf-grid3 .pf-bars{padding:10px 14px}
.pf-bar{display:grid;grid-template-columns:minmax(90px,38%) 1fr 64px;gap:10px;align-items:center;font-size:12.5px}.pf-bar .l{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--ink2)}
.pf-bar .b{height:8px;background:var(--gray-bg);border-radius:4px;overflow:hidden}.pf-bar .b i{display:block;height:100%;background:var(--ink2);border-radius:4px}
.pf-bar .b i.green{background:var(--green)}.pf-bar .b i.purple{background:var(--purple)}.pf-bar .b i.warn,.pf-bar .b i.orange{background:#d08a2e}.pf-bar .b i.blue{background:var(--blue)}.pf-bar .b i.gray{background:var(--muted)}
.pf-bar .v{text-align:right;font-variant-numeric:tabular-nums}
.pf-col{width:100%;height:150px}.pf-col rect{fill:var(--ink2)}.pf-col rect.warn{fill:#d08a2e}.pf-col rect.purple{fill:var(--purple)}.pf-col text{font-size:10px;fill:var(--muted)}
.pf-sec{margin:0 0 22px}.pf-sec h2{font-size:14px;font-weight:500;margin:0 0 10px;display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.pf-pipe{display:flex;align-items:center;gap:6px;margin:0 0 14px;flex-wrap:wrap}.pf-pipe>div{border:1px solid var(--line);background:var(--panel);border-radius:8px;padding:5px 11px;font-size:12.5px;color:var(--muted)}
.pf-pipe>div b{font-weight:500;margin-right:6px;color:var(--muted)}.pf-pipe>div.has{color:var(--ink)}.pf-pipe>div.has b{color:var(--ink)}.pf-pipe i{color:var(--muted);font-style:normal}
.pf-dl{padding:0}.pf-dr{display:grid;grid-template-columns:28px minmax(0,1fr) 140px 110px 80px 130px;gap:12px;align-items:center;padding:10px 14px;border-bottom:1px solid var(--line2)}
.pf-dr:last-child{border-bottom:0}.pf-dr:not(.hd):hover{background:var(--card)}.pf-dr.hd{font-size:12px;color:var(--muted);padding:8px 14px}.pf-dr .rk{color:var(--muted);font-variant-numeric:tabular-nums}
.pf-dr .t{font-weight:500}.pf-dr .cf,.pf-dr .im{display:flex;flex-direction:column;gap:2px;align-items:flex-start}.pf-dr .im b{font-weight:500;font-variant-numeric:tabular-nums}.pf-dr .pr{font-variant-numeric:tabular-nums;color:var(--ink2)}
.pf-meta{display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center;font-size:13px;color:var(--ink2);margin:-4px 0 18px}
.pf-hyp{display:flex;gap:10px;align-items:flex-start;padding:6px 0}.pf-recs{display:flex;flex-direction:column;border:1px solid var(--line);border-radius:8px;background:var(--panel);max-height:320px;overflow:auto}
.pf-recs>div{display:flex;flex-direction:column;padding:6px 10px;border-bottom:1px solid var(--line2);font-size:13px}.pf-recs>div:last-child{border-bottom:0}.pf-recs b{font-weight:500}
.pf-eng{display:grid;grid-template-columns:300px minmax(0,1fr);gap:18px;align-items:start}.pf-eng aside{position:sticky;top:0;max-height:calc(100vh - 150px);overflow:auto}
@media (max-width:1100px){.pf-eng{grid-template-columns:1fr}.pf-eng aside{position:static;max-height:none}}
.pf-es{display:block;padding:9px 14px;border-bottom:1px solid var(--line2)}.pf-es:hover{background:var(--card)}.pf-es.on{background:var(--active)}.pf-es .t{font-size:13px;font-weight:500;margin-bottom:3px}.pf-es .row2{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.pf-wsh{display:flex;justify-content:space-between;gap:16px;align-items:flex-start;margin-bottom:14px}.pf-wt{font-size:19px;font-weight:500;margin:2px 0 6px}
.pf-steps{border-left:1px solid var(--line);margin:0 0 24px 11px}
.pf-step{display:flex;gap:14px;margin:0 0 18px -12px}.pf-step .n{flex:none;width:23px;height:23px;border-radius:50%;display:grid;place-items:center;font-size:11.5px;background:var(--bg);border:1px solid var(--line);color:var(--muted)}
.pf-step.done .n{background:var(--ink);color:var(--bg);border-color:var(--ink)}.pf-step .c{flex:1;min-width:0}.pf-step h3{font-size:14px;font-weight:500;margin:2px 0 8px}.pf-step p{margin:0 0 6px}
.pf-alt{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}.pf-alt>div{border:1px solid var(--line);border-radius:8px;padding:8px 10px;display:flex;flex-direction:column;gap:3px;background:var(--panel)}
.pf-alt>div.on{border-color:var(--purple);background:var(--purple-bg)}.pf-alt b{font-weight:500;font-size:13px}
.pf-impl{border:1px solid var(--line);border-radius:8px;background:var(--panel);margin:0 0 8px}.pf-impl summary{padding:8px 12px;cursor:pointer;font-size:13px}.pf-impl>:not(summary){margin:0 12px 10px}
.pf-code{background:var(--card);border:1px solid var(--line2);border-radius:6px;padding:10px 12px;overflow:auto;max-height:340px;font:12px/1.5 ui-monospace,Menlo,monospace;margin:0}
.pf-run{border:1px solid var(--line);border-radius:8px;background:var(--panel);padding:10px 12px;margin:0 0 10px}.pf-runh{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:6px}
.pf-checks{display:flex;flex-wrap:wrap;gap:4px;margin:6px 0}
.pf-t{width:100%;font-size:12.5px}.pf-t td,.pf-t th{padding:6px 8px}.pf-t tr.sel td{background:var(--purple-bg)}.pf-t.click tbody tr{cursor:pointer}.pf-t.click tbody tr:hover td{background:var(--card)}
.pf-tests>div{display:flex;gap:8px;padding:4px 0;font-size:13px}.pf-tests i{font-style:normal;width:14px}.pf-tests .ok i{color:var(--green)}.pf-tests .bad i{color:var(--red)}.pf-tests .na i{color:var(--muted)}
.pf-dec{padding:7px 0;border-bottom:1px solid var(--line2);font-size:13px}.pf-dec:last-child{border-bottom:0}
.pf-tlx>div{display:grid;grid-template-columns:120px 1fr;column-gap:12px;padding:5px 0;border-bottom:1px solid var(--line2);font-size:13px}.pf-tlx .at{grid-row:1/3;color:var(--muted);font-size:12px;font-variant-numeric:tabular-nums}.pf-tlx b{font-weight:500}
.pf-tasks{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:14px;margin-bottom:22px}.pf-task{padding:0 14px 12px}.pf-task .pf-ph{margin:0 -14px 8px}
.pf-trns{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:8px}.pf-trn{border:1px solid var(--line);border-radius:8px;padding:8px 10px;background:var(--panel);display:flex;flex-direction:column}.pf-trn.off{opacity:.6}.pf-trn b{font-weight:500}
.pf-play{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin-bottom:10px}.pf-play label{display:flex;flex-direction:column;font-size:12px;color:var(--muted);gap:3px}
.pf-play select,.pf-play input{font:inherit;font-size:13px;padding:5px 6px;border:1px solid var(--line);border-radius:6px;background:var(--panel);color:var(--ink)}
.pf-flow{display:flex;align-items:stretch;gap:8px;overflow-x:auto;padding-bottom:4px}.pf-flow .arr{align-self:center;color:var(--muted)}
.pf-wn{flex:none;width:200px;border:1px solid var(--line);border-radius:9px;padding:10px 12px;background:var(--panel);display:flex;flex-direction:column;gap:3px}
.pf-wn .dep{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}.pf-wn b{font-weight:500}.pf-wn .st{display:flex;justify-content:space-between;font-size:12px;color:var(--ink2);font-variant-numeric:tabular-nums}
.pf-wn.bn{border-color:#d08a2e;box-shadow:inset 3px 0 0 #d08a2e}.pf-wn.ex{background:var(--card)}
.pf-branch{display:flex;gap:8px;align-items:center;margin-top:10px;padding-top:10px;border-top:1px dashed var(--line);flex-wrap:wrap}
.pf-iv{margin-top:6px;border-radius:6px;padding:5px 7px;font-size:12px;background:var(--gray-bg)}.pf-iv span{display:block;color:var(--muted);font-size:11.5px}
.pf-iv.agent.live{background:var(--green-bg)}.pf-iv.model.live{background:var(--purple-bg)}
.pf-conn{margin:0 0 8px}.pf-conn summary{display:flex;gap:10px;align-items:center;padding:11px 14px;cursor:pointer;flex-wrap:wrap}.pf-conn summary .btn{margin-left:auto}
.pf-conn>:not(summary){margin:0 14px 12px}.pf-schema>div{padding:8px 0;border-top:1px solid var(--line2)}.pf-schema .cols{display:flex;flex-wrap:wrap;gap:4px;margin-top:5px}
.pf-schema .cols span{font:11.5px ui-monospace,Menlo,monospace;padding:1px 6px;border-radius:4px;background:var(--gray-bg);color:var(--muted)}.pf-schema .cols span.m{background:var(--green-bg);color:var(--green)}
.pf-cats{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px}.pf-catg h4{margin:0 0 6px;font-size:12px;color:var(--muted);font-weight:500;text-transform:uppercase;letter-spacing:.04em}
.oa-ff{display:flex;flex-wrap:wrap;gap:4px;margin-bottom:8px}.oa-ff .btn.sm{padding:2px 8px;font-size:12px}#oa-feed{max-height:520px;overflow:auto}
.pf-oa-new{margin-top:12px;border:1px solid var(--orange);border-radius:8px;padding:10px 12px;background:var(--panel)}
.pf-cat{border:1px solid var(--line);border-radius:8px;padding:8px 10px;background:var(--panel);margin-bottom:6px}.pf-cat b{font-weight:500;margin-right:6px}.pf-cat.planned{background:transparent}
.pf-stop{display:flex;align-items:center;gap:12px;border:1px solid var(--line);border-radius:10px;padding:12px 14px;background:var(--panel);margin:0 0 20px}.pf-stop>div{flex:1;display:flex;flex-direction:column}
.pf-stop.on{border-color:var(--red);background:var(--red-bg)}
/* ── observation (static/ops/observe.js) ── */
.obs-cap{padding:12px 14px;display:flex;flex-direction:column;gap:9px}.obs-cap>label{display:flex;gap:10px;align-items:flex-start}.obs-cap>label>span{display:flex;flex-direction:column}
.obs-cap input[type=checkbox]{margin-top:3px}.obs-num{display:flex;gap:18px;flex-wrap:wrap;font-size:13px}.obs-num input{margin:0 4px}
.obs-key{margin:0 14px 12px;padding:10px 12px;border:1px solid var(--green);border-radius:8px;background:var(--green-bg,var(--card));display:flex;flex-direction:column;gap:6px}
.obs-key textarea{font:12px ui-monospace,monospace;width:100%;box-sizing:border-box;padding:6px;border:1px solid var(--line);border-radius:6px;background:var(--panel);color:var(--ink);resize:vertical}.obs-key .btn{align-self:flex-start}
.obs-steps{margin:0;padding-left:18px;display:flex;flex-direction:column;gap:6px}.obs-recent td{font-size:12.5px;vertical-align:top}.btn.danger{background:var(--red);border-color:var(--red);color:#fff}
.pf-modes{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:8px}.pf-mode{border:1px solid var(--line);border-radius:9px;padding:10px 12px;background:var(--panel);display:flex;flex-direction:column;gap:3px;cursor:pointer}
.pf-mode input{display:none}.pf-mode.on,.pf-mode:has(input:checked){border-color:var(--ink);box-shadow:inset 0 0 0 1px var(--ink)}.pf-mode b{font-weight:500}
.wf-meta{display:flex;flex-wrap:wrap;gap:4px 14px;margin-top:8px;color:var(--ink2)}
.view.wide{max-width:none}

.tm-sec{margin:0 0 22px}.tm-sh{display:flex;align-items:baseline;justify-content:space-between;gap:12px;margin:0 0 10px}.tm-sh h2{font-size:15px;font-weight:500;margin:0;display:flex;align-items:center;gap:8px}
.tm-pb{padding:10px 14px 12px}.tm-none{padding:6px 0}.tm-g2{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(0,1fr);gap:14px}.tm-g2>.panel{margin-bottom:14px}
.tm-g3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px;padding:12px 14px}.tm-k{font-size:11.5px;letter-spacing:.04em;text-transform:uppercase;color:var(--muted);margin-bottom:6px;display:flex;align-items:center;gap:6px}
.tm-ul{margin:0;padding-left:18px}.tm-ul li{margin:3px 0}.tm-brief{display:grid;grid-template-columns:1fr 1fr;gap:14px 20px}.tm-bp.warn .tm-k{color:var(--orange)}
.tm-banner{display:flex;gap:14px;align-items:center;border:1px solid var(--line);background:var(--panel);border-radius:10px;padding:12px 16px;margin:0 0 14px}.tm-banner:hover{background:var(--card)}.tm-banner span:last-child{margin-left:auto}
.tm-agent{border:1px solid var(--line);border-radius:10px;background:var(--panel)}.tm-agent-h{display:flex;align-items:center;gap:10px;padding:11px 14px;border-bottom:1px solid var(--line2)}.tm-agent-h a{margin-left:auto}
.tm-dot{width:8px;height:8px;border-radius:50%;background:var(--muted)}.tm-dot.on{background:var(--green)}.tm-dot.off{background:var(--red)}
.tm-row{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:7px 0;border-bottom:1px solid var(--line2);font-size:13.5px}.tm-row:last-child{border-bottom:0}a.tm-row:hover,a.tm-tr:hover,a.tm-q:hover{background:var(--card)}
.tm-link{font-weight:500}.tm-link:hover,.tm-row a:hover{text-decoration:underline}
.tm-q{display:flex;gap:8px;align-items:flex-start;padding:6px 0;border-bottom:1px solid var(--line2);font-size:13.5px}.tm-q:last-child{border-bottom:0}
.tm-table{border:1px solid var(--line);border-radius:10px;background:var(--panel);overflow:hidden}.tm-tr{display:grid;grid-template-columns:minmax(0,2.2fr) minmax(0,2fr) 70px 90px 130px;gap:12px;align-items:center;padding:9px 14px;border-bottom:1px solid var(--line2);font-size:13.5px}
.tm-tr:last-child{border-bottom:0}.tm-tr>span{min-width:0}.tm-tr>span:first-child{display:flex;flex-direction:column}.tm-th{font-size:11.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em;background:var(--card)}
.tm-tr.tm-opp{grid-template-columns:minmax(0,3fr) 120px 90px 90px 70px 120px}
.tm-graph{display:grid;grid-template-columns:minmax(0,1fr) 300px;border:1px solid var(--line);border-radius:10px;background:var(--panel);overflow:hidden}.tm-insp{border-left:1px solid var(--line2);padding:14px;font-size:13.5px;max-height:620px;overflow:auto}
.tm-insp .kv{grid-template-columns:100px 1fr;font-size:13px}.tm-ih{display:flex;gap:8px;align-items:center;justify-content:space-between;margin-bottom:10px}
.pf-mn.n-employee rect{fill:var(--blue-bg);stroke:color-mix(in srgb,var(--blue) 30%,transparent)}.pf-mn.n-outcome rect{fill:var(--green-bg);stroke:color-mix(in srgb,var(--green) 40%,transparent)}
.tm-qa{border:1px solid var(--line);border-radius:10px;background:var(--panel);padding:12px 14px;margin-bottom:10px}.tm-qa.hl{border-color:var(--orange)}.tm-qt{font-size:14.5px;font-weight:500;margin:6px 0 4px}
.tm-ans{display:flex;gap:8px;align-items:flex-start;margin-top:8px}.tm-ans textarea,.tm-f input,.tm-f select,.tm-f textarea,.tm-kf input,.tm-kf select{flex:1;background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:8px 10px;font:inherit}
.tm-btns{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}.head .tm-btns{margin-top:0}.tm-chips{display:flex;flex-wrap:wrap;gap:6px}
.tm-checks{display:grid;gap:8px;margin-top:8px;font-size:13.5px}.tm-checks>div{border-left:2px solid var(--line);padding-left:10px}
.tm-emps{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px}.tm-emp{display:flex;flex-direction:column;gap:5px;border:1px solid var(--line);border-radius:10px;background:var(--panel);padding:14px}
.pg-wrap{display:grid;grid-template-columns:minmax(0,1.6fr) minmax(0,1fr);gap:16px;align-items:start}@media(max-width:1100px){.pg-wrap{grid-template-columns:1fr}}
.pg-f{padding:16px 18px;margin-bottom:12px}.pg-bar{height:6px;border-radius:3px;background:var(--line2);margin-top:14px;overflow:hidden}.pg-bar i{display:block;height:100%;background:var(--accent,#7c6cf6);border-radius:3px;transition:width .4s}.pg-fh{display:flex;justify-content:space-between;gap:16px;align-items:flex-start}.pg-fn{display:flex;flex-direction:column;align-items:flex-end;gap:6px;white-space:nowrap}
.pg-ev{margin:10px 0;padding-left:18px;font-size:13px;color:var(--ink2)}.pg-ev li{margin:3px 0}.pg-hyp{border-left:3px solid var(--line);padding:4px 10px;margin:8px 0;color:var(--ink2);font-style:italic}
.pg-t{width:100%;border-collapse:collapse;font-size:13px}.pg-t th{text-align:left;font-weight:500;color:var(--muted);padding:10px 12px;border-bottom:1px solid var(--line)}.pg-t td{padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}
.sg-page .panel{margin:0}.sg-page{max-width:860px;display:grid;gap:14px}.sg-ol{list-style:none;margin:0;padding:0;display:grid;gap:10px}.sg{display:grid;grid-template-columns:32px minmax(0,1fr);gap:14px;padding:16px 18px;border:1px solid var(--line);border-radius:10px;background:var(--panel)}.sg.cur{border-color:var(--purple)}.sg p{margin:6px 0 10px}.sg .row{flex-wrap:wrap;align-items:center}
.sg-n{width:28px;height:28px;border-radius:50%;display:grid;place-items:center;font-size:13px;font-weight:600;border:1px solid var(--line);color:var(--muted)}.sg.cur .sg-n{background:var(--purple);border-color:var(--purple);color:#fff}.sg.ok .sg-n{background:var(--green-bg);border-color:transparent;color:var(--green)}.sg-t{min-height:28px;display:flex;align-items:center;gap:10px}
.sg input,.sg select,.sg-p input,.sg-p select,.sg-r select,.sg-f input{background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:8px 10px;font:inherit;font-size:13.5px;min-height:36px}.sg-p{display:flex;gap:8px;margin-top:8px}.sg-who{flex:1;min-width:0}.sg-p input{flex:1;min-width:0}.sg-f{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:8px 0 12px}.sg-f label{display:flex;flex-direction:column;gap:4px;font-size:12.5px;color:var(--muted)}
.sg-list{margin:8px 0}.sg-r{display:grid;grid-template-columns:minmax(0,1.3fr) 150px 180px 90px auto;gap:12px;align-items:center;padding:8px 0;border-top:1px solid var(--line2)}.sg-r .pill{justify-self:start}.sg-s{grid-template-columns:minmax(0,1fr) auto auto}.sg-low{margin:0 0 8px}.sg-links{border:1px solid var(--purple);border-radius:10px;padding:14px;margin:12px 0}.sg-links p{margin:4px 0 8px}
.sg-add{margin-top:10px}.sg-add summary{cursor:pointer;font-weight:500;font-size:13.5px}.sg-now{padding:18px;display:grid;grid-template-columns:minmax(0,1fr) auto;gap:14px 28px;align-items:center}.sg-now p{margin:4px 0 10px}.sg-now .row,.sg-wide{grid-column:1/-1}.sg-bar{height:8px;border-radius:4px;background:var(--line2);overflow:hidden}.sg-bar span{display:block;height:100%;background:var(--purple)}
@media(max-width:700px){.sg-f,.sg-now{grid-template-columns:1fr}.sg-p{flex-wrap:wrap}.sg-r{grid-template-columns:1fr auto}.sg-r .btn{justify-self:end}.pg-t{display:block;overflow-x:auto}}
.pg-f.hl{outline:2px solid var(--purple)}
.dm{margin-bottom:18px;overflow:hidden;flex:none;max-height:none}.dm-hd{display:flex;justify-content:space-between;gap:28px;padding:18px 20px;flex-wrap:wrap}.dm-hd>div:first-child{flex:1 1 320px;max-width:560px}.dm-hd p{margin:4px 0 0}.dm-stats{display:flex;gap:28px;flex-wrap:wrap}.dm-stats div{display:flex;flex-direction:column}.dm-stats b{font-size:24px;line-height:1.15;font-weight:600;font-variant-numeric:tabular-nums}.dm-stats span{font-size:12.5px;color:var(--muted)}
.pl{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);border-top:1px solid var(--line2);padding:14px 20px 16px;gap:18px}
.pl-s{position:relative;display:flex;flex-direction:column;align-items:flex-start;gap:4px;padding:10px 12px;border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--ink);font:inherit;font-size:13px;text-align:left;cursor:pointer;min-width:0}
.pl-s b{font-weight:500;font-size:14px}.pl-s:hover{background:var(--card)}.pl-s.on{border-color:var(--purple);box-shadow:inset 0 0 0 1px var(--purple)}.pl-s:focus-visible{outline:2px solid var(--purple);outline-offset:2px}
.pl-s+.pl-s:before{content:"";position:absolute;right:100%;top:50%;width:18px;height:1px;margin-right:1px;background:var(--line)}
.pl-h{color:var(--ink2);font-variant-numeric:tabular-nums}.pl-b{display:block;width:100%;height:6px;border-radius:3px;background:var(--line2);overflow:hidden;margin:2px 0}.pl-b i{display:block;height:100%;background:var(--purple)}.pl-p{color:var(--muted)}.pl-p.has{color:var(--ink);font-weight:500}
@media(max-width:1100px){.pl{grid-auto-flow:row;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px}.pl-s+.pl-s:before{display:none}}
.dm-all{margin:12px 20px 16px}#pg-fixh .btn{margin-left:10px;vertical-align:middle}#pg-calm>summary{margin-top:4px}
.dm-t{border-top:1px solid var(--line2)}.dm-t summary{display:grid;grid-template-columns:minmax(0,1fr) 96px 76px 190px 210px;gap:16px;align-items:center;padding:12px 20px;cursor:pointer;list-style:none}.dm-t summary::-webkit-details-marker{display:none}.dm-t summary:hover{background:var(--card)}
.dm-n{min-width:0;display:flex;flex-direction:column;gap:5px}.dm-p{display:flex;flex-wrap:wrap;gap:3px 5px;font-size:12px;align-items:center}.dm-p i{color:var(--muted);font-style:normal}.dm-s{padding:1px 7px;border-radius:5px}.dm-c{display:flex;flex-direction:column;font-weight:500;font-variant-numeric:tabular-nums}.dm-c small{font-weight:400;color:var(--muted);font-size:12px}
.dm-h{display:flex;align-items:center;gap:10px;font-variant-numeric:tabular-nums;white-space:nowrap}.dm-bar{flex:1;height:8px;border-radius:4px;background:var(--line2);overflow:hidden}.dm-bar span{display:block;height:100%;border-radius:4px;background:var(--purple)}.dm-h b{width:52px;text-align:right;font-weight:600}.dm-f{display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end}
.dm-w{padding:2px 20px 14px}.dm-w p{margin:10px 0 0}.dm-tl{display:flex;gap:3px}.dm-tl>div{min-width:0;padding:8px 10px;border-radius:6px;display:flex;flex-direction:column;font-size:13px}.dm-tl span{font-size:12px;opacity:.85}.dm-tl b,.dm-tl span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dm .a0{background:color-mix(in srgb,#7c6ae0 15%,var(--panel))}.dm .a1{background:color-mix(in srgb,#2f8f83 17%,var(--panel))}.dm .a2{background:color-mix(in srgb,#d08a2e 20%,var(--panel))}.dm .a3{background:color-mix(in srgb,#3b7bbf 17%,var(--panel))}.dm .a4{background:color-mix(in srgb,#b4517b 16%,var(--panel))}
.dm-fx{display:grid;grid-template-columns:minmax(0,1fr) auto 92px;gap:16px;align-items:center;padding:11px 20px;border-top:1px solid var(--line2);color:var(--ink)}.dm-fx:hover{background:var(--card)}.dm-fx b{font-variant-numeric:tabular-nums}.dm-fx .pill{justify-self:end}.dm-rest{margin-bottom:18px}.dm-rest>summary{display:inline-flex;list-style:none;cursor:pointer;margin-bottom:14px}
.dm-sum{display:flex;flex-direction:column;gap:2px;border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin-bottom:10px;background:var(--card)}.dm-more{position:relative}.dm-more>summary{list-style:none}.dm-more>div{position:absolute;right:0;top:calc(100% + 6px);z-index:5;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:8px;display:flex;flex-direction:column;gap:6px;white-space:nowrap}
@media(max-width:1100px){.dm-t summary{grid-template-columns:minmax(0,1fr) 80px 70px}.dm-h,.dm-f{grid-column:1/-1;justify-content:flex-start}.dm-tl{flex-direction:column}}@media(max-width:700px){.dm-hd,.dm-t summary,.dm-fx,.dm-w{padding-left:14px;padding-right:14px}.dm-t summary{grid-template-columns:1fr 1fr}.dm-n{grid-column:1/-1}.dm-fx{grid-template-columns:minmax(0,1fr) auto}.dm-fx span:first-child{grid-column:1/-1}.dm-tl>div{flex:none!important}}
.pg-step{display:inline-block;margin:0 8px 4px 0;padding:2px 8px;border:1px solid var(--line);border-radius:999px}
.ag-card{box-shadow:inset 0 3px 0 var(--ag,var(--line))}
.ag-card.working{animation:agp 1.6s ease-in-out infinite}@keyframes agp{50%{box-shadow:inset 0 3px 0 color-mix(in srgb,var(--ag) 30%,transparent)}}
.ag-m{flex:none;display:inline-block;background:var(--ink);-webkit-mask:url(/static/landing/img/althais-mark-ink.png) center/contain no-repeat;mask:url(/static/landing/img/althais-mark-ink.png) center/contain no-repeat}
.orb-w{display:inline-flex;align-items:center;gap:11px;min-width:0;font-size:inherit}.orb-x{display:flex;flex-direction:column;gap:2px;min-width:0}.orb-c{flex:none;display:inline-block;width:40px;height:40px;transition:opacity .3s}.orb-c canvas{display:block;width:100%;height:100%}.orb-c.big{width:190px;height:190px}.orb-c.off{opacity:.35;filter:grayscale(1)}.orb-c.none,.orb-t.none{display:none}
.orb-t{display:block;font-size:12.5px;font-weight:400;line-height:1.4;letter-spacing:0;color:var(--muted)}.orb-t b{font-weight:600;color:var(--ink2)}.orb-t.needs b{color:#a15c00}.orb-t.failed b,.orb-t .orb-e{color:#b42318}.orb-t.working b{color:#2f5fc4}.orb-t.done b{color:#1b7a4b}.orb-t .orb-e{display:block}.orb-t.in{display:inline}.orb-t.in .orb-e{display:inline}
:root[data-theme=dark] .orb-t.needs b{color:#f0b35a}:root[data-theme=dark] .orb-t.failed b,:root[data-theme=dark] .orb-t .orb-e{color:#ff8f86}:root[data-theme=dark] .orb-t.working b{color:#8fb1ff}:root[data-theme=dark] .orb-t.done b{color:#6fd3a0}
@media(prefers-color-scheme:dark){:root:not([data-theme=light]) .orb-t.needs b{color:#f0b35a}:root:not([data-theme=light]) .orb-t.failed b,:root:not([data-theme=light]) .orb-t .orb-e{color:#ff8f86}:root:not([data-theme=light]) .orb-t.working b{color:#8fb1ff}:root:not([data-theme=light]) .orb-t.done b{color:#6fd3a0}}
.orb-hero{display:flex;align-items:center;gap:26px;margin:4px 0 20px}.orb-hero .orb-t{font-size:17px}.orb-hero p{max-width:44ch;margin-top:8px}.orb-bar{padding:12px 18px;border-bottom:1px solid var(--line2)}.orb-list{display:grid;grid-template-columns:repeat(auto-fill,minmax(290px,1fr));gap:12px}.orb-list .tm-emp{gap:9px}
@media(max-width:640px){.orb-hero{flex-direction:column;align-items:flex-start;gap:10px}}
.ag-g{flex:none;vertical-align:-2px}.ag-r{display:inline-flex;align-items:center;gap:5px}.ag-n{display:inline-flex;align-items:center;gap:7px}
.ag-h{display:flex;align-items:center;gap:10px}.ag-h .ag-t{display:flex;flex-direction:column;min-width:0}
@media (prefers-reduced-motion:reduce){.ag-card.working{animation:none}}
.wait{opacity:0;animation:waitin .2s .15s forwards}.wait i{display:block;height:92px;border-radius:12px;margin-bottom:14px;background:var(--line);opacity:.45}.wait i:nth-child(2){height:190px}
@keyframes waitin{to{opacity:1}}
.tm-emp:hover{background:var(--card)}.tm-emp.off{opacity:.65}.tm-emp-h{display:flex;justify-content:space-between;align-items:center;gap:10px}.tm-emp-s{margin-top:auto;padding-top:6px;color:var(--ink2)}
.tm-kn{border-bottom:1px solid var(--line2);padding:10px 0;font-size:13.5px}.tm-kn>div{margin-bottom:3px}.tm-hist{margin-top:8px;padding-left:10px;border-left:2px solid var(--line)}.tm-hist>div{margin-bottom:6px}
.tm-kf{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:8px}.tm-kf input{min-width:0}.tm-act{margin-bottom:6px}.tm-kf select{flex:0 0 200px}
.tm-onb{max-width:880px}.tm-rail{display:flex;gap:6px;list-style:none;padding:0;margin:0 0 14px;flex-wrap:wrap}.tm-rail a{display:flex;align-items:center;gap:8px;padding:6px 12px;border:1px solid var(--line);border-radius:20px;font-size:13px;color:var(--ink2);background:var(--panel)}
.tm-rail i{font-style:normal;width:20px;height:20px;border-radius:50%;display:grid;place-items:center;background:var(--gray-bg);font-size:11.5px}.tm-rail .on a{border-color:var(--ink);color:var(--ink)}.tm-rail .on i{background:var(--ink);color:var(--bg)}.tm-rail .done i{background:var(--green-bg);color:var(--green)}
.tm-step{padding:18px 22px}.tm-step h2{font-size:18px;font-weight:500;margin:4px 0 14px}.tm-f{display:flex;flex-direction:column;gap:5px;margin-bottom:14px;font-size:13.5px}.tm-f>span{color:var(--ink2)}
.tm-cs{display:flex;flex-wrap:wrap;gap:6px 16px}.tm-c{font-size:13.5px;display:inline-flex;gap:6px;align-items:center;margin:2px 0}
@media (max-width:1100px){.tm-g2,.tm-g3,.tm-brief,.tm-graph{grid-template-columns:minmax(0,1fr)}.tm-insp{border-left:0;border-top:1px solid var(--line2)}.tm-tr,.tm-tr.tm-opp{grid-template-columns:1fr 1fr}}

/* ══ One look for every page. This comes after the parts above and wins over them: change type, spacing and form fields here. ══ */
.view,.view.wide{padding:34px 36px 60px;max-width:1240px}.view.wide{max-width:none;padding-bottom:24px}.view.full{padding:0;max-width:none}
.view.tool{display:flex;flex-direction:column;max-width:none;height:100%;padding:34px 36px 0}.view.tool .head{margin-bottom:16px}.toolframe{flex:1;min-height:0;width:calc(100% + 72px);height:auto;margin:0 -36px;border-radius:0 0 14px 14px}
.crumb{margin:0 0 12px}.head,.view.wide .head{margin-bottom:22px;flex:none}h1{font-size:28px;font-weight:500;line-height:1.2;margin:0 0 6px}.lead{font-size:15px;line-height:1.5;max-width:760px}h1 .orb-t{margin-top:2px}
.view h2,.pf-sec h2,.tm-sh h2,.hm-h h2,.tm-step h2{font-size:16px;font-weight:500;letter-spacing:0;line-height:1.35;margin:0 0 10px}.tm-sh{margin-bottom:10px}.tm-sh h2,.hm-h h2{margin:0}.hm-h{margin-bottom:10px}.view>h2,.view .panel~h2{margin-top:26px}
.panel,.hm-list,.pf-strip,.pf-nums,.wf-strip,.stat,.tm-emp,.tm-qa,.tm-graph,.hm-start,.sg,.empty,.find,.tm-banner{border-radius:12px}.panel,.hm-list,.stat,.tm-emp,.find,.hm-start{background:var(--panel)}
.hm-sec,.pf-sec,.tm-sec{margin-bottom:28px}.sg-page,.tm-onb{max-width:none}.sg-page .panel{padding:18px 20px}
.empty,.tm-none{border:1px solid var(--line);border-radius:12px;padding:18px 20px;text-align:left;color:var(--muted);font-size:14px;margin:0 0 14px;background:var(--panel)}.panel .tm-none,.panel .empty{border:0;padding:4px 0;margin:0;background:none}
.btn{height:36px;padding:0 14px;font-size:14px}.btn.sm{height:32px;padding:0 12px;font-size:13px}
.view input:not([type=checkbox]):not([type=radio]):not([type=file]):not([type=range]),.view select,.view textarea{font:inherit;font-size:14px;border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--ink);min-height:36px;padding:0 10px;height:auto}
.view textarea{padding:8px 10px}.view .cb-comp textarea{border:0;min-height:0;padding:5px 2px;background:none;font-size:15px}.view .iw-search input{width:270px}
.view input::placeholder,.view textarea::placeholder{color:var(--muted)}.view input[type=checkbox],.view input[type=radio]{accent-color:var(--ink)}
.view input[type=file]{font:inherit;font-size:13px;color:var(--muted)}.view input[type=file]::file-selector-button{font:inherit;font-size:13px;font-weight:500;height:32px;padding:0 12px;margin-right:10px;border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--ink);cursor:pointer}
.view :focus-visible{outline:2px solid var(--blue);outline-offset:2px}.view .cb-comp textarea:focus-visible{outline:0}
.tbl td,.tbl th,.pg-t td,.pg-t th{padding:10px 12px}.btn+.syn{margin-left:4px}
.head>div:first-child{flex:1 1 auto;min-width:0}.nav .ng+.ng{margin-top:14px}.nav .ng .sec{margin-top:0}
.panel.dm,.panel:has(>.pf-ph){padding:0}.panel>.pf-ph{padding:14px 20px}.panel>.pf-ph>b{flex:none;font-size:15px}.panel>.tm-pb{padding:12px 20px 16px}.panel.dm .dm-w p{max-width:760px}
.pf-nums,.pf-strip,.wf-strip,.lanes{margin-bottom:22px}.pf-strip.ag-card{box-shadow:none}.tm-emps>.tm-none{grid-column:1/-1}.wf-strip{background:var(--panel)}
.pf-num .v,.pf-num.purple .v,.stat .v,.lanes .v,.dm-stats b{font-size:22px;font-weight:500}.pf-num.purple .v{color:var(--ink)}
/* the path: Watch, Findings, Approvals, Agents */
.path{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));border:1px solid var(--line);border-radius:12px;background:var(--card);margin:0 0 26px;overflow:hidden;flex:none}
.path>*{display:flex;align-items:center;gap:11px;padding:11px 16px;color:var(--ink);position:relative;min-width:0}.path>*+*{border-left:1px solid var(--line)}
.path>*+*:before{content:"";position:absolute;left:-5px;top:50%;width:8px;height:8px;background:var(--card);border:solid var(--line);border-width:1px 1px 0 0;transform:translateY(-50%) rotate(45deg)}
.path a:hover{background:var(--hover)}.path .on{background:var(--panel)}.path .on b{font-weight:600}
.path i{flex:none;font-style:normal;width:24px;height:24px;border-radius:50%;display:grid;place-items:center;font-size:12.5px;font-weight:500;background:var(--gray-bg);color:var(--ink2)}.path .on i{background:var(--ink);color:var(--bg)}
.path span{min-width:0}.path b{display:block;font-weight:500;font-size:14px;line-height:1.3}.path small{display:block;font-size:12.5px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.path small.todo{color:var(--orange)}.path small.live{color:var(--purple)}.path small.ok{color:var(--green)}
/* Your account, People and roles (people.js) */
.pp-f{display:grid;gap:14px;padding:18px 20px;max-width:none}.pp-f label{display:grid;gap:5px;font-size:13px;color:var(--ink2);max-width:360px}.pp-b{display:flex;align-items:center;justify-content:space-between;gap:20px;padding:16px 20px}.pp-b p{margin:3px 0 0}
.pp-add{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.3fr) 150px auto;gap:10px;align-items:center;padding:16px 20px}.pp-add p{grid-column:1/-1;margin:0}.pp-add .btn{height:36px}
.pp-r{display:grid;grid-template-columns:minmax(0,1fr) 150px 170px 90px;gap:16px;align-items:center;padding:12px 20px;border-top:1px solid var(--line2)}.pp-r:first-child{border-top:0}.pp-r .pill{justify-self:start}.pp-n b{font-weight:500}.pp-n small{display:block;font-size:13px;color:var(--muted);overflow:hidden;text-overflow:ellipsis}
.view:has(.pp-r) .hm-list{overflow:visible}.pp-d{position:relative;justify-self:end}.pp-d>summary{list-style:none}.pp-d>summary::-webkit-details-marker{display:none}.pp-d>div,.pp-d>form{position:absolute;right:0;top:calc(100% + 6px);z-index:6;background:var(--panel);border:1px solid var(--line);border-radius:12px;box-shadow:0 12px 32px -12px rgba(0,0,0,.28);padding:6px;width:max-content}.pp-d>form{padding:16px;width:280px}
.pp-d>div button{display:block;width:100%;text-align:left;border:0;background:none;border-radius:8px;padding:8px 12px;color:var(--ink);font-size:13.5px}.pp-d>div button:hover{background:var(--hover)}.pp-d>div button.err{color:var(--red)}
.pp-m{padding:16px 20px;border-color:var(--purple);margin-bottom:24px}.pp-m p{margin:4px 0 10px}.pp-m code{font:15px ui-monospace,Menlo,monospace;background:var(--gray-bg);border-radius:8px;padding:6px 12px;user-select:all}
@media(max-width:700px){.pp-add{grid-template-columns:1fr}.pp-r{grid-template-columns:minmax(0,1fr) auto}.pp-b{flex-wrap:wrap}}
@media(max-width:980px){.path small{white-space:normal}.path{grid-template-columns:1fr 1fr}.path>*:nth-child(3){border-left:0}.path>*:nth-child(n+3){border-top:1px solid var(--line)}.path>*:before{display:none}}

/* ── installable app + phone layout (pwa.js) ── */
.mtop,.mtabs,.mshade{display:none}
.pwa-ib{display:flex;align-items:center;gap:8px;width:100%;margin:0 0 6px;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink);font:inherit;font-size:13px;cursor:pointer}
.app.collapsed .pwa-ib span{display:none}
.pwa-sheet{position:fixed;inset:0;z-index:100;background:rgba(0,0,0,.35);display:grid;place-items:end center}
.pwa-card{background:var(--panel);color:var(--ink);width:min(440px,100%);border-radius:16px 16px 0 0;padding:20px 20px calc(20px + env(safe-area-inset-bottom))}
.pwa-card ol{padding-left:20px;line-height:1.9}.pwa-card .btn{width:100%;min-height:44px}
.pwa-switch{display:flex;align-items:center;gap:10px;min-height:44px;cursor:pointer}.pwa-switch input{width:20px;height:20px}
@media (max-width:980px){
 .app{flex-direction:column;height:100dvh}
 .mtop{display:flex;align-items:center;gap:8px;padding:calc(6px + env(safe-area-inset-top)) 10px 6px;border-bottom:1px solid var(--line);background:var(--bg);flex:none}
 .mtop .logo{flex:1}.mtop .icon-btn,.mtop button{min-width:44px;min-height:44px}
 .side{display:flex;position:fixed;z-index:60;top:0;bottom:0;left:0;width:min(300px,86vw);background:var(--bg);transform:translateX(-105%);transition:transform .2s;overflow:auto;padding-top:calc(18px + env(safe-area-inset-top))}
 .app.drawer .side{transform:none;box-shadow:0 0 40px rgba(0,0,0,.25)}
 .app.drawer .mshade{display:block;position:fixed;inset:0;z-index:55;background:rgba(0,0,0,.3)}
 .side #collapse{display:none}.nav a{min-height:44px}
 .main{flex:1;margin:0;border:0;border-radius:0;box-shadow:none;padding-bottom:calc(64px + env(safe-area-inset-bottom))}
 .mtabs{display:flex;position:fixed;z-index:50;left:0;right:0;bottom:0;background:var(--panel);border-top:1px solid var(--line);padding-bottom:env(safe-area-inset-bottom)}
 .mtabs a,.mtabs button{flex:1;position:relative;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:2px;min-height:56px;color:var(--muted);font:inherit;font-size:11px;text-decoration:none;border:0;background:none}
 .mtabs a.on{color:var(--ink)}.mtabs .badge{position:absolute;top:6px;left:calc(50% + 6px);font-style:normal;background:var(--orange);color:#fff;border-radius:9px;padding:0 5px;font-size:10px;line-height:16px}
 .view,.view.wide{padding:20px 14px 40px}.view.full{padding:0}.view.tool{padding:20px 14px 0}.toolframe{width:calc(100% + 28px);margin:0 -14px;border-radius:0}.head{flex-direction:column;align-items:flex-start;gap:10px}
 .btn,.btn.sm{min-height:44px;height:auto;white-space:normal;max-width:100%}.oa-ff .btn.sm{min-width:44px;justify-content:center}.tm-btns{flex-wrap:wrap}.tm-btns .btn{flex:1}.tm-btns input{flex:1 1 100%!important}
 .view input:not([type=checkbox]):not([type=radio]),.view select,.view textarea{min-height:44px}
 .view input[type=checkbox],.view input[type=radio]{width:22px;height:22px;margin:11px}
 .pf-ph a,.view a.small,.tm-row a,.mtop .logo{display:inline-flex;align-items:center;min-height:44px;min-width:44px;justify-content:center}.mtop .logo{justify-content:flex-start}
 .tm-row,.item{min-height:44px}
}
@media (max-width:640px){
 .tbl thead{display:none}.tbl,.tbl tbody,.tbl tr,.tbl td{display:block;width:100%}
 .tbl tr{border:1px solid var(--line);border-radius:10px;margin:0 0 10px;padding:6px 4px;background:var(--panel)}
 .tbl td{border:0!important;padding:4px 10px!important;text-align:left!important;overflow-wrap:anywhere}
 .tbl td:empty{display:none}.tbl input[type=number]{width:100%!important}
 .pf-nums{grid-template-columns:1fr 1fr!important}.pf-stop{flex-direction:column;align-items:stretch;gap:10px}
 .row{flex-wrap:wrap}.row input,.row select{flex:1 1 100%;min-height:44px;width:100%!important}
 .oa-ff{flex-wrap:nowrap;overflow-x:auto;padding-bottom:4px}.oa-ff .btn.sm{flex:none;min-width:44px}
 #oa-feed{max-height:none}
}
</style><script src="/static/ops/graph.js" defer></script><script src="/static/ops/intelligence.js" defer></script><script src="/static/ops/chat.js" defer></script><script src="/static/ops/workforce.js" defer></script><script src="/static/ops/platform.js" defer></script><script src="/static/ops/observe.js" defer></script><script src="/static/ops/agents.js" defer></script><script src="/static/ops/althais-orb.js" defer></script><script src="/static/ops/orbs.js" defer></script><script src="/static/ops/people.js" defer></script><script src="/static/ops/program.js" defer></script><script src="/static/ops/team.js" defer></script><script src="/static/ops/pwa.js" defer></script></head><body>
<div class=app id=app>
<aside class=side>
  <div class=brand><a class=logo href="#command" aria-label="Althais"><i aria-hidden=true></i><span>ALTHAIS</span></a><button class=icon-btn id=collapse title="Collapse sidebar" aria-label="Collapse sidebar">
  <svg width=18 height=18 viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=1.7><rect x=3.5 y=4.5 width=17 height=15 rx=2 /><path d="M9.5 4.5v15"/></svg></button></div>
  <div class=wsw><button id=wsbtn onclick="toggleWS()" aria-haspopup=listbox><span class=o id=wsorg></span><span class=w id=wsname>All workspaces</span><svg width=14 height=14 viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=2><path d="m7 10 5 5 5-5"/></svg></button><div class=wsm id=wsmenu hidden></div></div>
  <nav class=nav id=nav></nav>
  <div class=foot id=foot></div>
  <div class=mini id=mini></div>
</aside>
<main class=main><div class=view id=view></div></main>
</div>
<script>
const ME=__ME__;
const $=id=>document.getElementById(id);
const e=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money=v=>{v=Number(v||0);if(!v)return'$0';return Math.abs(v)>=1000?'$'+(v/1000).toFixed(v>=100000?0:1).replace(/\.0$/,'')+'K':'$'+v.toLocaleString(undefined,{maximumFractionDigits:v>=100?0:2})};
const ago=iso=>{if(!iso)return'';const s=(Date.now()-new Date(iso))/1000;return s<60?'now':s<3600?Math.round(s/60)+'m':s<86400?Math.round(s/3600)+'h':Math.round(s/86400)+'d'};
const agoText=iso=>{const a=ago(iso);return a==='now'?'just now':a+' ago'};   // "5m ago", and "just now", never "now ago"
async function j(u,o){const r=await fetch(u,Object.assign({credentials:'same-origin',headers:{'Content-Type':'application/json'}},o||{}));const b=await r.json().catch(()=>({}));if(!r.ok)throw new Error(b.error||b.detail||('HTTP '+r.status));return b}
const post=(u,b)=>j(u,{method:'POST',body:JSON.stringify(b||{})});
const ADMIN=ME.role==='admin';
const I={vbc:'<path d="M12 21s-7-4.5-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 11c0 5.5-7 10-7 10z"/><path d="M8 12h2l1-2 2 4 1-2h2"/>',findings:'<path d="M4 5h10M4 10h7M4 15h5"/><circle cx=16.5 cy=15.5 r=3.5 /><path d="m19 18 2 2"/>',program:'<circle cx=12 cy=12 r=3 /><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/>',signout:'<path d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3M10 16l4-4-4-4M14 12H4"/>',
 overview:'<path d="M4 10.5 12 4l8 6.5V20a1 1 0 0 1-1 1h-4.5v-6h-5v6H5a1 1 0 0 1-1-1z"/>',
 discovery:'<circle cx=11 cy=11 r=6.5 /><path d="m20 20-4.2-4.2"/>',
 chat:'<path d="M5 18.5V7a2.5 2.5 0 0 1 2.5-2.5h9A2.5 2.5 0 0 1 19 7v6.5a2.5 2.5 0 0 1-2.5 2.5H9z"/><path d="M9 9.5h6M9 12.5h3.5"/>',
 agents:'<rect x=4.5 y=8 width=15 height=11 rx=3 /><path d="M12 4.5V8M9 13h.01M15 13h.01"/><path d="M9.5 16h5"/>',
 workflows:'<circle cx=6.5 cy=6.5 r=2 /><circle cx=17.5 cy=17.5 r=2 /><path d="M6.5 8.5v4a3 3 0 0 0 3 3h6M17.5 15.5v-4a3 3 0 0 0-3-3h-6"/>',
 intelligence:'<path d="M4 20h16M7 16V10M12 16V5M17 16v-4"/>',
 integrations:'<path d="M9 3.5v4M15 3.5v4M7 7.5h10v3a5 5 0 0 1-10 0zM12 15.5v5"/>',
 impact:'<path d="M4 17l5-5 4 4 7-7M15 9h5v5"/>',
 check:'<path d="m5 12.5 4.5 4.5L19 7.5"/>',sync:'<path d="M4 12a8 8 0 0 1 14-5.3M20 12a8 8 0 0 1-14 5.3M18 3v4h-4M6 21v-4h4"/>',
 sun:'<circle cx=12 cy=12 r=4 /><path d="M12 2.5v2M12 19.5v2M4.6 4.6 6 6M18 18l1.4 1.4M2.5 12h2M19.5 12h2M4.6 19.4 6 18M18 6l1.4-1.4"/>',moon:'<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',monitor:'<rect x=3.5 y=4.5 width=17 height=11.5 rx=2 /><path d="M8.5 20h7M12 16v4"/>',
 sliders:'<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx=16 cy=7 r=2 /><circle cx=10 cy=17 r=2 />',x:'<path d="M6 6l12 12M18 6 6 18"/>'};
const ico=(k,s=18)=>`<svg width=${s} height=${s} viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=1.7 stroke-linecap=round stroke-linejoin=round>${I[k]}</svg>`;
const ROLE_NAME={admin:'Manager',biller:'Billing',provider:'Provider',front_desk:'Front desk',viewer:'View only'}[ME.role]||ME.role;
const STAFF=!['biller','admin'].includes(ME.role);          // front desk, providers, viewers: Home, the agents and the tools they may use
const NAV=(STAFF?[['',[['command','Home'],['employees','Agents']]],
 ['Tools',[...(ME.role==='provider'?[['trials','Trial matching']]:[]),...(ME.role!=='viewer'?[['autofill','Autofill']]:[])]],['',[['settings','Settings']]]]
:[['',[['command','Home'],['ask','Ask Althais']]],
 // the order the work happens in: what was watched, what it found, what a person approved, what the agents did
 ['Your office',[...(ADMIN?[['program','Watch your clinic']]:[]),['findings','Findings'],['approvals','Approvals'],['employees','Agents']]],
 ['Tools',[['trials','Trial matching'],['autofill','Autofill'],['vbc','Value-based care'],['modelengine','Models'],...(ME.test_site?[['start','Try the tools']]:[])]],
 ['',[['settings','Settings']]]]).filter(g=>g[1].length);
// Pages reached from another page: their title, and the page they belong to (which stays lit in the menu, and gets a way back)
const HIDDEN={account:['Your account','settings'],people:['People and roles','settings'],agent:['Discovery Agent','employees'],roles:['AI Employees','settings'],program:['Watch your clinic','command'],integrations:['Integrations','settings'],governance:['Permissions and safety','settings'],
 app:['App and notifications','settings'],impact:['Impact','settings'],organization:['Organization','settings'],workflows:['Workflows','settings'],advanced:['Advanced Engineering','settings'],
 taskmining:['Task mining','advanced'],console:['Engineering console','advanced'],discovery:['Discovery pipeline','advanced'],engineering:['Engineering sessions','advanced'],models:['Models','advanced'],
 workforce:['Developed agents','advanced'],observation:['Observation','advanced'],intelligence:['Graph explorer','advanced'],onboarding:['Set up Althais','settings'],start:['Try the tools','settings'],opportunity:['Opportunity','agent']};
NAV.forEach(g=>g[1].forEach(([k])=>delete HIDDEN[k]));
const lit=k=>{while(HIDDEN[k])k=HIDDEN[k][1];return k};          // the menu item a page belongs to
const STAFF_OK=['command','employees','trials','autofill','settings','app','account'];
Object.assign(I,{command:'<rect x=3.5 y=3.5 width=7 height=7 rx=1.5 /><rect x=13.5 y=3.5 width=7 height=4.5 rx=1.5 /><rect x=13.5 y=11 width=7 height=9.5 rx=1.5 /><rect x=3.5 y=13.5 width=7 height=7 rx=1.5 />',
 settings:'<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx=16 cy=7 r=2 /><circle cx=10 cy=17 r=2 />',ask:I.chat,engineering:'<path d="m8 8-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14"/>',models:'<path d="M12 3.5 20 8v8l-8 4.5L4 16V8z"/><path d="M4 8l8 4.5L20 8M12 12.5v8"/>',
 workforce:I.agents,agent:I.discovery,employees:'<circle cx=9 cy=8 r=3 /><path d="M3.5 19a5.5 5.5 0 0 1 11 0"/><circle cx=17 cy=9 r=2.3 /><path d="M15.5 14.2A4.5 4.5 0 0 1 21 18.5"/>',
 approvals:'<rect x=4 y=4.5 width=16 height=16 rx=2.5 /><path d="m8.5 12.5 2.5 2.5 4.5-5"/>',organization:'<circle cx=12 cy=5.5 r=2.2 /><circle cx=5.5 cy=18 r=2.2 /><circle cx=18.5 cy=18 r=2.2 /><path d="M12 7.7v4.3M12 12l-5 4.2M12 12l5 4.2"/>',
 advanced:'<path d="M14.5 5.5a4 4 0 0 0-5.2 5.2L4 16v4h4l5.3-5.3a4 4 0 0 0 5.2-5.2l-2.6 2.6-2.4-.6-.6-2.4z"/>',observation:'<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx=12 cy=12 r=3 />',governance:'<path d="M12 3.5 19.5 6v5.5c0 4.5-3.2 8-7.5 9-4.3-1-7.5-4.5-7.5-9V6z"/><path d="m9 12 2 2 4-4"/>'});
// Clinic tools: the server-drawn pages (try_page.py, trials_page.py, autofill.py, observe_page.py), shown in a
// frame that takes this console's colors and theme (static/ops/embed.css)
Object.assign(I,{start:'<path d="M8 5.5v13l10-6.5z"/>',trials:'<path d="M9.5 3.5h5M10.5 3.5v5.2L5.3 18a1.8 1.8 0 0 0 1.6 2.5h10.2a1.8 1.8 0 0 0 1.6-2.5l-5.2-9.3V3.5"/><path d="M7.5 14.5h9"/>',
 autofill:'<rect x=3.5 y=5.5 width=17 height=13 rx=2 /><path d="M7 10h6M7 14h10"/><path d="m15.5 8.5 1.5 1.5 3-3"/>',
 taskmining:'<path d="M3.5 12h3l2.5-6 4 12 2.5-6h5"/>'});
I.modelengine=I.models;
const TOOLS={start:'/try',trials:'/trials',autofill:'/autofill',taskmining:'/observe',modelengine:'/models'};
function darkNow(){const t=document.documentElement.getAttribute('data-theme');return t?t==='dark':matchMedia('(prefers-color-scheme: dark)').matches}
function skin(f){try{const d=f.contentDocument;if(!d||!d.documentElement)return;const h=d.documentElement;
 if(!d.getElementById('ops-embed')){const l=d.createElement('link');l.id='ops-embed';l.rel='stylesheet';l.href='/static/ops/embed.css?v=2';(d.head||h).appendChild(l)}
 h.classList.add('in-ops');h.classList.toggle('dark',darkNow())}catch(x){}}
// what the framed tools say at the top: the same header as every other page (embed.css hides the page's own)
const TOOL_LEAD={trials:'Which patients may qualify for a trial or a medicine program. A person confirms every match.',autofill:'Type a patient\'s details once. Althais fills them into your EHR, payer portals and spreadsheets.',
 taskmining:'The billing team\'s own recorder, from before Watch your clinic.',start:'A made-up clinic to click through. Everything here is invented, and nothing leaves this test site.'};
function toolView(k){return header(k==='autofill'||k==='trials'?ORB.who(k,'<span>'+e(TITLES[k])+'</span>'):e(TITLES[k]),TOOL_LEAD[k],'')+`<iframe class=toolframe id=toolframe title="${e(TITLES[k]||k)}" src="${TOOLS[k]}"></iframe>`}
setInterval(()=>{const f=document.getElementById('toolframe');if(f)skin(f)},600);
window.WS='';window.WSLIST=[];
try{window.WS=localStorage.getItem('althais-ws')||''}catch(x){}
async function loadWS(){if(STAFF){window.WSLIST=[];drawWS(ME.org);return}try{const r=await j('/api/ops/workspaces');window.WSLIST=r.workspaces;const con=r.workspaces.filter(w=>w.connected);
 if(window.WS&&!con.some(w=>w.key===window.WS))window.WS='';if(!window.WS&&con.length)window.WS=con[0].key;drawWS(r.organization)}catch(x){}}
function drawWS(org){if(org)$('wsorg').textContent=org;document.querySelector('.wsw').classList.toggle('one',window.WSLIST.filter(w=>w.connected).length<2);const w=window.WSLIST.find(x=>x.key===window.WS);$('wsname').textContent=w?w.label:'All workspaces';
 $('wsmenu').innerHTML=window.WSLIST.map(x=>`<button class="${x.key===window.WS?'on':''}" ${x.connected?'':'disabled'} onclick="setWS('${e(x.key)}')"><b>${e(x.label)}</b><span>${x.connected?x.open+' open problems':'not connected'}</span></button>`).join('')+`<a href="#integrations" onclick="toggleWS(false)">Connect a system…</a>`}
function toggleWS(on){const m=$('wsmenu');m.hidden=on===false?true:!m.hidden}
function setWS(k){window.WS=k;try{localStorage.setItem('althais-ws',k)}catch(x){}toggleWS(false);PAGES={};drawWS();route()}
document.addEventListener('click',ev=>{if(!ev.target.closest('.wsw'))toggleWS(false)});
function navHTML(active){$('nav').innerHTML=NAV.map(([g,items])=>`<div class=ng>${g?`<div class=sec>${g}</div>`:''}${items.map(([k,l])=>`<a href="#${k}" class="${k===active?'on':''}" title="${l}">${ico(k,17)}<span class=lbl>${l}</span>${BADGE[k]?`<span class=badge>${BADGE[k]}</span>`:''}</a>`).join('')}</div>`).join('')}
const THEMES=[['light','sun','Light'],['dark','moon','Dark'],['system','monitor','System']];
function theme(){try{return localStorage.getItem('althais-ops-theme')||'system'}catch(x){return 'system'}}
function setTheme(t){try{localStorage.setItem('althais-ops-theme',t)}catch(x){}
 if(t==='system')document.documentElement.removeAttribute('data-theme');else document.documentElement.setAttribute('data-theme',t);drawTheme();if($('mini'))drawMini()}
function drawTheme(){const cur=theme();$('theme').innerHTML=THEMES.map(([k,i,l])=>`<button class="${k===cur?'on':''}" onclick="setTheme('${k}')" title="${l} mode" aria-pressed="${k===cur}">${ico(i,14)}${l}</button>`).join('')}
$('foot').insertAdjacentHTML('beforebegin','<div class=theme id=theme role=group aria-label="Color theme"></div>');drawTheme();
$('foot').innerHTML=`<b>${e(ME.org||'')}</b>${e(ME.name)} · ${e(ROLE_NAME)}<br><a href="/logout">Sign out</a>`;
function setCollapsed(on){$('app').classList.toggle('collapsed',on);if(on&&window.drawMini)drawMini();const b=$('collapse');b.title=b.ariaLabel=on?'Expand sidebar':'Collapse sidebar';try{localStorage.setItem('althais-ops-side',on?'1':'')}catch(x){}}
$('collapse').onclick=()=>setCollapsed(!$('app').classList.contains('collapsed'));
try{if(localStorage.getItem('althais-ops-side'))setCollapsed(true)}catch(x){}
function nextTheme(){const o=['light','dark','system'];setTheme(o[(o.indexOf(theme())+1)%3])}
function drawMini(){const t=theme(),ic=t==='dark'?'moon':t==='light'?'sun':'monitor';
 $('mini').innerHTML=`<button onclick="nextTheme()" title="Theme: ${t} (click to change)">${ico(ic,17)}</button><a href="/logout" title="Sign out">${ico('signout',17)}</a><span class=av title="${e(ME.name)} · ${e(ROLE_NAME)}">${e((ME.name||'?').trim().split(/\s+/).map(w=>w[0]).slice(0,2).join('').toUpperCase())}</span>`}
drawMini();
window.BADGE=window.BADGE||{};
async function refreshChrome(active){active=lit(active);navHTML(active);try{const h=await (window.HOMEP=j('/api/program/home'));BADGE={findings:(h.findings_new||0)||'',approvals:h.approvals||''};navHTML(lit((location.hash.slice(1)||'command').split('/')[0]))}catch(x){}}
// The clinic's AI teammates (teammates.py): who's doing what, and everything waiting for a person. Shown on the Command Center.
function teamPanel(tm,ny){if(!tm||!tm.team)return'';
 const cards=tm.team.map(t=>{const bits=[t.found?`${t.found} found`:'',t.needs_yes?`${t.needs_yes} waiting for a yes`:'',t.sent_waiting?`${t.sent_waiting} sent`:'',
  t.learned_checks?`${t.learned_checks} learned check${t.learned_checks>1?'s':''}`:'',t.claims_unanswered?`${t.claims_unanswered} unanswered claims`:'',
  t.paid&&t.paid.verified?`${money(t.paid.verified)} paid`:'',t.paid&&t.paid.simulated?`${money(t.paid.simulated)} paid in test mode`:''].filter(Boolean).join(' · ');
  return `<a class=item href="${e(t.where)}">${ORB.dot(t.key)}<div class=tx><div class=t>${e(t.name)}</div>${ORB.text(t.key)}<div class=sb>${e(bits||t.role)}</div></div></a>`}).join('');
 const asks=(ny&&ny.items||[]).slice(0,6).map(x=>`<a class=item href="${e(x.where)}"><div class=tx><div class=t>${e(x.title)}${x.blocked?' <span class="pill red">needs an edit</span>':''}</div><div class=sb>${e(x.teammate)} · ${e(x.how)}</div></div>${x.dollars?`<span class=tm>${money(x.dollars)}</span>`:''}</a>`).join('');
 return `<div class=grid2><div class=panel><div class=panel-h>Your teammates${tm.testMode?' <span class=syn>TEST MODE</span>':''}${tm.testMode&&ADMIN?'<button class="btn sm ghost" onclick="teamDemo(this)">Load teammates demo</button>':''}</div>${cards}</div>
  <div class=panel><div class=panel-h>Needs a yes${ny&&ny.count?` <span class="pill orange">${ny.count}</span>`:''}</div>${asks||'<div class=empty>Nothing is waiting for you. Nothing goes to a payer without a person\'s yes.</div>'}</div></div>`}
async function teamDemo(b){b.disabled=true;b.textContent='Loading…';try{await post('/api/team/demo');route()}catch(x){alert(x.message);b.disabled=false;b.textContent='Load teammates demo'}}
async function athena(b){const has=b.dataset.has==='1';const pid=has?'':prompt('athenahealth practice ID (digits). The sandbox practice is 195900.','');if(pid===null)return;
 b.disabled=true;const t=b.textContent;b.textContent='Reading athenaOne…';try{const r=await post('/api/ops/athenahealth',{practice_id:pid||''});
 if(r.run&&r.run.status==='failed')throw new Error(r.run.error||'The sync failed.');await post('/api/ops/discover');route()}catch(x){alert(x.message);b.disabled=false;b.textContent=t}}
async function oracle(b){const has=b.dataset.has==='1';let group='';if(!has){group=prompt('Oracle Health group ID (the patient group the hospital set up for Althais). Oracle\'s sandbox group with 10 patients is 11ec-d16a-b40370f8-9d31-577f11a339c5.','11ec-d16a-b40370f8-9d31-577f11a339c5');if(group===null)return}
 b.disabled=true;const t=b.textContent;b.textContent='Reading Oracle Health…';try{const r=await post('/api/ops/oraclehealth',{group:group||''});
 if(r.run&&r.run.status==='failed')throw new Error(r.run.error||'The sync failed.');await post('/api/ops/discover');route()}catch(x){alert(x.message);b.disabled=false;b.textContent=t}}
async function althais(b){b.disabled=true;try{const r=await post('/api/ops/connectors',{kind:'althais',industry:'healthcare',name:'Claims and payments in Althais'});
 await post(`/api/ops/connectors/${r.connector.id}/sync`);await post('/api/ops/discover');route()}catch(x){alert(x.message);b.disabled=false}}
function header(title,lead,btn){return `<div class=head><div><h1>${title}</h1>${lead?`<p class=lead>${lead}</p>`:''}</div>${btn||''}</div>`}
// The path every fix takes, on each page of it, with where things stand right now (GET /api/program/home)
const PATH=['program','findings','approvals','employees'],ON_PATH={command:'',program:'program',findings:'findings',approvals:'approvals',employees:'employees',agent:'employees'};
function pathHTML(H,here){const w=H.watching,p=w.progress,n=H.findings_new||0,a=H.approvals||0,J=H.jobs||{going:0,done:0,stopped:0,waiting:0},all=J.going+J.done+J.stopped,su=H.setup;
 const st={program:w.on&&p?[`Day ${p.day} of ${p.of}`,'live']:w.status==='paused'?['Paused','']:su?[su.step===1?'Not started':`Setup: step ${su.step} of ${su.of}`,'todo']:w.status==='complete'?['Finished','ok']:[w.status==='active'?'Starts soon':'Not started',''],
  findings:n?[`${n} to look at`,'todo']:H.findings?['All answered','ok']:['Nothing yet',''],
  approvals:a?[`${a} waiting for a yes`,'todo']:['Nothing waiting',''],
  employees:J.going?[`Working: ${J.done+J.stopped} of ${all} finished`,'live']:all-J.waiting>0&&J.done+J.stopped?[`${J.done} done${J.stopped?`, ${J.stopped} need${J.stopped===1?'s':''} a person`:''}`,J.stopped?'todo':'ok']:['Nothing run yet','']};
 const nm={program:'Watch',findings:'Findings',approvals:'Approvals',employees:'Agents'};
 return `<nav class=path aria-label="How a fix happens">${PATH.map((k,i)=>{const t=`<i>${i+1}</i><span><b>${nm[k]}</b><small class="${st[k][1]}">${st[k][0]}</small></span>`,c=k===here?' class=on aria-current=step':'';
  return k==='program'&&!ADMIN?`<span${c}>${t}</span>`:`<a href="#${k}"${c}>${t}</a>`}).join('')}</nav>`}
// now: what just changed here, shown before the server's own numbers are in
async function drawPath(now){if(!document.querySelector('nav.path'))return;try{if(now)paintPath(Object.assign({},await window.HOMEP,now))}catch(z){}try{paintPath(await (window.HOMEP=j('/api/program/home')))}catch(z){}}
function paintPath(H){BADGE={findings:H.findings_new||'',approvals:H.approvals||''};const k=(location.hash.slice(1)||'command').split('/')[0];navHTML(lit(ALIAS[k]||k));const y=document.querySelector('nav.path');if(y)y.outerHTML=pathHTML(H,ON_PATH[k])}
async function vIntelligence(){return header('Graph explorer','How Althais understands, engineers, executes and keeps improving this organization&#39;s operations: its intelligence architecture, knowledge graph, business process, where value is lost, and which agents and models act where.','')+'<div class=iw id=intel></div>'}
async function vAsk(){return '<div class=cb id=chat></div>'}
const VIEWS={account:()=>OpsPeople.account(),people:()=>OpsPeople.people(),start:()=>toolView('start'),trials:()=>toolView('trials'),autofill:()=>toolView('autofill'),taskmining:()=>toolView('taskmining'),modelengine:()=>`<iframe class="toolframe whole" id=toolframe title="${e(TITLES.modelengine)}" src="${TOOLS.modelengine}"></iframe>`,
 command:()=>OpsTeam.home(),agent:a=>OpsTeam.agent(a),employees:a=>OpsTeam.employees(a),approvals:a=>OpsTeam.approvals(a),onboarding:a=>OpsTeam.onboarding(a),
 organization:()=>OpsTeam.organization(),opportunity:a=>OpsTeam.opportunity(a),advanced:()=>OpsTeam.advanced(),settings:()=>OpsTeam.settings(),roles:()=>OpsTeam.roles(),console:()=>PF.command(),
 discovery:a=>PF.discovery(a),ask:vAsk,engineering:a=>PF.engineering(a),models:a=>PF.models(a),workforce:()=>OpsWF.agents(),
 intelligence:vIntelligence,workflows:()=>PF.workflows(),impact:()=>PF.impact(),integrations:()=>PF.integrations(),observation:()=>OpsObserve.page(),findings:()=>OpsProgram.findings(),program:()=>OpsProgram.period(),vbc:()=>OpsProgram.vbc(),governance:()=>PF.governance()};
const ALIAS={overview:'command',chat:'ask',agents:'workforce',permissions:'governance',team:'employees','task-mining':'taskmining',observe:'taskmining'};
const TITLES=Object.assign(Object.fromEntries(NAV.flatMap(g=>g[1])),Object.fromEntries(Object.entries(HIDDEN).map(([k,v])=>[k,v[0]])));
let ROUTE_N=0,PAGES={};
// A click on the menu answers at once: the page as it was last seen (kept in this tab's memory only), or its title and grey bars,
// until the fresh one is in. It can't be clicked meanwhile (inert), so nobody approves something from an old copy.
const FRAMED=k=>!!TOOLS[k]||k==='ask'||k==='intelligence';
const crumb=key=>{const up=HIDDEN[key]?HIDDEN[key][1]:'';return up?`<a class=crumb href="#${up}">← ${e(TITLES[up]||'Back')}</a>`:''};
function waiting(key){const v=$('view');v.innerHTML=PAGES[location.hash||'#command']||crumb(key)+header(e(TITLES[key]||''),'','')+'<div class=wait role=status aria-label="Loading"><i></i><i></i><i></i></div>';v.inert=true}
// Messages from the app, instead of the browser's own alert box
window.alert=t=>{const d=document.createElement('div');d.className='toast';d.setAttribute('role','alert');d.textContent=String(t);document.body.appendChild(d);setTimeout(()=>d.remove(),Math.max(4000,String(t).length*70))};
async function route(moved){let [k,arg]=(location.hash.slice(1)||'command').split('/');if(ALIAS[k]){location.replace('#'+ALIAS[k]+(arg?'/'+arg:''));return}
 const key=VIEWS[k]&&(!STAFF||STAFF_OK.includes(k))?k:'command',n=++ROUTE_N;refreshChrome(key);document.title=(TITLES[key]||'Althais')+' · Althais';
 $('view').classList.toggle('wide',['intelligence','engineering','console'].includes(key));$('view').classList.toggle('full',key==='ask'||key==='modelengine');$('view').classList.toggle('tool',!!TOOLS[key]&&key!=='modelengine');
 const at=location.hash||'#command';if(moved&&!FRAMED(key))waiting(key);
 try{const html=await VIEWS[key](arg);if(n!==ROUTE_N)return;let bar='';if(!STAFF&&key in ON_PATH){try{bar=pathHTML(await window.HOMEP,ON_PATH[key])}catch(x){}if(n!==ROUTE_N)return}
  $('view').innerHTML=crumb(key)+html;if(bar){const hd=$('view').querySelector('.head');if(hd)hd.insertAdjacentHTML('afterend',bar)}$('view').inert=false;if(!FRAMED(key))PAGES[at]=$('view').innerHTML;if($('pg-ehr'))OpsProgram.ehr();if(window.ORB)ORB.refresh();
  if(key==='intelligence'&&window.OpsIntel)OpsIntel.mount($('intel'),window.WS);if(key==='ask'&&window.OpsChat)OpsChat.mount($('chat'),arg);
  if(TOOLS[key]){const f=$('toolframe');f.addEventListener('load',()=>skin(f));skin(f)}}
 catch(x){if(n===ROUTE_N){$('view').inert=false;$('view').innerHTML=header(TITLES[key]||'','','')+'<div class="empty err">'+e(x.message)+'</div>'}}}
window.addEventListener('hashchange',()=>{route(true);document.querySelector('.main').scrollTop=0});
window.addEventListener('DOMContentLoaded',async()=>{const k=(location.hash.slice(1)||'command').split('/')[0];if(!FRAMED(k))waiting(k);await loadWS();route()});
</script></body></html>"""
