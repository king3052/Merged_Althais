/* Explore and Resources pages (templates/site_v2.html): auto-advancing steps, the Value Loop, the ROI calculator. */
(function () {
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  // a group of items where one is "on"; it advances on its own every few seconds until someone clicks
  function cycle(items, onShow, ms) {
    var cur = 0, timer = 0, stopped = reduce, visible = false;
    function show(i) { cur = i; onShow(i); }
    function next() { clearTimeout(timer); if (stopped || !visible) return; timer = setTimeout(function () { show((cur + 1) % items.length); next(); }, ms); }
    items.forEach(function (el, i) {
      el.addEventListener('click', function () { stopped = true; clearTimeout(timer); show(i); });
    });
    return function (v) { visible = v; if (v) next(); else clearTimeout(timer); };
  }
  function whenVisible(el, fn) {
    if (!('IntersectionObserver' in window)) { fn(true); return; }
    new IntersectionObserver(function (es) { fn(es[0].isIntersecting); }, { threshold: 0.3 }).observe(el);
  }

  // numbered steps with a screenshot
  document.querySelectorAll('[data-steps]').forEach(function (root) {
    var btns = [].slice.call(root.querySelectorAll('.sv-step')), imgs = [].slice.call(root.querySelectorAll('.sv-shot img'));
    var MS = 6000; root.style.setProperty('--dur', MS / 1000 + 's');
    var vis = cycle(btns, function (i) {
      btns.forEach(function (b, j) { var on = i === j; b.classList.toggle('on', on); b.setAttribute('aria-pressed', on ? 'true' : 'false'); });
      imgs.forEach(function (im, j) { im.classList.toggle('on', i === j); });
    }, MS);
    btns.forEach(function (b) { b.addEventListener('click', function () { root.classList.add('paused'); }); });
    whenVisible(root, vis);
  });

  // the Value Loop: the ring's highlight travels to the active stage
  document.querySelectorAll('[data-loop]').forEach(function (root) {
    var stages = [].slice.call(root.querySelectorAll('.sv-stage')), nodes = [].slice.call(root.querySelectorAll('.sv-node')), run = root.querySelector('.sv-ring-run');
    var turns = 0, last = 0;
    var vis = cycle(stages, function (i) {
      if (i < last) turns++; last = i;                      // keep moving forward around the ring
      run.style.setProperty('--k', turns * 4 + i);
      stages.forEach(function (s, j) { s.classList.toggle('on', i === j); });
      nodes.forEach(function (n, j) { n.classList.toggle('on', i === j); });
    }, 3200);
    nodes.forEach(function (n, i) { n.addEventListener('click', function () { stages[i].click(); }); });
    whenVisible(root, vis);
  });

  // ROI calculator (same formula as the previous page)
  var calc = document.getElementById('roi');
  if (calc) {
    var $ = function (id) { return document.getElementById(id); };
    var money = function (n) { return '$' + Math.round(n).toLocaleString('en-US'); };
    var fmt = { claims: function (v) { return Number(v).toLocaleString('en-US'); }, value: money, denial: function (v) { return v + '%'; }, lost: function (v) { return v + '%'; },
                hours: function (v) { return v + ' hrs'; }, rate: function (v) { return money(v) + '/hr'; }, cut: function (v) { return v + '%'; } };
    var update = function () {
      var v = {}; for (var k in fmt) { v[k] = Number($('r-' + k).value); $('o-' + k).textContent = fmt[k]($('r-' + k).value); }
      var denied = v.claims * 12 * v.value * (v.denial / 100) * (v.lost / 100), time = v.hours * 52 * v.rate;
      $('res-cost').textContent = money(denied + time); $('res-denied').textContent = money(denied); $('res-time').textContent = money(time);
      $('res-cut-pct').textContent = v.cut + '%'; $('res-keep').textContent = money((denied + time) * v.cut / 100);
      $('res-hours').textContent = (Math.round(v.hours * v.cut / 10) / 10).toLocaleString('en-US');
    };
    calc.querySelectorAll('input').forEach(function (i) { i.addEventListener('input', update); });
    update();
  }
})();

/* resource library: topic filters */
(function () {
  document.querySelectorAll('[data-arts]').forEach(function (root) {
    var btns = [].slice.call(root.querySelectorAll('.sv-filter')), arts = [].slice.call(root.querySelectorAll('.sv-art'));
    btns.forEach(function (b) {
      b.addEventListener('click', function () {
        var c = b.getAttribute('data-cat');
        btns.forEach(function (x) { var on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-pressed', on ? 'true' : 'false'); });
        arts.forEach(function (a) { a.hidden = c !== 'all' && a.getAttribute('data-cat') !== c; });
      });
    });
  });
})();
