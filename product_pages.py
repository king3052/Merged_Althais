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
    ("integrations", "plug", "Integrations", "Connect your existing software, data and AI systems."),
    ("security-compliance", "shield", "Security & Compliance", "Safeguards designed for your most sensitive data."),
    (None, "loop", "Continuous Improvement", "Every deployment makes the next one smarter."),
]

WORK = {
    "title": "Put intelligence to work across your business",
    "sub": "Every organization operates differently. These are examples of the work Althais is designed around.",
    "tabs": [
        {"name": "Financial operations", "title": "Clearer financial operations",
         "text": "Match invoices to orders, surface the exceptions, and give finance teams a clear view of what needs attention.",
         "doc": "Invoice review", "meta": "Example",
         "lines": ["Most of this week's invoices match their purchase orders.",
                   "Two invoices arrived without an order number and need an owner.",
                   "Suggested fix: ask suppliers for the order number when they submit."],
         "hl": 1, "prompt": "Show me every invoice that needs a person."},
        {"name": "Document intelligence", "title": "Answers from your own documents",
         "text": "Turn contracts, policies and records into structured knowledge your teams can search, check and reuse.",
         "doc": "Contract summary", "meta": "Example",
         "lines": ["The agreement renews automatically each January.",
                   "Either party can end it with 60 days' notice.",
                   "The liability clause differs from your standard terms."],
         "hl": 2, "prompt": "Which contracts renew this quarter?"},
        {"name": "Customer operations", "title": "Smoother customer operations",
         "text": "Understand what customers are asking for, send each request to the right team, and keep answers consistent.",
         "doc": "Support overview", "meta": "Example",
         "lines": ["Billing questions are the most common request this week.",
                   "Many are sent to a second team before they are answered.",
                   "Routing them directly would remove the extra step."],
         "hl": 1, "prompt": "Sort new requests by the team that should answer."},
        {"name": "Healthcare operations", "title": "Healthcare, where we began",
         "text": "Check claims before they go out, prepare denial follow-up, and give billing teams a clear view of what needs attention.",
         "doc": "Claim review", "meta": "Example",
         "lines": ["Modifier 25 is missing on the office visit billed with a same-day procedure.",
                   "The diagnosis on line 2 does not support medical necessity for this payer.",
                   "Suggested fix: add modifier 25 and link the visit to the documented diagnosis."],
         "hl": 1, "prompt": "Check tomorrow's batch against each payer's rules."},
    ],
}

