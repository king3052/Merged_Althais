"""Sample datasets for the Models chat. Every row is invented: written here from phrases, the same way each time, with no real person, company,
patient or claim behind it. They show how training works; a model trained on one knows only this made-up language."""
from __future__ import annotations

import json
import random
from functools import lru_cache
from typing import Dict, List

# ── classification: {answer: what a message about it can say} ───────────────────────────────────────────────────────

DENIALS = {
    "missing authorization": ["no prior authorization is on file for the {svc}", "precertification was never obtained before the {svc}", "payer states the {svc} needed approval in advance", "auth not requested ahead of the {svc}",
                              "authorization expired two weeks before the {svc}", "the approval on record covers a different procedure than the {svc}", "{svc} performed without the required pre-approval"],
    "coding error": ["modifier 25 left off the visit billed with the {svc}", "the diagnosis code does not support the {svc}", "procedure code for the {svc} was retired this year", "{svc} billed with an invalid modifier",
                     "the {svc} code and diagnosis pointer do not match", "units on the {svc} exceed what the code allows", "wrong place of service code on the {svc}"],
    "duplicate claim": ["the {svc} was already paid on an earlier submission", "same {svc} billed twice for the same day", "an identical claim for the {svc} is still in process", "exact duplicate of a {svc} line already adjudicated",
                        "we resubmitted the {svc} without marking it corrected, so it rejected as a repeat", "second submission of the {svc} came back as a copy"],
    "timely filing": ["the {svc} was sent after the filing deadline", "claim for the {svc} received 14 months after service", "past the payer's ninety day limit for the {svc}", "the {svc} went out too late to be considered",
                      "filing window closed before we billed the {svc}", "no proof of timely submission for the {svc}"],
    "not covered": ["the plan excludes the {svc}", "{svc} is not a benefit under this policy", "the {svc} is considered cosmetic by the plan", "benefit maximum for the {svc} is used up", "payer calls the {svc} experimental",
                    "the {svc} falls outside the member's covered services"],
    "eligibility": ["coverage ended the month before the {svc}", "member was not active on the day of the {svc}", "policy terminated prior to the {svc}", "payer cannot find this member for the {svc}",
                    "the {svc} was billed to a plan the patient no longer has", "coverage starts after the date of the {svc}"],
    "coordination of benefits": ["another insurer should be billed first for the {svc}", "payer wants the primary plan's explanation of benefits for the {svc}", "secondary was billed as primary for the {svc}",
                                 "member must update other insurance details before the {svc} can pay", "the {svc} needs the other carrier's payment information", "two plans on file and the order is unclear for the {svc}"],
    "medical necessity": ["records do not show why the {svc} was needed", "payer asks for chart notes supporting the {svc}", "the {svc} does not meet clinical criteria", "conservative treatment was not tried before the {svc}",
                          "documentation is too thin to justify the {svc}", "reviewer found the {svc} not medically necessary"],
}
SVC = ["knee MRI", "office visit", "physical therapy session", "sleep study", "colonoscopy", "echocardiogram", "injection", "CT scan", "wound care", "allergy testing", "cataract surgery", "lab panel", "nerve block", "infusion", "ultrasound",
       "hearing test", "bone density scan", "skin biopsy", "stress test", "telehealth visit"]
