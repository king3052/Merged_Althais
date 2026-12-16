/* Althais agent identities: one place that decides how each agent looks.
 * Every agent shares the ink α mark; what tells them apart is a color stripe (by department) and a symbol (by role).
 * Colors avoid green, amber and red: those mean clean / review / fix in claim checks.
 * Used by team.js (Command Center, AI Employees, Discovery Agent pages). The extension mirrors the same table in content.js. */
(function () {
  var C = { discovery: '#7f77dd', front: '#378add', coding: '#1d9e75', revenue: '#d4537e', research: '#6b7a8f', check: '#878787' };
  var G = {
    discovery: '<path d="M4 8V6a2 2 0 0 1 2-2h2M4 16v2a2 2 0 0 0 2 2h2M16 4h2a2 2 0 0 1 2 2v2"/><circle cx=11.5 cy=11.5 r=3.5 /><path d="m14 14 5 5"/>',
    taskmining: '<path d="M3.5 12h3l2.5-6 4 12 2.5-6h5"/>',
    medical_coding: '<path d="M8 4H7a2 2 0 0 0-2 2v4l-1.5 2L5 14v4a2 2 0 0 0 2 2h1M16 4h1a2 2 0 0 1 2 2v4l1.5 2-1.5 2v4a2 2 0 0 1-2 2h-1"/>',
    claims: '<path d="M14 3.5H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8.5z"/><path d="M14 3.5v5h5M9 13h6M9 16.5h4"/>',
    denial_management: '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>',
    revenue_cycle: '<path d="M20 11a8 8 0 0 0-14.9-4M4 4v3.5h3.5"/><path d="M4 13a8 8 0 0 0 14.9 4M20 20v-3.5h-3.5"/>',
    insurance_verification: '<path d="M12 3.5 5 6v5.5c0 4.2 2.9 7.6 7 9 4.1-1.4 7-4.8 7-9V6z"/><path d="m9 12 2 2 4-4"/>',
    prior_authorization: '<rect x=5.5 y=4.5 width=13 height=16 rx=2 /><path d="M9 4.5v-1h6v1"/><path d="m9.5 13 2 2 3.5-3.5"/>',
    scheduling: '<rect x=4 y=5.5 width=16 height=15 rx=2 /><path d="M4 10h16M8.5 3.5v4M15.5 3.5v4"/>',
    autofill: '<path d="M4 8h13l-3-3M20 16H7l3 3"/>',
    trials: '<circle cx=6 cy=6.5 r=2.2 /><circle cx=18 cy=6.5 r=2.2 /><circle cx=12 cy=18 r=2.2 /><path d="M8.2 6.5h7.6M7.2 8.5l3.7 7.6M16.8 8.5l-3.7 7.6"/>',
    claim_check: '<circle cx=12 cy=12 r=8 /><path d="m8.5 12 2.5 2.5 4.5-5"/>'
  };
  // key: [name, color group, department label]
  var A = {
    discovery: ['Discovery Agent', 'discovery', 'Operations'],
    taskmining: ['Task mining', 'discovery', 'Operations'],
    insurance_verification: ['Insurance Verification Employee', 'front', 'Front desk'],
    prior_authorization: ['Prior Authorization Employee', 'front', 'Front desk'],
    scheduling: ['Scheduling Employee', 'front', 'Front desk'],
    autofill: ['Autofill', 'front', 'Front desk'],
    medical_coding: ['Medical Coding Employee', 'coding', 'Coding'],
    claims: ['Claims Employee', 'revenue', 'Billing'],
    denial_management: ['Denial Management Employee', 'revenue', 'Revenue cycle'],
    revenue_cycle: ['Revenue Cycle Employee', 'revenue', 'Revenue cycle'],
    trials: ['Trial matching', 'research', 'Research'],
    claim_check: ['Claim check', 'check', 'Billing']
  };
  var BYNAME = {};
  Object.keys(A).forEach(function (k) { BYNAME[A[k][0].toLowerCase()] = k; });
  function key(k) { k = String(k || ''); return A[k] ? k : BYNAME[k.toLowerCase()] || ''; }
  function color(k) { k = key(k); return k ? C[A[k][1]] : 'var(--muted)'; }
  function glyph(k, s) {
    k = key(k); s = s || 14;
    return k ? '<svg class=ag-g width=' + s + ' height=' + s + ' viewBox="0 0 24 24" fill=none stroke="' + color(k) + '" stroke-width=2 stroke-linecap=round stroke-linejoin=round aria-hidden=true>' + G[k] + '</svg>' : '';
  }
  // The shared α mark, ink on paper.
  function mark(s) { s = s || 24; return '<span class=ag-m style="width:' + s + 'px;height:' + s + 'px"></span>'; }
  // Style attribute that gives a card its agent's stripe color (pair with class ag-card).
  function style(k) { return ' style="--ag:' + color(k) + '"'; }
  // Department line with the role's symbol: "⟨symbol⟩ Coding".
  function role(k, dept) { k = key(k); return '<span class=ag-r>' + glyph(k, 14) + '<span>' + (dept || (k ? A[k][2] : '')) + '</span></span>'; }
  window.AG = { key: key, color: color, glyph: glyph, mark: mark, style: style, role: role, list: A };
})();
