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
      // the new card slides up from below and lands on top of the current one, which settles back and then hides
      var cur = root.querySelector('.ind-chat:not([hidden]):not(.under)'), next = root.querySelector('.ind-chat[data-ind="' + k + '"]');
      if (!next || next === cur) return;
      chats.forEach(function (c) { if (c !== cur && c !== next) { c.hidden = true; c.classList.remove('under', 'enter'); } });
      if (cur) cur.classList.add('under');
      next.classList.remove('under'); next.hidden = false;
      next.classList.remove('enter'); void next.offsetWidth; next.classList.add('enter');
      clearTimeout(root._swap);
      root._swap = setTimeout(function () {
        if (cur && cur !== next) { cur.hidden = true; cur.classList.remove('under'); }
        next.classList.remove('enter');
      }, 750);
    });
  });
})();

/* "Recovered revenue" pilot chart: crosshair snaps to the nearest month; month one is measured, the rest projected */
(function () {
  var chart = document.querySelector('[data-chart="pilot"]');
  if (!chart) return;
  var svg = chart.querySelector('svg'), hit = chart.querySelector('.hit'), xh = chart.querySelector('.xh'), xd = chart.querySelector('.xd'), tip = chart.querySelector('.vw-tip');
  var W = 460, H = 190, L = 40, R = 14, T = 12, B = 26;
  hit.addEventListener('mousemove', function (e) {
    var box = svg.getBoundingClientRect(), sx = (e.clientX - box.left) * W / box.width;
    var i = Math.max(0, Math.min(11, Math.round((sx - L) / ((W - L - R) / 11))));
    var x = L + (W - L - R) * i / 11, v = 2500 * (i + 1), y = T + (H - T - B) * (1 - v / 30000);
    xh.setAttribute('x1', x); xh.setAttribute('x2', x); xd.setAttribute('cx', x); xd.setAttribute('cy', y);
    tip.innerHTML = '<b>Month ' + (i + 1) + (i ? ' (projected)' : ' (measured)') + '</b><br>$' + v.toLocaleString('en-US') + ' recovered to date';
    tip.style.left = (x * box.width / W) + 'px'; tip.style.top = (y * box.height / H - 10) + 'px';
    chart.classList.add('hov'); tip.classList.add('on');
  });
  hit.addEventListener('mouseleave', function () { chart.classList.remove('hov'); tip.classList.remove('on'); });

  // each time the tab opens (and the first time it scrolls into view): the line draws in and the numbers count up
  var card = chart.closest('.ind-chat'), clip = chart.querySelector('.pl-clip');
  var nums = card.querySelectorAll('[data-to]');
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  function play() {
    if (reduce) return;
    var t0 = performance.now();
    (function f(t) {
      var k = Math.min(1, (t - t0) / 1300), e = 1 - Math.pow(1 - k, 3);
      clip.setAttribute('width', (L + (W - L) * e).toFixed(1));
      nums.forEach(function (n) {
        var to = +n.getAttribute('data-to'), ke = Math.min(1, e * 1.25);
        n.textContent = (n.getAttribute('data-pre') || '') + Math.round(to * ke).toLocaleString('en-US');
      });
      if (k < 1) requestAnimationFrame(f);
    })(t0);
  }
  new MutationObserver(function () { if (!card.hidden) play(); }).observe(card, { attributes: true, attributeFilter: ['hidden'] });
  if ('IntersectionObserver' in window) {
    var seen = false;
    new IntersectionObserver(function (es) { if (es[0].isIntersecting && !seen && !card.hidden) { seen = true; play(); } }, { threshold: 0.4 }).observe(card);
  }
})();