SUPPORT = {
    "refund request": ["I want my money back for the {thing}", "please refund the {thing}", "the {thing} was cancelled but I still paid", "returning the {thing} and need the payment reversed", "how long until the refund for my {thing} arrives"],
    "delivery problem": ["the {thing} never arrived", "tracking for my {thing} has not moved in days", "my {thing} went to the wrong address", "the box with the {thing} came crushed", "when will the {thing} be delivered"],
    "login problem": ["I cannot sign in to see my {thing}", "the password reset email never comes, and I need my {thing}", "my account is locked and the {thing} is stuck in it", "the code to log in expires before I can use it for the {thing}", "it says my username is wrong when I look for the {thing}"],
    "billing question": ["why was I charged twice for the {thing}", "there is a fee on my statement next to the {thing}", "the invoice for the {thing} is higher than the quote", "which card did you bill for the {thing}", "I do not recognize this charge for a {thing}"],
    "cancel subscription": ["stop my plan, I no longer use the {thing}", "I want to end the membership that came with the {thing}", "please do not renew the {thing}", "how do I close my subscription for the {thing}", "turn off auto-renewal on the {thing}"],
    "technical fault": ["the {thing} keeps crashing", "the {thing} shows an error every time I open it", "my {thing} will not turn on", "the {thing} freezes after the update", "the screen on the {thing} stays black"],
    "product question": ["does the {thing} work with my older model", "what sizes does the {thing} come in", "is the {thing} waterproof", "which {thing} do you recommend for a beginner", "what is the difference between the two versions of the {thing}"],
    "change order": ["please switch my {thing} to the blue one", "I need to add another {thing} to my order", "can I change the quantity of the {thing} before it ships", "swap the {thing} for the larger size", "I picked the wrong option for the {thing}, can you edit it"],
}
THING = ["headphones", "desk lamp", "coffee maker", "running shoes", "backpack", "tablet", "phone case", "keyboard", "camera", "smart watch", "office chair", "water filter", "jacket", "speaker", "monitor", "blender", "tent", "router", "printer", "e-reader"]
ELIGIBILITY = {
    "active, in network": ["coverage is active and the clinic is in network for {svc}", "eligible, participating provider, {svc} covered at the usual copay", "plan is in force and {svc} is an in-network benefit", "member active; {svc} payable at the contracted rate", "policy current, {svc} covered with no extra steps here"],
    "active, out of network": ["coverage is active but this office does not participate, so {svc} pays at the out-of-network rate", "member active; {svc} here falls under non-participating benefits", "plan in force, provider not contracted, higher coinsurance for {svc}", "eligible, though {svc} is only covered in network and we are outside it",
                               "active policy, out-of-network deductible applies to {svc}"],
    "authorization needed": ["coverage is active, but {svc} must be approved before the visit", "eligible; precertification required for {svc}", "plan in force and {svc} needs a prior authorization request", "member active, submit clinical notes for approval of {svc} first", "{svc} is a benefit only with advance approval from the plan"],
    "inactive": ["coverage terminated at the end of last month, so {svc} is not payable", "policy lapsed for non-payment; {svc} would be self-pay", "member not active on the date planned for {svc}", "plan ended and no new coverage found for {svc}", "enrollment cancelled, {svc} not covered"],
    "needs more information": ["payer could not match the member, verify the details before {svc}", "two members with similar details, unable to confirm benefits for {svc}", "response incomplete: no benefit detail returned for {svc}", "payer system unavailable, eligibility for {svc} unknown", "subscriber record found but the dependent is missing, check before {svc}"],
}
CARE = ["physical therapy", "an MRI", "a sleep study", "outpatient surgery", "speech therapy", "a specialist visit", "home health", "an infusion", "durable equipment", "a colonoscopy", "imaging", "behavioral health", "chiropractic care", "lab work", "a follow-up visit", "cardiac rehab"]
CLAUSES = {
    "confidentiality": ["{a} shall keep all non-public information received from {b} secret", "{a} may not disclose the other side's proprietary information to any third party", "information marked confidential by {b} must be protected with reasonable care", "{a} will return or destroy confidential materials of {b} on request"],
    "termination": ["{a} may end this Agreement on thirty days written notice to {b}", "either side may terminate at once if {b} materially breaches and does not cure", "this Agreement ends automatically if {a} becomes insolvent", "upon termination {b} shall stop all use of the services of {a}"],
    "payment terms": ["{a} shall pay each undisputed invoice of {b} within forty-five days", "late amounts owed by {a} accrue interest at one percent a month", "fees due to {b} are payable in advance each quarter", "{a} will reimburse the pre-approved travel expenses of {b}"],
    "limitation of liability": ["in no event is {a} liable for indirect or consequential damages", "the total liability of {a} will not exceed the fees paid by {b} in the prior year", "{a} is not responsible for lost profits of {b}, however caused", "the aggregate damages {b} may recover are capped at the contract value"],
    "indemnification": ["{a} shall defend and hold harmless {b} from third-party claims", "{a} will indemnify {b} against losses arising from its negligence", "{b} must promptly notify {a} of any claim for which it seeks indemnity", "{a} agrees to cover the legal costs of {b} from infringement suits"],
    "governing law": ["this Agreement between {a} and {b} is governed by the laws of Delaware", "disputes between {a} and {b} are resolved exclusively in the courts of New York", "{a} and {b} submit to the jurisdiction of the state courts of Texas", "conflict of laws rules do not apply; {a} and {b} choose English law"],
    "intellectual property": ["{b} retains all right, title and interest in its pre-existing materials used by {a}", "work product created for {a} is assigned to it on payment to {b}", "{b} grants {a} a non-exclusive license to use the software", "no rights in the trademarks of {b} transfer to {a}"],
    "force majeure": ["{a} is excused from delays caused by events beyond its reasonable control", "neither {a} nor {b} is in breach where performance is prevented by natural disaster or war", "if a strike or epidemic stops the work of {a}, its deadlines are extended", "{a} must tell {b} promptly when an act of God prevents performance"],
}
PARTY = [("the Supplier", "the Customer"), ("the Licensor", "the Licensee"), ("the Contractor", "the Company"), ("the Vendor", "the Client"), ("the Landlord", "the Tenant"), ("the Consultant", "the Firm"), ("the Distributor", "the Manufacturer"),
         ("the Provider", "the Subscriber"), ("the Agency", "the Advertiser"), ("the Carrier", "the Shipper")]


