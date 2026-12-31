"""
explore_pages.py: the Explore and Resources pages from the Products menu, rebuilt in the new style
(templates/site_v2.html, static/landing/product.css + explore.css + explore.js):

  Explore:      /how-it-works, /value-loop, /compare, /roi-calculator
  Resources:    /pricing, /case-studies, /faq
  Solutions:    /solutions, /solutions/enterprise, /solutions/ai-native, /solutions/developers, /solutions/private-practices, /solutions/hospital-systems, /solutions/revenue-cycle-teams, /walkthrough
  Company:      /about, /customers, /careers, /contact, /hipaa-compliance

Main.py includes this router before practice_pages and more_pages, so these paths render here; the old versions
of those pages stay in those modules (their data is reused below, so the wording, tiers and FAQs stay the same).

Each page is a hero plus a list of sections; section types are rendered by templates/site_v2.html:
  stack (stacked cards), steps (numbered steps with a screenshot), grid, timeline, loop, curve, table, tiers,
  matrix, calc, cases, faq
"""

from fastapi import APIRouter, Request

import practice_pages
import more_pages
from product_pages import _theme
from careers import ROLES

router = APIRouter()
_templates = None   # set by main.py

PP = practice_pages.PAGES
MP = more_pages.PAGES


# themes: hero picture + colors (same keys as the product pages)
THEMES = {
    "how-it-works": _theme("silk-teal.jpg", "#061113", "#0E2328", "#7FB4C1", "#5E9E8A", "#BFD2D6", "#EEECE7", "#D9E8EC", "#2F7D8E", "127,180,193"),
    "value-loop":   _theme("card-lumen.svg", "#0C0B1A", "#1A1838", "#A9A4F5", "#7F78E0", "#D2CFF8", "#EDEBF4", "#E3E1FA", "#5B54C8", "169,164,245"),
    "compare":      _theme("silk-navy.jpg", "#05091A", "#102039", "#8FB4F0", "#5F8AD6", "#C9D9F4", "#E9EEF5", "#DCE7F8", "#2F5FB0", "143,180,240"),
    "roi":          _theme("card-glass.jpg", "#071215", "#10291F", "#8FD3A8", "#5FAE80", "#C4E3D0", "#EAEFEA", "#DCEFE3", "#2E7D55", "143,211,168"),
    "pricing":      _theme("silk-coral.jpg", "#0D0507", "#2B1A21", "#F0B49A", "#D9876A", "#F3D6C9", "#F4EDE9", "#F8E3DA", "#B65A3C", "240,180,154"),
    "cases":        _theme("cta-glow.jpg", "#0A1520", "#132636", "#9CC3E0", "#6D9CC0", "#CFE1EE", "#E8EEF2", "#DCEAF4", "#2D6A96", "156,195,224"),
    "faq":          _theme("card-particles.jpg", "#0A0A0B", "#1B1C1F", "#C9CED6", "#8E949E", "#DADDE2", "#ECECEC", "#E6E8EB", "#4A505A", "201,206,214"),
}

# color families shared by the pages below: (hero, card, acc, acc-strong, soft, tint, hl, ink-acc, rgb)
PAL = {
    "teal":     ("#061113", "#0E2328", "#7FB4C1", "#5E9E8A", "#BFD2D6", "#EEECE7", "#D9E8EC", "#2F7D8E", "127,180,193"),
    "emerald":  ("#071215", "#10291F", "#8FD3A8", "#5FAE80", "#C4E3D0", "#EAEFEA", "#DCEFE3", "#2E7D55", "143,211,168"),
    "violet":   ("#0C0B1A", "#1A1838", "#A9A4F5", "#7F78E0", "#D2CFF8", "#EDEBF4", "#E3E1FA", "#5B54C8", "169,164,245"),
    "navy":     ("#05091A", "#102039", "#8FB4F0", "#5F8AD6", "#C9D9F4", "#E9EEF5", "#DCE7F8", "#2F5FB0", "143,180,240"),
    "graphite": ("#0A0A0B", "#1B1C1F", "#C9CED6", "#8E949E", "#DADDE2", "#ECECEC", "#E6E8EB", "#4A505A", "201,206,214"),
    "coral":    ("#0D0507", "#2B1A21", "#F0B49A", "#D9876A", "#F3D6C9", "#F4EDE9", "#F8E3DA", "#B65A3C", "240,180,154"),
    "slate":    ("#0A1520", "#132636", "#9CC3E0", "#6D9CC0", "#CFE1EE", "#E8EEF2", "#DCEAF4", "#2D6A96", "156,195,224"),
    "plum":     ("#030105", "#1B1424", "#C7B6EC", "#9A86C9", "#DCD2F0", "#EEEBF2", "#E6E0F2", "#6B559A", "199,182,236"),
}


def pal(name, img):
    return _theme(img, *PAL[name])