PAGES = {
    "discovery-engine": {
        "name": "Discovery Engine",
        "title": "See how work really gets done",
        "sub": "Discovery Engine maps workflows across your organization, team by team and system by system, so you can see where time, money and attention are lost.",
        "hero": {"type": "flow", "title": "Workflow map · Invoice approval", "tag": "Example",
                 "steps": [("Invoice received", "done", "Email"), ("Details entered", "manual", "Typed by hand"), ("Matched to order", "done", "Finance system"),
                           ("Waiting on approval", "warn", "Longest wait"), ("Status follow-up", "manual", "Messages"), ("Payment scheduled", "todo", "Finance system")]},
        "grid_title": "More clarity,<br>less guesswork",
        "grid_sub": "Discovery Engine is the first layer of the Althais platform. Everything else builds on what it learns about the way your organization works.",
        "impact_title": "From scattered work to a clear picture",
        "impact_sub": "Connect your systems, map the work end to end, and find what's worth fixing first.",
        "cards": [
            {"eyebrow": "Connect and observe", "word": "Observe",
             "text": "Althais connects to the systems your teams already use and learns how work moves between them, without changing anyone's day.",
             "mock": {"type": "sources", "title": "Discovery Agent", "initial": "D", "chips": ["Finance", "Support", "Documents"],
                      "prompt": "Map how invoices are approved today"}},
            {"eyebrow": "Workflow mapping", "word": "Map",
             "text": "Every step, handoff and wait is laid out end to end, so every team finally sees the same process the same way.",
             "mock": {"type": "flow", "title": "Customer onboarding", "tag": "Mapped",
                      "steps": [("Contract signed", "done", "Sales"), ("Details entered", "manual", "Typed by hand"), ("Documents requested", "warn", "Often missing"),
                                ("Account opened", "done", "Operations"), ("Customer welcomed", "done", "Email")]}},
            {"eyebrow": "Root cause analysis", "word": "Diagnose",
             "text": "Discovery Engine traces delays and rework back to where they start, so you fix causes instead of symptoms.",
             "mock": {"type": "findings", "title": "Root causes · Invoice approval", "tag": "Example",
                      "rows": [("Missing order numbers", "Most common"), ("Unclear approver", "Rising"), ("Manual status checks", "High effort"), ("Duplicate data entry", "Easy fix")]}},
        ],
    },
    "operational-intelligence": {
        "name": "Operational Intelligence",
        "title": "Find the work worth changing",
        "sub": "Operational Intelligence turns what Althais learns about your workflows into a ranked list of opportunities, sized by the value each one can unlock.",
        "hero": {"type": "findings", "title": "Opportunities · ranked by value", "tag": "Example",
                 "rows": [("Match invoices automatically", "Highest value"), ("Route support requests directly", "High value"),
                          ("Pre-check claims before submission", "High value"), ("Simplify customer onboarding", "Medium")]},
        "grid_title": "More decisions,<br>fewer dashboards",
        "grid_sub": "See which improvements matter most and why, before you commit time, people or budget.",
        "impact_title": "Turn insight into a plan",
        "impact_sub": "Rank the opportunities, see the evidence behind each one, and turn them into a sequenced plan.",
        "cards": [
            {"eyebrow": "Opportunity scoring", "word": "Prioritize",
             "text": "Every opportunity is ranked by expected value, effort and risk, so the most important work rises to the top.",
             "mock": {"type": "findings", "title": "Top opportunities", "tag": "Ranked",
                      "rows": [("Invoice matching", "Highest value"), ("Support routing", "High value"), ("Contract review", "High value"), ("Customer onboarding", "Medium")]}},
            {"eyebrow": "Evidence behind every pick", "word": "Explain",
             "text": "Each recommendation shows the workflows, systems and patterns behind it, so leaders can trust the reasoning.",
             "mock": {"type": "doc", "title": "Why this ranks first", "meta": "Invoice matching",
                      "lines": ["Most invoices are matched to orders by hand.",
                                "Errors found late delay payment and strain suppliers.",
                                "The work is repetitive and rule-based, so it is a good place to start."]}},
            {"eyebrow": "Sequenced roadmap", "word": "Plan",
             "text": "Turn the top opportunities into a plan, in the right order, ready to hand to Autonomous Workflows.",
             "mock": {"type": "flow", "title": "Improvement roadmap", "tag": "Draft",
                      "steps": [("Invoice matching", "done", "Ready to deploy"), ("Support routing", "run", "Next"),
                                ("Contract review", "todo", "Planned"), ("Customer onboarding", "todo", "Planned")]}},
        ],
    },
    "autonomous-workflows": {
        "name": "Autonomous Workflows",
        "title": "Put intelligence to work on real workflows",
        "sub": "Specialized intelligence takes on repetitive operational work, with your people in the loop wherever judgment matters. Available today in healthcare operations, and expanding to other business workflows.",
        "hero": {"type": "config", "title": "Support Routing", "sub": "Example",
                 "fields": [("Description", "Read each new customer request, choose the right team, and flag anything unclear.", "area"),
                            ("Sources", "Support inbox, Help guides", "select"), ("Review", "Send exceptions to the support lead", "select")]},
        "grid_title": "More outcomes,<br>less manual work",
        "grid_sub": "Intelligence built for your operations, working inside the systems and rules your teams already follow.",
        "impact_title": "Less busywork, more momentum",
        "impact_sub": "Describe the work, let agents run it, and review only what needs a person.",
        "cards": [
            {"eyebrow": "Agent setup", "word": "Configure",
             "text": "Describe the work in plain language, choose the systems an agent can use, and decide where a person signs off.",
             "mock": {"type": "config", "title": "Claim Follow-up", "sub": "Healthcare operations",
                      "fields": [("Description", "Follow up on claims with no payer response after 21 days and log the outcome.", "area"),
                                 ("Tools", "Clearinghouse, Payer portals", "select")]}},
            {"eyebrow": "Hands-off execution", "word": "Run",
             "text": "Agents work through every step, around the clock, and record exactly what they did and why.",
             "mock": {"type": "flow", "title": "Invoice matching · this week", "tag": "Example",
                      "steps": [("Collect invoices", "done", "Email"), ("Read the details", "done", "Documents"), ("Match to orders", "run", "In progress"),
                                ("Flag exceptions", "todo", "Finance team"), ("Summary sent", "todo", "Email")]}},
            {"eyebrow": "People in the loop", "word": "Review",
             "text": "Only the exceptions reach your team, each with the context needed to resolve it quickly.",
             "mock": {"type": "findings", "title": "Needs review", "tag": "3 items",
                      "rows": [("Amount differs from order", "Confirm"), ("Order number missing", "Ask supplier"), ("Unusual contract term", "Legal review")]}},
        ],
    },
    "agent-orchestration": {
        "name": "Agent Orchestration",
        "title": "Many agents, one coordinated system",
        "sub": "Agent Orchestration coordinates specialized agents across teams and systems, so complex workflows run in the right order, with the right checks.",
        "hero": {"type": "flow", "title": "Request to resolution", "tag": "Example",
                 "steps": [("Intake agent", "done", "Request received"), ("Routing agent", "done", "Team chosen"), ("Knowledge agent", "done", "Policy found"),
                           ("Drafting agent", "run", "Preparing a reply"), ("Your team", "todo", "Approves"), ("Follow-up agent", "todo", "Waiting")]},
        "grid_title": "More coordination,<br>fewer handoffs",
        "grid_sub": "One layer that decides which agent does what, when, and with which information.",
        "impact_title": "Complex workflows, handled as one",
        "impact_sub": "Agents share context, hand off cleanly, and stay inside the guardrails you set.",
        "cards": [
            {"eyebrow": "Multi-agent workflows", "word": "Coordinate",
             "text": "Break a workflow into steps and assign each to the agent best suited for it, in sequence or side by side.",
             "mock": {"type": "flow", "title": "Denial recovery", "tag": "Healthcare example",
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
             "mock": {"type": "config", "title": "Orchestration rules", "sub": "Finance",
                      "fields": [("Approval required", "Payments above your set threshold", "select"),
                                 ("Escalate to", "Finance lead", "select"), ("If unsure", "Pause and ask a person", "select")]}},
        ],
    },
    "data-vault": {
        "name": "Data Vault",
        "title": "Your data. Your intelligence.",
        "sub": "Data Vault keeps what Althais learns about your organization organized, permissioned and private to you, so it becomes intelligence you can control, deploy and continuously improve.",
        "hero": {"type": "findings", "title": "Data Vault", "tag": "Private to you",
                 "rows": [("Policies and procedures", "Indexed"), ("Contracts", "Indexed"), ("Workflow history", "Synced"), ("Customer records", "Encrypted")]},
        "grid_title": "More knowledge,<br>less reinvention",
        "grid_sub": "The playbooks, rules and history your teams rely on, kept in one secure place that every agent can draw from.",
        "impact_title": "Knowledge that compounds",
        "impact_sub": "Store what matters, let agents learn from it, and keep control over who sees what.",
        "cards": [
            {"eyebrow": "One trusted source", "word": "Store",
             "text": "Bring policies, documents and workflow history together, so agents and people work from the same facts.",
             "mock": {"type": "sources", "title": "Data Vault", "initial": "V", "chips": ["Policies", "Contracts", "History"],
                      "prompt": "What changed in our supplier terms this quarter?"}},
            {"eyebrow": "Shared playbooks", "word": "Learn",
             "text": "Every outcome is recorded and turned into playbooks that make the next decision, request or workflow better.",
             "mock": {"type": "findings", "title": "Playbooks", "tag": "Example",
                      "rows": [("Supplier terms", "Ready"), ("Payer rules", "Ready"), ("Support answers", "Learning")]}},
            {"eyebrow": "Access controls", "word": "Protect",
             "text": "Decide exactly who and which agents can see each source. Your data stays private to your organization.",
             "mock": {"type": "config", "title": "Access policy", "sub": "Financial records",
                      "fields": [("Who can view", "Finance team, Approved systems", "select"), ("Retention", "Set by your organization", "select")]}},
        ],
    },
    "integrations": {
        "name": "Integrations",
        "title": "Connected to everything you do",
        "sub": "Connect your existing software, data, AI systems, and operational infrastructure through one unified platform. Databases, APIs, files and leading healthcare systems are supported today.",
        "hero": {"type": "sources", "title": "Connections", "initial": "A", "chips": ["Databases", "APIs", "Files"],
                 "prompt": "Bring in this week's orders and invoices"},
        "grid_title": "More connected,<br>less copy and paste",
        "grid_sub": "Integrations let Althais learn from the tools your teams use every day.",
        "impact_title": "Connected from day one",
        "impact_sub": "Plug Althais into what you already run, keep data in sync, and decide what it may do.",
        "cards": [
            {"eyebrow": "Your existing stack", "word": "Connect",
             "text": "Connect the databases, software and files you already use. Your teams keep working the way they do today.",
             "mock": {"type": "sources", "title": "Integration setup", "initial": "I", "chips": ["Database", "Finance", "Support"],
                      "prompt": "Connect our order database"}},
            {"eyebrow": "Always in sync", "word": "Sync",
             "text": "New records arrive on a schedule you set, so your intelligence works from current information.",
             "mock": {"type": "flow", "title": "Today's sync", "tag": "Example",
                      "steps": [("Orders imported", "done", "Database"), ("Invoices imported", "done", "Files"), ("Requests imported", "done", "API"),
                                ("Records linked", "run", "Althais"), ("Changes reviewed", "todo", "Your team")]}},
            {"eyebrow": "You set the limits", "word": "Control",
             "text": "Connections start read-only. In healthcare, Althais can also submit the claims your team approves. Every action is recorded.",
             "mock": {"type": "doc", "title": "Connection activity", "meta": "Example",
                      "lines": ["Read new orders from the database. Nothing was changed.",
                                "Submitted claims approved by the billing team.",
                                "Recorded each action, with who approved it and when."]}},
        ],
    },
    "security-compliance": {
        "name": "Security & Compliance",
        "title": "Security and compliance, built in",
        "sub": "Althais was first designed for protected health information. The same encryption, access controls and audit trails protect every kind of business data.",
        "hero": {"type": "findings", "title": "Security overview", "tag": "Your organization",
                 "rows": [("Encryption at rest and in transit", "On"), ("Role-based access", "On"), ("Audit trail", "Recording"), ("Two-step login", "Available")]},
        "grid_title": "More trust,<br>less risk",
        "grid_sub": "Every layer of the platform is built to keep your business and customer data safe.",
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
                                "rows": [["Finance lead", "Viewed invoice", "9:02 AM"], ["Contract review", "Flagged a clause", "9:04 AM"],
                                         ["Claim check", "Checked claim", "9:05 AM"], ["Administrator", "Changed access", "9:11 AM"]]}}},
            {"eyebrow": "Guardrails for AI", "word": "Govern",
             "text": "Control what agents can do, which actions need approval, and when something should be flagged for a person.",
             "mock": {"type": "flow", "title": "Approval flow", "tag": "Guardrails on",
                      "steps": [("Change proposed", "done", "Invoice matching"), ("Policy check", "done", "Passed"),
                                ("Human approval", "run", "Finance lead"), ("Change applied", "todo", "Recorded")]}},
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
