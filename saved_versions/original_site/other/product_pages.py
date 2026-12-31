"""
product_pages.py: the seven Products pages from the header menu (Discovery Engine, Operational Intelligence,
Autonomous Workflows, Agent Orchestration, Data Vault, Integrations, Security & Compliance), at /products/<slug>.

Built in the home page's style (templates/product_v2.html, static/landing/product.css, static/landing/product.js),
laid out like an enterprise product page:
  1. dark hero with a product window
  2. the platform capability grid (shared by every page)
  3. "impact" section: three stacked cards, each with a mock product card
  4. "Put AI to work" pill tabs (shared by every page)
  5. the home page's call to action and footer

Mock cards show example content only. Card types (rendered by the `mock` macro in the template):
  sources  - an agent with connected systems and a prompt being typed
  flow     - a workflow, step by step, with a status on each step
  findings - a short ranked list with a tag on each row
  config   - an agent's settings form
  doc      - a short written answer, optionally with a small table
"""

from fastapi import APIRouter, HTTPException, Request

router = APIRouter()
_templates = None   # set by main.py

# icon names refer to the ICONS set in templates/product_v2.html
GRID = [
    ("discovery-engine", "search", "Discovery Engine", "Map how work actually moves across your teams and systems."),
    ("operational-intelligence", "chart", "Operational Intelligence", "Rank every opportunity by the value it can unlock."),
    ("autonomous-workflows", "bolt", "Autonomous Workflows", "Deploy agents that take on repetitive work end to end."),
    ("agent-orchestration", "nodes", "Agent Orchestration", "Coordinate many specialized agents across one workflow."),
    ("data-vault", "db", "Data Vault", "Keep operational knowledge private, organized and in your control."),
    ("integrations", "plug", "Integrations", "Connect your EMR, billing, clearinghouse and payer tools."),
    ("security-compliance", "shield", "Security & Compliance", "Safeguards designed for protected health information."),
    (None, "loop", "Continuous Improvement", "Every deployment makes the next one smarter."),
]

WORK = {
    "title": "Put AI to work across healthcare",
    "sub": "Whatever the team and whatever the task, Althais frees people to focus on patients and the work that moves your organization forward.",
    "tabs": [
        {"name": "Revenue cycle", "title": "Strengthening the revenue cycle",
         "text": "Check claims before they go out, follow up on denials automatically, and give billing teams a clear view of what needs attention.",
         "doc": "Claim review", "meta": "Created just now",
         "lines": ["Modifier 25 is missing on the office visit billed with a same-day procedure.",
                   "The diagnosis on line 2 does not support medical necessity for this payer.",
                   "Suggested fix: add modifier 25 and link the visit to the documented diagnosis."],
         "hl": 1, "prompt": "Check tomorrow's batch against each payer's rules."},
        {"name": "Clinical documentation", "title": "Lightening the documentation load",
         "text": "Turn visits into structured notes, surface missing details before sign-off, and keep documentation consistent across providers.",
         "doc": "Visit note", "meta": "Draft · ready for review",
         "lines": ["Chief complaint: cough and low-grade fever for six days.",
                   "Exam: wheezing on auscultation, lungs otherwise clear.",
                   "Plan: nebulizer treatment given in office; follow up in one week."],
         "hl": 1, "prompt": "Flag anything a reviewer would ask about."},
        {"name": "Patient access", "title": "Smoothing every patient's path in",
         "text": "Verify eligibility ahead of visits, keep referrals and prior authorizations moving, and cut the back-and-forth at the front desk.",
         "doc": "Tomorrow's schedule", "meta": "Eligibility checked",
         "lines": ["Most visits are verified and ready.",
                   "Two patients have coverage changes that need a new card on file.",
                   "One visit needs a prior authorization before it can go ahead."],
         "hl": 2, "prompt": "Start the prior authorization for the flagged visit."},
        {"name": "Operations", "title": "Running operations with less friction",
         "text": "Spot bottlenecks across departments, standardize the way work is done, and scale without adding overhead.",
         "doc": "Weekly operations brief", "meta": "Created 12 minutes ago",
         "lines": ["Referral intake is the slowest step this week.",
                   "Most delays trace back to faxed referrals missing clinical notes.",
                   "An intake agent could request missing notes automatically."],
         "hl": 1, "prompt": "Draft a plan to automate referral intake."},
    ],
}

