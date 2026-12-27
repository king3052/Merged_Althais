/* Althais agent orb. One shape, color = department, motion = state.
   Original shader, no dependencies. One WebGL context draws every orb on the page.

   const orb = AlthaisOrb.mount(canvas, { state:'working', tone:'revenue', finish:'silk', liquid:0.35 });
   orb.set({ state:'needs' });         // watching | working | needs | done
   await orb.split('clinical');          // buds off a new agent                       */
(function () {
  const hex = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16) / 255);
  // deep, middle, light, spark
  const TONES = {
    althais: ['#1b2740', '#5b7196', '#cfdaea', '#ffffff'],
    revenue: ['#12308f', '#3f6fe0', '#b4d0ff', '#f2f8ff'],
    frontdesk: ['#6b1d57', '#bd4f94', '#f6bfdc', '#fff3fa'],
    clinical: ['#064a50', '#188a8c', '#a5e3da', '#f0fffb']
  };
  // stretch, frequency, hollow, swirl, filament
  const FINISH = {
    silk:    [0.55, 1.0, 0.45, 1.3, 0.5],
    current: [0.28, 1.7, 0.0, 0.0, 1.0],
    depth:   [1.0, 1.35, 1.0, 2.4, 0.7]
  };
  const STATES = {
    watching: { speed: .16, fil: .45, calm: .12, ring: 0, scale: 1,   wob: .6,  check: 0 },
    working:  { speed: .95, fil: 1,   calm: 0,   ring: 0, scale: 1,   wob: 1.3, check: 0 },
    needs:    { speed: .05, fil: .4,  calm: .2,  ring: 1, scale: .84, wob: .15, check: 0 },
    done:     { speed: .06, fil: 0,   calm: .96, ring: 0, scale: .96,   wob: .15, check: 1 }
  };
  const FS = `precision highp float;
uniform float S,t,w,fil,calm,ring,sc,breath,seed;uniform vec4 fin;uniform vec2 m;uniform vec3 bud;
uniform vec3 a0,a1,a2,a3,b0,b1,b2,b3,amber;
float hs(vec3 p){p=fract(p*.3183099+.1);p*=17.;return fract(p.x*p.y*p.z*(p.x+p.y+p.z));}
float ns(vec3 x){vec3 i=floor(x),f=fract(x);f=f*f*(3.-2.*f);
 return mix(mix(mix(hs(i),hs(i+vec3(1,0,0)),f.x),mix(hs(i+vec3(0,1,0)),hs(i+vec3(1,1,0)),f.x),f.y),
 mix(mix(hs(i+vec3(0,0,1)),hs(i+vec3(1,0,1)),f.x),mix(hs(i+vec3(0,1,1)),hs(i+vec3(1,1,1)),f.x),f.y),f.z);}
float fb(vec3 p){return ns(p)*.57+ns(p*2.03+3.1)*.29+ns(p*4.1+7.7)*.14;}
float body(vec2 p){vec2 q=p-m;float a=atan(q.y,q.x+(abs(q.x)<1e-6?1e-6:0.));
 return length(q)-.76*sc*(1.+smoothstep(0.,.6,length(q))*w*.020*(sin(3.*a+t*1.1)+.7*sin(2.*a-t*.8)+.4*sin(5.*a+t*1.7)));}
vec2 sd(vec2 p){float d=body(p);if(bud.z<.002)return vec2(d,0.);
 float e=length(p-bud.xy)-bud.z,k=.2,h=clamp(.5+.5*(d-e)/k,0.,1.);return vec2(mix(d,e,h)-k*h*(1.-h)*.6,h);}
void main(){float px=2./S;vec2 p=gl_FragCoord.xy*px-1.;vec2 s=sd(p);float d=s.x;vec4 o=vec4(0);
 if(d<px*1.5){
  vec2 e=vec2(.004,0.);vec2 g=vec2(sd(p+e.xy).x-sd(p-e.xy).x,sd(p+e.yx).x-sd(p-e.yx).x);g/=max(length(g),1e-5);
  float R=mix(.76*sc,max(bud.z,.05),s.y),r=clamp(1.+d/R,0.,1.),z=sqrt(max(0.,1.-r*r));vec3 P=vec3(g*r,z);
  vec3 q=P;float c=cos(t*.22),n=sin(t*.22);q.xz=mat2(c,-n,n,c)*q.xz;
  float sw=fin.w*(1.-r)+fin.w*.18*t;c=cos(sw);n=sin(sw);vec3 qs=P;qs.xy=mat2(c,-n,n,c)*qs.xy;q=mix(q,qs,fin.z);
  q.y=q.y*fin.x+t*.12*(1.-fin.x);q=q*fin.y+seed;
  vec3 W=vec3(fb(q+t*.10),fb(q+5.2-t*.08),fb(q+9.7));
  float v=fb(q+2.1*W);
  float silk=.5+.5*sin(v*15.+W.y*7.+t*.25);
  float ln=pow(silk,14.)*smoothstep(.3,.62,W.z);
  vec3 A=mix(a0,b0,s.y),B=mix(a1,b1,s.y),C=mix(a2,b2,s.y),D=mix(a3,b3,s.y);
  vec3 col=mix(A,B,smoothstep(.32,.62,v));
  col=mix(col,C,silk*silk*(.3+.6*smoothstep(.3,.65,W.x)));
  float hol=fin.z*(1.-smoothstep(.35,1.,r));
  col=mix(col,A*.55,hol*(1.-silk*.75)*.8);col=mix(col,D,fin.z*fin.z*exp(-r*r*16.)*.75);
  col=mix(col,D,ln*fil);
  vec3 rest=mix(A,B,.12+.6*(1.-smoothstep(-.95,.35,P.y)));rest=mix(rest,C,pow(r,3.5)*(1.-smoothstep(-.95,.15,P.y))*.75);
  col=mix(col,rest,calm);
  col*=.80+.32*dot(P,vec3(-.36,.62,.70));
  col=mix(col,C,pow(r,7.)*.5);col=mix(col,B,smoothstep(.955,1.,r)*.7);
  col+=pow(max(dot(P,normalize(vec3(-.42,.62,.66))),0.),34.)*.28;
  float al=1.-smoothstep(-px*.75,px*.75,d);o=vec4(clamp(col,0.,1.)*al,al);}
 float wd=max(.032,1.1*px),rg=(1.-smoothstep(-px,px,abs(length(p-m)-.92+wd)-wd))*ring*breath;
 o=mix(o,vec4(amber,1.),rg);gl_FragColor=o;}`;

  let gl, glc, U = {}, dead = false, proven = false;
  const orbs = new Set();
  const still = matchMedia('(prefers-reduced-motion: reduce)');

  function boot() {
    glc = document.createElement('canvas');
    gl = glc.getContext('webgl', { premultipliedAlpha: true, preserveDrawingBuffer: true, antialias: false });
    if (!gl) { dead = true; return; }
    const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(s)); return s; };
    const pr = gl.createProgram();
    gl.attachShader(pr, sh(gl.VERTEX_SHADER, 'attribute vec2 p;void main(){gl_Position=vec4(p,0,1);}'));
    gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, FS));
    gl.linkProgram(pr); if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(pr)); gl.useProgram(pr);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(pr, 'p'); gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    U = new Proxy({}, { get: (o, k) => o[k] ??= gl.getUniformLocation(pr, k) });
    glc.addEventListener('webglcontextlost', e => { e.preventDefault(); dead = true; orbs.forEach(o => { o.dirty = true; }); });
    glc.addEventListener('webglcontextrestored', () => { dead = false; proven = false; try { boot(); } catch (e) { dead = true; } });
  }

  class Orb {
    constructor(cv, o) {
      this.cv = cv; this.cx = cv.getContext('2d');
      this.o = Object.assign({ state: 'watching', tone: 'althais', finish: 'depth', liquid: .35 }, o);
      this.k = { ...STATES[this.o.state] }; this.f = [...FINISH[this.o.finish]];
      this.c = TONES[this.o.tone].map(hex); this.b = this.c;
      this.t = Math.random() * 40; this.seed = Math.random() * 20;
      this.m = [0, 0]; this.bud = [0, 0, 0]; this.shrink = 1; this.last = 0; this.vis = true; this.dirty = true;
      this.ro = new ResizeObserver(() => { this.dirty = true; }); this.ro.observe(cv);
      this.io = new IntersectionObserver(e => { this.vis = e[e.length - 1].isIntersecting; this.dirty = true; }); this.io.observe(cv);
      orbs.add(this);
    }
    set(o) { Object.assign(this.o, o); this.dirty = true; this.settle = performance.now() + 1500; }
    destroy() { orbs.delete(this); this.ro.disconnect(); this.io.disconnect(); }
    split(tone, ms = 2600) {
      this.b = TONES[tone].map(hex);
      return new Promise(done => { this.sp = { at: performance.now(), ms: still.matches ? 1 : ms, done }; });
    }
    step(now) {
      const css = this.cv.clientWidth; if (!css || !this.vis) return;
      const small = css <= 56, quiet = this.o.state !== 'working';
      const busy = this.sp || now < (this.settle || 0);
      // small orbs barely move: 12 fps while working, 4 fps otherwise
      const gap = still.matches ? 1e9 : busy ? 0 : small ? (quiet ? 250 : 83) : 0;
      if (!this.dirty && now - this.last < gap) return;
      const dt = Math.min(.1, (now - this.last) / 1000 || .016); this.last = now; this.dirty = false;
      const e = still.matches ? 1 : 1 - Math.exp(-dt * 5), S = STATES[this.o.state], F = FINISH[this.o.finish], T = TONES[this.o.tone].map(hex);
      for (const i in S) this.k[i] += (S[i] - this.k[i]) * e;
      this.f = this.f.map((x, i) => x + (F[i] - x) * e);
      this.c = this.c.map((v, i) => v.map((x, j) => x + (T[i][j] - x) * e));
      this.t += dt * this.k.speed * (small ? .7 : 1.6);
      if (this.sp) {
        const x = Math.min(1, (now - this.sp.at) / this.sp.ms), s = (a, b) => { const y = Math.max(0, Math.min(1, (x - a) / (b - a))); return y * y * (3 - 2 * y); };
        const out = s(.08, .62), end = s(.82, 1), bk = s(.8, 1);
        this.m = [-.22 * s(0, .5) * (1 - bk), 0]; this.shrink = 1 - .26 * s(0, .5) * (1 - bk);
        this.bud = [-.05 + .73 * out, .02 * out, .24 * s(.05, .4) * (1 - end)];
        if (x >= 1) { const d = this.sp.done; this.sp = null; this.bud = [0, 0, 0]; this.m = [0, 0]; this.shrink = 1; d(); }
      }
      this.draw(css, now);
    }
    draw(css, now) {
      const n = Math.round(css * Math.min(devicePixelRatio || 1, 2)), cv = this.cv, k = this.k, x = this.cx;
      if (cv.width !== n) cv.width = cv.height = n;
      if (dead) return this.flat(n);
      if (glc.width < n || glc.height < n) glc.width = glc.height = n;
      gl.viewport(0, 0, n, n); gl.scissor(0, 0, n, n); gl.enable(gl.SCISSOR_TEST); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
      const u = (i, v) => gl.uniform1f(U[i], v);
      u('S', n); u('t', this.t); u('w', k.wob * this.o.liquid * 2); u('fil', k.fil * this.f[4]); u('calm', k.calm); u('ring', k.ring);
      u('sc', k.scale * this.shrink); u('seed', this.seed); u('breath', still.matches ? 1 : .78 + .22 * Math.sin(now / 420));
      gl.uniform4f(U.fin, ...this.f.slice(0, 4)); gl.uniform2f(U.m, ...this.m); gl.uniform3f(U.bud, ...this.bud); gl.uniform3f(U.amber, .91, .55, .04);
      this.c.forEach((c, i) => gl.uniform3f(U['a' + i], ...c)); this.b.forEach((c, i) => gl.uniform3f(U['b' + i], ...c));
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      if (!proven) { // first draw: if the GPU returned nothing at the center, use the 2D orb instead
        const q = new Uint8Array(4); gl.readPixels(n >> 1, n >> 1, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, q);
        if (q[3] < 200 || gl.getError()) { dead = true; return this.flat(n); } proven = true;
      }
      x.clearRect(0, 0, n, n); x.drawImage(glc, 0, glc.height - n, n, n, 0, 0, n, n); this.tick(n);
    }
    tick(n) { // the bright thread inside the orb resolves into a check, drawn stroke by stroke
      const p = Math.min(1, Math.max(0, (this.k.check - .3) / .65)); if (!p) return;
      const x = this.cx, small = this.cv.clientWidth <= 56, P = [[.375, .515], [.463, .6], [.632, .408]].map(q => q.map(v => v * n));
      const l1 = Math.hypot(P[1][0] - P[0][0], P[1][1] - P[0][1]), l2 = Math.hypot(P[2][0] - P[1][0], P[2][1] - P[1][1]);
      x.save(); x.strokeStyle = `rgb(${this.c[3].map(v => v * 255 | 0)})`; x.lineWidth = n * (small ? .068 : .036); x.lineCap = x.lineJoin = 'round';
      x.shadowColor = `rgb(${this.c[2].map(v => v * 255 | 0)})`; x.shadowBlur = small ? 0 : n * .07;
      x.setLineDash([(l1 + l2) * p, 9999]); x.beginPath(); x.moveTo(...P[0]); x.lineTo(...P[1]); x.lineTo(...P[2]); x.stroke(); x.restore();
    }
    flat(n) { // no WebGL: a plain shaded ball that still shows state and color
      const x = this.cx, r = n * .38 * this.k.scale, c = i => `rgb(${this.c[i].map(v => v * 255 | 0)})`;
      const g = x.createRadialGradient(n * .4, n * .36, 0, n / 2, n / 2, r * 1.1); g.addColorStop(0, c(2)); g.addColorStop(.55, c(1)); g.addColorStop(1, c(0));
      x.clearRect(0, 0, n, n); x.fillStyle = g; x.beginPath(); x.arc(n / 2, n / 2, r, 0, 7); x.fill();
      if (this.k.ring > .1) { x.strokeStyle = '#e88c0a'; x.lineWidth = n * .035; x.beginPath(); x.arc(n / 2, n / 2, n * .445, 0, 7); x.stroke(); }
      this.tick(n);
    }
  }
  let on = false;
  const loop = now => { orbs.forEach(o => o.step(now)); requestAnimationFrame(loop); };
  window.AlthaisOrb = {
    TONES, STATES: Object.keys(STATES), FINISHES: Object.keys(FINISH),
    mount(cv, o) { if (!on) { on = true; try { boot(); } catch (e) { dead = true; console.warn('Althais orb: using 2D fallback', e); } requestAnimationFrame(loop); } return new Orb(cv, o); }
  };
})();
