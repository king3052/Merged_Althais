/* Althais landing page: the rotating dot globe on the "Althais models" card (templates/landing.html, data-ref="globe").
   - About 2,000 dots on a sphere, lit from the upper left; front dots are larger and brighter.
   - A small network of nodes on the surface, joined by thin lines that light pulses travel along.
   - Runs only while the card is on screen; draws a single still frame for prefers-reduced-motion. */
(function () {
  var canvas = document.querySelector('[data-ref="globe"]');
  if (!canvas || !canvas.getContext) return;
  var ctx = canvas.getContext('2d');
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  // Same placement as the halo in card-sphere-bg.svg (viewBox 1440 x 600, centre 800,305, radius 255)
  var CX = 800 / 1440, CY = 305 / 600, RR = 255 / 600;
  var TILT = 0.42, SPEED = 0.07; // radians per second, about one turn every 90 seconds

  var N = 2000, pts = [], ga = Math.PI * (3 - Math.sqrt(5));
  for (var i = 0; i < N; i++) {
    var y = 1 - 2 * (i + 0.5) / N, r = Math.sqrt(1 - y * y), t = ga * i;
    pts.push([Math.cos(t) * r, y, Math.sin(t) * r]);
  }

  // network: nodes spread over the sphere, each joined to its two nearest neighbours
  var rnd = (function (s) { return function () { s = (s * 16807) % 2147483647; return s / 2147483647; }; })(42);
  var nodes = [];
  while (nodes.length < 26) {
    var c = pts[Math.floor(rnd() * N)], ok = true;
    for (var k = 0; k < nodes.length; k++) {
      var d = nodes[k], dd = (c[0] - d[0]) * (c[0] - d[0]) + (c[1] - d[1]) * (c[1] - d[1]) + (c[2] - d[2]) * (c[2] - d[2]);
      if (dd < 0.12) { ok = false; break; }
    }
    if (ok) nodes.push(c);
  }
  var edges = [], seen = {};
  nodes.forEach(function (a, ia) {
    nodes.map(function (b, ib) { return [ib, (a[0] - b[0]) * (a[0] - b[0]) + (a[1] - b[1]) * (a[1] - b[1]) + (a[2] - b[2]) * (a[2] - b[2])]; })
      .sort(function (p, q) { return p[1] - q[1]; }).slice(1, 3)
      .forEach(function (p) {
        var key = Math.min(ia, p[0]) + '-' + Math.max(ia, p[0]);
        if (!seen[key]) { seen[key] = 1; edges.push([ia, p[0], rnd(), 0.18 + rnd() * 0.22]); }
      });
  });

  var L = [-0.55, 0.6, 0.58], ln = Math.hypot(L[0], L[1], L[2]); L = L.map(function (v) { return v / ln; });
  var W = 0, H = 0, dpr = 1, cx = 0, cy = 0, R = 0;

  function size() {
    var box = canvas.getBoundingClientRect();
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    W = box.width; H = box.height;
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    // match object-fit:cover on the 1440x600 backdrop
    var s = Math.max(W / 1440, H / 600), ox = (W - 1440 * s) / 2, oy = (H - 600 * s) / 2;
    cx = ox + 1440 * s * CX; cy = oy + 600 * s * CY; R = 600 * s * RR;
  }

  function project(p, a) {
    var ca = Math.cos(a), sa = Math.sin(a);
    var x = p[0] * ca + p[2] * sa, z = -p[0] * sa + p[2] * ca, y = p[1];
    var ct = Math.cos(TILT), st = Math.sin(TILT);
    return [x, y * ct - z * st, y * st + z * ct];
  }

  function draw(time) {
    var a = (time / 1000) * SPEED + 0.6;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);

    // rim light and dark body
    var g = ctx.createRadialGradient(cx, cy, R * 0.9, cx, cy, R * 1.12);
    g.addColorStop(0, 'rgba(255,255,255,0)'); g.addColorStop(0.45, 'rgba(255,255,255,0.10)'); g.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(cx, cy, R * 1.12, 0, 7); ctx.fill();
    var b = ctx.createRadialGradient(cx - R * 0.35, cy - R * 0.4, 0, cx, cy, R);
    b.addColorStop(0, '#262626'); b.addColorStop(0.7, '#0a0a0a'); b.addColorStop(1, '#050505');
    ctx.fillStyle = b; ctx.beginPath(); ctx.arc(cx, cy, R, 0, 7); ctx.fill();
    ctx.strokeStyle = 'rgba(255,255,255,0.16)'; ctx.lineWidth = 1; ctx.stroke();

    // dots
    for (var i = 0; i < N; i++) {
      var p = project(pts[i], a), d = (p[2] + 1) / 2;
      var lit = Math.max(0, p[0] * L[0] + p[1] * L[1] + p[2] * L[2]);
      var rim = Math.pow(1 - Math.abs(p[2]), 3);
      var op = Math.min(1, 0.04 + 0.5 * d * d + 0.45 * lit * d + 0.3 * rim * d);
      var g2 = Math.round(150 + 105 * Math.min(1, lit + 0.3 * d));
      ctx.fillStyle = 'rgba(' + g2 + ',' + g2 + ',' + g2 + ',' + op.toFixed(3) + ')';
      var rad = 0.45 + 0.95 * d;
      ctx.fillRect(cx + p[0] * R - rad, cy - p[1] * R - rad, rad * 2, rad * 2);
    }

    // network: lines and travelling pulses on the front half
    var P = nodes.map(function (n) { return project(n, a); });
    ctx.lineWidth = 0.8;
    edges.forEach(function (e) {
      var p1 = P[e[0]], p2 = P[e[1]];
      var vis = Math.min(p1[2], p2[2]);
      if (vis < -0.1) return;
      var al = Math.min(1, (vis + 0.1) * 1.6);
      var x1 = cx + p1[0] * R, y1 = cy - p1[1] * R, x2 = cx + p2[0] * R, y2 = cy - p2[1] * R;
      ctx.strokeStyle = 'rgba(255,255,255,' + (0.22 * al).toFixed(3) + ')';
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      var f = ((time / 1000) * e[3] + e[2]) % 1;
      var px = x1 + (x2 - x1) * f, py = y1 + (y2 - y1) * f;
      var pg = ctx.createRadialGradient(px, py, 0, px, py, 7);
      pg.addColorStop(0, 'rgba(255,255,255,' + (0.9 * al).toFixed(3) + ')'); pg.addColorStop(1, 'rgba(255,255,255,0)');
      ctx.fillStyle = pg; ctx.beginPath(); ctx.arc(px, py, 7, 0, 7); ctx.fill();
    });
    P.forEach(function (p) {
      if (p[2] < -0.05) return;
      var al = Math.min(1, (p[2] + 0.05) * 1.8), x = cx + p[0] * R, y = cy - p[1] * R;
      var ng = ctx.createRadialGradient(x, y, 0, x, y, 9);
      ng.addColorStop(0, 'rgba(255,255,255,' + (0.35 * al).toFixed(3) + ')'); ng.addColorStop(1, 'rgba(255,255,255,0)');
      ctx.fillStyle = ng; ctx.beginPath(); ctx.arc(x, y, 9, 0, 7); ctx.fill();
      ctx.fillStyle = 'rgba(255,255,255,' + al.toFixed(3) + ')';
      ctx.beginPath(); ctx.arc(x, y, 2.1, 0, 7); ctx.fill();
    });
  }

  var running = false, raf = 0;
  function loop(t) { draw(t); if (running) raf = requestAnimationFrame(loop); }
  function start() { if (running || reduce) return; running = true; raf = requestAnimationFrame(loop); }
  function stop() { running = false; cancelAnimationFrame(raf); }

  size(); draw(0);
  window.addEventListener('resize', function () { size(); draw(performance.now()); });
  if (reduce) return;
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(function (es) { es[0].isIntersecting ? start() : stop(); }).observe(canvas);
  } else start();
})();