THEMES.update({
    "enterprise":          pal("slate", "hero-tahoe.jpg"),
    "ai-native":           pal("violet", "silk-violet.jpg"),
    "developers":          pal("graphite", "vault-silk-bw.jpg"),
    "private-practices":   pal("coral", "pastel-swirl.jpg"),
    "hospital-systems":    pal("navy", "hero-silk.jpg"),
    "revenue-cycle-teams": pal("emerald", "silk-emerald.jpg"),
    "solutions":           pal("teal", "hero-art.jpg"),
    "walkthrough":         pal("violet", "card-lumen.svg"),
    "about":               pal("violet", "silk-violet.jpg"),
    "customers":           pal("slate", "hero-silk.jpg"),
    "careers":             pal("emerald", "card-glass.jpg"),
    "contact":             pal("graphite", "silk-silver.jpg"),
    "hipaa":               pal("slate", "hero-tahoe.jpg"),
    "multi-specialty-groups": pal("violet", "silk-violet.jpg"),
    "urgent-care":         pal("coral", "silk-coral.jpg"),
    "fqhc":                pal("emerald", "card-glass.jpg"),
    "specialty-clinics":   pal("navy", "silk-navy.jpg"),
    "medical-billers":     pal("teal", "silk-teal.jpg"),
    "resources":           pal("plum", "discovery-silk.jpg"),
})


SEG_PAGES = ("private-practices", "hospital-systems", "revenue-cycle-teams", "multi-specialty-groups", "urgent-care", "fqhc", "specialty-clinics", "medical-billers")


def _own(href):
    """Every care setting now has its own page, so send /solutions#x links to /solutions/x."""
    return "/solutions/" + href.split("#", 1)[1] if href.startswith("/solutions#") else href


def _segment(path, key, title, sub_override=None, data=None):
    """A Who We Serve page, built from the existing segment data (more_pages / marketing_data)."""
    d = data or MP[path]
    rows = d["rows"]
    return {
        "key": key, "name": d["nav"], "title": title, "sub": sub_override or d["lede"],
        "hero": {"type": "findings", "title": d["hero"][0]["eyebrow"].replace("Before and after · ", "Before and after · "), "tag": "One organization",
                 "rows": [(a, b) for a, b, _ in d["hero"][0]["rows"]]},
        "sections": [
            {"type": "stack", "title": "What changes with Althais", "sub": "The pressures we hear about most, how the work usually gets done, and what Althais changes.",
             "cards": [{"eyebrow": rows[0]["eyebrow"], "word": "Problem", "text": rows[0]["text"], "mock": {"type": "list", "title": "The problem", "items": rows[0]["cards"][0]["list"]}},
                       {"eyebrow": rows[1]["eyebrow"], "word": "Today", "text": rows[1]["text"], "mock": {"type": "list", "title": "How it's done today", "items": rows[1]["cards"][0]["list"]}},
                       {"eyebrow": rows[2]["eyebrow"], "word": "With Althais", "text": rows[2]["text"], "mock": {"type": "list", "title": "With Althais", "good": True, "items": rows[2]["cards"][0]["list"]}}]},
            {"type": "stats", "title": d["stats_head"][1] + " " + d["stats_head"][2], "sub": "", "stats": d["stats"], "note": d["stats_note"]},
            {"type": "quote", "title": "", "sub": "", "quote": d["quote"]},
            {"type": "fit", "title": "Where teams like yours start", "sub": "", "fit": d["recommend"]},
            {"type": "links", "title": "Also built for", "sub": "Every kind of care setting.", "links": [dict(l, href=_own(l["href"])) for l in d["links_grid"]]},
            {"type": "faq", "title": "Questions from teams like yours", "groups": [("", d["faq"])]},
        ],
    }


_hiw = PP["/how-it-works"]
_cmp = PP["/compare"]
_prc = PP["/pricing"]

# what's true for every business, kept in one place; "available today" must match docs/MODEL_ENGINE.md and docs/OPS_PLATFORM.md
GENERAL_FAQ = [
    ("What does Althais do?", "Althais builds intelligence around the way businesses operate, transforming proprietary data, knowledge, and workflows into intelligent systems that organizations can own and control."),
    ("Who owns what we build?", "You do. Your data stays private to your organization, and you can download the intelligence built from it and run it yourself."),
    ("What is available today, and what is coming?", "Today: connecting databases, APIs and files, finding inefficiencies in how work moves, and building specialized intelligence that sorts, reads and extracts from text. Healthcare coding and claims is our most established use. Still in development: images and audio, and taking action inside a wider range of business software."),
    ("Do we need an AI team?", "No. You describe the work and provide examples. Althais handles the building and testing, and your team approves what goes live."),
]

