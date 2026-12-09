# Deploy notes

## Ops Console (beta): TEMPORARY

This is the Ops Agents dashboard shown inside Althais in an iframe, for admins only. Remove it when the Ops views are fully ported into Althais.

### Environment variables

| Where | Variable | Default | Meaning |
|---|---|---|---|
| Althais | `OPS_CONSOLE_ENABLED` | off | `1` shows **Operations → Ops Console (beta)** to admins. Any other value, or unset: the nav entry isn't sent and `/api/ops/console` answers 404. |
| Althais | `OPS_AGENTS_DASHBOARD_URL` | `http://localhost:5173` | Where the Ops Agents dashboard runs. |
| Ops Agents | `OPS_EMBED_ALLOWED_ORIGINS` | `http://localhost:8010` | Space-separated origins allowed to frame the dashboard. Sent as `Content-Security-Policy: frame-ancestors 'self' <origins>`. Read from the environment or `ops-agents/.env`. Set it to Althais's exact origin, e.g. `https://app.althais.example`. |

Access:

- Admins only. Althais has no "owner" role today; `owner` is accepted if one is added.
- Everyone else gets 403 from `/api/ops/console`, and their `/ops` page doesn't include the console script at all.

If the dashboard can't be shown, the page says *"Ops Agents dashboard isn't reachable at <URL>. Make sure it's running."* and offers **Open in new tab**. That happens when:

- nothing answers at the URL;
- `frame-ancestors` blocks it because the Althais origin isn't in `OPS_EMBED_ALLOWED_ORIGINS`;
- the dashboard doesn't say it loaded within 6 s.

The dashboard reports that it loaded with a data-less `postMessage`, sent only to the allowed origins.

### How to remove it

1. Delete `opsintel/ops_console.py`.
2. Delete `static/ops/console.js`.
3. Delete `tests/test_ops_console.py`.
4. In `main.py`, delete the two lines marked `TEMPORARY: Ops Console`, i.e. the `from opsintel import ops_console …` line and `app.include_router(ops_console.router)`.
5. In `opsintel/api.py`, in the `/ops` route, delete the `from opsintel import ops_console …` line and restore the return line to:
   ```python
   return HTMLResponse(PAGE.replace("__ME__", me_json), headers={"Cache-Control": "no-store"})
   ```
6. Unset `OPS_CONSOLE_ENABLED` and `OPS_AGENTS_DASHBOARD_URL`.
7. In Ops Agents, optionally remove the `frame-ancestors` header from `dashboard/vite.config.js` and the `postMessage` block at the end of `dashboard/src/main.jsx`. Keeping the header is harmless and safer.

Check that nothing is left:

```bash
grep -rn "ops_console\|console.js\|OPS_CONSOLE" --include=*.py --include=*.js --include=*.md .
```

## Installable app (PWA) and push notifications

Althais can be installed from the browser as an app, on phones and on desktops. Installed, it opens `/ops` in its own window. Nothing here is temporary.

- **Manifest and service worker:** `/manifest.webmanifest`, `/sw.js` and `/offline`, served by `opsintel/pwa.py`. Install needs HTTPS (or `localhost`).
- **What the service worker caches:** only the app shell (scripts, icons, the manifest and the offline page). It never caches `/api` responses or the `/ops` page itself, which carries the signed-in user. Pages are fetched network-first. With no network, the offline screen shows: "You're offline — reconnect to see live operations."
- **Sign-out:** signing out (or reaching `/login`) empties the service worker's caches.
- **Idle sign-out:** this is the clinic's existing idle timeout (`session-guard.js`, 15 minutes by default, set per clinic under its security policy). It now covers `/ops` too.

### Push notifications

| Variable | Meaning |
|---|---|
| `VAPID_PUBLIC_KEY` | Public key, base64url, uncompressed P-256 point (65 bytes). |
| `VAPID_PRIVATE_KEY` | Private key, base64url, raw 32 bytes. Keep it secret: put it in the secret manager, never in the repo. |
| `VAPID_SUBJECT` | Contact for the push services, e.g. `mailto:ops@your-domain`. |
| `SENSOR_WATCH_DISABLED` | `1` turns off the background check that notifies when an Ops Agents sensor goes offline (the tests set this). |

Without both keys, push is off: **App & notifications** says so, and `/api/ops/push/*` answers 503.

Generate a key pair once per environment. If you change the keys, every device must turn notifications on again.

```bash
./venv/bin/python -c "from cryptography.hazmat.primitives.asymmetric import ec; from cryptography.hazmat.primitives import serialization as s; import base64; k=ec.generate_private_key(ec.SECP256R1()); b=lambda x: base64.urlsafe_b64encode(x).rstrip(b'=').decode(); print('VAPID_PUBLIC_KEY='+b(k.public_key().public_bytes(s.Encoding.X962,s.PublicFormat.UncompressedPoint))); print('VAPID_PRIVATE_KEY='+b(k.private_numbers().private_value.to_bytes(32,'big')))"
```

**When a notification is sent:**

- A new HIGH- or MEDIUM-risk action waits for approval. This covers both Althais's own actions and actions from an Ops Agents sensor.
- An Ops Agents sensor misses heartbeats for 2 minutes. It notifies once per outage.

**Who receives it:** every subscribed device in that organisation.

**What it contains:** only a fixed sentence ("New action needs approval" / "An Ops Agents sensor went offline") and a link such as `/ops#approvals/s42`. It never includes clinic, patient or action details. Opening the link requires being signed in.

**When it is sent:** only after the database commit. If the transaction rolls back, nothing is sent.

**Subscriptions:**

- Stored in `ops_push_subscriptions` (migration 12), per user and organisation, under row-level security on Postgres.
- Push services that answer 404/410 have their subscription deleted.
- Users turn notifications on and off under **Configuration → App & notifications**. That page also has **Send a test**.

iPhone and iPad support Web Push only for apps installed to the Home Screen (iOS/iPadOS 16.4+). Native store apps are covered in [NATIVE_APPS.md](NATIVE_APPS.md).

## Ports (local)

- Althais runs on `$PORT`: 8010 locally (`PORT=8010 ./venv/bin/uvicorn tmp.local_login:app --port $PORT`).
- Ops Agents uses 8000 (API) and 5173 (dashboard).
- See `~/Projects/ops-agents/RUNBOOK.md`.