def _fill(rnd, groups, each, slot, starts, middles, ends, aside: str) -> List[dict]:
    """About one row in seven also mentions something from another category, the way real messages do: without that, every model scores 100%."""
    out, seen = [], set()
    for label, says in groups.items():
        n = 0
        while n < each:
            t = slot(rnd, rnd.choice(says))
            other = rnd.random() < .15 and slot(rnd, rnd.choice(groups[rnd.choice([g for g in groups if g != label])]))
            parts = [rnd.choice(starts), t, f"{aside} {other}" if other else rnd.choice(middles), rnd.choice(ends)]
            text = " ".join(p for p in parts if p).strip()
            text = text[0].upper() + text[1:]
            if text not in seen:
                seen.add(text)
                out.append({"text": text, "label": label})
                n += 1
    rnd.shuffle(out)
    return out


def _denials(rnd):
    return _fill(rnd, DENIALS, 80, lambda r, t: t.format(svc=r.choice(SVC)) + ".",
                 ["Remit note:", "Biller comment:", "Payer called back:", "Denial reason:", "From the portal:", "Worklist note:", "Per the EOB,", "Rep on the phone said", "Second review:", ""],
                 ["Balance is 240 dollars.", "Large commercial plan.", "State Medicaid plan.", "Patient has been told nothing yet.", "This is the third one from them this month.", "Front desk is aware.", "Provider asks for an update.", "Payer portal shows it as closed.", "Medicare Advantage plan.", "It is a small balance."],
                 ["Please work it this week.", "Needs a decision.", "Hold the statement.", "Assigned to the denials team.", "Follow up next Tuesday.", "Appeal window is open.", "Manager wants to see it.", "Nothing else on the account.", "Low priority.", ""], 'Different claim on the same account:')


def _support(rnd):
    return _fill(rnd, SUPPORT, 80, lambda r, t: t.format(thing=r.choice(THING)) + r.choice([".", "?", "!", "."]),
                 ["Hi,", "Hello team,", "Good morning,", "Hey,", "Second time writing:", "Quick one:", "Not happy.", "Sorry to bother you,", "", ""],
                 ["I bought it as a gift.", "I have been a customer for years.", "I ordered from my phone.", "It was a weekend purchase.", "My colleague had the same thing.", "I already tried the help page.", "I am travelling next week.", "Chat was closed when I tried.", "The store told me to write to you.", "I have the receipt."],
                 ["Thanks.", "Please advise.", "Can someone call me?", "Hoping for a quick answer.", "Cheers.", "This is urgent.", "Let me know.", "What are my options?", "Regards.", ""], 'My earlier question is settled, it was this:')