PAGES = {
    "/solutions/enterprise": {
        "key": "enterprise", "name": "Enterprise",
        "title": "Intelligence built around your organization",
        "sub": "Turn what your teams already know into intelligence your organization can own, control, and use across departments.",
        "hero": {"type": "findings", "title": "Opportunities across teams", "tag": "Example",
                 "rows": [("Finance · invoice matching", "Highest value"), ("Legal · contract review", "High value"), ("Support · request routing", "High value"), ("Operations · onboarding", "Medium")]},
        "sections": [
            {"type": "stack", "title": "One platform, many kinds of work", "sub": "Start with one team. Reuse what you learn in the next.",
             "cards": [
                 {"eyebrow": "Operations", "word": "Understand", "text": "See how work moves between teams and systems, and where time is lost.",
                  "mock": {"type": "flow", "title": "Customer onboarding", "tag": "Example", "steps": [("Contract signed", "done", "Sales"), ("Details entered", "manual", "Typed by hand"), ("Documents requested", "warn", "Often missing"), ("Account opened", "done", "Operations")]}},
                 {"eyebrow": "Documents and knowledge", "word": "Build", "text": "Create intelligence that reads your contracts, invoices and records the way your experts do.",
                  "mock": {"type": "doc", "title": "Contract summary", "meta": "Example", "lines": ["Renews automatically each January.", "Either party can end it with 60 days' notice.", "The liability clause differs from your standard terms."]}},
                 {"eyebrow": "Governance", "word": "Control", "text": "Decide who can see each source, what needs approval, and when something new goes live.",
                  "mock": {"type": "config", "title": "Launch policy", "sub": "Organization", "fields": [("Before launch", "Must pass every test and be approved", "select"), ("Who can approve", "Administrators", "select")]}},
             ]},
            {"type": "grid", "title": "Built for control", "sub": "",
             "items": [("shield", "Private to you", "Each organization's data is kept separate."), ("users", "Access by role", "People see only what their role allows."), ("doc", "A clear record", "Key actions are recorded, with who approved them."),
                       ("db", "Yours to keep", "Download what you build and run it on your own infrastructure.")]},
            {"type": "faq", "title": "Questions from enterprise teams", "groups": [("", GENERAL_FAQ[1:])]},
        ],
    },
    "/solutions/ai-native": {
        "key": "ai-native", "name": "AI-native businesses",
        "title": "Better intelligence. Less complexity.",
        "sub": "If your business already runs on AI, Althais helps you see what each workload costs, reduce unnecessary dependencies, and replace repeated work with intelligence you own.",
        "hero": {"type": "findings", "title": "Your AI workloads", "tag": "Example",
                 "rows": [("Request sorting", "Ready to own"), ("Field extraction", "Ready to own"), ("Summaries", "Needs more examples"), ("Open-ended chat", "Keep as is")]},
        "sections": [
            {"type": "stack", "title": "From rented to owned", "sub": "Keep your existing providers where they are the best choice.",
             "cards": [
                 {"eyebrow": "See the whole picture", "word": "Measure", "text": "Send your existing AI requests through Althais to see usage, speed and cost for each kind of work.",
                  "mock": {"type": "sources", "title": "Connected AI", "initial": "A", "chips": ["Your app", "Your provider", "Althais"], "prompt": "Which requests do we repeat the most?"}},
                 {"eyebrow": "Build a replacement", "word": "Build", "text": "Althais creates specialized intelligence for the work you repeat and compares it on examples it has never seen.",
                  "mock": {"type": "flow", "title": "Request sorting", "tag": "Example", "steps": [("Examples collected", "done", "Yours"), ("Candidates built", "done", "Althais"), ("Compared on unseen work", "run", "In progress"), ("Approved for use", "todo", "Your team")]}},
                 {"eyebrow": "Stay in control", "word": "Switch", "text": "Move a workload over when it passes your checks. When your own intelligence isn't sure, the request goes to the provider you chose.",
                  "mock": {"type": "config", "title": "Routing", "sub": "Example", "fields": [("When confident", "Use your own intelligence", "select"), ("When unsure", "Send to your current provider", "select")]}},
             ]},
            {"type": "grid", "title": "What to expect", "sub": "",
             "items": [("check", "Evidence first", "Nothing replaces a working system until it passes the checks you set."), ("shield", "Provider terms respected", "A provider's answers are used for building only after you confirm its terms allow it."),
                       ("db", "Portable", "Download what you build, with everything needed to run it.")]},
            {"type": "faq", "title": "Questions from AI-native teams", "groups": [("", [("Do we have to change our code?", "Very little. Althais works with OpenAI-compatible clients: you change the address and the key.")] + GENERAL_FAQ[1:3])]},
        ],
    },
    "/solutions/developers": {
        "key": "developers", "name": "Developers",
        "title": "Your intelligence, through one API",
        "sub": "Call the intelligence your organization owns, and the providers you already use, from one familiar interface.",
        "hero": {"type": "doc", "title": "API", "meta": "OpenAI-compatible",
                 "table": {"head": ["Call", "What it does"], "rows": [["/chat/completions", "Ask your own or a connected model"], ["/models", "List what is in use"], ["/feedback", "Send back the right answer"]]}},
        "sections": [
            {"type": "stack", "title": "Simple to adopt, simple to leave", "sub": "Built so your code doesn't depend on any single provider.",
             "cards": [
                 {"eyebrow": "Connect", "word": "Call", "text": "Point an OpenAI-compatible client at Althais with a key made for that program. The rest of your code stays the same.",
                  "mock": {"type": "config", "title": "Client settings", "sub": "Example", "fields": [("Base URL", "/api/engine/v1", "select"), ("Model", "auto, or one of your own", "select")]}},
                 {"eyebrow": "Improve", "word": "Correct", "text": "Send the final decision back. Corrected answers become the examples your intelligence learns from.",
                  "mock": {"type": "flow", "title": "Feedback", "tag": "Example", "steps": [("Answer returned", "done", "API"), ("Person corrects it", "done", "Your app"), ("Correction sent", "run", "/feedback"), ("Used in the next build", "todo", "Althais")]}},
                 {"eyebrow": "Export", "word": "Take it", "text": "Download what you build with a server and instructions, and run it on your own infrastructure.",
                  "mock": {"type": "list", "title": "In every download", "good": True, "items": ["Your trained files", "An OpenAI-compatible server", "A container file", "Instructions"]}},
             ]},
            {"type": "faq", "title": "Questions from developers", "groups": [("", [
                ("What can I send today?", "Text. Images, audio and files through the API are still in development."),
                ("What happens when no answer is reliable?", "The API says a person should review it. It doesn't guess."),
                ("How do I get access?", "Get in touch and we'll set up your organization and your first key."),
                GENERAL_FAQ[1]])]},
        ],
    },
    "/how-it-works": {
        "key": "how-it-works", "name": "How It Works",
        "title": "From discovery to deployment",
        "sub": "Althais builds intelligence around the way your business operates. It learns how work gets done, finds what is worth improving, and builds specialized intelligence for it, with your team in control.",
        "hero": {"type": "flow", "title": "Your Althais rollout", "tag": "Example",
                 "steps": [("Connect your systems", "done", "Integrations"), ("Discover how work moves", "done", "Discovery Engine"), ("Prioritize opportunities", "done", "Operational Intelligence"),
                           ("Build and deploy", "run", "Specialized intelligence"), ("Learn and improve", "todo", "Every deployment")]},
        "sections": [
            {"type": "stack", "title": "Five stages, one platform", "sub": "Each stage builds on the last, so every improvement makes the next one easier.",
             "cards": [
                 {"eyebrow": "Stage 1 · Connect", "word": "Connect", "text": "Althais connects to the databases, software and files you already use. Your teams keep working the way they do today.",
                  "mock": {"type": "sources", "title": "Integrations", "initial": "A", "chips": ["Databases", "APIs", "Files"], "prompt": "Connect our order database"}},
                 {"eyebrow": "Stage 2 · Discover", "word": "Discover", "text": "Discovery Engine maps how work actually moves across teams and systems, including every handoff and wait.",
                  "mock": {"type": "flow", "title": "Workflow map · Invoice approval", "tag": "Example",
                           "steps": [("Invoice received", "done", "Email"), ("Details entered", "manual", "Typed by hand"), ("Waiting on approval", "warn", "Longest wait"), ("Payment scheduled", "done", "Finance")]}},
                 {"eyebrow": "Stage 3 · Prioritize", "word": "Prioritize", "text": "Operational Intelligence ranks every opportunity by the value it can unlock, with the evidence behind each one.",
                  "mock": {"type": "findings", "title": "Top opportunities", "tag": "Ranked",
                           "rows": [("Invoice matching", "Highest value"), ("Support routing", "High value"), ("Contract review", "High value"), ("Customer onboarding", "Medium")]}},
                 {"eyebrow": "Stage 4 · Build", "word": "Build", "text": "Althais creates specialized intelligence from your own examples, tests it on work it has never seen, and deploys it when you approve.",
                  "mock": {"type": "config", "title": "Contract review", "sub": "Example",
                           "fields": [("Description", "Pull the key terms from each contract and flag anything outside our standard.", "area"), ("Review", "Send exceptions to legal", "select")]}},
                 {"eyebrow": "Stage 5 · Improve", "word": "Improve", "text": "Every outcome is recorded and fed back, so your intelligence gets sharper and the next project starts further ahead.",
                  "mock": {"type": "findings", "title": "Playbooks", "tag": "Example", "rows": [("Supplier terms", "Ready"), ("Payer rules", "Ready"), ("Support answers", "Learning")]}},
             ]},
            {"type": "timeline", "title": "What a healthcare rollout looks like", "sub": "Healthcare is our most established use. Most healthcare organizations go live in 30 to 60 days, starting with a small pilot on real work.",
             "steps": _hiw["timeline"]},
            {"type": "faq", "title": "Questions about getting started", "groups": [("", GENERAL_FAQ + _hiw["faq"][:1])]},
        ],
    },
    "/value-loop": {
        "key": "value-loop", "name": "The Althais Value Loop",
        "title": "Intelligence that compounds",
        "sub": "Every deployment teaches Althais more about how your organization runs, so each workflow you improve makes the next one faster, smarter and more valuable.",
        "hero": {"type": "flow", "title": "The Value Loop", "tag": "Always on",
                 "steps": [("Discover", "done", "How work moves"), ("Prioritize", "done", "What's worth fixing"), ("Build", "run", "Intelligence at work"), ("Learn", "todo", "Feeds the next loop")]},
        "sections": [
            {"type": "loop", "title": "One loop, running continuously", "sub": "Four stages feed each other. The more workflows go through the loop, the more Althais knows, and the more each new workflow is worth.",
             "stages": [("Discover", "search", "Discovery Engine maps how work moves across teams and systems.", "/products/discovery-engine"),
                        ("Prioritize", "chart", "Operational Intelligence ranks opportunities by the value they unlock.", "/products/operational-intelligence"),
                        ("Build", "bolt", "Autonomous Workflows puts specialized intelligence to work on the top opportunities.", "/products/autonomous-workflows"),
                        ("Learn", "loop", "Outcomes flow back into Data Vault as playbooks, so the next loop starts smarter.", "/products/data-vault")]},
            {"type": "curve", "title": "Why it compounds", "sub": "Traditional automation is built one project at a time and stays flat. With Althais, what's learned in one workflow carries into the next.",
             "note": "Conceptual illustration, not measured data."},
            {"type": "grid", "title": "What carries forward", "sub": "Each pass through the loop leaves something behind that makes the next one easier.",
             "items": [("layers", "Shared playbooks", "Policies and procedures learned once can be reused across your organization."),
                       ("check", "Validated workflows", "Workflows proven in one team can be reused in another."),
                       ("clock", "Faster deployments", "Each new project starts from what Althais already knows about you."),
                       ("shield", "You stay in control", "Your data stays private to your organization, and people approve what matters.")]},
            {"type": "faq", "title": "Questions about the Value Loop", "groups": [("", [
                ("What does compounding mean in practice?", "What Althais learns in one workflow, such as a policy or a common cause of delay, is reused in the next. Each deployment starts further ahead than the last."),
                ("How soon does the loop start?", "With the first workflow. A pilot on real work is the first full pass through the loop."),
                ("Do we stay in control?", "Yes. Your team decides what gets automated, which actions need approval, and who can see each source of data.")])]},
        ],
    },
    "/compare": {
        "key": "compare", "name": "Compare Althais",
        "title": "Beyond the traditional EMR",
        "sub": "For healthcare teams. Most tools were built to store records or automate one task. Althais understands the whole workflow, from the visit to the payment, and improves it over time.",
        "hero": {"type": "doc", "title": "Side by side", "meta": "Typical setup",
                 "table": {"head": ["", "Althais", "Traditional"], "rows": [["Note to claim", "One flow", "Separate tools"], ["Checks", "Before it leaves", "After a denial"], ["Denials", "Appeal drafted", "Worked by hand"]]}},
        "sections": [
            {"type": "stack", "title": "Four reasons teams choose Althais", "sub": "The difference shows up in the everyday work.",
             "cards": [
                 {"eyebrow": "One flow", "word": "Connected", "text": _cmp["rows"][0]["text"],
                  "mock": {"type": "flow", "title": "One visit in Althais", "tag": "Example", "steps": [(t, "done", "") for t, _ in _cmp["rows"][0]["cards"][0]["items"]]}},
                 {"eyebrow": "Explainable coding", "word": "Explained", "text": _cmp["rows"][1]["text"],
                  "mock": {"type": "doc", "title": "Suggested codes", "meta": "Example",
                           "table": {"head": ["Code", "Why", "Confidence"], "rows": [[c[1], c[2], c[3]] for c in _cmp["rows"][1]["cards"][0]["codes"]]}}},
                 {"eyebrow": "Checked first", "word": "Checked", "text": _cmp["rows"][2]["text"],
                  "mock": {"type": "findings", "title": "Before sending", "tag": "Example", "rows": [(a, b) for a, b, _ in _cmp["rows"][2]["cards"][0]["rows"]]}},
                 {"eyebrow": "Althea", "word": "Assisted", "text": _cmp["rows"][3]["text"],
                  "mock": {"type": "sources", "title": "Althea", "initial": "A", "chips": ["Chart", "Codes", "Claims"], "prompt": "Althea, scribe my visit with Maria Alvarez"}},
             ]},
            {"type": "grid", "title": "And six more", "sub": "", "items": [(ic, t, x) for ic, (t, x) in zip(["layers", "doc", "clock", "users", "spark", "tag"], _cmp["grid"])]},
            {"type": "table", "title": "Althais and a traditional EMR", "sub": "Side by side, task by task.", "cols": _cmp["table"]["cols"], "rows": _cmp["table"]["rows"]},
            {"type": "timeline", "title": "Moving over without starting over", "sub": "", "steps": _cmp["timeline"]},
            {"type": "faq", "title": "Questions about switching", "groups": [("", _cmp["faq"])]},
        ],
    },
    "/roi-calculator": {
        "key": "roi", "name": "ROI Calculator",
        "title": "What are denied claims costing you?",
        "sub": "For healthcare organizations. Enter your own numbers to see what denied claims and manual billing work cost your organization today, and what you could keep by cutting them.",
        "hero": {"type": "config", "title": "Your organization", "sub": "Your numbers",
                 "fields": [("Claims per month", "1,200", "select"), ("Average claim value", "$180", "select"), ("Current denial rate", "10%", "select")]},
        "sections": [
            {"type": "calc", "title": "Run the numbers", "sub": "Move the sliders to match your organization. Nothing you enter is saved or sent anywhere."},
            {"type": "grid", "title": "What goes into the estimate", "sub": "",
             "items": [("doc", "Unrecovered denials", "Denied claims that are never appealed or resubmitted, so the revenue is written off."),
                       ("clock", "Manual billing time", "The hours your team spends on billing work each week, at what that time costs."),
                       ("chart", "What you'd keep", "The share of both you could recover by cutting denials and manual work.")]},
            {"type": "faq", "title": "About the calculator", "groups": [("", MP["/roi-calculator"]["faq"])]},
        ],
    },
    "/pricing": {
        "key": "pricing", "name": "Pricing",
        "title": "Priced around your volume",
        "sub": "Healthcare plans follow claim volume and provider count, not a flat per-seat fee. For every other business, pricing depends on what we build together, so talk to our team.",
        "hero": {"type": "findings", "title": "Every tier includes", "tag": "All plans", "rows": [(a, b) for a, b, _ in _prc["hero"][0]["rows"]]},
        "sections": [
            {"type": "tiers", "title": "Choose your starting point", "sub": "Three healthcare tiers, from independent practices to full health systems.", "tiers": _prc["tiers"], "note": _prc["tiers_note"]},
            {"type": "matrix", "title": "Everything in each tier, side by side", "sub": "", "matrix": _prc["matrix"]},
            {"type": "faq", "title": "Questions about pricing", "groups": [("", [("What if we're not in healthcare?", "Tell us what you want to build or improve. Pricing depends on your data, your systems and the work involved, so we quote it with you.")] + _prc["faq"])]},
        ],
    },
    "/case-studies": {
        "key": "cases", "name": "Case Studies",
        "title": "Healthcare organizations putting Althais to work",
        "sub": MP["/case-studies"]["lede"],
        "hero": {"type": "findings", "title": "Before and after", "tag": "One health system",
                 "rows": [(m, f"{b} → {a}") for m, b, a in MP["/case-studies"]["cases"][0]["stats"]]},
        "sections": [
            {"type": "cases", "title": "In their own words", "sub": "Results from individual organizations; yours will depend on your volume, payers and specialties.", "cases": MP["/case-studies"]["cases"]},
            {"type": "faq", "title": "Questions about results", "groups": [("", MP["/case-studies"]["faq"])]},
        ],
    },
    "/faq": {
        "key": "faq", "name": "FAQs",
        "title": "Questions, answered",
        "sub": "The things organizations ask most before getting started with Althais.",
        "hero": {"type": "sources", "title": "Ask Althais", "initial": "?", "chips": ["About Althais", "Healthcare", "Security"],
                 "prompt": "Who owns what we build?"},
        "sections": [
            {"type": "faq", "title": "Everything people ask before getting started", "groups": [("About Althais", GENERAL_FAQ)] + [("Healthcare: " + g[0].lower(), g[1]) for g in MP["/faq"]["faq_groups"]], "wide": True},
        ],
    },

    # ── Who We Serve ─────────────────────────────────────────────────────────────
    "/solutions/private-practices": _segment("/solutions/private-practices", "private-practices", "A full billing team, without hiring one"),
    "/solutions/hospital-systems": _segment("/solutions/hospital-systems", "hospital-systems", "One standard, across every facility"),
    "/solutions/revenue-cycle-teams": _segment("/solutions/revenue-cycle-teams", "revenue-cycle-teams", "Your team, at full throughput"),
    "/solutions": {
        "key": "solutions", "name": "Healthcare",
        "title": "Built for every care setting",
        "sub": "Healthcare is where Althais began. From a three-provider practice to a multi-hospital system, Althais fits the way your organization codes, bills and operates.",
        "hero": {"type": "findings", "title": "Who it's for", "tag": "8 settings", "rows": [(c, "Built for") for c in MP["/solutions"]["hero"][0]["chips"][:5]]},
        "sections": [
            {"type": "links", "title": "Find your starting point", "sub": "Pick the setting closest to yours.", "links": [dict(l, href=_own(l["href"]), go="See how") for l in MP["/solutions"]["links_grid"]]},
            {"type": "matrix", "title": "Where each kind of team usually starts", "sub": "", "matrix": MP["/solutions"]["matrix"]},
            {"type": "faq", "title": "Questions about fit", "groups": [("", MP["/solutions"]["faq"])]},
        ],
    },
    "/walkthrough": {
        "key": "walkthrough", "name": "Walkthrough",
        "title": "One visit, start to finish",
        "sub": MP["/walkthrough"]["lede"],
        "hero": {"type": "doc", "title": "You say", "meta": "The visit",
                 "lines": [MP["/walkthrough"]["rows"][0]["cards"][0]["text"]]},
        "sections": [
            {"type": "steps", "title": "Follow the encounter", "sub": "From the note to the follow-through, with a person deciding at every step that matters.",
             "steps": [{"title": r["eyebrow"], "text": r["text"], "shot": {"src": r["cards"][0]["src"], "alt": r["cards"][0]["alt"]}}
                       for r in MP["/walkthrough"]["rows"] if r["cards"][0].get("type") == "shot"]},
            {"type": "faq", "title": "Questions about the flow", "groups": [("", MP["/walkthrough"]["faq"])]},
        ],
    },

    "/solutions/multi-specialty-groups": _segment("", "multi-specialty-groups", "Every specialty, one way of working",
                                                  data=more_pages._segment_page("multi-specialty-groups", "", "")),
    "/solutions/urgent-care": _segment("", "urgent-care", "Built for the pace of walk-in care", data=more_pages._segment_page("urgent-care", "", "")),
    "/solutions/fqhc": _segment("", "fqhc", "Built for how community health centers get paid", data=more_pages._segment_page("fqhc", "", "")),
    "/solutions/specialty-clinics": _segment("", "specialty-clinics", "Coding logic built for your specialty", data=more_pages._segment_page("specialty-clinics", "", "")),
    "/solutions/medical-billers": _segment("", "medical-billers", "One queue for every claim you touch", data=more_pages._segment_page("medical-billers", "", "")),

    "/resources": {
        "key": "resources", "name": "Resources",
        "title": "Guides, updates and insights",
        "sub": "Our library starts with healthcare: coding changes, revenue cycle guides, and thinking on where AI helps in medical billing, and where it doesn't.",
        "hero": {"type": "list", "title": "Topics", "good": True, "items": [label for key, label in MP["/resources"]["categories"]][:5]},
        "sections": [
            {"type": "articles", "title": "Browse the library", "sub": "Want the full piece? Ask and we'll send it over.",
             "articles": MP["/resources"]["articles"], "categories": MP["/resources"]["categories"]},
            {"type": "faq", "title": "About our resources", "groups": [("", MP["/resources"]["faq"])]},
        ],
    },

    # ── Company ──────────────────────────────────────────────────────────────────
    "/about": {
        "key": "about", "name": "About", "template": "about_v2.html",
        "ctx": {"story": MP["/about"]["story"], "people": MP["/about"]["people"], "faq": MP["/about"]["faq"]},
        "title": "Intelligence should belong to the businesses that use it",
        "sub": MP["/about"]["lede"],
        "hero": {"type": "doc", "title": "Why we're building Althais", "meta": "Our story",
                 "lines": [MP["/about"]["story"][1], MP["/about"]["story"][2]]},
        "sections": [
            {"type": "story", "title": MP["/about"]["story"][0], "sub": "", "big": MP["/about"]["story"][1], "text": MP["/about"]["story"][2]},
            {"type": "people", "title": "Two co-founders, one problem", "sub": "", "people": MP["/about"]["people"]},
            {"type": "links", "title": "Keep exploring", "sub": "",
             "links": [{"eyebrow": "Careers", "title": "Work with us", "text": MP["/careers"]["lede"], "href": "/careers", "go": "See careers"},
                       {"eyebrow": "Contact", "title": "Talk to the founders", "text": "We're a small team and read every message.", "href": "/contact", "go": "Get in touch"},
                       {"eyebrow": "Platform", "title": "See how it works", "text": "From discovery to deployment, in five stages.", "href": "/how-it-works", "go": "How it works"}]},
            {"type": "faq", "title": "Questions about Althais", "groups": [("", MP["/about"]["faq"])]},
        ],
    },
    "/customers": {
        "key": "customers", "name": "Customers", "light": True, "cream": True,   # plain cream background, black accents (static/landing/cream.css)
        "title": "Meet our customers", "sub": "", "meta": "The organizations working with Althais.",
        # To add a customer, add a line here: (logo file in static/landing/img/, name)
        "logos": [("logo-permian.svg", "Permian Regional Medical Center"), ("logo-tarin.svg", "Tarin Health"), ("logo-hamilton.svg", "Hamilton Health Box")],
        "light_ctas": [],
        "light_end": ("Your organization could be next.", "Request a demo", "/demo"),
        "hero": None,
        "sections": [],
    },
    "/careers": {
        "key": "careers", "name": "Careers", "light": True,
        "title": "Help businesses own their intelligence",
        "sub": "We're a small team building the infrastructure for businesses to create, optimize, and own their intelligence. If that's work you want to do, we'd love to hear from you.",
        "light_ctas": [("View roles", "#roles"), ("Email us", "mailto:contact@althais.com")],
        "light_end": ("Don't see your role?", "Email us", "mailto:contact@althais.com"),
        "hero": None,
        "sections": [
            {"type": "links", "id": "roles", "title": "Open roles", "sub": "Pick a role to read more and apply.",
             "links": [{"eyebrow": r["team"] + " · " + r["type"], "title": r["title"], "text": r["summary"], "href": "/careers/" + slug, "go": "View role and apply"}
                       for slug, r in ROLES.items()]},
            {"type": "grid", "title": "Why Althais", "sub": "A small team, a hard problem, and work businesses rely on.",
             "items": [(ic, t, x) for ic, (t, x) in zip(["spark", "check", "users"], [("Work that matters", "Help organizations turn what they know into something they own."), ("Real ownership", "Ship things customers use the same week."), ("Built with customers", "Design alongside the people who do the work, from finance teams to clinicians.")])]},
            {"type": "faq", "title": "Questions about working here", "groups": [("", [
                ("Do you have open roles?", "Yes. We're hiring a Software Engineer and a GTM Engineer; see the open roles above."),
                ("How do I apply?", "Pick a role and fill out the short application. It goes straight to the founders."),
                ("Don't see a role that fits?", "Email contact@althais.com with what you'd like to work on and a link to something you've built."),
                MP["/careers"]["faq"][2]])]},
        ],
    },
    "/hipaa-compliance": {
        "key": "hipaa", "name": "HIPAA Compliance",
        "title": "Built for protected health information",
        "sub": PP["/hipaa-compliance"]["lede"],
        "hero": {"type": "list", "title": "HIPAA safeguards", "good": True, "items": [t for t, _ in PP["/hipaa-compliance"]["hero"][0]["items"]]},
        "sections": [
            {"type": "stack", "title": "How patient information is protected", "sub": "Access, accountability and training, built in.",
             "cards": [{"eyebrow": r["eyebrow"], "word": w, "text": r["text"],
                        "mock": ({"type": "findings", "title": r["cards"][0]["eyebrow"], "tag": "Example", "rows": [(a, b) for a, b, _ in r["cards"][0]["rows"]]} if r["cards"][0]["type"] == "rows"
                                 else {"type": "list", "title": r["cards"][0]["eyebrow"], "good": True, "items": [t for t, _ in r["cards"][0]["items"]]})}
                       for r, w in zip(PP["/hipaa-compliance"]["rows"], ["Access", "Accountability", "Training"])]},
            {"type": "matrix", "title": "What Althais handles, and what stays with you", "sub": "", "matrix": PP["/hipaa-compliance"]["matrix"]},
            {"type": "grid", "title": "The safeguards", "sub": "", "items": [(ic, t, x) for ic, (t, x) in zip(["doc", "shield", "users", "clock", "db", "check"], PP["/hipaa-compliance"]["grid"])]},
            {"type": "faq", "title": "Questions about HIPAA", "groups": [("", PP["/hipaa-compliance"]["faq"])]},
        ],
    },
}


