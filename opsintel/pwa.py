"""Althais as an installable app (PWA): manifest, service worker, offline screen, and Web Push for approvals.

    GET  /manifest.webmanifest     name, start_url /ops, standalone, theme colours, icons (192, 512, maskable)
    GET  /sw.js                    the service worker (scope /). It only touches /ops pages and the app shell:
                                   network-first for /ops pages with an offline screen, network-first with a cached copy
                                   for the shell (/static/ops/*.js, /static/pwa/*, icons). It never caches /api/ or any
                                   page with clinic data, and it empties its caches on /logout and /login.
    GET  /offline                  "You're offline — reconnect to see live operations."

    GET  /api/ops/push/config      {enabled, public_key}; enabled only when VAPID keys are set
    POST /api/ops/push/subscribe   {endpoint, keys: {p256dh, auth}}  (this person, this org)
    POST /api/ops/push/unsubscribe {endpoint}
    POST /api/ops/push/test        "Notifications are on" to this person's own devices

Notifications (VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY, VAPID_SUBJECT) go to everyone in the org who opted in, when:
    a HIGH or MEDIUM action starts waiting for approval (Ops Agents sensor actions and Althais's own engine actions)
    an Ops Agents sensor goes offline (no heartbeat for 2 minutes)
A payload is a fixed sentence and a link (/ops#approvals/s12). It never carries clinic, patient or action details.
Sends happen after the database commit, in a background thread, and dead subscriptions (404/410) are removed.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import re
import threading
from typing import Callable, List, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from sqlalchemy import event, select
from sqlalchemy.orm import Session

import agent_loop as al
from opsintel import models as m
from opsintel.api import _body, _db, _who

router = APIRouter()

THEME = "#1b1b1a"            # --ink: the sidebar mark and buttons
BACKGROUND = "#f5f4f0"       # --bg
SHELL_VERSION = "althais-shell-v1"

# ── manifest, service worker, offline screen ─────────────────────────────────────────────────────────────────

MANIFEST = {
    "id": "/ops", "name": "Althais", "short_name": "Althais", "description": "Operational intelligence for your clinic.",
    "start_url": "/ops", "scope": "/", "display": "standalone", "orientation": "any",
    "theme_color": THEME, "background_color": BACKGROUND,
    "icons": [
        {"src": "/static/favicon/android-chrome-192x192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/static/favicon/android-chrome-512x512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        {"src": "/static/pwa/maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        {"src": "/static/pwa/maskable-192.png", "sizes": "192x192", "type": "image/png", "purpose": "maskable"},
    ],
    "shortcuts": [{"name": "Approvals", "url": "/ops#approvals", "icons": [{"src": "/static/favicon/android-chrome-192x192.png", "sizes": "192x192"}]}],
}

SHELL = ["/offline", "/manifest.webmanifest", "/static/favicon/android-chrome-192x192.png", "/static/favicon/android-chrome-512x512.png",
         "/static/pwa/maskable-512.png", "/static/favicon/apple-touch-icon.png", "/static/ops/pwa.js",
         "/static/ops/team.js", "/static/ops/people.js", "/static/ops/platform.js", "/static/ops/workforce.js", "/static/ops/chat.js",
         "/static/ops/graph.js", "/static/ops/intelligence.js", "/static/ops/observe.js",
         "/static/ops/orbs.js", "/static/ops/tabs.js", "/static/ops/places.js", "/static/ops/tabs.css"]

SW = r"""// Althais service worker (opsintel/pwa.py). Caches the app shell only: never /api/, never a page with clinic data.
const CACHE = '__VERSION__';
const SHELL = __SHELL__;
const isShell = (u) => u.origin === location.origin && (u.pathname.startsWith('/static/ops/') || u.pathname.startsWith('/static/pwa/') ||
  u.pathname.startsWith('/static/favicon/') || u.pathname === '/manifest.webmanifest' || u.pathname === '/offline');
const wipe = () => caches.keys().then((ks) => Promise.all(ks.map((k) => caches.delete(k))));

