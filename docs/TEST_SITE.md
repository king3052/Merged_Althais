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

**Start here:** on the test site the menu starts with **Start here** (`/v4/start`): one button loads a whole made-up clinic (task-mining recording, the example protocol, 120 patients with problems, medicines and Quest labs, and a record set for autofill), then four steps say where to go and tick off as you go. Pressing it again reloads; it never doubles anything.

**Use it:** sign up fresh at test.althais.com (it has its own accounts; live logins don't work there). The browser
extension already accepts `*.althais.com`: set its server to `https://test.althais.com`.

**Rules:** made-up data only. The test site shares the live app's other settings (encryption key, model access), and it
has no BAA-reviewed process of its own, so no real patient data there, ever. Emails it sends (invites, password resets)
are real emails.

**Why not althais.com/test:** every page links to `/static/...`, `/api/...` from the site root, so serving the app under
a folder would break it unless every link were rewritten, and it would need a Google load balancer in front. A
subdomain needs neither.
