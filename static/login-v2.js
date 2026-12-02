/* Sign-in page: the glass shapes are toys. Grab one to drag it, flick it to throw it; it spins with its motion,
   bounces off the screen edges and off the other shapes, then slows to a stop. Hovering tilts it slightly.
   Reduced motion: shapes can still be dragged, but they don't fly or tilt. */
(function () {
  var els = Array.prototype.slice.call(document.querySelectorAll('.lg2-art .sh'));
  if (!els.length) return;
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var B = els.map(function (el) {
    var r = el.getBoundingClientRect();
    return { el: el, x: 0, y: 0, vx: 0, vy: 0, rot: parseFloat(getComputedStyle(el).getPropertyValue('--rot')) || 0, vr: 0,
             w: el.offsetWidth, h: el.offsetHeight, ox: r.left + r.width / 2, oy: r.top + r.height / 2, drag: false };
  });
  function draw(b) {
    b.el.style.setProperty('--x', b.x.toFixed(1) + 'px'); b.el.style.setProperty('--y', b.y.toFixed(1) + 'px');
    b.el.style.setProperty('--rot', b.rot.toFixed(1) + 'deg');
  }
  var running = false;
  function tick() {
    var W = innerWidth, H = innerHeight, moving = false;
    B.forEach(function (b) {
      if (b.drag) { moving = true; return; }
      b.x += b.vx; b.y += b.vy; b.rot += b.vr;
      b.vx *= 0.975; b.vy *= 0.975; b.vr *= 0.97;
      var cx = b.ox + b.x, cy = b.oy + b.y, rad = Math.min(b.w, b.h) / 2;
      if (cx - rad < 0 && b.vx < 0) { b.x += rad - cx; b.vx *= -0.7; b.vr += b.vy * 0.3; }
      if (cx + rad > W && b.vx > 0) { b.x -= cx + rad - W; b.vx *= -0.7; b.vr -= b.vy * 0.3; }
      if (cy - rad < 0 && b.vy < 0) { b.y += rad - cy; b.vy *= -0.7; b.vr -= b.vx * 0.3; }
      if (cy + rad > H && b.vy > 0) { b.y -= cy + rad - H; b.vy *= -0.7; b.vr += b.vx * 0.3; }
      if (Math.abs(b.vx) + Math.abs(b.vy) + Math.abs(b.vr) > 0.05) moving = true;
    });
    // shapes push each other apart and trade momentum
    for (var i = 0; i < B.length; i++) for (var j = i + 1; j < B.length; j++) {
      var a = B[i], c = B[j];
      var dx = (c.ox + c.x) - (a.ox + a.x), dy = (c.oy + c.y) - (a.oy + a.y), d = Math.hypot(dx, dy) || 1;
      var min = (Math.min(a.w, a.h) + Math.min(c.w, c.h)) * 0.42;
      if (d < min && (a.drag || c.drag || Math.abs(a.vx) + Math.abs(a.vy) + Math.abs(c.vx) + Math.abs(c.vy) > 0.3)) {
        var nx = dx / d, ny = dy / d, push = (min - d) / 2;
        if (!a.drag) { a.x -= nx * push; a.y -= ny * push; }
        if (!c.drag) { c.x += nx * push; c.y += ny * push; }
        var rel = (c.vx - a.vx) * nx + (c.vy - a.vy) * ny;
        if (rel < 0) {
          if (!a.drag) { a.vx += rel * nx * 0.9; a.vy += rel * ny * 0.9; a.vr += rel * 0.4; }
          if (!c.drag) { c.vx -= rel * nx * 0.9; c.vy -= rel * ny * 0.9; c.vr -= rel * 0.4; }
        }
        moving = true;
      }
    }
    B.forEach(draw);
    if (moving) requestAnimationFrame(tick); else running = false;
  }
  function kick() { if (!running) { running = true; requestAnimationFrame(tick); } }

  B.forEach(function (b) {
    var el = b.el, px = 0, py = 0, pt = 0;
    el.addEventListener('pointerdown', function (e) {
      e.preventDefault(); b.drag = true; el.setPointerCapture(e.pointerId); el.classList.add('grab');
      px = e.clientX; py = e.clientY; pt = performance.now(); b.vx = b.vy = b.vr = 0;
      el.style.setProperty('--tx', '0deg'); el.style.setProperty('--ty', '0deg'); kick();
    });
    el.addEventListener('pointermove', function (e) {
      if (b.drag) {
        var t = performance.now(), dt = Math.max(1, (t - pt) / 16.7), dx = e.clientX - px, dy = e.clientY - py;
        b.x += dx; b.y += dy; b.vx = dx / dt; b.vy = dy / dt; b.rot += dx * 0.25; b.vr = dx * 0.25 / dt;
        px = e.clientX; py = e.clientY; pt = t; draw(b);
      } else if (!reduce) {
        var r = el.getBoundingClientRect();
        el.style.setProperty('--ty', (((e.clientX - r.left) / r.width - 0.5) * 20).toFixed(1) + 'deg');
        el.style.setProperty('--tx', (-((e.clientY - r.top) / r.height - 0.5) * 20).toFixed(1) + 'deg');
      }
    });
    function end() {
      if (!b.drag) return; b.drag = false; el.classList.remove('grab');
      if (reduce) { b.vx = b.vy = b.vr = 0; return; }
      var sp = Math.hypot(b.vx, b.vy), cap = 40; if (sp > cap) { b.vx *= cap / sp; b.vy *= cap / sp; }
      kick();
    }
    el.addEventListener('pointerup', end);
    el.addEventListener('pointercancel', end);
    el.addEventListener('pointerleave', function () { if (!b.drag) { el.style.setProperty('--tx', '0deg'); el.style.setProperty('--ty', '0deg'); } });
  });
  addEventListener('resize', function () { B.forEach(function (b) { var r = b.el.getBoundingClientRect(); b.ox = r.left + r.width / 2 - b.x; b.oy = r.top + r.height / 2 - b.y; }); kick(); });
})();
