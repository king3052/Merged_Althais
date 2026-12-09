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

## Ports (local)

- Althais runs on `$PORT`: 8010 locally (`PORT=8010 ./venv/bin/uvicorn tmp.local_login:app --port $PORT`).
- Ops Agents uses 8000 (API) and 5173 (dashboard).
- See `~/Projects/ops-agents/RUNBOOK.md`.
