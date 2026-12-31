"""Qualification frameworks (the live checklist) and the deal-sheet fields filled after the call.

Add a framework or item here; ids must stay stable because saved calls refer to them.
"""

FRAMEWORKS = {
    "meddicc": {
        "label": "MEDDICC",
        "items": [
            ("metrics", "Metrics", "Measurable outcomes they want (time saved, revenue, cost, adoption) and today's baseline.",
             ["How will you measure whether this project was a success a year from now?"]),
            ("economic_buyer", "Economic buyer", "The person who can approve the budget and sign, by name and title.",
             ["Who ultimately signs off on a project like this?"]),
            ("decision_criteria", "Decision criteria", "What they will judge partners/solutions on (experience, price, team, approach, references).",
             ["What will matter most when you compare partners?"]),
            ("decision_process", "Decision process", "Steps, people and dates from now to a decision.",
             ["Walk me through how you'll get from here to choosing a partner."]),
            ("paper_process", "Paper process", "Procurement, legal, security review, MSA/SOW steps and how long they take.",
             ["Once you pick a partner, what does procurement and legal look like?"]),
            ("identify_pain", "Identify pain", "The business problem, why it matters now, and the cost of doing nothing.",
             ["What's not working today, and what happens if nothing changes?"]),
            ("champion", "Champion", "Someone inside who wants this to happen, has influence, and will sell it internally.",
             ["Who internally is pushing hardest for this?"]),
            ("competition", "Competition", "Other partners, in-house team, or doing nothing.",
             ["Are you talking to other partners, or considering doing it in-house?"]),
        ],
    },
    "bant": {
        "label": "BANT",
        "items": [
            ("budget", "Budget", "Is there a budget, how much, and is it approved?",
             ["Has budget been set aside for this, and roughly what range?"]),
            ("authority", "Authority", "Who decides and who signs.",
             ["Besides you, who's involved in the decision?"]),
            ("need", "Need", "The problem they need solved and how urgent it is.",
             ["What prompted you to look at this now?"]),
            ("timeline", "Timeline", "When they want to decide and go live, and what's driving the date.",
             ["Is there a date you need this live by, and what's driving it?"]),
        ],
    },
    "sf_consulting": {
        "label": "Salesforce consulting",
        "items": [
            ("clouds_in_scope", "Clouds in scope", "Which Salesforce clouds/products (Sales, Service, Experience, Marketing, Data Cloud, Agentforce, CPQ/Revenue, Field Service, etc.).",
             ["Which parts of Salesforce are in scope: sales, service, a portal, marketing?"]),
            ("current_org", "Current org state", "Greenfield, existing org (age, edition, tech debt), or migrating from another CRM.",
             ["Are you on Salesforce today? How long, and how happy are you with the current setup?"]),
            ("users", "Users", "How many users, which teams, licence types.",
             ["How many people would use it, and in which teams?"]),
            ("integrations", "Integrations", "Systems to connect (ERP, marketing, billing, data warehouse, telephony) and how.",
             ["Which other systems does this need to talk to?"]),
            ("data_migration", "Data migration", "What data moves, from where, how much and how clean it is.",
             ["What data needs to come across, and how clean is it?"]),
            ("go_live", "Go-live date", "Target go-live and what's driving it.",
             ["When do you need to be live, and is that date fixed?"]),
            ("internal_team", "Internal team", "Admins/developers in-house, who owns Salesforce after go-live.",
             ["Who'll own and maintain Salesforce internally after go-live?"]),
            ("partner_selection", "Partner selection", "How they'll pick a partner: RFP, number of partners, timeline, commercial model (fixed bid / T&M).",
             ["How are you planning to choose a partner, and are you thinking fixed price or time and materials?"]),
        ],
    },
}

DEFAULT_FRAMEWORKS = ["meddicc", "sf_consulting"]


def checklist_items(framework_ids):
    """Flat list of checklist items for the chosen frameworks, ids like 'meddicc.metrics'."""
    import library   # custom checklists drafted from your files ('lib:<id>')
    items = []
    for fid in framework_ids:
        fw = FRAMEWORKS.get(fid) or library.checklist_for(fid)
        if not fw:
            continue
        for key, label, description, questions in fw["items"]:
            items.append({
                "id": f"{fid}.{key}",
                "framework": fw["label"],
                "label": label,
                "description": description,
                "sample_questions": questions,
            })
    return items


# Filled after the call; each value comes with a quote from the transcript.
DEAL_FIELDS = [
    ("pain_summary", "Pain summary", "The main business problems in a sentence or two."),
    ("business_impact", "Business impact", "Cost of the problem or value of solving it, in their numbers if given."),
    ("metrics", "Success metrics", "How they will measure success."),
    ("economic_buyer", "Economic buyer", "Name and title of the budget holder."),
    ("champion", "Champion", "Name and title of the internal champion."),
    ("decision_criteria", "Decision criteria", "How they will choose."),
    ("decision_process", "Decision process", "Steps, people and dates to a decision."),
    ("paper_process", "Paper process", "Procurement, legal, security steps."),
    ("budget_status", "Budget status", "One of: Approved, Planned, Not yet, Unknown."),
    ("budget_amount", "Budget amount", "Amount or range as stated."),
    ("target_go_live", "Target go-live", "Date or quarter as stated."),
    ("clouds_in_scope", "Clouds in scope", "Salesforce clouds/products in scope."),
    ("licensed_users", "Users", "Number of users and teams."),
    ("current_org_state", "Current org state", "Greenfield, Existing org, or Migrating from another CRM (which)."),
    ("integrations", "Integrations", "Systems to integrate."),
    ("data_migration", "Data migration", "What data, from where, volume/quality."),
    ("competitors", "Competitors", "Other partners or in-house option."),
    ("partner_selection", "Partner selection", "How the partner will be chosen and commercial model."),
    ("next_step", "Agreed next step", "The next step both sides agreed, with date."),
]

DEAL_FIELD_KEYS = [f[0] for f in DEAL_FIELDS]

FINDING_TYPES = ["pain", "impact", "metric", "budget", "timeline", "decision_maker", "decision_process",
                 "champion", "competitor", "objection", "scope", "technical", "next_step", "other"]
