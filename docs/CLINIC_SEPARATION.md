# Keeping clinics apart

`tenancy.py`. One clinic must never see another's records, even when some code forgets to filter.

| Layer | What it does |
|---|---|
| One key per clinic | Rows are filed under the clinic's name, or `org_` + its name without punctuation. A new clinic whose name would share a key with one already here is refused (sign-up, naming an account's clinic, /admin add and rename). An account with no clinic has a key of its own. |
| Every request is pinned | `auth.current_user()` tells `tenancy` whose request it is. Every database session opened during that request sees that clinic only. |
| The database refuses | Row-level security on every table that holds a clinic's rows (129). Older tables have the policy `<table>_clinic`; the agent and ops tables keep their own, stricter one. A request with nobody signed in sees nothing. |
| It fails closed | At startup and about every 10 minutes the app proves this on its own database. On a live server, if the proof fails, real clinics get "Althais is paused" and we get an alert. Test clinics (`BILLING_SANDBOX_ORGS`) and /admin keep working. `/api/health` says `clinics_separate`. |

## Rules for new code

- A new table with an `org_key` is covered at the next start, with nothing to add. A table that holds a clinic's files **without** an `org_key` goes in `tenancy.CHILDREN`.
- A link, device token or invitation: `tenancy.owned(db, query)` finds the row whoever's it is, then limits the session to its clinic.
- `with tenancy.as_system(db):` sees every clinic. Use it for one lookup, and say why.
- Raw `engine.connect()` doesn't say who it is, so the rule lets it through (that keeps the previous version working during a deploy or a rollback). Never read a clinic's rows with one.
- Work outside a request (nightly jobs) sees every clinic in the older tables: go one clinic at a time with `agent_loop.tenant(org)`.

## What it doesn't cover

- Althais's admins see every clinic.
- Two people in the same clinic: that's roles, not this.
- Someone with the database password.
- Rows named `__...` are Althais's own (code tables, payer patterns) and every clinic can read them. Never put a patient there.
- `org_memberships` (which logins belong to which clinics) and `admin_audit_log` are not under the rule. Neither holds patient data.

## If /admin says clinics aren't kept separate

The line under it says why. "Superuser or can bypass": `DATABASE_URL` uses the wrong database user; use an ordinary one that owns the tables. "No rule on ...": a table was locked at startup; deploy again. "Its name is too close to another clinic's": rename the newer clinic in /admin.

Tests: `tests/test_tenancy.py`, and `tests/tenancy_pg.py` (the whole app on a real Postgres, with routes that forget to filter on purpose).