self.addEventListener('install', (ev) => { ev.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting())); });
self.addEventListener('activate', (ev) => {
  ev.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('message', (ev) => { if (ev.data === 'logout') ev.waitUntil(wipe()); });

self.addEventListener('fetch', (ev) => {
  const req = ev.request, u = new URL(req.url);
  if (req.method !== 'GET' || u.origin !== location.origin || u.pathname.startsWith('/api/')) return;   // never touched
  if (req.mode === 'navigate') {
    if (u.pathname === '/logout' || u.pathname.startsWith('/login')) { ev.waitUntil(wipe()); return; }  // signing out: empty the caches
    if (u.pathname === '/ops' || u.pathname.startsWith('/ops/')) {
      // network-first; the page itself (it names the user and org) is never stored
      ev.respondWith(fetch(req).catch(() => caches.match('/offline')));
    }
    return;
  }
  if (isShell(u)) {
    ev.respondWith(fetch(req).then((r) => {
      if (r.ok) { const copy = r.clone(); caches.open(CACHE).then((c) => c.put(req, copy)); }
      return r;
    }).catch(() => caches.match(req)));
  }
});

// Web Push: the payload is a fixed sentence and a link; nothing about the clinic.
self.addEventListener('push', (ev) => {
  let d = {};
  try { d = ev.data ? ev.data.json() : {}; } catch (x) { d = {}; }
  ev.waitUntil(self.registration.showNotification(d.title || 'Althais', {
    body: d.body || 'Something needs your attention', tag: d.tag || 'althais', data: { url: d.url || '/ops' },
    icon: '/static/favicon/android-chrome-192x192.png', badge: '/static/favicon/android-chrome-192x192.png',
  }));
});
self.addEventListener('notificationclick', (ev) => {
  ev.notification.close();
  const url = new URL((ev.notification.data && ev.notification.data.url) || '/ops', location.origin);
  if (url.origin !== location.origin) return;
  ev.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((ws) => {
    for (const w of ws) {
      if (new URL(w.url).pathname === '/ops' && 'focus' in w) { w.navigate(url.href); return w.focus(); }
    }
    return self.clients.openWindow(url.href);
  }));
});
"""

OFFLINE = """<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<meta name=theme-color content="__THEME__"><title>Offline · Althais</title><link rel=manifest href="/manifest.webmanifest">
<style>:root{--bg:#f5f4f0;--ink:#1b1b1a;--muted:#8a867f}@media (prefers-color-scheme:dark){:root{--bg:#121211;--ink:#ecebe8;--muted:#8d8981}}
body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:340px;padding:24px;text-align:center}img{width:72px;height:72px;border-radius:16px}h1{font-size:20px;font-weight:600;margin:18px 0 6px}
p{color:var(--muted);margin:0 0 22px}button{min-height:44px;padding:0 22px;border:0;border-radius:10px;background:var(--ink);color:var(--bg);font:inherit;cursor:pointer}</style></head>
<body><main><img src="/static/favicon/android-chrome-192x192.png" alt=""><h1>You’re offline — reconnect to see live operations.</h1>
<p>Althais doesn’t keep clinic data on this device, so there’s nothing to show until you’re back online.</p>
<button onclick="location.href='/ops'">Try again</button></main>
<script>addEventListener('online',()=>location.href='/ops')</script></body></html>""".replace("__THEME__", THEME)


@router.get("/manifest.webmanifest")
def manifest():
    return Response(json.dumps(MANIFEST), media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})


@router.get("/sw.js")
def service_worker():
    body = SW.replace("__VERSION__", SHELL_VERSION).replace("__SHELL__", json.dumps(SHELL))
    return Response(body, media_type="application/javascript", headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@router.get("/offline", response_class=HTMLResponse)
def offline():
    return HTMLResponse(OFFLINE)


HEAD_TAGS = (f'<link rel=manifest href="/manifest.webmanifest"><meta name=theme-color content="{THEME}">'
             '<meta name=apple-mobile-web-app-capable content=yes><meta name=mobile-web-app-capable content=yes>'
             '<meta name=apple-mobile-web-app-status-bar-style content=default><meta name=apple-mobile-web-app-title content=Althais>'
             '<link rel=apple-touch-icon href="/static/favicon/apple-touch-icon.png">')

# ── Web Push ─────────────────────────────────────────────────────────────────────────────────────────────────

def keys() -> Optional[dict]:
    pub, priv = os.getenv("VAPID_PUBLIC_KEY", "").strip(), os.getenv("VAPID_PRIVATE_KEY", "").strip()
    if not pub or not priv:
        return None
    return {"public": pub, "private": priv, "subject": os.getenv("VAPID_SUBJECT", "").strip() or "mailto:ops@example.com"}


# Every payload comes from here: a fixed title, a fixed sentence and an in-app link. Nothing else is ever sent.
MESSAGES = {
    "approval": "New action needs approval",
    "sensor_offline": "An Ops Agents sensor went offline",
    "test": "Notifications are on",
}
URL_OK = re.compile(r"^/ops(#(approvals(/[as]\d+)?|integrations))?$")


def payload(kind: str, ref: str = "") -> dict:
    if kind == "approval":
        if not re.fullmatch(r"[as]\d+", ref):
            raise ValueError("approval ref must be a<id> or s<id>")
        url, tag = f"/ops#approvals/{ref}", f"approval-{ref}"
    elif kind == "sensor_offline":
        url, tag = "/ops#integrations", f"sensor-offline-{int(ref or 0)}"
    elif kind == "test":
        url, tag = "/ops", "test"
    else:
        raise ValueError(kind)
    return {"title": "Althais", "body": MESSAGES[kind], "url": url, "tag": tag}


def _webpush(sub: m.OpsPushSubscription, data: dict, k: dict) -> int:
    """Send one push. Returns the push service's status code (201 ok; 404/410 = gone)."""
    from pywebpush import WebPushException, webpush
    try:
        r = webpush({"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}}, json.dumps(data),
                    vapid_private_key=k["private"], vapid_claims={"sub": k["subject"]}, ttl=3600, timeout=10)
        return r.status_code
    except WebPushException as e:
        return e.response.status_code if e.response is not None else 0


SEND: Callable[[m.OpsPushSubscription, dict, dict], int] = _webpush      # tests replace this


def deliver(org: str, data: dict, user_id: Optional[int] = None) -> int:
    """Send `data` to the org's subscriptions (or one person's). Removes dead ones. Returns how many were accepted."""
    k = keys()
    if not k:
        return 0
    from auth import SessionLocal
    sent = 0
    with SessionLocal() as db:
        al.scope(db, org)
        q = select(m.OpsPushSubscription).where(m.OpsPushSubscription.org_key == org)
        if user_id is not None:
            q = q.where(m.OpsPushSubscription.user_id == user_id)
        for sub in db.scalars(q).all():
            code = SEND(sub, data, k)
            if code in (404, 410):
                db.delete(sub)
            elif 200 <= code < 300:
                sub.last_sent_at, sub.failures = m.now(), 0
                sent += 1
            else:
                sub.failures = (sub.failures or 0) + 1
        db.commit()
    return sent


SYNC = False      # tests: send inline instead of in a thread


def _dispatch(items: List[tuple]) -> None:
    def run():
        for org, data in items:
            try:
                deliver(org, data)
            except Exception as e:                       # a push problem must never break the request that caused it
                print(f"[PUSH] {type(e).__name__}", flush=True)
    if SYNC:
        run()
    else:
        threading.Thread(target=run, daemon=True).start()


def queue(db: Session, org: str, kind: str, ref: str = "") -> None:
    """Send after this session commits (never for work that is rolled back)."""
    db.connection()                                  # inside a transaction, so a rollback drops the queue
    db.info.setdefault("push_queue", []).append((org, payload(kind, ref)))


@event.listens_for(Session, "after_commit")
def _after_commit(session):
    items = session.info.pop("push_queue", None)
    if items and keys():
        _dispatch(items)


@event.listens_for(Session, "after_rollback")
def _after_rollback(session):
    session.info.pop("push_queue", None)


def wants_push(risk: str) -> bool:
    return (risk or "").strip().lower() in ("high", "medium")


# ── sensor offline watch ─────────────────────────────────────────────────────────────────────────────────────

OFFLINE_AFTER = dt.timedelta(minutes=2)


def check_offline(db: Session) -> int:
    """One push per outage: a token whose last heartbeat is over 2 minutes old and not yet notified for it."""
    cutoff = m.now() - OFFLINE_AFTER
    rows = db.scalars(select(m.OpsSensorToken).where(m.OpsSensorToken.revoked_at.is_(None), m.OpsSensorToken.last_heartbeat_at.is_not(None),
                                                     m.OpsSensorToken.last_heartbeat_at < cutoff)).all()
    n = 0
    for t in rows:
        if t.offline_notified_at and t.offline_notified_at >= t.last_heartbeat_at:
            continue
        t.offline_notified_at = m.now()
        queue(db, t.org_key, "sensor_offline", str(t.id))
        n += 1
    db.commit()
    return n


async def watch(every: int = 30) -> None:
    from auth import SessionLocal
    while True:
        try:
            def tick():
                with SessionLocal() as db:
                    check_offline(db)
            await asyncio.to_thread(tick)
        except Exception as e:                           # keep watching
            print(f"[PUSH] watch: {type(e).__name__}", flush=True)
        await asyncio.sleep(every)


def start_watch() -> None:
    if os.getenv("SENSOR_WATCH_DISABLED") == "1":
        return
    asyncio.get_event_loop().create_task(watch())


# ── the people's side ────────────────────────────────────────────────────────────────────────────────────────

B64 = re.compile(r"^[A-Za-z0-9_\-=]{16,255}$")


@router.get("/api/ops/push/config")
def push_config(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    k = keys()
    mine = db.scalars(select(m.OpsPushSubscription.endpoint).where(m.OpsPushSubscription.org_key == org,
                                                                   m.OpsPushSubscription.user_id == u.id)).all()
    return {"enabled": bool(k), "public_key": k["public"] if k else "", "devices": len(mine)}


@router.post("/api/ops/push/subscribe")
async def push_subscribe(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    if not keys():
        return JSONResponse({"error": "Push isn't set up on this server (VAPID keys)."}, status_code=503)
    b = await _body(request)
    ep, kk = str(b.get("endpoint") or ""), b.get("keys") or {}
    if not ep.startswith("https://") or len(ep) > 1000 or not B64.match(str(kk.get("p256dh") or "")) or not B64.match(str(kk.get("auth") or "")):
        return JSONResponse({"error": "Not a valid push subscription."}, status_code=400)
    sub = db.scalar(select(m.OpsPushSubscription).where(m.OpsPushSubscription.endpoint == ep))
    if sub is not None and (sub.org_key != org or sub.user_id != u.id):
        db.delete(sub)                                   # the browser changed hands: it belongs to whoever is signed in now
        db.flush()
        sub = None
    if sub is None:
        sub = m.OpsPushSubscription(org_key=org, user_id=u.id, endpoint=ep, p256dh=kk["p256dh"], auth=kk["auth"],
                                    user_agent=(request.headers.get("user-agent") or "")[:160])
        db.add(sub)
    else:
        sub.p256dh, sub.auth = kk["p256dh"], kk["auth"]
    al.audit(db, org, u.email, "ops_push_subscribed", detail="a device turned on approval notifications")
    db.commit()
    return {"ok": True}


@router.post("/api/ops/push/unsubscribe")
async def push_unsubscribe(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    ep = str((await _body(request)).get("endpoint") or "")
    sub = db.scalar(select(m.OpsPushSubscription).where(m.OpsPushSubscription.endpoint == ep, m.OpsPushSubscription.org_key == org,
                                                        m.OpsPushSubscription.user_id == u.id))
    if sub is not None:
        db.delete(sub)
        al.audit(db, org, u.email, "ops_push_unsubscribed", detail="a device turned off approval notifications")
    db.commit()
    return {"ok": True}


@router.post("/api/ops/push/test")
def push_test(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    if not keys():
        return JSONResponse({"error": "Push isn't set up on this server (VAPID keys)."}, status_code=503)
    return {"sent": deliver(org, payload("test"), user_id=u.id)}
