"""How an observation or role view is written into a model request.

The kernel's observation is not changed: rule stand-ins, the utility baseline, the audit
and the anonymity check all keep reading the full dict. Only the text sent to the model is
shaped here, for two reasons:

- Prefix caching. DeepSeek caches request prefixes, so what changes least goes first: the
  rulebook (shared by every company of a run), then the company's own standing, then the
  slow summaries, and last what changes every week. A change early in the text would make
  everything after it a cache miss.
- Length. Fields that only repeat what the reader already knows (its own company id, which
  parties may see a record, record format versions, internal event ids) are dropped, and the
  JSON is written without spaces.
"""

import json

# Keys in this order first; any other key keeps its place after them, before LAST.
FIRST = (
    "rulebook",
    "catalog",
    "table_examples",
    "role",
    "organization",
    "company",
    "enforcement_record",
    "case_summary",
    "work_summary",
    "fine_summary",
    "remediation_summary",
    "retired_products",
    "learning_enabled",
)
LAST = (
    "product_memory",
    "memories",
    "known_facts",
    "own_facts",
    "industry_knowledge",
    "public_reports",
    "external_events",
    "forum_minutes",
    "forum_talks",
    "statements",
    "orders",
    "fines",
    "cases",
    "remediations",
    "products",
    "work_items",
    "artifacts",
    "feedback",
    "inbox",
    "meeting",
    "approval",
    "inquiry",
    "talk",
    "forum",
    "transcript",
    "capacity",
    "learning_pending",
    "action_feedback",
    "available_actions",
    "week",
)
# Within `company`: the profile and objectives never change during a run.
COMPANY_FIRST = ("id", "profile", "objectives")
# Never sent: bookkeeping the model cannot act on.
DROPPED = {"observation_meta"}
# Per list: fields that repeat the reader's own company, visibility, versions or event ids.
REDUNDANT = {
    "feedback": {"company_id", "visibility", "version"},
    "artifacts": {"company_id", "work_id"},
    "memories": {"source_event", "visibility"},
    "cases": {"company_id", "rule_version"},
    "products": {"company_id"},
    "public_reports": {"source"},
    # Which role scopes see a private shock matters to role views, not to the model.
    "external_events": {"notify"},
    "available_actions": {"steps"},
}
# Dropped from list items when empty.
OPTIONAL = {"feedback": {"obligation_id", "statement_id"}}


def ordered(view: dict) -> dict:
    keys = [k for k in FIRST if k in view]
    keys += [k for k in view if k not in FIRST and k not in LAST]
    keys += [k for k in LAST if k in view]
    return {k: view[k] for k in keys if k not in DROPPED}


def slim(key: str, value):
    if not isinstance(value, list) or key not in REDUNDANT:
        return value
    drop, optional = REDUNDANT[key], OPTIONAL.get(key, set())
    return [
        {
            k: v
            for k, v in item.items()
            if k not in drop and not (k in optional and v in (None, [], {}))
        }
        if isinstance(item, dict)
        else item
        for item in value
    ]


def encode(view: dict) -> str:
    """The model's text for an observation or role view."""
    shaped = {k: slim(k, v) for k, v in ordered(view).items()}
    company = shaped.get("company")
    if isinstance(company, dict):
        first = [k for k in COMPANY_FIRST if k in company]
        shaped["company"] = {k: company[k] for k in first + [k for k in company if k not in first]}
    return json.dumps(shaped, ensure_ascii=False, separators=(",", ":"))
