/* The agent colony (How It Works): a pastel river of little Althais agents.
   They drift and bump into each other (squash and stretch). When a problem (a tangled knot) shows up, a few of them gather,
   merge into one big blob, stretch, split into small specialists, untangle it together, then cheer and rejoin the river.
   Click the river to give them a problem. Pauses when off screen; shows a still frame for reduced motion. */
(function () {
  var cv = document.querySelector('[data-colony]');
  if (!cv) return;
  var ctx = cv.getContext('2d');
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var W = 0, H = 0, DPR = 1, t = 0, last = 0, running = false, visible = false;
  var blobs = [], problems = [], pops = [], mouse = { x: -999, y: -999 }, solved = 0;
  var badge = document.querySelector('[data-colony-solved]');
  var warm = !!document.querySelector('.page.suede'); // brown and cream on the suede homepage
  var pick = function (cool, brown) { return warm ? brown : cool; };
  var INK = pick('#1F2540', '#2B1A10'), FRAME = pick('#3B4570', '#5A3A24');
  var FILLS = pick(['#BFD3F2', '#A9C1EC', '#CFC6F2', '#B9B1EC', '#D3E2F7', '#C6D9F0', '#D9D1F6'],
    ['#E3C4A0', '#CFA67C', '#EBD6BC', '#C1926A', '#F0E0CB', '#DDB58C', '#D8BFA3']);
  var TRIMS = ['glasses', 'sprout', 'band', 'antenna'];
  var rnd = function (a, b) { return a + Math.random() * (b - a); };
  var lerp = function (a, b, k) { return a + (b - a) * k; };

  function riverY(x, tt) { return H * 0.56 + Math.sin(x * 0.0045 + tt * 0.6) * H * 0.06 + Math.sin(x * 0.011 - tt * 0.9) * H * 0.025; }

  function makeBlob(x, opts) {
    opts = opts || {};
    var r = opts.r || rnd(20, 30) * sc();
    return {
      x: x, y: riverY(x, t) + rnd(-H * 0.12, H * 0.12), vx: 0, vy: 0, r: r, base: opts.base || r,
      fill: opts.fill || FILLS[(Math.random() * FILLS.length) | 0],
      speed: rnd(0.35, 0.8), lane: rnd(-H * 0.13, H * 0.13), phase: rnd(0, 6.28), wob: rnd(0.035, 0.07),
      eye: rnd(0.9, 1.2), blinkAt: rnd(1, 5), blink: 0, hopAt: rnd(3, 9), hop: 0,
      sx: 1, sy: 1, vsx: 0, vsy: 0,          // squash and stretch, on springs
      mood: 'happy', state: opts.state || 'drift', trim: opts.trim || null, target: null, life: 0, alpha: 1
    };
  }

  function sc() { return Math.max(0.62, Math.min(1, W / 900)); }   // smaller agents on small screens
  function want() { return Math.max(7, Math.min(14, Math.round(W / 90))); }

  function resize() {
    var r = cv.getBoundingClientRect();
    DPR = Math.min(window.devicePixelRatio || 1, 2); W = r.width; H = r.height;
    cv.width = Math.round(W * DPR); cv.height = Math.round(H * DPR); ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    while (blobs.filter(function (b) { return b.state === 'drift'; }).length < want()) blobs.push(makeBlob(rnd(-40, W)));
  }

  function addProblem(x, y) {
    if (problems.length > 2) return;
    problems.push({ x: x, y: y, state: 'waiting', t: 0, health: 1, crew: [], squad: [], spin: rnd(0, 6.28) });
  }

  // ---------- update ----------
  function update(dt) {
    t += dt;
    // a new problem every so often, ahead of the colony
    if (!problems.length && Math.random() < dt * 0.12) addProblem(rnd(W * 0.45, W * 0.85), riverY(W * 0.6, t) + rnd(-H * 0.08, H * 0.08));

    blobs.forEach(function (b) {
      b.life += dt;
      // blink and hop on their own rhythm
      if (t > b.blinkAt) { b.blink = 1; b.blinkAt = t + rnd(2, 6); }
      b.blink = Math.max(0, b.blink - dt * 7);
      if (b.state === 'drift' && t > b.hopAt) { b.hop = 1; b.vy -= 2.2; kick(b, -0.18, 0.22); b.hopAt = t + rnd(4, 11); }

      if (b.state === 'drift') {
        var ty = riverY(b.x, t) + b.lane + Math.sin(t * 1.3 + b.phase) * 6;
        b.vx = lerp(b.vx, b.speed + Math.sin(t * 0.7 + b.phase) * 0.15, 0.05);
        b.vy += (ty - b.y) * 0.004; b.vy *= 0.94;
        b.mood = b.hop > 0.3 ? 'joy' : 'happy';
        // shy of the cursor
        var dx = b.x - mouse.x, dy = b.y - mouse.y, d = Math.hypot(dx, dy) || 1;
        if (d < 110) { b.vx += dx / d * 0.25; b.vy += dy / d * 0.25; b.mood = 'surprised'; }
        // grow back if it was a small specialist
        if (b.r < b.base) b.r = Math.min(b.base, b.r + dt * 2.5);
        // wrap around, keeping the colony a steady size
        if (b.x > W + 60) {
          if (blobs.filter(function (o) { return o.state === 'drift' && o.alpha > 0.5; }).length > want()) { b.alpha = 0; }
          else { b.x = -50; b.y = riverY(0, t) + b.lane; b.r = b.base = rnd(20, 30) * sc(); b.trim = null; }
        }
      } else if (b.target) {
        var tx = b.target.x - b.x, tyy = b.target.y - b.y;
        b.vx = lerp(b.vx, tx * 0.06, 0.2); b.vy = lerp(b.vy, tyy * 0.06, 0.2);
      }
      b.hop = Math.max(0, b.hop - dt * 1.5);
      b.x += b.vx * dt * 60; b.y += b.vy * dt * 60;

      // squash and stretch: stretch along fast movement, spring back to round
      var sp = Math.min(1.6, Math.hypot(b.vx, b.vy));
      var stretch = 1 + sp * 0.05;
      b.vsx += ((stretch) - b.sx) * 0.12; b.vsy += ((1 / stretch) - b.sy) * 0.12;
      b.vsx *= 0.82; b.vsy *= 0.82; b.sx += b.vsx; b.sy += b.vsy;
      b.sx = Math.max(0.6, Math.min(1.8, b.sx)); b.sy = Math.max(0.55, Math.min(1.5, b.sy));
      if (!isFinite(b.x) || !isFinite(b.y) || !isFinite(b.r) || !isFinite(b.sx) || !isFinite(b.sy)) {
        b.x = -40; b.y = riverY(0, t); b.vx = b.vy = 0; b.sx = b.sy = 1; b.vsx = b.vsy = 0; b.r = b.base = 24; b.state = 'drift'; b.target = null; b.alpha = 1;
      }
    });

    // soft bumps between drifting blobs
    var d = blobs.filter(function (b) { return b.state === 'drift'; });
    for (var i = 0; i < d.length; i++) for (var j = i + 1; j < d.length; j++) {
      var a = d[i], c = d[j], dx = c.x - a.x, dy = c.y - a.y, dist = Math.hypot(dx, dy) || 1, min = (a.r + c.r) * 0.92;
      if (dist < min) {
        var push = (min - dist) / min * 0.6, nx = dx / dist, ny = dy / dist;
        a.vx -= nx * push; a.vy -= ny * push; c.vx += nx * push; c.vy += ny * push;
        kick(a, 0.12 * push * 4, -0.1 * push * 4); kick(c, 0.12 * push * 4, -0.1 * push * 4);
      }
    }

    problems.forEach(updateProblem.bind(null, dt));
    problems = problems.filter(function (p) { return p.state !== 'gone'; });
    blobs = blobs.filter(function (b) { return b.alpha > 0.02; });
    pops.forEach(function (p) { p.k += dt * 1.6; }); pops = pops.filter(function (p) { return p.k < 1; });
  }

  function kick(b, x, y) { b.vsx += x; b.vsy += y; }

  function updateProblem(dt, p) {
    p.t += dt; p.spin += dt * 0.8;
    if (p.state === 'waiting') {
      // recruit up to three nearby drifting agents that haven't passed it yet
      var near = blobs.filter(function (b) { return b.state === 'drift' && b.x < p.x - 20 && p.x - b.x < 260 && Math.abs(b.y - p.y) < H * 0.3; })
        .sort(function (a, b) { return (p.x - a.x) - (p.x - b.x); }).slice(0, 3);
      if (p.t > 2.5 && near.length < 3) {
        near = blobs.filter(function (b) { return b.state === 'drift' && b.alpha > 0.5; })
          .sort(function (a, b) { return Math.hypot(a.x - p.x, a.y - p.y) - Math.hypot(b.x - p.x, b.y - p.y); }).slice(0, 3);
      }
      if (near.length >= 3 || (p.t > 2.5 && near.length >= 2)) {
        p.crew = near; p.state = 'gather'; p.t = 0;
        var gx = p.x - 80, gy = p.y;
        near.forEach(function (b, i) { b.state = 'gather'; b.mood = 'surprised'; b.target = { x: gx + (i - 1) * 6, y: gy + (i - 1) * 8 }; kick(b, -0.2, 0.3); });
      }
    } else if (p.state === 'gather') {
      // they huddle, then melt together into one big agent
      var gxx = p.x - 80, gyy = p.y, close = p.crew.every(function (b) { return Math.hypot(b.x - gxx, b.y - gyy) < 26; });
      p.crew.forEach(function (b) { b.mood = 'focus'; });
      if (close || p.t > 3) {
        p.crew.forEach(function (b) { b.state = 'merging'; b.target = { x: gxx, y: gyy }; });
        var big = makeBlob(gxx, { r: 8, state: 'big', fill: pick('#B9C8EF', '#D9AE83') }); big.y = gyy; big.target = { x: gxx, y: gyy }; big.growTo = Math.sqrt(p.crew.reduce(function (s, b) { return s + b.r * b.r; }, 0)) * 0.95;
        blobs.push(big); p.big = big; p.state = 'merge'; p.t = 0;
      }
    } else if (p.state === 'merge') {
      var k = Math.min(1, p.t / 0.7);
      p.crew.forEach(function (b) { b.r = lerp(b.r, 4, 0.08); b.alpha = 1 - k; });
      p.big.r = lerp(p.big.r, p.big.growTo, 0.1); p.big.mood = 'focus';
      if (p.t > 0.8) { p.crew.forEach(function (b) { b.alpha = 0; }); p.state = 'stretch'; p.t = 0; }
    } else if (p.state === 'stretch') {
      // the big agent stretches and wobbles, getting ready to divide
      var s = Math.sin(p.t * 9) * 0.22 * Math.min(1, p.t * 2);
      p.big.sx = 1 + Math.abs(s) + p.t * 0.25; p.big.sy = 1 - Math.abs(s) * 0.6; p.big.vsx = p.big.vsy = 0;
      if (p.t > 1.3) {
        // divide into four specialists who travel off around the problem
        var n = 4, r = p.big.r * 0.5;
        for (var i = 0; i < n; i++) {
          var ang = -Math.PI * 0.75 + i * (Math.PI * 1.5 / (n - 1));
          var sb = makeBlob(p.big.x, { r: r, base: rnd(18, 26) * sc(), state: 'solve', trim: TRIMS[i], fill: FILLS[(i * 2 + 1) % FILLS.length] });
          sb.y = p.big.y; sb.vx = Math.cos(ang) * 3 + 2; sb.vy = Math.sin(ang) * 3; sb.mood = 'focus';
          sb.target = { x: p.x + Math.cos(ang) * 58, y: p.y + Math.sin(ang) * 46 };
          kick(sb, 0.3, -0.25); p.squad.push(sb); blobs.push(sb);
        }
        p.big.alpha = 0; pops.push({ x: p.big.x, y: p.big.y, r: p.big.r, k: 0 });
        p.state = 'solve'; p.t = 0;
      }
    } else if (p.state === 'solve') {
      // each specialist pokes the knot in turn until it comes undone
      p.squad.forEach(function (b, i) {
        var poke = Math.max(0, Math.sin(p.t * 5 + i * 1.6));
        var ang = Math.atan2(b.target.y - p.y, b.target.x - p.x);
        b.target.x = p.x + Math.cos(ang) * (58 - poke * 14); b.target.y = p.y + Math.sin(ang) * (46 - poke * 11);
        if (poke > 0.95) kick(b, -0.06, 0.06);
      });
      p.health = Math.max(0, 1 - p.t / 3.2);
      if (p.health <= 0) {
        pops.push({ x: p.x, y: p.y, r: 30, k: 0 });
        p.squad.forEach(function (b) { b.state = 'drift'; b.target = null; b.mood = 'joy'; b.hop = 1; b.vy -= 3; b.vx = rnd(0.6, 1.4); b.lane = rnd(-H * 0.12, H * 0.12); kick(b, -0.3, 0.4); });
        p.state = 'gone'; solved++; if (badge) { badge.textContent = solved; badge.classList.remove('bump'); void badge.offsetWidth; badge.classList.add('bump'); }
      }
    }
  }

  // ---------- drawing ----------
  function drawRiver() {
    ctx.clearRect(0, 0, W, H);
    [[0.20, pick('rgba(201,214,242,.55)', 'rgba(222,194,160,.5)'), 0], [0.13, pick('rgba(214,206,244,.5)', 'rgba(207,170,130,.38)'), 1.7], [0.07, pick('rgba(232,238,250,.7)', 'rgba(250,240,226,.6)'), 3.1]].forEach(function (band) {
      ctx.beginPath();
      for (var x = -10; x <= W + 10; x += 12) { var y = riverY(x, t + band[2] * 0.3) - H * band[0]; x === -10 ? ctx.moveTo(x, y) : ctx.lineTo(x, y); }
      for (var x2 = W + 10; x2 >= -10; x2 -= 12) ctx.lineTo(x2, riverY(x2, t + band[2] * 0.3) + H * band[0]);
      ctx.closePath(); ctx.fillStyle = band[1]; ctx.fill();
    });
    // gentle ripples drifting downstream
    ctx.strokeStyle = pick('rgba(150,170,220,.35)', 'rgba(150,105,66,.35)'); ctx.lineWidth = 1.5; ctx.lineCap = 'round';
    for (var i = 0; i < 9; i++) {
      var rx = ((i * 173 + t * 28) % (W + 120)) - 60, ry = riverY(rx, t) + Math.sin(i * 2.3) * H * 0.13;
      ctx.beginPath(); ctx.moveTo(rx - 14, ry); ctx.quadraticCurveTo(rx, ry - 4, rx + 14, ry); ctx.stroke();
    }
  }

  function blobPath(b) {
    var n = 28;
    ctx.beginPath();
    for (var i = 0; i <= n; i++) {
      var a = i / n * Math.PI * 2;
      var wob = 1 + Math.sin(a * 3 + t * 2.2 + b.phase) * b.wob + Math.sin(a * 5 - t * 1.7 + b.phase) * b.wob * 0.5;
      var x = Math.cos(a) * b.r * wob * b.sx, y = Math.sin(a) * b.r * wob * b.sy;
      if (y > 0) y *= 0.92;                         // a slightly flat bottom, like it's sitting on the water
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    }
    ctx.closePath();
  }

  function drawBlob(b) {
    if (b.alpha <= 0.02 || b.r < 3) return;
    ctx.save(); ctx.globalAlpha = b.alpha;
    var tilt = Math.max(-0.25, Math.min(0.25, b.vx * 0.06));
    ctx.translate(b.x, b.y - b.hop * 6); ctx.rotate(tilt);
    // soft shadow on the water
    ctx.save(); ctx.scale(1, 0.3); ctx.beginPath(); ctx.arc(0, b.r * 3.4, b.r * 0.85 * b.sx, 0, 7); ctx.fillStyle = pick('rgba(90,110,170,.12)', 'rgba(90,55,30,.14)'); ctx.fill(); ctx.restore();
    blobPath(b);
    var g = ctx.createRadialGradient(-b.r * 0.35, -b.r * 0.45, b.r * 0.1, 0, 0, b.r * 1.2);
    g.addColorStop(0, '#FFFFFF'); g.addColorStop(0.35, b.fill); g.addColorStop(1, shade(b.fill, -18));
    ctx.fillStyle = g; ctx.fill();
    ctx.strokeStyle = pick('rgba(90,110,170,.28)', 'rgba(90,55,30,.3)'); ctx.lineWidth = 1.2; ctx.stroke();
    drawTrim(b);
    drawFace(b);
    ctx.restore();
  }

  function drawFace(b) {
    var look = Math.max(-1, Math.min(1, b.vx * 0.6)), s = b.r / 26, ey = -b.r * 0.12;
    var ex = b.r * 0.3 * b.eye, eh = 4.2 * s * b.eye * (1 - b.blink * 0.9), ew = 3.4 * s * b.eye;
    if (b.mood === 'surprised') { eh *= 1.25; ew *= 1.15; }
    ctx.fillStyle = INK;
    [-1, 1].forEach(function (side) {
      ctx.beginPath(); ctx.ellipse(side * ex + look * 3 * s, ey, ew, Math.max(0.6, eh), 0, 0, 7); ctx.fill();
      if (b.blink < 0.5) { ctx.fillStyle = '#FFFFFF'; ctx.beginPath(); ctx.arc(side * ex + look * 3 * s - ew * 0.35, ey - eh * 0.4, Math.max(0.6, 1.1 * s), 0, 7); ctx.fill(); ctx.fillStyle = INK; }
    });
    // rosy cheeks
    ctx.fillStyle = 'rgba(240,160,175,.35)';
    [-1, 1].forEach(function (side) { ctx.beginPath(); ctx.ellipse(side * b.r * 0.52 + look * 2 * s, b.r * 0.12, 4.5 * s, 2.6 * s, 0, 0, 7); ctx.fill(); });
    // mouth
    ctx.strokeStyle = INK; ctx.lineWidth = Math.max(1, 1.4 * s); ctx.lineCap = 'round';
    var mx = look * 3 * s, my = b.r * 0.16;
    ctx.beginPath();
    if (b.mood === 'surprised') { ctx.ellipse(mx, my + 1, 2.2 * s, 2.8 * s, 0, 0, 7); ctx.stroke(); }
    else if (b.mood === 'focus') { ctx.moveTo(mx - 3.5 * s, my + 1); ctx.lineTo(mx + 3.5 * s, my + 1); ctx.stroke(); }
    else if (b.mood === 'joy') { ctx.arc(mx, my - 1, 5 * s, 0.15 * Math.PI, 0.85 * Math.PI); ctx.fillStyle = INK; ctx.fill(); }
    else { ctx.arc(mx, my - 2, 4 * s, 0.2 * Math.PI, 0.8 * Math.PI); ctx.stroke(); }
  }

  // each specialist's little touch, so you can tell them apart
  function drawTrim(b) {
    if (!b.trim) return;
    var r = b.r, s = r / 26;
    ctx.strokeStyle = FRAME; ctx.fillStyle = FRAME; ctx.lineWidth = Math.max(1, 1.3 * s); ctx.lineCap = 'round';
    if (b.trim === 'antenna') {
      ctx.beginPath(); ctx.moveTo(0, -r * 0.9); ctx.quadraticCurveTo(r * 0.15, -r * 1.25, r * 0.05, -r * 1.42); ctx.stroke();
      ctx.beginPath(); ctx.arc(r * 0.05, -r * 1.48, 2.8 * s, 0, 7); ctx.fillStyle = '#F1B6A8'; ctx.fill();
    } else if (b.trim === 'sprout') {
      ctx.beginPath(); ctx.moveTo(0, -r * 0.92); ctx.lineTo(0, -r * 1.22); ctx.strokeStyle = '#6FA07E'; ctx.stroke();
      ctx.fillStyle = '#9ACFA9';
      ctx.beginPath(); ctx.ellipse(-4 * s, -r * 1.25, 4.5 * s, 2.4 * s, -0.5, 0, 7); ctx.fill();
      ctx.beginPath(); ctx.ellipse(4 * s, -r * 1.3, 4.5 * s, 2.4 * s, 0.5, 0, 7); ctx.fill();
    } else if (b.trim === 'band') {
      ctx.save(); blobPath(b); ctx.clip();
      ctx.fillStyle = 'rgba(241,182,168,.85)'; ctx.fillRect(-r * 1.4, -r * 0.62, r * 2.8, r * 0.18); ctx.restore();
    } else if (b.trim === 'glasses') {
      var ex = r * 0.3, ey = -r * 0.12;
      ctx.beginPath(); ctx.arc(-ex, ey, 6 * s, 0, 7); ctx.arc(ex + 6 * s, ey, 0.01, 0, 0); ctx.stroke();
      ctx.beginPath(); ctx.arc(ex, ey, 6 * s, 0, 7); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(-ex + 6 * s, ey); ctx.lineTo(ex - 6 * s, ey); ctx.stroke();
    }
  }

  // a problem: a soft tangled knot that loosens as the agents work on it
  function drawProblem(p) {
    if (p.state === 'gone') return;
    var k = p.health, wob = p.state === 'solve' ? Math.sin(t * 18) * 2 * k : 0;
    ctx.save(); ctx.translate(p.x + wob, p.y); ctx.rotate(p.spin * 0.2);
    ctx.globalAlpha = 0.35 + 0.65 * k;
    ctx.strokeStyle = '#E59A94'; ctx.lineWidth = 3; ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    var R = 20 * (0.5 + 0.5 * k);
    ctx.beginPath();
    for (var i = 0; i <= 120; i++) {
      var a = i / 120 * Math.PI * 6, rr = R * (0.55 + 0.45 * Math.sin(a * 1.7 + p.spin)) * (0.4 + 0.6 * k + (1 - k) * 0.9);
      var x = Math.cos(a) * rr, y = Math.sin(a * 1.3) * rr * 0.8;
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    }
    ctx.stroke(); ctx.restore();
    // a little "!" bubble while it waits for help
    if (p.state === 'waiting') {
      var by = p.y - 44 + Math.sin(t * 4) * 3;
      ctx.save(); ctx.fillStyle = '#FFFFFF'; ctx.strokeStyle = 'rgba(229,154,148,.7)'; ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(p.x, by, 11, 0, 7); ctx.fill(); ctx.stroke();
      ctx.fillStyle = '#D9766E'; ctx.font = '600 13px Inter, sans-serif'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText('!', p.x, by + 1); ctx.restore();
    }
  }

  function drawPops() {
    pops.forEach(function (p) {
      ctx.save(); ctx.globalAlpha = (1 - p.k) * 0.6; ctx.strokeStyle = pick('#A9B9E6', '#C1926A'); ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(p.x, p.y, p.r * (0.8 + p.k * 1.2), 0, 7); ctx.stroke(); ctx.restore();
    });
  }

  function shade(hex, amt) {
    var n = parseInt(hex.slice(1), 16), r = Math.max(0, Math.min(255, (n >> 16) + amt)), g = Math.max(0, Math.min(255, ((n >> 8) & 255) + amt)), b = Math.max(0, Math.min(255, (n & 255) + amt));
    return 'rgb(' + r + ',' + g + ',' + b + ')';
  }

  function frame(now) {
    if (!running) return;
    var dt = Math.min(0.05, (now - (last || now)) / 1000); last = now;
    try { update(dt); render(); }
    catch (err) { problems = []; blobs.forEach(function (b) { if (b.state !== 'drift') { b.state = 'drift'; b.target = null; b.alpha = Math.max(b.alpha, 0); } }); }
    requestAnimationFrame(frame);
  }
  function render() {
    drawRiver();
    problems.forEach(drawProblem);
    blobs.slice().sort(function (a, b) { return a.y - b.y; }).forEach(drawBlob);
    drawPops();
  }

  // ---------- wiring ----------
  resize();
  window.addEventListener('resize', resize);
  cv.addEventListener('pointermove', function (e) { var r = cv.getBoundingClientRect(); mouse.x = e.clientX - r.left; mouse.y = e.clientY - r.top; });
  cv.addEventListener('pointerleave', function () { mouse.x = mouse.y = -999; });
  cv.addEventListener('click', function (e) { var r = cv.getBoundingClientRect(); addProblem(e.clientX - r.left, e.clientY - r.top); });

  if (reduce) { for (var i = 0; i < 240; i++) update(1 / 30); render(); return; }
  for (var k = 0; k < 90; k++) update(1 / 30);       // let them settle into the river before the first frame
  function start() { if (!running) { running = true; last = 0; requestAnimationFrame(frame); } }
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(function (es) { visible = es[0].isIntersecting; if (visible) start(); else running = false; }, { threshold: 0 }).observe(cv);
  } else start();
  document.addEventListener('visibilitychange', function () { if (!document.hidden && visible) start(); });
})();
