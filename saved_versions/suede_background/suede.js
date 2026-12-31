/* Brushable suede (homepage). Moving the pointer lays the nap over: strokes toward the light (up and to the left) turn
   darker, strokes away from it turn lighter, as on real suede. Marks stay where they were made on the page and slowly settle. */
(function () {
  var page = document.querySelector('.page.suede'); if (!page) return;
  var UP = [186, 132, 94, 78, 96], DOWN = [16, 7, 2, 112, 135]; // r, g, b, strength, limit
  var cv = document.createElement('canvas'), g = cv.getContext('2d'); if (!g) return;
  cv.className = 'nap'; cv.setAttribute('aria-hidden', 'true'); page.insertBefore(cv, page.firstChild);
  var CELL = 3, R = 46, cols = 0, rows = 0, vr = 0, nap = null, grain = null, img = null, last = null, raf = 0;
  function size() {
    var c = Math.ceil(innerWidth / CELL), r = Math.ceil(page.scrollHeight / CELL) + 2, v = Math.ceil(innerHeight / CELL) + 1;
    if (c === cols && r === rows && v === vr) return;
    var old = nap, oc = cols, or = rows; nap = new Float32Array(c * r);
    if (old && oc === c) nap.set(old.subarray(0, Math.min(or, r) * c));
    if (oc !== c) { grain = new Float32Array(c * 256); for (var i = 0; i < grain.length; i++) grain[i] = .78 + Math.random() * .44; }
    cols = c; rows = r; vr = v; cv.width = c; cv.height = v; img = g.createImageData(c, v); wake();
  }
  function stamp(x, y, target, force) {
    var cx = x / CELL, cy = y / CELL, q = R / CELL, x0 = Math.max(0, Math.floor(cx - q)), x1 = Math.min(cols - 1, Math.ceil(cx + q)), y0 = Math.max(0, Math.floor(cy - q)), y1 = Math.min(rows - 1, Math.ceil(cy + q));
    for (var j = y0; j <= y1; j++) for (var i = x0; i <= x1; i++) {
      var d = ((i - cx) * (i - cx) + (j - cy) * (j - cy)) / (q * q); if (d >= 1) continue;
      var k = j * cols + i, w = (1 - d) * (1 - d) * force; nap[k] += (target - nap[k]) * w;
    }
  }
  function move(e) {
    var p = e.touches ? e.touches[0] : e, top = page.getBoundingClientRect().top, x = p.clientX, y = p.clientY - top;
    if (last && e.timeStamp - last.t < 250) {
      var dx = x - last.x, dy = y - last.y, len = Math.hypot(dx, dy); if (len < 2) return;
      var t = Math.max(-1, Math.min(1, (dx * .75 + dy * .66) / len * 1.15)), n = Math.min(80, Math.ceil(len / 9));
      if (Math.abs(t) < .35) t = t < 0 ? -.35 : .35;   // even a sideways stroke leaves a trace
      for (var i = 1; i <= n; i++) stamp(last.x + dx * i / n, last.y + dy * i / n, t, .3);
      wake();
    }
    last = { x: x, y: y, t: e.timeStamp };
  }
  function draw() {
    raf = 0; var off = Math.round(-page.getBoundingClientRect().top / CELL), px = img.data, live = false;
    for (var j = 0; j < vr; j++) { var r = j + off; for (var i = 0; i < cols; i++) {
      var o = (j * cols + i) * 4, v = 0;
      if (r >= 0 && r < rows) { var k = r * cols + i; v = nap[k]; if (v) { if (Math.abs(v) < .008) v = nap[k] = 0; else { nap[k] = v * .9955; live = true; v *= grain[(r & 255) * cols + i]; } } }
      var c = v > 0 ? UP : DOWN; px[o] = c[0]; px[o + 1] = c[1]; px[o + 2] = c[2]; px[o + 3] = Math.min(c[4], Math.abs(v) * c[3]);
    } }
    g.putImageData(img, 0, 0); if (live) wake();
  }
  function wake() { if (!raf) raf = requestAnimationFrame(draw); }
  addEventListener('mousemove', move, { passive: true }); addEventListener('touchmove', move, { passive: true });
  addEventListener('touchend', function () { last = null; }, { passive: true });
  addEventListener('scroll', function () { last = null; wake(); }, { passive: true });
  if ('ResizeObserver' in window) new ResizeObserver(size).observe(page); addEventListener('resize', size);
  size();
})();