def _eligibility(rnd):
    return _fill(rnd, ELIGIBILITY, 80, lambda r, t: t.format(svc=r.choice(CARE)) + ".",
                 ["Payer response:", "Eligibility check:", "Automated reply:", "Rep stated", "Benefit summary:", "Portal result:", "Front desk note:", "Verification call:", "", ""],
                 ["Deductible has 300 dollars left.", "Copay on file is 25 dollars.", "Preferred provider plan.", "Health maintenance plan.", "Employer group coverage.", "Marketplace plan.", "Out-of-pocket maximum not met.", "Deductible is met.", "Family coverage.", "High-deductible plan."],
                 ["Checked this morning.", "Visit is next week.", "Tell the patient before the visit.", "Copy saved to the chart.", "Recheck on the day.", "Nothing further from the payer.", "Scheduler has been told.", "Verified by phone.", "Verified online.", ""], "Last year's reply was different:")


def _clauses(rnd):
    def slot(r, t):
        a, b = r.choice(PARTY)
        a, b = (a, b) if r.random() < .5 else (b, a)
        return t.format(a=a, b=b) + "."
    return _fill(rnd, CLAUSES, 80, slot,
                 ["Except as stated elsewhere,", "Subject to the schedules,", "During the term,", "For the avoidance of doubt,", "Notwithstanding anything to the contrary,", "The parties agree that", "To the extent permitted by law,", "As of the effective date,", "", ""],
                 ["This applies to affiliates as well.", "The obligation is a material term.", "Notice must be in writing.", "This section survives expiry.", "The parties negotiated this wording.", "Exceptions are listed in the exhibit.", "No waiver is implied.", "Subcontractors are bound in the same way.", "It does not limit other remedies.", "Email is sufficient notice."],
                 ["See also the definitions.", "Capitalized terms have the meaning given above.", "Time is of the essence.", "This is the entire understanding on the subject.", "Amendments must be signed.", "Headings are for convenience only.", "Both sides had legal advice.", "The remainder stays in effect.", "", ""], 'This is separate from section 4, under which')


# ── extraction ──────────────────────────────────────────────────────────────────────────────────────────────────────

V1 = "Northgate Bluebird Cedar Harbor Summit Ironwood Larkspur Redstone Clearwater Falcon Juniper Maple Granite Silverline Oakridge Pinecrest Beacon Copper Evergreen Meridian Driftwood Lakeside Brightway Foxglove".split()
V2 = "Supply;Office Goods;Logistics;Printing;Medical Supply;Hardware;Foods;Electric;Packaging;Cleaning;Textiles;Software;Tools;Paper;Freight".split(";")
V3 = ["Co.", "Inc.", "LLC", "Ltd.", "Group", "Partners"]
ITEMS = "copy paper;toner cartridges;nitrile gloves;shipping boxes;desk chairs;cleaning spray;label rolls;extension cords;coffee beans;hand soap;storage bins;network cable;light bulbs;safety vests;pallet wrap;notebooks;exam table paper;face masks;door locks;floor mats".split(";")
TERMS = ["Net 15", "Net 30", "Net 45", "Net 60", "Due on receipt"]


