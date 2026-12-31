/* Suede homepage: the "Intelligence built around your business" band. Fine bronze and brown strands on cream gather, fold and open
   again like a length of silk. Every frame is drawn fresh, so nothing builds up or muddies over time.
   Runs only while on screen; one still frame for prefers-reduced-motion. */
(function () {
  var cv = document.querySelector('.page.suede [data-ref="flow"]'); if (!cv) return;
  var g = cv.getContext('2d'); if (!g) return;
  var still = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  var W = 0, H = 0, inks = [], raf = 0, t0 = performance.now(), N = 120;
  var LOW = [196, 150, 108], HIGH = [92, 52, 26];
  function size() {
    var b = cv.getBoundingClientRect(), d = Math.min(window.devicePixelRatio || 1, 2);
    if (!b.width || !b.height) return;
    W = b.width; H = b.height; cv.width = Math.round(W * d); cv.height = Math.round(H * d); g.setTransform(d, 0, 0, d, 0, 0);
    var narrow = W < 900; inks = [];
    for (var i = 0; i < N; i++) {
      var k = Math.pow(Math.sin(Math.PI * i / (N - 1)), 2), c = LOW.map(function (v, j) { return Math.round(v + (HIGH[j] - v) * k); }).join(',');
      var a = (.2 + .5 * k) * (narrow ? .8 : 1), q = g.createLinearGradient(0, 0, W, 0);
      q.addColorStop(narrow ? 0 : .4, 'rgba(' + c + ',0)'); q.addColorStop(narrow ? .45 : .7, 'rgba(' + c + ',' + (a * .75).toFixed(3) + ')'); q.addColorStop(1, 'rgba(' + c + ',' + a.toFixed(3) + ')');
      inks.push(q);
    }
  }
  function draw(now) {
    if (!W) return;
    var t = still ? 9 : (now - t0) / 1000 + 9, from = W < 900 ? 0 : W * .38, step = Math.max(8, W / 150);
    g.clearRect(0, 0, W, H); g.lineWidth = .9;
    for (var i = 0; i < N; i++) {
      var u = i / (N - 1) - .5; g.beginPath();
      for (var x = from; x <= W + step; x += step) {
        var p = x / W;
        var mid = H * ((W < 900 ? .17 : .5) + (W < 900 ? .035 : .11) * Math.sin(p * 4.2 - t * .16) + .05 * Math.sin(p * 9 + t * .11));
        var fold = Math.cos(p * 5.4 - t * .13 + u * 1.5), open = H * (W < 900 ? .24 : 1.15) * (.8 + .22 * Math.sin(p * 3.1 + t * .09));
        var y = mid + u * open * fold + H * (W < 900 ? .02 : .05) * Math.sin(u * 7 + p * 6 + t * .2);
        x === from ? g.moveTo(x, y) : g.lineTo(x, y);
      }
      g.strokeStyle = inks[i]; g.stroke();
    }
  }
  function loop(now) { draw(now); raf = requestAnimationFrame(loop); }
  function on(v) { cancelAnimationFrame(raf); raf = 0; if (v && !still) raf = requestAnimationFrame(loop); }
  size(); draw(t0);
  if ('ResizeObserver' in window) new ResizeObserver(function () { size(); draw(performance.now()); }).observe(cv);
  if ('IntersectionObserver' in window) new IntersectionObserver(function (e) { on(e[e.length - 1].isIntersecting); }).observe(cv); else on(true);
})();
