/* Althais product pages (templates/product_v2.html): scroll reveals, stacked-card depth, typed prompts, team tabs. */
(function () {
  var root = document.querySelector('.pp');
  if (!root) return;
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  document.documentElement.classList.add('js-pp');

  // fade sections up as they scroll into view
  var rv = root.querySelectorAll('.rv');
  if ('IntersectionObserver' in window && !reduce) {
    var io = new IntersectionObserver(function (es) {
      es.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); } });
    }, { threshold: 0.15 });
    rv.forEach(function (el, i) { el.style.transitionDelay = (i % 4) * 60 + 'ms'; io.observe(el); });
  } else rv.forEach(function (el) { el.classList.add('in'); });

  // stacked cards: as the next card slides over, the one beneath settles back slightly
  var cards = [].slice.call(root.querySelectorAll('.pp-card'));
  function depth() {
    if (window.innerWidth <= 900 || reduce) { cards.forEach(function (c) { c.style.transform = ''; c.style.filter = ''; }); return; }
    cards.forEach(function (c, i) {
      var next = cards[i + 1];
      if (!next) { c.style.transform = ''; c.style.filter = ''; return; }
      var gap = next.getBoundingClientRect().top - c.getBoundingClientRect().top;   // shrinks as the next card covers this one
      var k = Math.max(0, Math.min(1, 1 - (gap - 56) / 500));
      c.style.transform = 'scale(' + (1 - 0.05 * k).toFixed(4) + ')';
      c.style.filter = 'brightness(' + (1 - 0.25 * k).toFixed(3) + ')';
    });
  }
  window.addEventListener('scroll', function () { requestAnimationFrame(depth); }, { passive: true });
  window.addEventListener('resize', depth); depth();

  // typed prompts: each types itself out when it comes into view, then repeats every so often
  root.querySelectorAll('.mk-type').forEach(function (el) {
    var text = el.getAttribute('data-text') || el.textContent;
    if (reduce || !('IntersectionObserver' in window)) return;
    el.textContent = '';
    var timer = 0, running = false;
    function type() {
      if (running) return; running = true;
      var i = 0; el.textContent = '';
      (function step() {
        el.textContent = text.slice(0, ++i);
        if (i < text.length) timer = setTimeout(step, 38 + Math.random() * 40);
        else timer = setTimeout(function () { running = false; type(); }, 4200);
      })();
    }
    new IntersectionObserver(function (es) {
      if (es[0].isIntersecting) type(); else { clearTimeout(timer); running = false; }
    }, { threshold: 0.4 }).observe(el);
  });

  // "Put AI to work" tabs: click or arrow keys switch the team
  var pills = [].slice.call(root.querySelectorAll('.pp-pill')), panels = [].slice.call(root.querySelectorAll('.pp-panel'));
  function show(i) {
    pills.forEach(function (p, j) { var on = i === j; p.classList.toggle('on', on); p.setAttribute('aria-selected', on ? 'true' : 'false'); p.tabIndex = on ? 0 : -1; });
    panels.forEach(function (p, j) { var on = i === j; p.hidden = !on; p.classList.toggle('on', on); });
  }
  pills.forEach(function (p, i) {
    p.tabIndex = i === 0 ? 0 : -1;
    p.addEventListener('click', function () { show(i); });
    p.addEventListener('keydown', function (e) {
      var d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
      if (!d) return; e.preventDefault();
      var n = (i + d + pills.length) % pills.length; show(n); pills[n].focus();
    });
  });
})();
