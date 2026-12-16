# The test site: test.althais.com

A second copy of the app for trying branches before they reach the live app. It can't touch the live app or its data.

| | Live (app.althais.com) | Test (test.althais.com) |
|---|---|---|
| Deploys from | pushes to `main` (trigger `althais-main`) | pushes to `mvp` or `test/...` (trigger `althais-test`) |
| Cloud Run service | `althais` | `althais-test` |
| Database | the live one (`DATABASE_URL`) | `althais_test`, same instance, separate data (`DATABASE_URL_TEST`) |
| Billing jobs | on | off (`JOBS_DISABLED=1`) |
| Clinics | real | every clinic in test mode (`TEST_SITE=1`): claims go to the sandbox clearinghouse, never a payer |
| Search engines | | told to stay out (robots.txt, `X-Robots-Tag`) |
| Banner | | "TEST SITE · made-up data only" on every page |
| Cost when idle | always one instance | scales to zero |

**Set up once** (Cloud Shell, repo folder): `PROJECT_ID=althais bash deploy/gcloud-test-setup.sh`. Then add the DNS
record it prints (where app.althais.com's record is). After that, every push to `mvp` updates the test site in about
5 minutes (Cloud Build › History).

**Start here:** on the test site the Ops console (/ops) sidebar starts with **Start here** (`/ops#start`): one button loads a whole made-up clinic (task-mining recording, the example protocol, 120 patients with problems, medicines and Quest labs, and a record set for autofill), then four steps say where to go and tick off as you go. Pressing it again reloads; it never doubles anything.

**Use it:** sign up fresh at test.althais.com (it has its own accounts; live logins don't work there). The browser
extension already accepts `*.althais.com`: set its server to `https://test.althais.com`.

**Rules:** made-up data only. The test site shares the live app's other settings (encryption key, model access), and it
has no BAA-reviewed process of its own, so no real patient data there, ever. Emails it sends (invites, password resets)
are real emails.

**Why not althais.com/test:** every page links to `/static/...`, `/api/...` from the site root, so serving the app under
a folder would break it unless every link were rewritten, and it would need a Google load balancer in front. A
subdomain needs neither.

## Where things are

- **Clinic tools** (Trial matching, Autofill, Task mining, Pilot readiness, and Start here on the test site) live in the
  **Ops console** (`/ops`), under *Clinic tools*. They're no longer in the EMR menu; their old `/v4/...` addresses
  redirect there. In the console they take its colors and its light/dark theme (`static/ops/embed.css`).
- **Admin console** (`/admin`, Althais team only) is rebuilt in the Ops console's look (`admin_console.py`): Overview,
  Clinics, Accounts, **Pilot** (the pilot clinics side by side: readiness checklist and MVP usage), Plans & tools,
  Settings, **System** (email, encryption, AI, alerts, clearinghouse, demo data) and Audit log. The previous page is at
  `/admin/classic` (brand colors and the clinic palette are only there for now). Mark the two pilot clinics with
  *In the pilot* on each clinic's page.