/* "Fewer denials" chart: crosshair tooltip per month, line draws in and the rate counts down when the tab opens */
(function () {
  var chart = document.querySelector('[data-chart="denials"]');
  if (!chart) return;
  var vals = JSON.parse(chart.getAttribute('data-vals')), labels = JSON.parse(chart.getAttribute('data-labels'));
  var svg = chart.querySelector('svg'), hit = chart.querySelector('.hit'), xh = chart.querySelector('.xh'), xd = chart.querySelector('.xd'), tip = chart.querySelector('.vw-tip');
  var W = 460, H = 200, L = 36, R = 14, T = 16, B = 26, n = vals.length;
  var X = function (i) { return L + (W - L - R) * i / (n - 1); }, Y = function (v) { return T + (H - T - B) * (1 - v / 14); };
  hit.addEventListener('mousemove', function (e) {
    var box = svg.getBoundingClientRect(), sx = (e.clientX - box.left) * W / box.width;
    var i = Math.max(0, Math.min(n - 1, Math.round((sx - L) / ((W - L - R) / (n - 1)))));
    var x = X(i), y = Y(vals[i]);
    xh.setAttribute('x1', x); xh.setAttribute('x2', x); xd.setAttribute('cx', x); xd.setAttribute('cy', y);
    xd.style.fill = i < 3 ? '#A3ABB0' : '#2F7D8E';
    var name = labels[i] === 'Live' ? 'Go-live month' : (i < 3 ? (3 - i) + ' month' + (3 - i > 1 ? 's' : '') + ' before' : 'Month ' + (i - 3) + ' with Althais');
    tip.innerHTML = '<b>' + name + '</b><br>' + vals[i].toFixed(1) + '% of claims denied';
    tip.style.left = (x * box.width / W) + 'px'; tip.style.top = (y * box.height / H - 10) + 'px';
    chart.classList.add('hov'); tip.classList.add('on');
  });
  hit.addEventListener('mouseleave', function () { chart.classList.remove('hov'); tip.classList.remove('on'); xd.style.fill = ''; });
  var card = chart.closest('.ind-chat'), clip = chart.querySelector('.pl-clip'), to = card.querySelector('.dn-to');
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  function play() {
    if (reduce) return;
    var t0 = performance.now();
    (function f(t) {
      var k = Math.min(1, (t - t0) / 1400), e = 1 - Math.pow(1 - k, 3);
      clip.setAttribute('width', (L + (W - L) * e).toFixed(1));
      to.textContent = (11 - (11 - 3.9) * e).toFixed(1) + '%';
      if (k < 1) requestAnimationFrame(f);
    })(t0);
  }
  new MutationObserver(function () { if (!card.hidden) play(); }).observe(card, { attributes: true, attributeFilter: ['hidden'] });
})();

/* "Lower billing costs": bar tooltips, and the cost per claim counts down from $8.30 when the tab opens */
(function () {
  var bars = document.querySelector('[data-chart="cost"]');
  if (!bars) return;
  var tip = bars.querySelector('.vw-tip'), card = bars.closest('.ind-chat'), num = card.querySelector('.cs-num');
  bars.addEventListener('mouseover', function (e) {
    var b = e.target.closest('.cs-bar'); if (!b) return;
    var cb = bars.getBoundingClientRect(), bb = b.getBoundingClientRect();
    tip.textContent = b.getAttribute('data-tip');
    tip.style.left = (bb.left - cb.left + bb.width / 2) + 'px'; tip.style.top = (bb.top - cb.top - 6) + 'px';
    tip.classList.add('on');
  });
  bars.addEventListener('mouseleave', function () { tip.classList.remove('on'); });
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  new MutationObserver(function () {
    if (card.hidden || reduce) return;
    var t0 = performance.now();
    (function f(t) {
      var k = Math.min(1, (t - t0) / 1100), e = 1 - Math.pow(1 - k, 3);
      num.textContent = '$' + (8.3 - (8.3 - 2.4) * e).toFixed(2);
      if (k < 1) requestAnimationFrame(f);
    })(t0);
  }).observe(card, { attributes: true, attributeFilter: ['hidden'] });
})();

/* "Faster payment": stage tooltips on the timeline bars, and the day count drops from 32 when the tab opens */
(function () {
  var tl = document.querySelector('[data-chart="timeline"]');
  if (!tl) return;
  var tip = tl.querySelector('.vw-tip'), card = tl.closest('.ind-chat'), num = card.querySelector('.tl-num');
  tl.addEventListener('mouseover', function (e) {
    var g = e.target.closest('.tl-seg'); if (!g) return;
    var cb = tl.getBoundingClientRect(), bb = g.getBoundingClientRect();
    tip.textContent = g.getAttribute('data-tip');
    tip.style.left = (bb.left - cb.left + bb.width / 2) + 'px'; tip.style.top = (bb.top - cb.top - 6) + 'px';
    tip.classList.add('on');
  });
  tl.addEventListener('mouseleave', function () { tip.classList.remove('on'); });
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  new MutationObserver(function () {
    if (card.hidden || reduce) return;
    var t0 = performance.now();
    (function f(t) {
      var k = Math.min(1, (t - t0) / 1100), e = 1 - Math.pow(1 - k, 3);
      num.textContent = Math.round(32 - 18 * e) + ' days';
      if (k < 1) requestAnimationFrame(f);
    })(t0);
  }).observe(card, { attributes: true, attributeFilter: ['hidden'] });
})();

/* testimonials carousel: arrows step one card at a time; swiping and trackpad scrolling work natively */
(function () {
  var row = document.querySelector('#stories .stories');
  if (!row) return;
  var btns = document.querySelectorAll('#stories .st-btn');
  function step() { var c = row.querySelector('.story'); return c ? c.getBoundingClientRect().width + 24 : row.clientWidth; }
  function update() {
    var max = row.scrollWidth - row.clientWidth - 2;
    btns[0].disabled = row.scrollLeft <= 2; btns[1].disabled = row.scrollLeft >= max;
  }
  btns.forEach(function (b) { b.addEventListener('click', function () { row.scrollBy({ left: step() * +b.getAttribute('data-dir'), behavior: 'smooth' }); }); });
  row.addEventListener('scroll', update, { passive: true });
  window.addEventListener('resize', update);
  update();
})();
