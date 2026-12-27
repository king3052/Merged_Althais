/* Settings > Your account (#account, everyone) and Settings > People and roles (#people, the clinic's admins).
   Both use what the server already had: /api/me/security, /api/change-password, /api/me/2fa/..., /api/clinic/members.
   The server decides who may do what; these pages only ask. Uses the shell's helpers: $, e, j, post, header, route, ME. */
(function () {
  'use strict';
  var ROLE = { admin: 'Manager', biller: 'Billing', provider: 'Provider', front_desk: 'Front desk', viewer: 'View only' };
  var CAN = { admin: 'Everything, including people and settings.', biller: 'Findings, approvals and billing work.', provider: 'Home, agents, trial matching and autofill.', front_desk: 'Home, agents and autofill.', viewer: 'Home and agents. Can’t change anything.' };
  var MADE = null, P = null;                                                      // the sign-in just made, shown once; the list
  function box(title, body) { return '<section class=hm-sec><div class=hm-h><h2>' + title + '</h2></div>' + body + '</section>'; }
  function when(iso) { return iso ? new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : ''; }
  async function busy(b, fn) { b.disabled = true; try { await fn(); } catch (x) { alert(x.message); b.disabled = false; } }
  function msg(t) { alert(t); }                                                    // the app's own toast (page.py)

  // ── Your account ──
  async function account() {
    var S = await j('/api/me/security'), others = S.sessions.filter(function (s) { return !s.current; }).length;
    return header('Your account', e(ME.name) + ' · ' + e(S.email) + ' · ' + e(ROLE[ME.role] || ME.role), '') +
      box('Password', '<form class="panel pp-f" onsubmit="OpsPeople.password(this);return false"><label>Current password<input type=password name=a autocomplete=current-password required></label><label>New password<input type=password name=b autocomplete=new-password required></label><label>New password again<input type=password name=c autocomplete=new-password required></label>' +
        '<div class=row><button class="btn sm">Change password</button><span class="small muted">You stay signed in here and are signed out everywhere else.</span></div></form>') +
      box('Two-step sign-in', '<div class="panel pp-b"><div><b>' + (S.mfa_enabled ? 'On' : 'Off') + '</b><p class="small muted">' + (S.mfa_enabled ? 'Signing in needs a code from your phone. ' + S.recovery_left + ' recovery codes left.' : 'Adds a code from your phone when you sign in, so a stolen password isn’t enough.') + (S.mfa_required ? ' Your clinic requires it.' : '') + '</p></div>' +
        (S.mfa_enabled ? (S.mfa_required ? '' : '<details class=pp-d><summary class="btn sm ghost">Turn off</summary><form class=pp-f onsubmit="OpsPeople.off(this);return false"><label>Password<input type=password name=a autocomplete=current-password required></label><label>Code from your phone<input name=b inputmode=numeric autocomplete=one-time-code required></label><button class="btn sm">Turn off two-step sign-in</button></form></details>') : '<a class="btn sm" href="/setup-2fa">Set it up</a>') + '</div>') +
      box('Where you’re signed in', '<div class="panel pp-b"><div><b>' + (others ? 'This browser and ' + others + ' other' + (others === 1 ? '' : 's') : 'Only this browser') + '</b><p class="small muted">You’re signed out by itself after ' + S.policy.idle_minutes + ' minutes without activity.</p></div>' + (others ? '<button class="btn sm ghost" onclick="OpsPeople.others(this)">Sign out everywhere else</button>' : '') + '</div>');
  }

  // ── People and roles ──
  function roles(v) { return Object.keys(ROLE).map(function (r) { return '<option value="' + r + '"' + (r === v ? ' selected' : '') + '>' + ROLE[r] + '</option>'; }).join(''); }
  function person(m) {
    var st = !m.active ? ['gray', 'paused'] : m.invited ? ['orange', 'hasn’t signed in yet'] : ['green', 'last in ' + when(m.last_login)];
    return '<div class=pp-r><span class=pp-n><b>' + e(m.full_name || m.email) + (m.is_me ? ' <span class="small muted">you</span>' : '') + '</b><small>' + e(m.email) + '</small></span>' +
      '<select aria-label="Role for ' + e(m.full_name || m.email) + '"' + (m.is_me ? ' disabled title="Ask another manager to change your own role"' : '') + ' onchange="OpsPeople.role(' + m.id + ',this)">' + roles(m.role) + '</select><span class="pill ' + st[0] + '">' + st[1] + '</span>' +
      (m.is_me ? '<span></span>' : '<details class=pp-d><summary class="btn sm ghost">Change</summary><div><button onclick="OpsPeople.reset(' + m.id + ',this)">New temporary password</button><button onclick="OpsPeople.phone(' + m.id + ',this)">Lost phone: reset two-step sign-in</button>' +
        '<button onclick="OpsPeople.pause(' + m.id + ',' + !m.active + ',this)">' + (m.active ? 'Pause their sign-in' : 'Let them sign in again') + '</button><button class=err onclick="OpsPeople.remove(' + m.id + ',this)">Remove from the clinic</button></div></details>') + '</div>';
  }
  function madeHTML() {
    if (!MADE) return '';
    var x = MADE;
    return '<div class="panel pp-m"><b>' + e(x.who) + (x.invite ? ' is added' : ' has a new temporary password') + '</b><p class=small>' + (x.temp ? 'The email couldn’t be sent, so give them this password yourself. It’s shown once. They choose their own after signing in.' : 'Althais emailed them a temporary password. If it doesn’t arrive in a few minutes, check their spam folder, then make a new one.') + '</p>' +
      (x.temp ? '<div class=row><code>' + e(x.temp) + '</code><button class="btn sm ghost" onclick="OpsPeople.copy(this)">Copy</button></div>' : '') + '</div>';
  }
  async function people() {
    if (!ADMIN) return header('People and roles', 'Only your clinic’s managers can change this.', '');
    P = await j('/api/clinic/members');
    return header('People and roles', 'Who can sign in to Althais at your clinic, and what each person can do.', '') + madeHTML() +
      box('Add someone', '<form class="panel pp-add" onsubmit="OpsPeople.add(this);return false"><input name=n placeholder="Name" aria-label=Name required maxlength=200><input name=m type=email placeholder="Work email" aria-label="Work email" required><select name=r aria-label=Role onchange="$(\'pp-can\').textContent=OpsPeople.can[this.value]">' + roles('front_desk') + '</select><button class="btn sm">Add</button><p class="small muted" id=pp-can>' + CAN.front_desk + '</p></form>') +
      box(P.members.length + (P.members.length === 1 ? ' person' : ' people'), '<div class=hm-list>' + P.members.map(person).join('') + '</div>') +
      '<p class="small muted">This is who can sign in. Who is being watched is set in <a href="#program" style="text-decoration:underline">Watch your clinic</a>.</p>';
  }
  function name(id) { var m = P.members.filter(function (x) { return x.id === id; })[0]; return m ? m.full_name || m.email : 'This person'; }
  function patch(id, b) { return j('/api/clinic/members/' + id, { method: 'PATCH', body: JSON.stringify(b) }); }

  window.addEventListener('hashchange', function () { MADE = null; });
  window.OpsPeople = {
    account: account, people: people, can: CAN,
    password: function (f) {
      if (f.b.value !== f.c.value) return msg('The two new passwords aren’t the same.');
      busy(f.querySelector('.btn'), async function () { await j('/api/change-password', { method: 'POST', headers: {}, body: new URLSearchParams({ current_password: f.a.value, new_password: f.b.value }) }); msg('Password changed.'); route(); });
    },
    off: function (f) { busy(f.querySelector('.btn'), async function () { await post('/api/me/2fa/disable', { password: f.a.value, code: f.b.value }); msg('Two-step sign-in is off.'); route(); }); },
    others: function (b) { busy(b, async function () { await post('/api/me/sessions/end-others'); route(); }); },
    add: function (f) { busy(f.querySelector('.btn'), async function () { var r = await post('/api/clinic/members', { full_name: f.n.value, email: f.m.value, role: f.r.value }); MADE = { who: f.n.value, invite: true, temp: r.temp_password || '' }; route(); }); },
    role: async function (id, s) { try { await patch(id, { role: s.value }); msg(name(id) + ' is now ' + ROLE[s.value] + '.'); } catch (x) { alert(x.message); } route(); },
    pause: function (id, on, b) { busy(b, async function () { await patch(id, { active: on }); route(); }); },
    reset: function (id, b) { if (confirm('Make a new temporary password for ' + name(id) + '? Their current one stops working and they’re signed out.')) busy(b, async function () { var r = await post('/api/clinic/members/' + id + '/reset-password'); MADE = { who: name(id), temp: r.temp_password || '' }; route(); }); },
    phone: function (id, b) { if (confirm('Reset two-step sign-in for ' + name(id) + '? They’re signed out and set it up again next time.')) busy(b, async function () { await post('/api/clinic/members/' + id + '/reset-2fa'); msg('Two-step sign-in was reset.'); route(); }); },
    remove: function (id, b) { if (confirm('Remove ' + name(id) + ' from the clinic? Their sign-in is deleted. This can’t be undone.')) busy(b, async function () { await j('/api/clinic/members/' + id, { method: 'DELETE' }); route(); }); },
    copy: async function (b) { try { await navigator.clipboard.writeText(MADE.temp); b.textContent = 'Copied'; } catch (x) { alert('Select the password and copy it.'); } }
  };
})();
