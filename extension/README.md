# Althais for EMRs (browser extension prototype)

A small Althais capsule that floats on top of the clinic's EMR, in the bottom-right corner (drag it, and it glides to the
nearer bottom corner; the side is remembered per site; Alt+Shift+A hides or shows it). It's drawn in the Althais app's own
look (warm neutrals, ink, Inter; light and dark follow the computer), inside an isolated shadow root, so the EMR's styles
never touch it and it never touches the EMR's. A colored dot on the capsule shows the check result. Its card has four tabs:

- **Check**: checks each claim as the biller opens it. Shows **Ready to submit**, **Worth a look** or **Fix first**, outlines the fields to fix, and warns if someone presses the EMR's Submit button while the claim still has problems.
- **Autofill**: pick a patient (search by name, date of birth or MRN) and press **Fill this page**, or press **Capture from
  this page** on a chart to save the patient on screen. The patient picked is remembered, so capture on the chart, open the
  payer portal, press Fill. It never presses the site's own Save or Submit. With no claim on screen, the card opens here.
- **Code note**: reads the visit note on screen (or the text you select) and suggests CPT and ICD-10 codes, each with the line from the note that supports it. **Fill into EMR** types the picked codes into empty code fields on the claim screen; **Use in claim** carries them to the next tab.
- **New claim**: builds a claim from the screen (codes, charges, patient, insurance) and lets the biller fix any field. **Preview and save draft** or **Preview and approve** first shows the whole claim laid out like the claim form (patient, insurance, provider, diagnoses A–L, services and total) with anything that would stop it; nothing is saved or approved until the biller confirms on that preview. Once started, the form follows the screen: open another claim and it refills for that claim. Approved claims go out with Althais's end-of-day batch to the clearinghouse, and Althais holds them, with the reason, if the clinic isn't ready to send yet.

A side panel holds the full check breakdown, manual editing and settings, and Autofill's setup (**Set up this page**, to
check and save which field is which on a site):

- **Autofill** fills a patient's details (name, date of birth, contact details, insurance, visit date, codes) into any web
  form: a registration screen, a payer portal, a referral form. Pick a patient from a record set (the clinic's uploaded
  spreadsheet, or the made-up demo set), press **Fill this page**. Fields are matched by their labels; **Set up this
  page** shows every match, lets you fix one by pressing **Pick** and clicking the right field, and saves the setup for
  that site (where each field is, never any values). Filled fields are outlined green; fields that already had something
  are outlined amber and left alone unless **Replace what's already typed** is on. Autofill never presses Save, Submit or
  any other button. Try it on `/static/mock-emr/register.html` (a made-up registration screen). Spreadsheets (record sets
  and Excel templates to fill) are managed on the Althais **Autofill** page (`/autofill`).

**Dental practices** get the same three tabs with dental rules. The badge reads the tooth, surface and quadrant of each procedure and catches what dental plans deny for: a filling code that doesn't match its surfaces, an occlusal surface on a front tooth, a front-tooth code on a molar, a missing tooth number or quadrant, an extraction and a filling on the same tooth, two exams or a cleaning with scaling and root planing at one visit, and crowns, root canals, scaling and root planing or surgical extractions that need X-rays, a perio chart or a narrative. Code note recognizes a dental note and suggests CDT codes with tooth and surfaces; Fill into EMR puts each code in a row with its tooth and surfaces; Create claim builds an ADA dental claim. Dental claims are held in Althais until its dental (837D) clearinghouse route is set up.

The badge only works on web-based practice systems (Dentrix Ascend, Denticon, Curve, tab32, Cloud 9). Dentrix, Eaglesoft and Open Dental are Windows programs, so for those clinics use an uploaded report in Connect EMR, or a live connection once Althais has the vendor's API access.