PAGES = {
    "discovery-engine": {
        "name": "Discovery Engine",
        "title": "See how work really gets done",
        "sub": "Discovery Engine maps workflows across your organization, from the front desk to the billing office, so you can see where time, money and attention are lost.",
        "hero": {"type": "flow", "title": "Workflow map · Prior authorization", "tag": "Example",
                 "steps": [("Order placed", "done", "EMR"), ("Benefits checked", "done", "Payer portal"), ("Request sent", "done", "Fax"),
                           ("Waiting on payer", "warn", "Longest wait"), ("Status follow-up", "manual", "Phone calls"), ("Decision recorded", "todo", "EMR")]},
        "grid_title": "More clarity,<br>less guesswork",
        "grid_sub": "Discovery Engine is the first layer of the Althais platform. Everything else builds on what it learns about the way your organization works.",
        "impact_title": "From scattered work to a clear picture",
        "impact_sub": "Connect your systems, map the work end to end, and find what's worth fixing first.",
        "cards": [
            {"eyebrow": "Connect and observe", "word": "Observe",
             "text": "Althais connects to the systems your teams already use and learns how work moves between them, without changing anyone's day.",
             "mock": {"type": "sources", "title": "Discovery Agent", "initial": "D", "chips": ["EMR", "Billing", "Payer portal"],
                      "prompt": "Map how prior authorizations move today"}},
            {"eyebrow": "Workflow mapping", "word": "Map",
             "text": "Every step, handoff and wait is laid out end to end, so every team finally sees the same process the same way.",
             "mock": {"type": "flow", "title": "Referral intake", "tag": "Mapped",
                      "steps": [("Referral received", "done", "Fax"), ("Entered in EMR", "manual", "Typed by hand"), ("Records requested", "warn", "Often missing"),
                                ("Scheduled", "done", "Front desk"), ("Patient reminded", "done", "Text")]}},
            {"eyebrow": "Root cause analysis", "word": "Diagnose",
             "text": "Discovery Engine traces delays and rework back to where they start, so you fix causes instead of symptoms.",
             "mock": {"type": "findings", "title": "Root causes · Prior authorization", "tag": "Example",
                      "rows": [("Missing clinical notes", "Most common"), ("Payer rule changes", "Rising"), ("Manual status checks", "High effort"), ("Duplicate data entry", "Easy fix")]}},
        ],
    },
    "operational-intelligence": {
        "name": "Operational Intelligence",
        "title": "Find the work worth changing",
        "sub": "Operational Intelligence turns what Althais learns about your workflows into a ranked list of opportunities, sized by the value each one can unlock.",
        "hero": {"type": "findings", "title": "Opportunities · ranked by ROI", "tag": "Example",
                 "rows": [("Automate eligibility checks", "Highest value"), ("Pre-check claims before submission", "High value"),
                          ("Reduce prior authorization rework", "Medium"), ("Streamline referral intake", "Medium")]},
        "grid_title": "More decisions,<br>fewer dashboards",
        "grid_sub": "See which improvements matter most and why, before you commit time, people or budget.",
        "impact_title": "Turn insight into a plan",
        "impact_sub": "Rank the opportunities, see the evidence behind each one, and hand a sequenced plan to your agents.",
        "cards": [
            {"eyebrow": "Opportunity scoring", "word": "Prioritize",
             "text": "Every opportunity is ranked by expected value, effort and risk, so the most important work rises to the top.",
             "mock": {"type": "findings", "title": "Top opportunities", "tag": "Ranked",
                      "rows": [("Eligibility checks", "Highest value"), ("Claim pre-check", "High value"), ("Denial follow-up", "High value"), ("Referral intake", "Medium")]}},
            {"eyebrow": "Evidence behind every pick", "word": "Explain",
             "text": "Each recommendation shows the workflows, systems and patterns behind it, so leaders can trust the reasoning.",
             "mock": {"type": "doc", "title": "Why this ranks first", "meta": "Eligibility checks",
                      "lines": ["Eligibility is verified by hand before most visits.",
                                "Coverage errors found late are a leading source of denials.",
                                "The work is repetitive and rule-based, which suits an agent."]}},
            {"eyebrow": "Sequenced roadmap", "word": "Plan",
             "text": "Turn the top opportunities into a plan, in the right order, ready to hand to Autonomous Workflows.",
             "mock": {"type": "flow", "title": "Improvement roadmap", "tag": "Draft",
                      "steps": [("Eligibility automation", "done", "Ready to deploy"), ("Claim pre-check", "run", "Next"),
                                ("Denial follow-up", "todo", "Planned"), ("Referral intake", "todo", "Planned")]}},
        ],
    },
    "autonomous-workflows": {
        "name": "Autonomous Workflows",
        "title": "Put AI agents to work on real workflows",
        "sub": "Deploy specialized agents that take on repetitive operational work end to end, with your people in the loop wherever judgment matters.",
        "hero": {"type": "config", "title": "Eligibility Agent", "sub": "My agent",
                 "fields": [("Description", "Verify insurance eligibility for tomorrow's scheduled visits and flag anything that needs attention.", "area"),
                            ("Tools", "EMR, Payer portals, Clearinghouse", "select"), ("Review", "Send exceptions to the front desk", "select")]},
        "grid_title": "More outcomes,<br>less manual work",
        "grid_sub": "Agents built for healthcare operations, working inside the systems and rules your teams already follow.",
        "impact_title": "Less busywork, more momentum",
        "impact_sub": "Describe the work, let agents run it, and review only what needs a person.",
        "cards": [
            {"eyebrow": "Agent setup", "word": "Configure",
             "text": "Describe the work in plain language, choose the systems an agent can use, and decide where a person signs off.",
             "mock": {"type": "config", "title": "Claim Follow-up Agent", "sub": "My agent",
                      "fields": [("Description", "Follow up on claims with no payer response after 21 days and log the outcome.", "area"),
                                 ("Tools", "Clearinghouse, Payer portals", "select")]}},
            {"eyebrow": "Hands-off execution", "word": "Run",
             "text": "Agents work through every step, around the clock, and record exactly what they did and why.",
             "mock": {"type": "flow", "title": "Eligibility run · tomorrow's visits", "tag": "Running",
                      "steps": [("Pull schedule", "done", "EMR"), ("Check coverage", "done", "Payer portals"), ("Update patient records", "run", "In progress"),
                                ("Flag exceptions", "todo", "Front desk"), ("Summary sent", "todo", "Email")]}},
            {"eyebrow": "People in the loop", "word": "Review",
             "text": "Only the exceptions reach your team, each with the context needed to resolve it quickly.",
             "mock": {"type": "findings", "title": "Needs review", "tag": "3 items",
                      "rows": [("Coverage ended last month", "Update card"), ("Secondary payer missing", "Confirm"), ("Prior auth required", "Start auth")]}},
        ],
    },
    "agent-orchestration": {
        "name": "Agent Orchestration",
        "title": "Many agents, one coordinated system",
        "sub": "Agent Orchestration coordinates specialized agents across teams and systems, so complex workflows run in the right order, with the right checks.",
        "hero": {"type": "flow", "title": "Visit to payment", "tag": "Orchestrated",
                 "steps": [("Intake agent", "done", "Registration"), ("Eligibility agent", "done", "Coverage verified"), ("Coding agent", "done", "Codes suggested"),
                           ("Claim check agent", "run", "Checking payer rules"), ("Submission agent", "todo", "Waiting"), ("Follow-up agent", "todo", "Waiting")]},
        "grid_title": "More coordination,<br>fewer handoffs",
        "grid_sub": "One layer that decides which agent does what, when, and with which information.",
        "impact_title": "Complex workflows, handled as one",
        "impact_sub": "Agents share context, hand off cleanly, and stay inside the guardrails you set.",
        "cards": [
            {"eyebrow": "Multi-agent workflows", "word": "Coordinate",
             "text": "Break a workflow into steps and assign each to the agent best suited for it, in sequence or side by side.",
             "mock": {"type": "flow", "title": "Denial recovery", "tag": "Live",
                      "steps": [("Read the denial", "done", "Remittance agent"), ("Find the cause", "done", "Coding agent"),
                                ("Correct the claim", "run", "Claim agent"), ("Resubmit", "todo", "Submission agent")]}},
            {"eyebrow": "Shared context", "word": "Hand off",
             "text": "Every agent passes along what it found and why, so the next step never starts from scratch.",
             "mock": {"type": "doc", "title": "Handoff note", "meta": "Coding agent → Claim agent",
                      "lines": ["Denial reason: procedure not covered without modifier 25.",
                                "The visit note documents a separate evaluation.",
                                "Add modifier 25 to the office visit and resubmit."]}},
            {"eyebrow": "Guardrails and approvals", "word": "Govern",
             "text": "Set which actions need a person's approval, which systems each agent can reach, and what happens when something looks unusual.",
             "mock": {"type": "config", "title": "Orchestration rules", "sub": "Revenue cycle",
                      "fields": [("Approval required", "Resubmissions above your set threshold", "select"),
                                 ("Escalate to", "Billing lead", "select"), ("If unsure", "Pause and ask a person", "select")]}},
        ],
    },
    "data-vault": {
        "name": "Data Vault",
        "title": "Your operational knowledge, in your control",
        "sub": "Data Vault keeps what Althais learns about your organization organized, permissioned and private to you, so every agent works from the same trusted source.",
        "hero": {"type": "findings", "title": "Data Vault", "tag": "Private to you",
                 "rows": [("Payer rules", "Synced"), ("Workflow history", "Synced"), ("Policies and procedures", "Indexed"), ("Remittance data", "Encrypted")]},
        "grid_title": "More knowledge,<br>less reinvention",
        "grid_sub": "The playbooks, rules and history your teams rely on, kept in one secure place that every agent can draw from.",
        "impact_title": "Knowledge that compounds",
        "impact_sub": "Store what matters, let agents learn from it, and keep control over who sees what.",
        "cards": [
            {"eyebrow": "One trusted source", "word": "Store",
             "text": "Bring payer rules, procedures and workflow history together, so agents and people work from the same facts.",
             "mock": {"type": "sources", "title": "Data Vault", "initial": "V", "chips": ["Payer rules", "Procedures", "History"],
                      "prompt": "What changed in this payer's rules this quarter?"}},
            {"eyebrow": "Payer playbooks", "word": "Learn",
             "text": "Every outcome is recorded and turned into playbooks that make the next claim, call or workflow better.",
             "mock": {"type": "findings", "title": "Payer playbooks", "tag": "Updated daily",
                      "rows": [("Medicare Part B", "Ready"), ("Commercial PPO", "Ready"), ("Medicaid managed care", "Learning")]}},
            {"eyebrow": "Access controls", "word": "Protect",
             "text": "Decide exactly who and which agents can see each source. Your data stays private to your organization.",
             "mock": {"type": "config", "title": "Access policy", "sub": "Remittance data",
                      "fields": [("Who can view", "Billing team, Revenue cycle agents", "select"), ("Retention", "Set by your organization", "select")]}},
        ],
    },
    "integrations": {
        "name": "Integrations",
        "title": "Works with the systems you already run",
        "sub": "Althais connects to your EMR, practice management, clearinghouse and payer tools, so agents work where your data already lives. Nothing new to learn or switch to.",
        "hero": {"type": "sources", "title": "Connections", "initial": "A", "chips": ["EMR", "Clearinghouse", "Payer portals"],
                 "prompt": "Sync today's visits and claims"},
        "grid_title": "More connected,<br>less copy and paste",
        "grid_sub": "Integrations let every Althais agent read from and act in the tools your teams use every day.",
        "impact_title": "Connected from day one",
        "impact_sub": "Plug Althais into your stack, keep data in sync, and let agents act where the work happens.",
        "cards": [
            {"eyebrow": "Your existing stack", "word": "Connect",
             "text": "Connect the EMR, billing and payer tools you already use. Your teams keep working the way they do today.",
             "mock": {"type": "sources", "title": "Integration setup", "initial": "I", "chips": ["EMR", "Billing", "Clearinghouse"],
                      "prompt": "Connect our practice management system"}},
            {"eyebrow": "Always in sync", "word": "Sync",
             "text": "Visits, notes, codes and claims move between systems automatically, so nobody re-enters the same data twice.",
             "mock": {"type": "flow", "title": "Today's sync", "tag": "Live",
                      "steps": [("Visits imported", "done", "EMR"), ("Notes attached", "done", "EMR"), ("Codes returned", "done", "EMR"),
                                ("Claims sent", "run", "Clearinghouse"), ("Responses received", "todo", "Payers")]}},
            {"eyebrow": "Action, not just data", "word": "Act",
             "text": "Agents don't just read your systems. They update records, submit claims and log their work, with every action recorded.",
             "mock": {"type": "doc", "title": "Agent activity", "meta": "Today",
                      "lines": ["Updated coverage for patients on tomorrow's schedule.",
                                "Submitted the morning's checked claims to the clearinghouse.",
                                "Logged payer responses back to each patient's account."]}},
        ],
    },
    "security-compliance": {
        "name": "Security & Compliance",
        "title": "Security and compliance, built in",
        "sub": "Althais is designed for protected health information from the ground up, with encryption, access controls and audit trails aligned with HIPAA.",
        "hero": {"type": "findings", "title": "Security overview", "tag": "Your organization",
                 "rows": [("Encryption at rest and in transit", "On"), ("Role-based access", "On"), ("Audit trail", "Recording"), ("Two-step login", "Available")]},
        "grid_title": "More trust,<br>less risk",
        "grid_sub": "Every layer of the platform is built to keep patient and operational data safe.",
        "impact_title": "Safeguards at every step",
        "impact_sub": "Protect data, record every action, and keep agents inside the rules you set.",
        "cards": [
            {"eyebrow": "Data protection", "word": "Protect",
             "text": "Data is encrypted in transit and at rest, and access is limited to the people and agents who need it.",
             "mock": {"type": "config", "title": "Security settings", "sub": "Organization",
                      "fields": [("Two-step login", "Required for all staff", "select"), ("Session timeout", "Signs out after inactivity", "select")]}},
            {"eyebrow": "Full audit trail", "word": "Audit",
             "text": "Every view, change and agent action is recorded, so you can always answer who did what, and when.",
             "mock": {"type": "doc", "title": "Access log", "meta": "Example entries",
                      "table": {"head": ["Who", "Action", "When"],
                                "rows": [["Billing lead", "Viewed claim", "9:02 AM"], ["Coding agent", "Suggested codes", "9:04 AM"],
                                         ["Claim agent", "Checked claim", "9:05 AM"], ["Front desk", "Updated coverage", "9:11 AM"]]}}},
            {"eyebrow": "Guardrails for AI", "word": "Govern",
             "text": "Control what agents can do, which actions need approval, and when something should be flagged for a person.",
             "mock": {"type": "flow", "title": "Approval flow", "tag": "Guardrails on",
                      "steps": [("Agent proposes change", "done", "Claim agent"), ("Policy check", "done", "Passed"),
                                ("Human approval", "run", "Billing lead"), ("Change applied", "todo", "Recorded")]}},
        ],
    },
}