def _invoices(rnd):
    out = []
    money = lambda c: f"{c / 100:,.2f}"      # noqa: E731
    for _ in range(360):
        vendor = f"{rnd.choice(V1)} {rnd.choice(V2)} {rnd.choice(V3)}"
        no = f"{rnd.choice(['INV', 'IN', 'A', 'SI', 'BL'])}-{rnd.randint(1000, 99999)}"
        lines = [(rnd.randint(1, 24), it, rnd.randint(250, 18000)) for it in rnd.sample(ITEMS, rnd.randint(1, 3))]
        sub = sum(q * p for q, _, p in lines)
        tax = round(sub * rnd.choice([0, .05, .0625, .08]))
        total, terms, po = money(sub + tax), rnd.choice(TERMS), rnd.randint(100, 9999)
        body = [rnd.choice([f"{q} x {it} @ ${money(p)}", f"{it}, qty {q}, ${money(p)} each", f"{it} ({q}) ${money(q * p)}"]) for q, it, p in lines]
        head = rnd.choice([[vendor, f"Invoice {no}"], ["INVOICE", f"From: {vendor}", f"Invoice no: {no}"], [f"{vendor} - Invoice # {no}"], [f"Bill from {vendor}", f"Ref {no}"], [f"Invoice number: {no}", f"Seller: {vendor}"]])
        foot = [f"Subtotal ${money(sub)}", f"Tax ${money(tax)}", rnd.choice([f"Total due: ${total}", f"TOTAL ${total}", f"Amount due ${total}", f"Please pay ${total}"])]
        extra = [rnd.choice([f"Terms: {terms}", f"Payment terms {terms}", terms])]
        note = [rnd.choice([f"PO {po}", "Thank you for your business", "Questions? Ask accounts receivable", "Shipped by ground", ""])]
        text = "\n".join(x for x in head + body + (foot + extra if rnd.random() < .6 else extra + foot) + note if x)
        out.append({"text": text, "vendor": vendor, "invoice_number": no, "total": total, "terms": terms})
    return out


SAMPLES: Dict[str, dict] = {
    "billing": {"name": "Medical billing denials", "make": _denials, "say": "Sort denial notes by the reason a claim was refused", "words": "denial denied claim billing medical payer remit cpt hospital",
                "ask": "Build a model that sorts claim denial notes by the reason for the denial", "try": "Payer called back: the MRI was done without pre-approval. Needs a decision."},
    "invoices": {"name": "Invoice extraction", "make": _invoices, "say": "Pull the vendor, invoice number, total and terms out of invoices", "words": "invoice receipt bill vendor total purchase accounts payable",
                 "ask": "Build a model that extracts the vendor, invoice number, total and terms from invoices",
                 "try": "Invoice no: INV-48213\nFrom: Harbor Printing LLC\n4 x label rolls @ $12.50\nSubtotal $50.00\nTax $4.00\nTotal due: $54.00\nTerms: Net 30"},
    "support": {"name": "Customer support", "make": _support, "say": "Sort customer messages by what they need", "words": "customer support ticket message helpdesk complaint email refund service",
                "ask": "Build a model that sorts customer support messages by topic", "try": "Hello, the blender I ordered still hasn't shown up and tracking hasn't changed since Monday."},
    "eligibility": {"name": "Insurance eligibility", "make": _eligibility, "say": "Read a payer's reply and say whether coverage is usable", "words": "insurance eligibility eligible coverage benefits plan member verification",
                    "ask": "Build a model that reads insurance eligibility replies and gives the coverage status", "try": "Rep stated the plan is in force, but an MRI has to be approved first."},
    "contracts": {"name": "Contract clauses", "make": _clauses, "say": "Say what kind of clause a piece of a contract is", "words": "contract clause legal agreement lease terms nda",
                  "ask": "Build a model that says what type of clause a contract paragraph is", "try": "The Vendor will cover the Client's legal costs if a third party sues over the software."},
}


@lru_cache(maxsize=8)
def rows(key: str) -> tuple:
    return tuple(SAMPLES[key]["make"](random.Random("althais " + key)))


def table() -> List[dict]:
    return [{"key": k, "name": s["name"], "say": s["say"], "ask": s["ask"], "try": s["try"], "rows": len(rows(k)), "columns": list(rows(k)[0]), "first": [json.loads(json.dumps(r)) for r in rows(k)[:3]]} for k, s in SAMPLES.items()]


def match(text: str) -> List[str]:
    """Samples a description sounds like, best first."""
    t = text.lower()
    n = {k: sum(w in t for w in s["words"].split()) for k, s in SAMPLES.items()}
    return [k for k in sorted(n, key=n.get, reverse=True) if n[k]]
