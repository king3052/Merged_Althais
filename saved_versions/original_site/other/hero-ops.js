/* Home hero: the Operational Intelligence dashboard preview comes alive.
   New activity (problems discovered, agents generated, workflows resolved) slides into the feed,
   the counters tick, and running workflows fill up and complete. All data is illustrative. */
(function () {
  var feed = document.querySelector('[data-op-feed]');
  if (!feed) return;
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduce) return;
  var EVENTS = [
    ['found', 'Inefficiency discovered', 'Prior auth status checked by phone, 3x a day', 'Discovered'],
    ['opt', 'Agent deployed: Auth follow-up', 'Now tracking payer responses automatically', 'Executing'],
    ['agent', 'Agent generated: Auth follow-up', 'Specialist split off to track payer responses', 'New agent'],
    ['ok', 'Prior authorization approved', 'Payer response logged to the patient record', 'Resolved'],
    ['opt', 'Eligibility workflow optimized', 'Skips re-checks for coverage verified this week', 'Optimized'],
    ['found', 'Inefficiency discovered', 'Same insurance details typed into two systems', 'Discovered'],
    ['agent', 'Agent generated: Data sync', 'Keeps EMR and billing records in step', 'New agent'],
    ['ok', 'Claim batch checked', '24 claims passed payer rules before sending', 'Resolved'],
    ['ok', 'Referral notes received', '5 missing notes requested and attached', 'Resolved'],
  ];
  var i = 0, ineff = 3, agents = 8, disc = 3;
  var elIneff = document.querySelector('[data-op-ineff]'), elAgents = document.querySelector('[data-op-agents]');
  var elDisc = document.querySelector('[data-op-disc]'), side = document.querySelector('[data-op-sideagent]');
  function bump(el, v) { if (!el) return; el.textContent = v; el.classList.remove('bump'); void el.offsetWidth; el.classList.add('bump'); }
  function li(e) {
    var n = document.createElement('li'); n.className = e[0] + ' enter';
    n.innerHTML = '<span class="op-ic"></span><span class="op-tx"><b></b><small></small></span><span class="op-tag"></span><time>now</time>';
    n.querySelector('b').textContent = e[1]; n.querySelector('small').textContent = e[2]; n.querySelector('.op-tag').textContent = e[3];
    return n;
  }
  function age() {   // older rows read 2m, 5m, 9m... like a real feed
    var mins = [0, 3, 7, 12, 18];
    [].slice.call(feed.children).forEach(function (r, k) { var t = r.querySelector('time'); if (t) t.textContent = k ? mins[k] + 'm' : 'now'; });
  }
  function step() {
    var e = EVENTS[i++ % EVENTS.length];
    feed.insertBefore(li(e), feed.firstChild);
    while (feed.children.length > 3) feed.removeChild(feed.lastChild);
    age();
    if (e[0] === 'found') { ineff = ineff >= 6 ? 3 : ineff + 1; disc = ineff; bump(elIneff, ineff); bump(elDisc, disc); }
    if (e[0] === 'agent') { agents = agents >= 11 ? 8 : agents + 1; bump(elAgents, agents); if (side) { side.classList.remove('flash'); void side.offsetWidth; side.classList.add('flash'); } }
  }
  // running workflows fill up, complete, then start their next run
  var bars = [].slice.call(document.querySelectorAll('.op-wf')).map(function (row) {
    var bar = row.querySelector('.op-bar i'), em = row.querySelector('em');
    return { bar: bar, em: em, p: parseInt(bar.style.getPropertyValue('--w'), 10) || 0, hold: 0 };
  });
  function tickBars() {
    bars.forEach(function (b) {
      if (b.p >= 100) {
        if (++b.hold > 3) { b.p = 8; b.hold = 0; b.bar.classList.add('run'); }
      } else b.p = Math.min(100, b.p + 4 + Math.random() * 9);
      b.bar.style.setProperty('--w', b.p + '%');
      if (b.p >= 100) { b.em.textContent = 'Done'; b.em.classList.add('done'); b.bar.classList.remove('run'); }
      else { b.em.textContent = Math.round(b.p) + '%'; b.em.classList.remove('done'); }
    });
  }
  // autonomous workflows move through their states on their own (a person approves where required)
  var LABEL = { gen: 'Generating agent', exec: 'Executing', opt: 'Optimized', appr: 'Needs approval' };
  var flows = [].slice.call(document.querySelectorAll('[data-op-cycle]')).map(function (row, k) {
    return { el: row.querySelector('.op-st'), seq: row.getAttribute('data-op-cycle').split(','), i: 0, wait: k };
  });
  var appr = document.querySelector('[data-op-appr]');
  function tickFlows() {
    flows.forEach(function (f) {
      if (f.wait-- > 0) return;
      f.i = (f.i + 1) % f.seq.length; f.wait = 1 + Math.floor(Math.random() * 2);
      var st = f.seq[f.i];
      f.el.className = 'op-st ' + st + ' swap'; f.el.querySelector('b').textContent = LABEL[st];
    });
    if (appr) appr.textContent = flows.filter(function (f) { return f.seq[f.i] === 'appr'; }).length;
  }
  var timers = [];
  function start() { if (timers.length) return; timers.push(setInterval(step, 3400), setInterval(tickBars, 1300), setInterval(tickFlows, 2200)); }
  function stop() { timers.forEach(clearInterval); timers = []; }
  if ('IntersectionObserver' in window) new IntersectionObserver(function (es) { es[0].isIntersecting ? start() : stop(); }).observe(feed);
  else start();
})();