# Each page's colors and hero picture. The silk-*.jpg pictures are the site's silk-wave art (static/backgrounds/wave-*.png) recolored onto black for each theme. Keys become CSS variables on the page (see static/landing/product.css):
# hero = hero background, card = stacked-card color, acc = accent on dark, soft = light text on dark,
# tint = the light "impact" section background, hl = highlighted line in the team-tabs window.
def _theme(img, hero, card, acc, acc_strong, soft, tint, hl, ink_acc, rgb):
    return {"img": img, "vars": {"hero": hero, "card": card, "acc": acc, "acc-strong": acc_strong, "soft": soft, "tint": tint, "hl": hl,
                                 "ink-acc": ink_acc, "edge": f"rgba({rgb},.28)", "edge2": f"rgba({rgb},.36)", "edge3": f"rgba({rgb},.5)",
                                 "chip": f"rgba({rgb},.16)", "win": f"color-mix(in srgb,{hero} 88%,transparent)"}}

THEMES = {
    "discovery-engine":         _theme("discovery-silk.jpg", "#030105", "#1B1424", "#C7B6EC", "#9A86C9", "#DCD2F0", "#EEEBF2", "#E6E0F2", "#6B559A", "199,182,236"),
    "operational-intelligence": _theme("card-glass.jpg", "#08140F", "#10291F", "#8FD3A8", "#5FAE80", "#C4E3D0", "#EAEFEA", "#DCEFE3", "#2E7D55", "143,211,168"),
    "autonomous-workflows":     _theme("card-lumen.svg", "#0C0B1A", "#1A1838", "#A9A4F5", "#7F78E0", "#D2CFF8", "#EDEBF4", "#E3E1FA", "#5B54C8", "169,164,245"),
    "agent-orchestration":      _theme("hero-silk.jpg", "#08111F", "#102039", "#8FB4F0", "#5F8AD6", "#C9D9F4", "#E9EEF5", "#DCE7F8", "#2F5FB0", "143,180,240"),
    "data-vault":               _theme("vault-silk-bw.jpg", "#030303", "#1B1C1F", "#C9CED6", "#8E949E", "#DADDE2", "#ECECEC", "#E6E8EB", "#4A505A", "201,206,214"),
    "integrations":             _theme("pastel-swirl.jpg", "#1A1014", "#2B1A21", "#F0B49A", "#D9876A", "#F3D6C9", "#F4EDE9", "#F8E3DA", "#B65A3C", "240,180,154"),
    "security-compliance":      _theme("hero-tahoe.jpg", "#0A1520", "#132636", "#9CC3E0", "#6D9CC0", "#CFE1EE", "#E8EEF2", "#DCEAF4", "#2D6A96", "156,195,224"),
}

ORDER = list(PAGES)


@router.get("/products/{slug}")
def product_page(request: Request, slug: str):
    page = PAGES.get(slug)
    if not page:
        raise HTTPException(status_code=404)
    return _templates.TemplateResponse(request, "product_v2.html", {
        "page": page, "slug": slug, "grid": GRID, "work": WORK, "theme": THEMES[slug]})
