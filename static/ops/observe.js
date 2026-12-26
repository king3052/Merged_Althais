/* Observation (opsintel/observe_api.py): which applications are observed, who is enrolled, the policy, and the events
   collected. Every number is a count of stored events; with nothing collected the page says so. All text is escaped. */
(function () {
  'use strict';
  var D = null;                                   // last /api/ops/observe response
  var dt = function (iso) { return iso ? new Date(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—'; };
  var n = function (v) { return (v || 0).toLocaleString(); };
  function sec(t, body, extra) { return '<section class=pf-sec><h2>' + t + (extra || '') + '</h2>' + body + '</section>'; }
  function empty(t) { return '<div class=empty>' + t + '</div>'; }
  function num(k, v, s, tone) { return '<div class="pf-num ' + (tone || '') + '"><span class=k>' + k + '</span><span class=v>' + v + '</span><span class=s>' + e(s) + '</span></div>'; }
  function bars(rows) {
    var max = Math.max.apply(null, rows.map(function (r) { return r.value; }).concat([1]));
    return '<div class=pf-bars>' + rows.map(function (r) {
      return '<div class=pf-bar><span class=l title="' + e(r.label) + '">' + e(r.label) + '</span><span class=b><i style="width:' + (r.value / max * 100) + '%"></i></span><span class=v>' + n(r.value) + '</span></div>';
    }).join('') + '</div>';
  }
  function days(rows) {
    var max = Math.max.apply(null, rows.map(function (r) { return r.events; }).concat([1])), W = 640, H = 96, step = (W - 20) / rows.length, bw = Math.min(30, step - 6);
    return '<svg class=pf-col viewBox="0 0 ' + W + ' ' + (H + 22) + '" preserveAspectRatio="none" role=img aria-label="Events per day, last 14 days">' + rows.map(function (r, i) {
      var h = r.events / max * H, x = 10 + i * step;
      return '<rect x="' + x + '" y="' + (H - h) + '" width="' + bw + '" height="' + Math.max(h, r.events ? 1 : 0) + '" rx=2><title>' + e(r.day) + ': ' + n(r.events) + ' events</title></rect>' +
        '<text x="' + (x + bw / 2) + '" y="' + (H + 15) + '" text-anchor=middle>' + e(r.day.slice(5)) + '</text>';
    }).join('') + '</svg>';
  }
  var CAP = { clicks: ['Clicks', 'buttons and links, by label'], fields: ['Form fields', 'label, type, keystroke count, pasted or typed; never the value'],
    forms: ['Forms', 'start, submit and duration'], navigation: ['Navigation', 'page path with ids and query strings removed'],
    tabs: ['Tab switches', 'between approved applications'], clipboard: ['Copy and paste', 'that it happened and its length; never the text'], idle: ['Idle time', 'start and duration'] };
  var ACT = { click: 'Click', field_focus: 'Field focus', field_change: 'Field changed', form_submit: 'Form submitted', navigate: 'Navigate', tab_activate: 'Switched to app',
    tab_leave: 'Left app', copy: 'Copy', paste: 'Paste', task_start: 'Task started', task_end: 'Task finished', idle_start: 'Idle', idle_end: 'Back from idle',
    app_focus: 'App focus', window_switch: 'Window switch' };
  var ST = { active: ['green', 'Active'], paused: ['orange', 'Paused'], revoked: ['gray', 'Revoked'] };
  function dur(ms) { return !ms ? '' : ms < 1000 ? ms + ' ms' : ms < 60000 ? (ms / 1000).toFixed(1) + ' s' : Math.round(ms / 60000) + ' min'; }
  function metaText(m) {
    var b = [];
    if (m.keys != null) b.push(m.keys + ' keys');
    if (m.pasted) b.push('pasted');
    if (m.fields != null) b.push(m.fields + ' fields');
    if (m.chars != null) b.push(m.chars + ' chars');
    if (m.from_app) b.push('from ' + m.from_app);
    return b.join(' · ');
  }

  async function page() {
    D = await j('/api/ops/observe');
    var p = D.policy, t = D.totals, ed = D.can_edit;
    var status = p.status === 'active' ? (p.sites.length ? 'on' : 'waiting') : p.status;
    var strip = '<div class="pf-stop ' + (p.status !== 'active' ? 'on' : '') + '"><div><b>Observation is ' +
      { on: 'on', waiting: 'on, but no applications are approved yet', paused: 'paused for the whole organization', terminated: 'ended' }[status] + '</b>' +
      '<span class=small>' + (p.status === 'active' ? 'Enrolled browsers observe only the approved applications below, and only after the employee allows each one. Employees can pause at any time.' :
        p.status === 'paused' ? 'Nothing is collected from any browser until an admin resumes.' : 'Nothing is collected. Enrolled browsers show that observation ended.') + '</span></div>' +
      (ed ? (p.status === 'active' ? '<button class="btn danger" onclick="OpsObserve.status(\'paused\',this)">Pause for everyone</button>' :
        '<button class=btn onclick="OpsObserve.status(\'active\',this)">Resume observation</button>') +
        (p.status !== 'terminated' ? '<button class="btn ghost" onclick="OpsObserve.status(\'terminated\',this)">End observation</button>' : '') : '') + '</div>';

    var nums = '<div class=pf-nums>' + num('Enrolled employees', n(t.enrolled), t.observing + ' observing now', 'green') + num('Approved applications', n(p.sites.length), t.apps_seen + ' with events') +
      num('Events collected', n(t.events), n(t.last_24h) + ' in the last 24 hours', 'purple') + num('Last event', t.last_event_at ? agoText(t.last_event_at) + '' : '—', t.last_event_at ? dt(t.last_event_at) : 'nothing collected yet') +
      num('Retention', p.retention_days + ' days', 'older events are deleted') + '</div>';

    var siteRows = p.sites.map(function (s, i) {
      var seen = D.apps.filter(function (a) { return a.app === s.app; })[0];
      return '<tr><td><b>' + e(s.app) + '</b>' + (/synthetic/i.test(s.app + s.match) ? ' <span class=syn>SYNTHETIC</span>' : '') + '</td><td class=mono>' + e(s.match) + '</td><td class=r>' + (seen ? n(seen.events) : '0') + '</td><td>' + (seen ? agoText(seen.last_at) + '' : '—') + '</td>' +
        (ed ? '<td class=r><button class="btn sm ghost" onclick="OpsObserve.removeSite(' + i + ',this)">Remove</button></td>' : '') + '</tr>';
    }).join('');
    var host = D.server.replace(/^https?:\/\//, '');
    var sites = '<div class=panel>' + (siteRows ? '<table class="tbl pf-t"><thead><tr><th>Application</th><th>Address</th><th class=r>Events</th><th>Last event</th>' + (ed ? '<th></th>' : '') + '</tr></thead><tbody>' + siteRows + '</tbody></table>' :
      empty('No applications approved. Nothing is observed until at least one is.')) +
      (ed ? '<div class=row style="padding:12px 14px;border-top:1px solid var(--line2)"><input id=obs-app placeholder="Application name" style="width:180px"><input id=obs-match placeholder="tms.example.com or host/path" style="flex:1">' +
        '<button class=btn onclick="OpsObserve.addSite(this)">Approve</button>' +
        (!ME.demo || p.sites.some(function (s) { return s.match.indexOf('/synthetic/freight') > 0; }) ? '' : '<button class="btn ghost" onclick="OpsObserve.freight(this)">Approve the SYNTHETIC freight apps</button>') + '</div>' +
        '<div class="small muted" style="padding:0 14px 12px">Use a host (all of it) or a host and path prefix. Query strings and record ids in paths are never stored. ' + (ME.demo ? 'The <a href="/synthetic/freight/" target=_blank>synthetic freight apps</a> on ' + e(host) + ' are made up, for trying this out.' : '') + '</div>' : '') + '</div>';

    var capture = '<div class="panel obs-cap">' + Object.keys(CAP).map(function (k) {
      return '<label><input type=checkbox data-cap="' + k + '"' + (p.capture[k] ? ' checked' : '') + (ed ? '' : ' disabled') + '><span><b>' + CAP[k][0] + '</b><span class="small muted">' + CAP[k][1] + '</span></span></label>';
    }).join('') +
      '<label><input type=checkbox id=obs-hc' + (p.healthcare_mode ? ' checked' : '') + (ed ? '' : ' disabled') + '><span><b>Healthcare mode</b><span class="small muted">shorter labels, dates of birth redacted; on by default. Sensitive workflows need separate compliant handling.</span></span></label>' +
      '<div class=obs-num><label>Keep events for <input type=number id=obs-ret min=1 max=730 value="' + p.retention_days + '"' + (ed ? '' : ' disabled') + ' style="width:70px"> days</label>' +
      '<label>Idle after <input type=number id=obs-idle min=15 max=3600 value="' + p.idle_seconds + '"' + (ed ? '' : ' disabled') + ' style="width:70px"> seconds</label></div>' +
      (ed ? '<div class=row><button class=btn onclick="OpsObserve.saveCapture(this)">Save privacy settings</button><span class="small muted">Policy v' + p.version + (p.updated_by ? ' · ' + e(p.updated_by) : '') + '</span></div>' : '') +
      '<div class="small muted">Never collected: what anyone types, clipboard text, screenshots, passwords, payment details, one-time codes. The browser redacts emails, phone numbers and long numbers before sending, and the server does it again.</div></div>';

    var people = D.enrollments.map(function (x) {
      var s = ST[x.status] || ['gray', x.status];
      return '<tr><td class=mono>' + e(x.pid) + '</td>' + (ed ? '<td>' + e(x.label) + '</td>' : '') + '<td>' + e(x.client) + '</td><td><span class="tag t-' + s[0] + '">' + s[1] + (x.paused_by ? ' by ' + e(x.paused_by) : '') + '</span></td>' +
        '<td>' + dt(x.enrolled_at) + '</td><td>' + (x.last_seen_at ? agoText(x.last_seen_at) + '' : '—') + '</td><td class=r>' + n(x.events) + '</td>' +
        (ed ? '<td class=r>' + (x.status === 'active' ? '<button class="btn sm ghost" onclick="OpsObserve.enr(' + x.id + ',\'pause\',this)">Pause</button>' : '') +
          (x.status === 'paused' && x.paused_by === 'admin' ? '<button class="btn sm ghost" onclick="OpsObserve.enr(' + x.id + ',\'resume\',this)">Resume</button>' : '') +
          (x.status !== 'revoked' ? '<button class="btn sm ghost" onclick="OpsObserve.enr(' + x.id + ',\'revoke\',this)">Revoke</button>' : '') + '</td>' : '') + '</tr>';
    }).join('');
    var invites = D.invites.map(function (i) { return '<span class=tag>' + e(i.label) + ' · expires ' + dt(i.expires_at) + ' <a href="#" onclick="OpsObserve.revokeInvite(' + i.id + ',this);return false">revoke</a></span>'; }).join(' ');
    var enroll = sec('Employees', '<div class=panel>' + (people ? '<table class="tbl pf-t"><thead><tr><th>Employee id</th>' + (ed ? '<th>Who</th>' : '') + '<th>Client</th><th>Status</th><th>Enrolled</th><th>Last seen</th><th class=r>Events</th>' + (ed ? '<th></th>' : '') + '</tr></thead><tbody>' + people + '</tbody></table>' :
      empty('Nobody is enrolled. Invite an employee, then they install the extension and paste their key.')) +
      (ed ? '<div class=row style="padding:12px 14px;border-top:1px solid var(--line2)"><input id=obs-who placeholder="Who is this for (name or team)" style="flex:1"><button class=btn onclick="OpsObserve.invite(this)">Create enrollment key</button></div>' +
        '<div id=obs-key></div>' + (invites ? '<div class="small" style="padding:0 14px 12px">Open keys: ' + invites + '</div>' : '') : '') + '</div>',
      ' <span class="small muted">Events carry a pseudonymous id; ' + (ed ? 'only admins see who it is.' : 'admins see who it is.') + '</span>');

    var acts = D.actions.map(function (a) { return { label: ACT[a.action] || a.action, value: a.events }; });
    var apps = D.apps.map(function (a) { return { label: a.app + (a.approved ? '' : ' (no longer approved)'), value: a.events }; });
    var activity = t.events ? '<div class=pf-grid2b><div class="panel" style="padding:12px 14px"><h4 style="margin:0 0 8px">By application</h4>' + bars(apps) + '</div><div class="panel" style="padding:12px 14px"><h4 style="margin:0 0 8px">By interaction</h4>' + bars(acts) + '</div></div>' +
      '<div class=panel style="padding:12px 14px;margin-top:12px"><h4 style="margin:0 0 6px">Events per day, last 14 days</h4>' + days(D.days) + '</div>' : empty('No events collected yet. They appear here as enrolled browsers send them.');
    var recent = D.recent.map(function (r) {
      return '<tr><td>' + dt(r.ts) + '</td><td class=mono>' + e(r.pid) + '</td><td>' + e(r.app) + '</td><td class=mono>' + e(r.page) + '</td><td>' + e(ACT[r.action] || r.action) + '</td><td>' + e(r.label) + (r.field_kind ? ' <span class="small muted">' + e(r.field_kind) + '</span>' : '') + '</td><td class=small>' + e([dur(r.duration_ms), metaText(r.meta)].filter(Boolean).join(' · ')) + '</td></tr>';
    }).join('');

    var dl = '<a class=btn href="/ops/observe/althais-observer.zip">Download the browser extension</a>';
    return header('Observation', 'How work is actually done in your approved web applications, observed with each employee’s consent. This is what Althais’s process engine will learn workflows from.', dl) +
      strip + nums +
      '<div class=pf-grid2b><div>' + sec('Approved applications', sites) + enroll + '</div><div>' + sec('What is collected', capture) +
      sec('Install', '<div class="panel" style="padding:12px 14px"><ol class="small obs-steps"><li><a href="/ops/observe/althais-observer.zip">Download the extension</a> and unzip it.</li><li>Open <span class=mono>chrome://extensions</span> (Edge: <span class=mono>edge://extensions</span>), turn on <b>Developer mode</b>, choose <b>Load unpacked</b> and pick the <span class=mono>althais-observer</span> folder.</li><li>The extension opens its setup page. Paste the enrollment key, read what is collected, agree, and press <b>Enroll</b>.</li><li>Press <b>Allow approved sites</b> in the toolbar popup. The badge shows <b>ON</b> on approved sites.</li></ol><div class="small muted">Chrome and Edge, Manifest V3. Store listing and managed (policy) install: future.</div></div>') + '</div></div>' +
      sec('Event activity', activity) +
      sec('Recent events', recent ? '<div class=panel><table class="tbl pf-t obs-recent"><thead><tr><th>When</th><th>Employee</th><th>Application</th><th>Page</th><th>Interaction</th><th>Element</th><th>Detail</th></tr></thead><tbody>' + recent + '</tbody></table></div>' : empty('Nothing yet.'),
        ed && t.events ? '<button class="btn sm ghost" style="margin-left:auto" onclick="OpsObserve.wipe(this)">Delete all collected events</button>' : '');
  }

  async function put(body, btn) {
    if (btn) btn.disabled = true;
    try { await j('/api/ops/observe/policy', { method: 'PUT', body: JSON.stringify(body) }); route(); }
    catch (x) { alert(x.message); if (btn) btn.disabled = false; }
  }
  window.OpsObserve = {
    page: page,
    status: function (s, btn) {
      if (s === 'terminated' && !confirm('End observation for the whole organization? Every enrolled browser stops collecting. You can resume later.')) return;
      put({ status: s }, btn);
    },
    addSite: function (btn) {
      var m = $('obs-match').value.trim(), a = $('obs-app').value.trim();
      if (!m) { $('obs-match').focus(); return; }
      put({ sites: D.policy.sites.concat([{ match: m, app: a || m }]) }, btn);
    },
    removeSite: function (i, btn) { var s = D.policy.sites.slice(); s.splice(i, 1); put({ sites: s }, btn); },
    freight: function (btn) {
      var h = D.server.replace(/^https?:\/\//, '');
      put({ sites: D.policy.sites.concat([{ match: h + '/synthetic/freight/mail', app: 'Relay Mail (synthetic)' }, { match: h + '/synthetic/freight/tms', app: 'FreightDesk TMS (synthetic)' },
        { match: h + '/synthetic/freight/rates', app: 'Contract Rates (synthetic)' }]) }, btn);
    },
    saveCapture: function (btn) {
      var cap = {};
      document.querySelectorAll('[data-cap]').forEach(function (c) { cap[c.dataset.cap] = c.checked; });
      put({ capture: cap, healthcare_mode: $('obs-hc').checked, retention_days: +$('obs-ret').value, idle_seconds: +$('obs-idle').value }, btn);
    },
    invite: async function (btn) {
      var who = $('obs-who').value.trim();
      if (!who) { $('obs-who').focus(); return; }
      btn.disabled = true;
      try {
        var r = await post('/api/ops/observe/invites', { label: who });
        $('obs-key').innerHTML = '<div class=obs-key><b>Enrollment key for ' + e(who) + '</b><span class="small muted">Shown once. Single use, expires ' + dt(r.expires_at) + '. Send it to them privately.</span>' +
          '<textarea readonly rows=3 onclick="this.select()">' + e(r.key) + '</textarea><button class="btn sm" onclick="navigator.clipboard.writeText(this.previousSibling.value);this.textContent=\'Copied\'">Copy key</button></div>';
        $('obs-who').value = '';
      } catch (x) { alert(x.message); }
      btn.disabled = false;
    },
    revokeInvite: async function (id) { try { await post('/api/ops/observe/invites/' + id + '/revoke'); route(); } catch (x) { alert(x.message); } },
    enr: async function (id, act, btn) {
      if (act === 'revoke' && !confirm('Revoke this enrollment? The browser stops sending and needs a new key to rejoin. Events already collected are kept until retention.')) return;
      btn.disabled = true;
      try { await post('/api/ops/observe/enrollments/' + id + '/' + act); route(); } catch (x) { alert(x.message); btn.disabled = false; }
    },
    wipe: async function (btn) {
      if (!confirm('Delete every observation event collected for this organization? This can’t be undone.')) return;
      btn.disabled = true;
      try { await post('/api/ops/observe/events/delete'); route(); } catch (x) { alert(x.message); btn.disabled = false; }
    }
  };
})();