# ── Legal pages: same wording as templates/privacy.html and terms.html, laid out in the new style ─────────────
import re as _re


def _legal(template_name):
    """Pull the title, date and numbered sections out of an old legal template, so the words stay exactly the same."""
    src = open("templates/" + template_name, encoding="utf-8").read()
    title = _re.search(r"<h1[^>]*>(.*?)</h1>", src, _re.S).group(1).strip()
    updated = _re.search(r'<p class="hero-sub[^"]*">(.*?)</p>', src, _re.S).group(1).strip()
    sections = []
    for h, body in _re.findall(r"<h2[^>]*>(.*?)</h2>\s*(.*?)\s*</div>", src, _re.S):
        body = _re.sub(r' style="[^"]*"', "", body).strip()
        num, _, name = h.partition(". ")
        sections.append({"id": "s" + num.strip(), "num": num.strip(), "name": name.strip() or h, "html": body})
    return {"title": title, "updated": updated, "sections": sections}


LEGAL = {"/legal/privacy": _legal("privacy.html"), "/legal/terms": _legal("terms.html")}


def _legal_view(path):
    def view(request: Request):
        d = LEGAL[path]
        other = ("/legal/terms", "Terms of Use") if path == "/legal/privacy" else ("/legal/privacy", "Privacy Policy")
        return _templates.TemplateResponse(request, "legal_v2.html", {"doc": d, "path": path, "other": other})
    view.__name__ = "legal_" + path.rsplit("/", 1)[1]
    return view


for _path in LEGAL:
    router.add_api_route(_path, _legal_view(_path), methods=["GET"], include_in_schema=False)


def _view(path):
    def view(request: Request):
        page = PAGES[path]
        ctx = {"page": page, "theme": THEMES[page["key"]], "path": path}
        ctx.update(page.get("ctx", {}))
        return _templates.TemplateResponse(request, page.get("template", "site_v2.html"), ctx)
    view.__name__ = "explore_" + path.strip("/").replace("-", "_")
    return view


for _path in PAGES:
    router.add_api_route(_path, _view(_path), methods=["GET"], include_in_schema=False)
