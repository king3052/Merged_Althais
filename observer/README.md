# Althais Workflow Observer

A separate Chrome extension, not part of Claim Check. With a clinic's consent it records **which screen** a billing
person is on and **which button, link or field** they use, with the time, on the clinic's own billing sites only. The
mapping step (week 3) turns that into process maps and hours per week.

## What leaves the browser

One event per step, and nothing else:

```json
{"clinic_id": "synthetic-clinic", "user_hash": "<random per browser>", "session_id": "<random>", "ts": 1765212345678,
 "type": "click", "app": "payer_portal", "screen_sig": "payer.test/claim-status | claim status",
 "element": {"role": "button", "label": "search", "fieldType": null, "pos": "main:1>form:1>button:1"}}
```

- `screen_sig`: the host, the URL path with every segment that isn't a known route word replaced by `:x`, and the main
  heading **only if** it's a known screen name. The query string and fragment are never read.
- `label`: kept only if it is exactly a word on the vocabulary list (`src/sanitize.js`, plus the clinic's policy).
  Anything else is `null`: unknown text is **dropped, never hashed** (a hash of a patient's name is still derived from the
  patient, HIPAA §164.514(c)).
- `fieldType`: what kind of field was edited (`member_id`, `date`, `modifier`, `free_text`…), worked out locally from the
  field's label and type. Never its value.
- `pos`: where the element sits, by tag and position only; table and list rows are all `n`, so which row (which patient)
  isn't kept.

Never read or sent: field values, typed or selected text, the clipboard, tab titles, query strings, fragments, element
ids, classes or data attributes, screenshots, recordings. Every event is checked against the schema in the page
(`sanitize.problem`), again in the background worker, and again before each batch is sent. Events wait in
`chrome.storage.session` (memory, never disk) and go to Althais every 30 seconds or at 200.

## Permissions

Each clinic gets its own build: `python observer/build.py <policy.json> <out-dir>`. The policy's sites become the
manifest's `host_permissions` and content-script matches, and nothing else does. The only other permissions are
`storage` and `alarms`: no `<all_urls>`, optional hosts, tabs, scripting, history, cookies or capture. Chrome's managed
storage (the clinic's IT) can narrow the sites and dates or stop recording entirely, never widen them.

Recording is off until the person reads the notice in the popup, agrees, and turns the switch on. Each tab it records
shows **REC** on the toolbar icon. It stops outside the clinic's observation dates.

## Tests

`tests/test_observer.py` (runs in CI on every pull request, `.github/workflows/tests.yml`):

- the policy: single https hosts only; vocabulary words that look like identifiers are refused
- the manifest asks for nothing but the clinic's sites
- the guard refuses extra fields, other hosts, ID-like path segments, query strings, unknown labels and headings
- the filters on a hostile page (names in the title, URL, heading, labels, aria-labels, field names, values, an iframe)
- **the leak suite**: the real extension in Chromium, recording switched on in its popup, a denial follow-up run 10 times
  across a fake EHR, payer portal and clearinghouse (`testsite/`, every patient made up). Not one of the fake names, MRNs,
  dates of birth, phone numbers, member IDs, claim numbers or addresses reaches the server; nothing is sent before consent
  or after the switch goes off; nothing from a site not on the list.

Try it by hand: `python -m observer.testsite.server` (port 8770), build with
`python observer/build.py observer/policies/synthetic.json /tmp/observer --dev` (edit the server to
`http://althais.test:8770`), and start Chrome for Testing with `--host-resolver-rules="MAP *.test 127.0.0.1"
--load-extension=/tmp/observer`. Branded Chrome 137+ ignores `--load-extension`; load it from chrome://extensions instead.

## On the server (`observe.py`, `observe_mining.py`, `/observe`)

1. **Set-up (clinic admin, /observe):** list the clinic's sites (one host each), set the observation dates, record each
   staff member's written consent (name + date signed), and download the clinic's own build of the extension.
2. **Pairing:** the admin makes a one-time code for a person (24 hours, works once); they type it into the popup. The
   browser gets a device token; revoking the person revokes it and deletes everything they recorded.
3. **Ingest:** `POST /api/observe/ingest` checks every event again (`check_event`, the same word lists as the extension,
   read from `sanitize.js`) and refuses the whole batch if one fails. Nothing refused is stored or echoed. The clinic can
   switch observation off at any time; browsers learn it within 5 minutes (`GET /api/observe/policy`) or on their next send.
4. **Maps (`observe_mining`):** sessions split at 10 idle minutes; a screen map (what follows what, median seconds);
   repeated workflows (paths followed 3+ times, grouped with their variations) with runs a week, median minutes,
   **hours a week** (runs / days observed x 5 x median minutes), fields typed into two systems (re-keying) and waits.
5. **Dollars:** staff cost (hours x the clinic's hourly cost) and, for denial follow-up, the denial dollars it handles
   from the clinic's own payment files: counts and averages, never a claim joined to a recording.
6. **Confirm, then hand off:** someone who does the work confirms the map ("Matches how I work"); then an admin hands it
   to a teammate (Denials, Follow-up). That records the baseline hours and runs the teammate, whose fixes land in Agent
   review, where a person approves each. Hours are measured again from the steps recorded afterwards.
7. **Retention:** steps older than the clinic's retention (30 days; 7 to 90) are deleted daily; "Delete every recorded
   step" deletes them all now. Every admin action is in the hash-chained audit log.

Tables are per clinic under the agent tables' row-level security, except `observe_devices` (ids, hashes and times only),
which is read by token hash before the clinic is known.

`tests/test_observe.py` covers the server; `tests/test_observer.py::test_done_for_this_phase` is the whole phase end to
end: the real extension, downloaded from the app and paired with a code, records 10 denial follow-ups into the live app,
which finds the workflow with its hours and the re-keyed member ID; it's confirmed and handed to the Denials teammate,
whose fixes land in Agent review; and no fake identifier is anywhere in what was stored.

Test-mode clinics can load a made-up recording (3 billers, 5 days) from /observe to see the dashboard.

## Before a real clinic

A BAA with the clinic, written consent from each person observed, a security review, and the clinic's own vocabulary
(their EHR's screen and button names) so its screens are readable on the map.
