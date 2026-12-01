/* Althais landing page (templates/landing.html).
   - Hero: drifting square-grid ribbons drawn on a canvas; squares near the cursor flicker teal, black and a little coral.
   - Scroll: the page turns dark grey once "Trusted by industry leaders" reaches mid-screen, and back to cream once
     half of the last product card has left the screen.
   - Product cards stack as you scroll; the covered card stays put, dims slightly, and its label slides up into its tab.
   - The first card's claim animation is driven by the --t custom property (0-15 seconds, looping). */
(function () {
  var ref = function (name) { return document.querySelector('[data-ref="' + name + '"]'); };
  var page = document.querySelector('.page');
  var canvas = ref('canvas'), hero = ref('hero'), trusted = ref('trusted'), proc = ref('proc');
  var cards = [ref('card0'), ref('card1'), ref('card2')];
  if (!page || !canvas || !hero) return;

  var reduce = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  var ACCENT_RGB = '50,101,116';
  var CELL = 8;
  var t0 = performance.now();
  var ctx = null, W = 0, H = 0, cols = 0, rows = 0;
  var jit, life, tone, vis;
  var mouse = null, moved = 0, dark = false;

  function setup() {
    var w = canvas.offsetWidth, h = canvas.offsetHeight;
    if (!w || !h) return false;
    if (w === W && h === H) return true;
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    W = w; H = h;
    cols = Math.ceil(w / CELL); rows = Math.ceil(h / CELL);
    var n = cols * rows;
    jit = new Float32Array(n); life = new Float32Array(n); tone = new Uint8Array(n); vis = new Uint8Array(n);
    for (var i = 0; i < n; i++) jit[i] = Math.random();
    return true;
  }

  function ignite(count) {
    if (!mouse || !life) return;
    var R = CELL * 9;
    for (var k = 0, tries = 0; k < count && tries < count * 6; tries++) {
      var ang = Math.random() * Math.PI * 2, rad = Math.sqrt(Math.random()) * R;
      var q = Math.floor((mouse.x + Math.cos(ang) * rad) / CELL), r = Math.floor((mouse.y + Math.sin(ang) * rad) / CELL);
      if (q < 0 || r < 0 || q >= cols || r >= rows) continue;
      var i = r * cols + q;
      if (!vis[i]) continue;
      k++;
      life[i] = 0.45 + Math.random() * 0.55;
      var roll = Math.random();
      tone[i] = roll < 0.1 ? 2 : roll < 0.28 ? 1 : 0;
    }
  }

  function updateTheme() {
    if (!trusted) return;
    var vh = window.innerHeight || 0;
    var next = vh > 0 && trusted.getBoundingClientRect().top < vh * 0.5;
    var last = cards[2];
    if (next && last) {
      var r = last.getBoundingClientRect();
      if (r.top + r.height * 0.5 < 0) next = false;
    }
    if (next !== dark) {
      dark = next;
      page.classList.toggle('dark', dark);
    }
  }

  function updateCards(now) {
    var clock = cards[0] || proc; // the card holds the clock so the floating notes outside the window animate too
    if (clock) clock.style.setProperty('--t', reduce ? '13.6' : (((now - t0) / 1000) % 15).toFixed(2));
    for (var i = 0; i < cards.length - 1; i++) {
      var a = cards[i], b = cards[i + 1];
      if (!a || !b) continue;
      var ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
      var ov = 24; // cards start overlapping by this much (margin-top:-24px in landing.html)
      var p = Math.min(1, Math.max(0, (ra.top + ra.height - rb.top - ov) / (ra.height - ov)));
      a.style.filter = p ? 'brightness(' + (1 - 0.4 * p).toFixed(3) + ')' : '';
      // the label glides from its place above the headline up into the tab strip (21px from the top),
      // in step with the next card sliding in: it starts as that card starts to cover this one and lands as it settles
      var lbl = a.querySelector('.cardlabel');
      if (lbl) {
        var home = lbl.offsetTop, gap = rb.top - ra.top, full = ra.height - ov, tab = 56;
        var k = Math.min(1, Math.max(0, (full - gap) / (full - tab)));
        k = k * k * (3 - 2 * k); // ease in and out
        lbl.style.transform = k ? 'translateY(' + ((21 - home) * k).toFixed(1) + 'px)' : '';
      }
    }
  }

  function drawGrid(now) {
    if (!setup()) return;
    var heroBox = hero.getBoundingClientRect();
    if (heroBox.bottom < 0 || heroBox.top > (window.innerHeight || 0)) return; // off screen: skip drawing
    var t = reduce ? 4 : (now - t0) / 1000;
    ctx.clearRect(0, 0, W, H);
    var paths = [new Path2D(), new Path2D(), new Path2D(), new Path2D()];
    var k = (Math.PI * 2) / 820;
    for (var r = 0; r < rows; r++) {
      var y = r * CELL;
      for (var q = 0; q < cols; q++) {
        var x = q * CELL, i = r * cols + q;
        var u = x + y * 0.75, v = y - x * 0.75;
        var warp = 1.1 * Math.sin(v * 0.0042 + t * 0.23) + 0.55 * Math.sin(v * 0.011 - t * 0.37 + 1.3);
        var s = Math.sin(u * k - t * 0.3 + warp);
        var thr = 0.36 + (jit[i] - 0.5) * 0.34;
        vis[i] = s > thr ? 1 : 0;
        if (s > thr) {
          var al = (s - thr) / 0.24;
          paths[al > 0.75 ? 3 : al > 0.5 ? 2 : al > 0.25 ? 1 : 0].rect(x + 0.5, y + 0.5, CELL, CELL);
        }
      }
    }
    ctx.lineWidth = 1;
    var alphas = [0.04, 0.065, 0.09, 0.115];
    for (var b = 0; b < 4; b++) { ctx.strokeStyle = 'rgba(20,20,20,' + alphas[b] + ')'; ctx.stroke(paths[b]); }
    if (mouse) {
      ignite(Math.min(14, 1 + Math.round(moved / CELL)));
      moved = 0;
    }
    for (var j = 0; j < life.length; j++) {
      var L = life[j];
      if (L < 0.03 || !vis[j]) { if (L) life[j] = 0; continue; }
      var cq = j % cols, cr = (j - cq) / cols;
      ctx.fillStyle = (tone[j] === 2 ? 'rgba(170,170,166,' : tone[j] === 1 ? 'rgba(60,60,58,' : 'rgba(118,118,114,') + L.toFixed(2) + ')'; // grays only
      ctx.fillRect(cq * CELL + 1, cr * CELL + 1, CELL - 1, CELL - 1);
      life[j] = Math.random() < 0.03 ? 0 : L * 0.93;
    }
  }

  // The app window in the hero keeps its desktop layout and scales down to fit narrow screens, like a screenshot.
  var mockPanel = ref('panel'), mockWin = ref('win');
  function fitMock() {
    if (!mockPanel || !mockWin || !mockPanel.offsetWidth) return;
    // the window is 1085px wide at full size, fills 76% of the panel and runs off its bottom edge
    var s = Math.min(1, (mockPanel.offsetWidth * 0.76) / 1085);
    if (mockPanel.offsetWidth < 700) s = (mockPanel.offsetWidth * 0.92) / 1085;
    mockWin.style.transform = 'translateX(-50%) scale(' + s.toFixed(4) + ')';
    mockWin.style.top = Math.round(104 * s) + 'px';
    mockPanel.style.height = Math.round(Math.max(300, 600 * s)) + 'px';
  }
  fitMock();
  window.addEventListener('resize', fitMock);

  hero.addEventListener('mousemove', function (e) {
    var rect = canvas.getBoundingClientRect();
    var mx = e.clientX - rect.left, my = e.clientY - rect.top;
    if (mouse) moved += Math.hypot(mx - mouse.x, my - mouse.y);
    mouse = { x: mx, y: my };
  });
  hero.addEventListener('mouseleave', function () { mouse = null; });

  function loop(now) {
    // the page stays light the whole way down (no dark-mode switch on scroll)
    updateCards(now);
    drawGrid(now);
    requestAnimationFrame(loop);
  }
  requestAnimationFrame(loop);
})();

/* "Built for every care setting": clicking a setting opens it and shows its sample Althea answer */
(function () {
  var root = document.getElementById('industries');
  if (!root) return;
  var items = root.querySelectorAll('.ind-item'), chats = root.querySelectorAll('.ind-chat');
  items.forEach(function (it) {
    it.querySelector('.ind-t').addEventListener('click', function () {
      var k = it.getAttribute('data-ind');
      items.forEach(function (x) {
        var on = x === it;
        x.classList.toggle('on', on);
        x.querySelector('.ind-t').setAttribute('aria-expanded', on ? 'true' : 'false');
      });
      chats.forEach(function (c) { c.hidden = c.getAttribute('data-ind') !== k; });
    });
  });
})();