## Install (Chrome or Edge)
1. Open `chrome://extensions` (Edge: `edge://extensions`) and turn on **Developer mode**.
2. Press **Load unpacked** and choose this `extension` folder. Pin the Althais icon from the puzzle-piece menu.
3. In Althais, open **Revenue › Connect EMR › Browser Extension** and press **Connect This Browser**. That's it: no token to copy.
   (If the button isn't there, reload the Althais page. You can also press **Create Token** and paste it under the gear in the side panel.)

## Use
- Open a claim in your EMR. The first time on a new site, click the Althais icon, press **Read page** and choose **Allow**. From then on the badge appears on that site by itself.
- Click the badge for the problems and how to fix each one. **Show on page** scrolls to the field and flashes its outline.
- Drag the badge anywhere; it remembers the spot for each site. **Alt+Shift+A** shows or hides it.
- **Hide on this site** turns it off for that site. Turn it back on under the gear in the side panel.
- The toolbar icon shows the number of problems on the current claim.

## Test it with fake patients
Open `/static/mock-emr/index.html` on your Althais server. Seven synthetic claims each carry a known problem (no diagnosis, an ICD-9 code, NCCI bundling, a $0 charge, an aging visit, no payer). Click through them and watch the badge.

Dental: open `/static/mock-dental/index.html`. Seven synthetic dental claims each carry a known problem; claim 60002's clinical note has two fillings that aren't on the claim, for trying Code note and Fill into EMR.

To try the other tabs: open claim 50002 (no diagnosis), switch the mock EMR to **Visit note**, and press **Code note › Code this note**. Switch back to **Claim** and press **Fill into EMR**: the diagnosis goes into the first empty row and the badge turns to Ready to submit. Then **Use in claim** to build the claim, and **Approve for sending**.

## How it works
- `content.js` runs in each frame of a site you allowed (EMRs like athenaOne put claim screens inside frames). It notices page changes, reads the page with `parse.js` when asked, outlines fields, and draws the badge in an isolated layer that can't change the EMR's styling.
- `background.js` merges what every frame found, asks Althais to check it (only when the claim changed), and sends the result to the page, the toolbar badge and the side panel.
- `pair.js` runs only on Althais's own pages and handles the one-click connection.
- `panel.html` / `panel.js` is the side panel: full results, manual edits, Fetch by claim ID (athenahealth), the page report, and settings, including turning the on-page overlay off.

## What it does and doesn't do
- Reads only sites you allowed, plus Althais's own test screens.
- **Check** looks for claim ID, date of service, payer, CPT/HCPCS, ICD-10, modifiers and charge. It never reads or sends the patient's name or date of birth, and Althais stores nothing about the check.
- **Code note** sends the note text to Althais's coder only when you press the button. Every suggestion needs a person's review.
- **Create claim** reads the patient's name, date of birth, sex and member ID only when you press **Start claim from this screen**, because a claim can't be sent without them. It saves the claim to your Althais account.
- Nothing is sent to a payer or clearinghouse without a person pressing **Approve for sending**, and even then Althais checks the claim again before its batch.
- The extension only changes the EMR when you press **Fill into EMR**, and then only empty code fields. You review and save in the EMR as usual. It never blocks a click, including Submit.
- Calls act as the person who connected the browser. Browsers connected before version 0.6 need to connect again for Code note and Create claim.
- Page reading is pattern based. On a layout it hasn't seen it may miss fields; the side panel's page report (every value masked) helps tune it.

## Before real patient data
Test on sandbox or test data only until the practice has a signed agreement with Althais (and Althais has its own agreements with the services it uses). Drawing on an EMR's screens and typing into them should also be cleared against that vendor's terms for third-party tools before a clinic uses it.

**Don't use Create claim for clinics whose EMR sends claims itself** (athenaOne, Tebra and similar): the payer would get the claim twice. For those clinics, use Code note and Fill into EMR, then submit from the EMR.

## Money checks (0.9.0)

Every check also runs the clinic's money checks (money_checks.py on the server): the panel shows what's at stake on the
claim and what the payer usually pays the clinic for these codes, and flags missed add-ons the payer already pays the
clinic for (99051 on weekends, S9088), injections without the drug and the reverse, nebulizer and blood-draw pairs,
modifier 25 and QW, deleted and consult codes, and the payer's own repeated denials. The clinic's payer memory comes
from its Lost Money Reports, so run one first. Nothing new is sent from the page: still only codes, payer, date and charge.
