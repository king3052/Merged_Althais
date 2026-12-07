"""The /ops app: Althais Operational Intelligence, its own product with its own shell (sidebar + views).

Views: Overview, Discovery, Agents, Workflows, Intelligence (the knowledge graph), Integrations, Impact. Everything shown
comes from /api/ops/...; all text is escaped before it goes in the page. States are shown as they are: an agent that
hasn't been approved and run is "Proposed", never "Active" or "Executing"; an estimate is never shown as savings.
"""

PAGE = r"""<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Althais · Operational Intelligence</title><link rel=icon href="/static/favicon/favicon.ico">
<link rel=preconnect href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&display=swap" rel=stylesheet>
<script>try{var t=localStorage.getItem('althais-ops-theme');if(t==='light'||t==='dark')document.documentElement.setAttribute('data-theme',t)}catch(e){}</script>
<style>
:root{--bg:#f4f3f0;--panel:#fff;--card:#fbfaf8;--line:#e7e5e0;--line2:#efede9;--ink:#1b1b1a;--ink2:#4f4c47;--muted:#8a867f;--hover:#ebe9e4;--active:#e8e6e1;
--green:#2f7d4a;--green-bg:#e8f3eb;--orange:#9a5a12;--orange-bg:#fbefdc;--purple:#5a46c8;--purple-bg:#efebff;--blue:#2d5bb4;--blue-bg:#e9effb;--red:#b4322a;--red-bg:#fbeceb;--gray-bg:#f0efec;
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
.logo i{font-style:normal;display:grid;place-items:center;width:26px;height:26px;border:1.5px solid var(--ink);border-radius:3px;font:500 18px/1 Georgia,serif;letter-spacing:0}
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
.view{padding:38px 32px 60px;max-width:1240px}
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
</style><script src="/static/ops/graph.js" defer></script><script src="/static/ops/intelligence.js" defer></script></head><body>
<div class=app id=app>
<aside class=side>
  <div class=brand><a class=logo href="#overview"><i>α</i><span>ALTHAIS</span></a><button class=icon-btn id=collapse title="Collapse sidebar" aria-label="Collapse sidebar">
  <svg width=18 height=18 viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=1.7><rect x=3.5 y=4.5 width=17 height=15 rx=2 /><path d="M9.5 4.5v15"/></svg></button></div>
  <nav class=nav id=nav></nav>
  <div class=sec id=asec>Agents</div><div class=alist id=alist></div>
  <div class=foot id=foot></div>
</aside>
<main class=main><div class=view id=view></div></main>
</div>
<script>
const ME=__ME__;
const $=id=>document.getElementById(id);
const e=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money=v=>{v=Number(v||0);if(!v)return'$0';return Math.abs(v)>=1000?'$'+(v/1000).toFixed(v>=100000?0:1).replace(/\.0$/,'')+'K':'$'+v.toLocaleString(undefined,{maximumFractionDigits:v>=100?0:2})};
const ago=iso=>{if(!iso)return'';const s=(Date.now()-new Date(iso))/1000;return s<60?'now':s<3600?Math.round(s/60)+'m':s<86400?Math.round(s/3600)+'h':Math.round(s/86400)+'d'};
async function j(u,o){const r=await fetch(u,Object.assign({credentials:'same-origin',headers:{'Content-Type':'application/json'}},o||{}));const b=await r.json().catch(()=>({}));if(!r.ok)throw new Error(b.error||b.detail||('HTTP '+r.status));return b}
const post=(u,b)=>j(u,{method:'POST',body:JSON.stringify(b||{})});
const ADMIN=ME.role==='admin';
const I={
 overview:'<path d="M4 10.5 12 4l8 6.5V20a1 1 0 0 1-1 1h-4.5v-6h-5v6H5a1 1 0 0 1-1-1z"/>',
 discovery:'<circle cx=11 cy=11 r=6.5 /><path d="m20 20-4.2-4.2"/>',
 agents:'<rect x=4.5 y=8 width=15 height=11 rx=3 /><path d="M12 4.5V8M9 13h.01M15 13h.01"/><path d="M9.5 16h5"/>',
 workflows:'<circle cx=6.5 cy=6.5 r=2 /><circle cx=17.5 cy=17.5 r=2 /><path d="M6.5 8.5v4a3 3 0 0 0 3 3h6M17.5 15.5v-4a3 3 0 0 0-3-3h-6"/>',
 intelligence:'<path d="M4 20h16M7 16V10M12 16V5M17 16v-4"/>',
 integrations:'<path d="M9 3.5v4M15 3.5v4M7 7.5h10v3a5 5 0 0 1-10 0zM12 15.5v5"/>',
 impact:'<path d="M4 17l5-5 4 4 7-7M15 9h5v5"/>',
 check:'<path d="m5 12.5 4.5 4.5L19 7.5"/>',sync:'<path d="M4 12a8 8 0 0 1 14-5.3M20 12a8 8 0 0 1-14 5.3M18 3v4h-4M6 21v-4h4"/>',
 sun:'<circle cx=12 cy=12 r=4 /><path d="M12 2.5v2M12 19.5v2M4.6 4.6 6 6M18 18l1.4 1.4M2.5 12h2M19.5 12h2M4.6 19.4 6 18M18 6l1.4-1.4"/>',moon:'<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',monitor:'<rect x=3.5 y=4.5 width=17 height=11.5 rx=2 /><path d="M8.5 20h7M12 16v4"/>',
 sliders:'<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx=16 cy=7 r=2 /><circle cx=10 cy=17 r=2 />',x:'<path d="M6 6l12 12M18 6 6 18"/>'};
const ico=(k,s=18)=>`<svg width=${s} height=${s} viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=1.7 stroke-linecap=round stroke-linejoin=round>${I[k]}</svg>`;
const KIND_ICON={sync:['sync','green'],finding:['discovery','orange'],agent:['agents','purple'],decision:['check','green']};
const NAV=[['overview','Overview'],['discovery','Discovery'],['agents','Agents'],['workflows','Workflows'],['intelligence','Intelligence'],['integrations','Integrations'],['impact','Impact']];
let STATE={overview:null,agents:null};

function navHTML(active,openCount){$('nav').innerHTML=NAV.map(([k,l])=>`<a href="#${k}" class="${k===active?'on':''}">${ico(k)}<span class=lbl>${l}</span>${k==='discovery'&&openCount?`<span class=badge>${openCount}</span>`:''}</a>`).join('')}
function sideAgents(agents){const act=agents.filter(a=>a.state==='active'),prop=agents.filter(a=>a.state==='proposed');
 $('asec').textContent=act.length?'Active agents':'Proposed agents';const list=act.length?act:prop;
 $('alist').innerHTML=list.length?list.map(a=>`<a href="#agents"><span class="dot ${a.state==='active'?'green':'purple'}"></span><span class=nm>${e(a.name)}</span><span class="n ${a.state==='proposed'?'new':''}" title="findings that recommend it">${a.state==='proposed'?a.recommended_by.findings:''}</span></a>`).join(''):'<div class="small muted" style="padding:0 10px">None yet</div>'}
const THEMES=[['light','sun','Light'],['dark','moon','Dark'],['system','monitor','System']];
function theme(){try{return localStorage.getItem('althais-ops-theme')||'system'}catch(x){return 'system'}}
function setTheme(t){try{localStorage.setItem('althais-ops-theme',t)}catch(x){}
 if(t==='system')document.documentElement.removeAttribute('data-theme');else document.documentElement.setAttribute('data-theme',t);drawTheme()}
function drawTheme(){const cur=theme();$('theme').innerHTML=THEMES.map(([k,i,l])=>`<button class="${k===cur?'on':''}" onclick="setTheme('${k}')" title="${l} mode" aria-pressed="${k===cur}">${ico(i,14)}${l}</button>`).join('')}
$('foot').insertAdjacentHTML('beforebegin','<div class=theme id=theme role=group aria-label="Color theme"></div>');drawTheme();
$('foot').innerHTML=`<b>${e(ME.org||'')}</b>${e(ME.name)} · ${e(ME.role)}<br><a href="/v4/overview">Open EMR</a> · <a href="/logout">Sign out</a>`;
$('collapse').onclick=()=>$('app').classList.toggle('collapsed');

async function refreshChrome(active){try{const [o,a]=await Promise.all([j('/api/ops/overview'),j('/api/ops/agents')]);STATE.overview=o;STATE.agents=a;navHTML(active,o.findings.open);sideAgents(a.agents)}catch(x){navHTML(active,0)}}

function header(title,lead,btn){return `<div class=head><div><h1>${title}</h1><p class=lead>${lead}</p></div>${btn||''}</div>`}
const oversight=`<a class=btn href="#agents">${ico('sliders',17)}Agent Oversight</a>`;
function synBanner(o){return o.systems.synthetic?`<div class=banner><span class=syn>SYNTHETIC</span>${o.systems.synthetic} connected system${o.systems.synthetic>1?'s hold':' holds'} made-up demo data. Findings and dollars from ${o.systems.synthetic>1?'them':'it'} are illustrative, not real.</div>`:''}

// ── Overview ─────────────────────────────────────────────────────────────────────────────────────────────
async function vOverview(){const [o,a,act]=await Promise.all([j('/api/ops/overview'),j('/api/ops/agents'),j('/api/ops/activity?limit=8')]);
 const prop=a.agents.filter(x=>x.state==='proposed');const est=o.impact.estimated+o.impact.observed;
 const items=act.items.map(it=>{const [ik,tone]=KIND_ICON[it.kind]||['check','gray'];return `<div class=item><div class="ic ${it.kind==='finding'&&it.tone==='blue'?'blue':tone}">${ico(ik,15)}</div><div class=tx><div class=t>${e(it.title)}</div><div class=sb>${e(it.sub)}</div></div><span class="pill ${e(it.tone)}">${e(it.pill)}</span><span class=tm>${ago(it.at)}</span></div>`}).join('');
 const flows=prop.slice(0,4).map(x=>`<div class=item><div class=tx><div class=t>${e(x.name)}</div><div class=sb>${x.recommended_by.findings} finding${x.recommended_by.findings>1?'s':''}${x.recommended_by.dollars?', '+money(x.recommended_by.dollars):''}</div></div><span class="pill purple lg"><span class=pd></span>Awaiting approval</span></div>`).join('');
 return header('Operational Intelligence','Real-time intelligence across your operations.',oversight)+synBanner(o)+`
 <div class=stats>
  <div class=stat><div class=k>Active agents</div><div class=v>${o.agents.active}</div><div class="s ${prop.length?'up':''}">${prop.length?prop.length+' proposed, awaiting approval':'none proposed yet'}</div></div>
  <div class=stat><div class=k>Inefficiencies found</div><div class=v>${o.findings.open}</div><div class=s>${o.findings.verified} verified · ${o.findings.hypothesis} hypothes${o.findings.hypothesis===1?'is':'es'}</div></div>
  <div class=stat><div class=k>Est. impact</div><div class=v>${money(est)}</div><div class=s>${o.systems.synthetic?'illustrative · ':''}${money(o.impact.observed)} observed, ${money(o.impact.estimated)} estimated</div></div></div>
 <div class=grid2>
  <div class=panel><div class=panel-h>Live activity<span class=live>Live</span></div>${items||`<div class=empty>Nothing yet. ${ADMIN?'Connect a system under Integrations.':'An admin connects systems under Integrations.'}</div>`}</div>
  <div class=panel><div class=panel-h>Agent workflows<a class="small muted" href="#workflows">View all</a></div>${flows||'<div class=empty>Workflows appear when discovery recommends an agent.</div>'}</div></div>
 ${o.top.length?`<h2>Top opportunities</h2><div class=panel style="padding:0 8px"><table class=tbl><thead><tr><th>Finding</th><th>Status</th><th class=r>Records</th><th class=r>Confidence</th><th class=r>Impact</th></tr></thead><tbody>${o.top.map(f=>`<tr><td><a href="#discovery/${f.id}">${e(f.title)}</a><div class="small muted">${e(f.industry)}</div></td><td>${statusPill(f.status)}</td><td class=r>${f.frequency}</td><td class=r>${Math.round(f.confidence*100)}%</td><td class=r>${f.impact_dollars?money(f.impact_dollars):'<span class=muted>—</span>'}<div class="small muted">${f.impact_dollars?(f.impact_basis==='observed'?'observed':'estimated'):''}</div></td></tr>`).join('')}</tbody></table></div>`:''}
 <p class=note>Verified findings are facts the records show directly; hypotheses are patterns worth checking. Every dollar figure shows its arithmetic in Discovery. An estimate is not a saving: verified impact counts only after an approved agent runs and the records show the change.</p>`}
const statusPill=s=>s==='verified'?'<span class="pill green">Verified</span>':'<span class="pill blue">Hypothesis</span>';

// ── Discovery ────────────────────────────────────────────────────────────────────────────────────────────
let FSTATE='open';
function findingHTML(r,open){const f=r.finding||{};const im=f.impact||{};
 const inputs=Object.entries(im.inputs||{}).map(([k,v])=>`${e(k.replace(/_/g,' '))} <b>${e(typeof v==='object'?JSON.stringify(v):v)}</b>`).join(' · ');
 const ev=f.evidence||[];const det=(f.details||[]).slice(0,10);
 return `<div class="find ${open?'open':''}" id=f${r.id}><div class=find-h onclick="this.parentNode.classList.toggle('open')">${statusPill(r.status)}<span class=t>${e(r.title)}</span><span class="pill gray">${e(r.industry)}</span><span class=d>${r.impact_dollars?money(r.impact_dollars):im.hours?e(Math.round(im.hours))+' h':'—'}</span></div>
 <div class=find-b><div class=kv><div>Likely cause</div><div>${e(f.cause)}</div><div>Frequency</div><div>${r.frequency} record${r.frequency>1?'s':''} · confidence ${Math.round(r.confidence*100)}%</div>
 <div>Impact</div><div>${money(im.dollars)}${im.hours?' · '+e(im.hours)+' hours':''} <span class=muted>(${im.basis==='observed'?'observed in the records':'estimated'})</span><div class="small muted" style="margin-top:3px">${e(im.method)}${inputs?' — '+inputs:''}</div>${(im.assumptions||[]).map(a=>`<div class="small muted">Assumes: ${e(a)}</div>`).join('')}</div>
 <div>Recommended</div><div>${e(f.intervention)}${r.agent_template?`<div class=small style="margin-top:4px">Agent: <a href="#agents" style="text-decoration:underline">${e(r.agent_template)}</a></div>`:''}</div>
 <div>Difficulty · risk</div><div>${e(r.difficulty)} · ${e(r.risk)}</div><div>Evidence (${ev.length})</div><div class=mono>${ev.slice(0,40).map(e).join(', ')}${ev.length>40?' …':''}</div>
 ${det.length?`<div>Details</div><div class=mono>${det.map(d=>e(Object.entries(d).map(([k,v])=>k+'='+(Array.isArray(v)?v.join('-'):v)).join('  '))).join('<br>')}</div>`:''}</div>
 <div class=row style="margin-top:16px">${r.state!=='accepted'?`<button class="btn sm" onclick="act(${r.id},'accept')">Accept</button>`:''}${r.state!=='dismissed'?`<button class="btn sm ghost" onclick="act(${r.id},'dismiss')">Dismiss</button>`:''}${r.state!=='open'?`<button class="btn sm ghost" onclick="act(${r.id},'reopen')">Reopen</button>`:''}
 <span class="small muted">${e(r.state)}${r.decided_by?' by '+e(r.decided_by):''} · rule ${e(r.rule)}</span></div></div></div>`}
async function vDiscovery(arg){const r=await j('/api/ops/findings?state='+FSTATE);
 const seg=['open','accepted','dismissed','superseded','all'].map(s=>`<button class="${s===FSTATE?'on':''}" onclick="FSTATE='${s}';route()">${s[0].toUpperCase()+s.slice(1)}</button>`).join('');
 return header('Discovery','Where operations lose value, with the records that show it.',`<button class=btn id=run onclick="runDiscovery()">${ico('discovery',17)}Run discovery</button>`)+
 `<div class=toolbar><div class=seg>${seg}</div><span class="small muted" id=dmsg></span></div>`+(r.findings.length?r.findings.map(f=>findingHTML(f,String(f.id)===arg)).join(''):'<div class=empty>No findings here. Discovery reports only what the records show, so clean data gives none.</div>')}
async function runDiscovery(){const b=$('run');b.disabled=true;b.lastChild.textContent='Running…';try{const s=await post('/api/ops/discover');await route();$('dmsg').textContent=`${s.new} new · ${s.updated} updated · ${s.superseded} superseded`+(s.errors.length?' · '+s.errors.join('; '):'')}catch(x){$('dmsg').innerHTML='<span class=err>'+e(x.message)+'</span>';b.disabled=false}}
async function act(id,a){try{await post(`/api/ops/findings/${id}/${a}`);route()}catch(x){alert(x.message)}}

// ── Agents ───────────────────────────────────────────────────────────────────────────────────────────────
async function vAgents(){const r=await j('/api/ops/agents');const c={};r.agents.forEach(a=>c[a.state]=(c[a.state]||0)+1);
 const lanes=r.states.map(s=>`<div class=stat><div class=k>${s[0].toUpperCase()+s.slice(1)}</div><div class=v>${c[s]||0}</div></div>`).join('');
 const L=(t,xs)=>xs&&xs.length?`<div><b>${t}</b><ul>${xs.map(x=>`<li>${e(x)}</li>`).join('')}</ul></div>`:'';
 return header('Agent Oversight','Every agent, what it may touch, how it is checked, and who approves it.','')+`<div class=lanes>${lanes}</div><div class=banner>${e(r.note)}</div>`+
 (r.agents.length?r.agents.map(a=>`<div class=agent><h3>${e(a.name)}<span class="pill ${a.state==='proposed'?'purple':'gray'}">${a.state==='proposed'?'Proposed':'Available'}</span><span class="pill gray">${e(a.industry)}</span></h3>
 <div class=muted style="margin-top:4px">${e(a.purpose)}</div>${a.state==='proposed'?`<div style="margin-top:10px">Recommended by <b>${a.recommended_by.findings}</b> finding${a.recommended_by.findings>1?'s':''}${a.recommended_by.dollars?` worth <b>${money(a.recommended_by.dollars)}</b>`:''}.</div>`:''}
 <div class=cols>${L('Instructions',a.instructions)}${L('Tools',a.tools)}${L('Permissions',a.permissions)}${L('Triggers',a.triggers)}${L('Validation',a.validation)}${L('Success metrics',a.success_metrics)}${a.existing_module?L('Runs today in',[a.existing_module]):''}</div>
 <div class=row style="margin-top:16px"><button class="btn sm" disabled title="The agent engine (Phase 2) adds replay on history, sandbox tests and approval">Approve for testing</button><span class="small muted">Human approval required. No write access or deployment without explicit authorization.</span></div></div>`).join(''):'<div class=empty>No agents to suggest until a system is connected.</div>')}

// ── Workflows ────────────────────────────────────────────────────────────────────────────────────────────
async function vWorkflows(){const r=await j('/api/ops/agents');const flows=r.agents.filter(a=>a.state==='proposed');
 const STEPS=[['Problem discovered','with evidence'],['Agent configured','from a tested template'],['Replay on history','what it would have caught'],['Human approval','an admin signs off'],['Deployed','read-only first'],['Outcome verified','before vs after']];
 return header('Workflows','How each recommended agent goes from a discovered problem to a verified outcome.','')+(flows.length?flows.map(a=>`<div class=agent><h3>${e(a.name)}<span class="pill purple lg"><span class=pd></span>Awaiting approval</span></h3>
 <div class=muted style="margin-top:4px">Trigger: ${e(a.triggers.join(' · '))} · ${a.recommended_by.findings} finding${a.recommended_by.findings>1?'s':''}${a.recommended_by.dollars?', '+money(a.recommended_by.dollars):''}</div>
 <div class=steps>${STEPS.map(([t,s],i)=>`<div class="step ${i<2?'done':i===2?'next':''}"><i></i><b>${t}</b>${s}</div>`).join('')}</div></div>`).join('')+
 '<p class=note>Steps after "Agent configured" arrive with the agent engine (Phase 2): replay, sandbox tests, approval and rollback. Nothing moves past approval without an admin.</p>':'<div class=empty>No workflows yet. Run discovery to get agent recommendations.</div>')}

// ── Intelligence (the workspace lives in static/ops/intelligence.js) ─────────────────────────────────────
async function vIntelligence(){return header('Intelligence','How your organization operates: its systems and records, how work flows, where value is lost, and which agents would fix it.','')+'<div class=iw id=intel></div>'}

// ── Integrations ─────────────────────────────────────────────────────────────────────────────────────────
const FORMS={csv:`<input type=text id=ftable placeholder="table name, e.g. encounters"><input type=file id=ffile accept=".csv,text/csv">`,
 webhook:`<span class="small muted">A signing secret is made for you and shown once.</span>`,
 rest:`<input type=text id=furl placeholder="https://api.example.com" style="width:240px"><input type=text id=fep placeholder='{"table":"/path"}'><input type=text id=ftok placeholder="token env var">`,
 database:`<input type=text id=fenv placeholder="connection string env var"><input type=text id=ftabs placeholder='{"table":["col"]}' style="width:240px">`,
 extension:`<span class="small muted">The browser extension sends what it reads, with your own sign-in.</span>`};
const HEALTH={ok:'green',degraded:'orange',failing:'red',new:'gray'};
async function vIntegrations(){const r=await j('/api/ops/connectors');
 const rows=r.connectors.map(c=>`<tr><td><b style="font-weight:500">${e(c.name)}</b> ${c.synthetic?'<span class=syn>SYNTHETIC</span>':''}<div class="small muted">${e(r.industries[c.industry]||c.industry)}</div></td>
 <td>${e(c.kind)}${c.push?' <span class=muted>(receives)</span>':''}</td><td><span class="pill gray">Read-only</span></td><td><span class="pill ${HEALTH[c.health]||'gray'}">${e(c.health)}</span>${c.last_error?`<div class="small err">${e(c.last_error.slice(0,140))}</div>`:''}</td>
 <td class=muted>${c.last_sync_at?ago(c.last_sync_at+'Z')+' ago':'never'}</td><td class="r small muted">${c.last_run?`+${c.last_run.created} · ${c.last_run.unchanged} same${c.last_run.rejected?' · '+c.last_run.rejected+' rejected':''}`:''}</td>
 <td class=r>${!c.push&&ADMIN?`<button class="btn sm ghost" onclick="syncC(${c.id},this)">Sync</button>`:''}</td></tr>`).join('');
 return header('Integrations','Systems Althais reads from. Read-only by default: nothing here writes back.',ADMIN?`<div class=row><button class="btn ghost" onclick="demo('healthcare',this)">Load healthcare demo</button><button class="btn ghost" onclick="demo('aerospace',this)">Load aerospace demo</button></div>`:'')+
 (rows?`<div class=panel style="padding:0 8px"><table class=tbl><thead><tr><th>System</th><th>Kind</th><th>Access</th><th>Health</th><th>Last sync</th><th class=r>Last run</th><th></th></tr></thead><tbody>${rows}</tbody></table></div><p class=note>Syncs are incremental: records already seen change nothing. Demo connectors hold synthetic data with known problems planted.</p>`:'<div class=empty>No systems connected yet.</div>')+
 (ADMIN?`<h2>Add a system</h2><div class=panel style="padding:18px 20px"><div class=row><select id=nkind onchange="$('nform').innerHTML=FORMS[this.value]"><option value=csv>CSV files</option><option value=webhook>Webhook (signed)</option><option value=rest>REST API (GET only)</option><option value=database>Database (read-only)</option><option value=extension>Browser extension</option></select>
 <select id=nind>${Object.entries(r.industries).map(([k,v])=>`<option value=${e(k)}>${e(v)}</option>`).join('')}</select><input type=text id=nname placeholder="Name"></div>
 <div class=row id=nform style="margin:12px 0">${FORMS.csv}</div><div class=row><button class=btn onclick="addC()">Add system</button><span class=small id=nmsg></span></div></div>`:'')}
async function syncC(id,b){b.disabled=true;try{await post(`/api/ops/connectors/${id}/sync`);route()}catch(x){alert(x.message);b.disabled=false}}
async function demo(ind,b){b.disabled=true;try{await post('/api/ops/demo/'+ind);await post('/api/ops/discover');route()}catch(x){alert(x.message);b.disabled=false}}
async function addC(){const k=$('nkind').value;const b={kind:k,industry:$('nind').value,name:$('nname').value||k,config:{}};
 try{if(k==='csv'){const f=$('ffile').files[0];if(!f)throw new Error('Choose a CSV file.');b.config={tables:{[$('ftable').value||'records']:await f.text()}}}
 if(k==='rest')b.config={base_url:$('furl').value,endpoints:JSON.parse($('fep').value||'{}'),token_env:$('ftok').value};
 if(k==='database')b.config={url_env:$('fenv').value,tables:JSON.parse($('ftabs').value||'{}')};
 const r=await post('/api/ops/connectors',b);if(r.webhook)prompt('Webhook URL and secret (copy now, the secret is not shown again):',r.webhook.url+'  secret: '+r.webhook.secret);route()}
 catch(x){$('nmsg').innerHTML='<span class=err>'+e(x.message)+'</span>'}}

// ── Impact ───────────────────────────────────────────────────────────────────────────────────────────────
async function vImpact(){const o=await j('/api/ops/overview');
 return header('Impact','Verified outcomes from approved agents.','')+`<div class=stats>
 <div class=stat><div class=k>Verified savings</div><div class=v>${money(o.impact.verified_savings)}</div><div class=s>measured after an approved change</div></div>
 <div class=stat><div class=k>Observed in records</div><div class=v>${money(o.impact.observed)}</div><div class=s>e.g. recorded nonconformance cost</div></div>
 <div class=stat><div class=k>Estimated opportunity</div><div class=v>${money(o.impact.estimated)}</div><div class=s>from your own payment history</div></div></div>
 <div class=empty>No verified outcomes yet. Impact counts only when an agent has been approved, has run, and the records afterwards show the change compared with before. Estimates are never shown here as savings.</div>`}

const VIEWS={overview:vOverview,discovery:vDiscovery,agents:vAgents,workflows:vWorkflows,intelligence:vIntelligence,integrations:vIntegrations,impact:vImpact};
async function route(){const [k,arg]=(location.hash.slice(1)||'overview').split('/');const key=VIEWS[k]?k:'overview';
 refreshChrome(key);$('view').classList.toggle('wide',key==='intelligence');try{$('view').innerHTML=await VIEWS[key](arg);if(key==='intelligence'&&window.OpsIntel)OpsIntel.mount($('intel'));if(arg){const el=$('f'+arg);el&&el.scrollIntoView({block:'center'})}}catch(x){$('view').innerHTML=header(NAV.find(n=>n[0]===key)[1],'','')+'<div class="empty err">'+e(x.message)+'</div>'}}
window.addEventListener('hashchange',()=>{route();document.querySelector('.main').scrollTop=0});
route();
</script></body></html>"""
