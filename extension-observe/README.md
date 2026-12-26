# Althais Observer (browser extension)

Observes how work is done in an organization's **approved** web applications, with each employee's consent, and sends
cleaned interaction events to Althais. This is Phase 1 of [docs/AUTONOMOUS_PLATFORM_PLAN.md](../docs/AUTONOMOUS_PLATFORM_PLAN.md).
It is a different extension from `extension/` (Claim Check), which is unchanged.

## What it collects, and what it never does
On approved sites the employee has allowed: clicks (by the element's accessible name), form field focus and change (label,
type, keystroke count, pasted or typed), form start and submit with duration, page path (query strings and record ids
removed), switches between approved applications, copy and paste (that it happened and its length), and idle time.

Never: field values, clipboard text, page text, screenshots, or anything in password, payment, one-time-code or token
fields. Nothing on sites that aren't approved, or that the browser hasn't allowed, or while observation is paused.
Labels are redacted in the browser (`src/redact.ts`) and again on the server (`opsintel/observe.py`).

## Install (Chrome or Edge)
1. Open the personal link from your clinic (or `/observer`), press **Download the add-on**, and unzip it.
2. Open `chrome://extensions` (Edge: `edge://extensions`), turn on **Developer mode**, press **Load unpacked** and pick
   the `althais-observer` folder.
3. The setup page opens. Paste the enrollment key your administrator made for you, read what is collected, agree, and
   press **Enroll**.
4. Press **Allow approved sites** in the toolbar popup. The toolbar badge shows **ON** on approved sites and **II** when paused.

Pause, resume or leave from the toolbar popup at any time.

## Build
The compiled `.js` files are committed so **Load unpacked** works without a build. After changing `src/*.ts`:

```
npm install
npm run build
```

## How it works
- `background.ts`: enrollment, the policy (refreshed every 5 minutes and with every upload), dynamic content scripts for
  approved and allowed sites only, tab and idle events, a persistent queue (batched, retried with backoff, at most 5,000
  events), and the badge.
- `content.ts`: interaction capture in the page. Every event gets an id in the browser, so a retried batch is
  stored once.
- `popup.ts`, `options.ts`: the employee's status, controls and consent.

Future: Chrome Web Store / Edge Add-ons listing, managed install by enterprise policy, iframe capture.
