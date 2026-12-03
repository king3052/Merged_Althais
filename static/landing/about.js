/* Our Story page (templates/about_v2.html): shapes drift with the pointer, story cards settle back as the next one covers them,
   and the "Run" buttons on the agents light up in turn. */
(function () {
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  // floating shapes follow the pointer a little, each by a different amount
  var blobs = [].slice.call(document.querySelectorAll('.ab-b'));
  if (blobs.length && !reduce) {
    window.addEventListener('pointermove', function (e) {
      var x = e.clientX / window.innerWidth - .5, y = e.clientY / window.innerHeight - .5;
      blobs.forEach(function (b, i) { var k = 10 + i * 6; b.style.setProperty('--px', (x * k).toFixed(1) + 'px'); b.style.setProperty('--py', (y * k).toFixed(1) + 'px'); });
    }, { passive: true });
  }

  // stacked story cards
  var cards = [].slice.call(document.querySelectorAll('.ab-card'));
  function depth() {
    if (window.innerWidth <= 900 || reduce) { cards.forEach(function (c) { c.style.transform = ''; }); return; }
    cards.forEach(function (c, i) {
      var next = cards[i + 1];
      if (!next) { c.style.transform = ''; return; }
      var gap = next.getBoundingClientRect().top - c.getBoundingClientRect().top;
      var k = Math.max(0, Math.min(1, 1 - (gap - 64) / 520));
      c.style.transform = 'scale(' + (1 - 0.04 * k).toFixed(4) + ')';
    });
  }
  window.addEventListener('scroll', function () { requestAnimationFrame(depth); }, { passive: true });
  window.addEventListener('resize', depth); depth();

  // agents take turns "running"
  var agents = [].slice.call(document.querySelectorAll('.ab-agent'));
  if (agents.length && !reduce) {
    var n = 0;
    setInterval(function () { agents.forEach(function (a, i) { a.classList.toggle('running', i === n % agents.length); }); n++; }, 1800);
  }
})();
