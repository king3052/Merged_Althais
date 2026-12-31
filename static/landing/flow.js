/* Althais landing page: the flow-field art on the right of "AI for every clinic" (templates/landing.html, data-ref="flow").
   Thin teal and white light trails drift through a slowly changing current, in the same palette as the swirl texture
   on the left. Runs only while on screen; draws one settled frame for prefers-reduced-motion. */
(function () {
  var canvas = document.querySelector('[data-ref="flow"]');
  if (!canvas || !canvas.getContext) return;
  if (document.querySelector('.page.suede')) return; // the suede homepage draws strands.js here instead
  var ctx = canvas.getContext('2d');
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var W = 0, H = 0, dpr = 1, parts = [], t = 0;
  var COLORS = ['#8fd3dc', '#5fb0bf', '#cfeef2', '#ffffff', '#3f8a9c'];

  function field(x, y) {
    // smooth layered waves: a cheap stand-in for noise, enough for long flowing curves
    var a = Math.sin(x * 0.0042 + t * 0.00035) + Math.cos(y * 0.0051 - t * 0.0003);
    var b = Math.sin((x + y) * 0.0023 + t * 0.0002) * 0.8;
    return (a + b) * 1.25 + 0.35;
  }

  function spawn(p) {
    p.x = Math.random() * W; p.y = Math.random() * H;
    p.life = 120 + Math.random() * 260;
    p.c = COLORS[(Math.random() * COLORS.length) | 0];
    p.w = Math.random() < 0.12 ? 1.4 : 0.7;
    return p;
  }

  function size() {
    var box = canvas.getBoundingClientRect();
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    W = box.width; H = box.height;
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = '#02070b'; ctx.fillRect(0, 0, W, H);
    var n = Math.round(W * H / 170);
    parts = []; for (var i = 0; i < n; i++) parts.push(spawn({}));
    warmed = false;
  }

  // draw a few hundred steps at once so the panel opens with trails already formed; done on first view, not at page load
  var warmed = false;
  function settle() { if (warmed) return; warmed = true; for (var k = 0; k < 260; k++) step(); }

  function step() {
    t += 16;
    ctx.globalCompositeOperation = 'source-over';
    ctx.fillStyle = 'rgba(2,7,11,0.018)'; ctx.fillRect(0, 0, W, H);
    ctx.globalCompositeOperation = 'lighter';
    for (var i = 0; i < parts.length; i++) {
      var p = parts[i], a = field(p.x, p.y), sp = 1.1;
      var nx = p.x + Math.cos(a) * sp, ny = p.y + Math.sin(a) * sp;
      ctx.strokeStyle = p.c; ctx.globalAlpha = p.w > 1 ? 0.55 : 0.32; ctx.lineWidth = p.w;
      ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(nx, ny); ctx.stroke();
      p.x = nx; p.y = ny;
      if (--p.life < 0 || nx < -5 || ny < -5 || nx > W + 5 || ny > H + 5) spawn(p);
    }
    ctx.globalAlpha = 1;
  }

  var running = false, raf = 0;
  function loop() { step(); if (running) raf = requestAnimationFrame(loop); }
  function start() { if (running || reduce) return; settle(); running = true; raf = requestAnimationFrame(loop); }
  function stop() { running = false; cancelAnimationFrame(raf); }

  size();
  var rt = 0;
  window.addEventListener('resize', function () { clearTimeout(rt); rt = setTimeout(function () { size(); if (running || reduce) settle(); }, 150); });
  if (reduce) { settle(); return; }
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(function (es) { es[0].isIntersecting ? start() : stop(); }).observe(canvas);
  } else start();
})();
