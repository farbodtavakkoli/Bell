"""Telco behaviour packs: concept bindings and the row builders that give tables telco meaning.

A binding maps telco concepts to the user's tables and columns:

    customer            the person or household the operator serves
    billing_account     who an invoice is addressed to (defaults to the customer)
    offering            a plan, product or bundle with a monthly price
    offering_rate       a separate price table for offerings (optional)
    subscription        a service the customer holds; invoice lines charge for it
    invoice             a monthly bill
    invoice_line        a charge on a bill
    payment             money received against a bill
    payment_allocation  a payment applied to an invoice (optional)
    usage_event         a call, session or data record of a subscription
    network_element     a cell, node or site
    outage              an element being down for a while
    ticket              a care contact or trouble ticket

``draft_binding`` guesses it from names, keys and roles; the agent reviews and edits it. For a
bound table the generator asks the pack for its row skeletons (how many rows, when, the parent,
and preset column values) instead of using generic volumes. Columns a pack does not set are
filled generically, so every compiled check still holds. After all tables exist, ``post`` makes
cross-table facts true: an invoice total is the sum of its lines, a payment pays its invoice,
an invoice's status agrees with its payments.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from bisect import bisect_right
from datetime import date, datetime, time, timedelta
from typing import Any, Callable

from .spec import is_final, period_column, table_index


CONCEPT_WORDS = {
    "customer": ("subscriber", "customer", "household", "organization", "organisation", "company", "client", "tenant",
                 "party", "account_holder"),
    "invoice": ("invoice", "bill", "statement"),
    "invoice_line": ("invoice_line", "bill_line", "line_item", "billing_rate", "bill_item", "bill_detail", "applied", "charge"),
    "offering": ("tariff", "plan", "product", "offering", "offer", "bundle", "package"),
    # SID product inventory (product, installed product) is a subscription; offerings are the catalog.
    "subscription": ("subscription", "product_inventory", "installed_product", "service", "contract", "product"),
    "payment": ("payment", "receipt", "remittance", "settlement", "collection"),
    "payment_allocation": ("payment_allocation", "allocation", "application"),
    "usage_event": ("usage", "cdr", "call_detail", "session"),
    "network_element": ("cell", "node", "site", "tower", "headend", "element", "cabinet", "olt", "exchange", "splitter", "resource"),
    "outage": ("outage", "service_problem", "problem", "incident", "fault", "alarm"),
    "ticket": ("ticket", "contact", "case", "complaint", "interaction"),
}

# Which concept a pack row hangs from, and which other concepts it needs generated first.
PARENT_CONCEPT = {
    "subscription": "customer", "invoice": "billing_account", "invoice_line": "invoice", "payment": "billing_account",
    "payment_allocation": "payment", "usage_event": "subscription", "outage": "network_element", "ticket": "customer",
}
NEEDS = {
    "subscription": ("customer", "offering"), "invoice": ("billing_account", "subscription"),
    "invoice_line": ("invoice", "subscription", "offering", "offering_rate", "usage_event"), "payment": ("invoice", "billing_account"),
    "payment_allocation": ("payment", "invoice"), "usage_event": ("subscription",),
    "outage": ("network_element",), "ticket": ("customer", "outage", "invoice_line", "subscription", "usage_event"),
}

DEFAULT_PARAMETERS: dict[str, Any] = {
    "subscriptions_per_customer": 1.3,
    "offering_price_tiers": [25.0, 35.0, 45.0, 55.0, 65.0, 75.0, 90.0, 110.0],
    "invoice_due_days": 21,
    "tax_rate": 0.075,
    "extra_line_probability": 0.25,
    "extra_line_median": 9.0,
    # profile: [share of payers, on-time probability, on-time lag low/high days, late lag low/high days]
    "payer_mix": {"autopay": [0.55, 0.97, 5, 14, 24, 35], "prompt": [0.32, 0.88, 2, 20, 22, 38],
                  "late": [0.10, 0.45, 12, 21, 24, 55], "non_payer": [0.03, 0.0, 0, 0, 0, 0]},
    "partial_payment_probability": 0.04,
    # Share of bills whose first payment attempt fails (a declined card, a returned debit) before the
    # payment that settles it, by payer profile; accounts that stop paying mostly fail.
    "failed_payment_share": {"autopay": 0.03, "prompt": 0.012, "late": 0.07, "non_payer": 0.5},
    # Payer profiles that follow a risk rating held elsewhere (a party's credit profile):
    # {"table": "...credit_profile", "column": "credit_risk_rating", "factors": {"high": {"late": 2.5}, ...}}.
    # Each profile's share is multiplied by the factor for the customer's rating.
    "payer_risk": None,
    # Optional ledger-backed billing history: {"history_months": 6}. Payments reduce
    # opening debt only when posted, risk uses assessments known at bill issue,
    # and collection balances contain only the unpaid portion of overdue bills.
    "financial_timeline": None,
    "collection_timeline": None,
    "commercial_promotions": None,
    "usage_events_per_day": {"data": 5.0, "voice": 2.0, "sms": 1.5},
    # Share of new lines by a column of a row the offering references:
    # {"by": "table.column", "shares": {value: share}, "by_segment": {"enterprise": {value: share}}}.
    "offering_mix": None,
    # Direct offering columns eligible for single-line pack behavior. Other catalog
    # entries stay available to mapped project behaviors without becoming lines.
    "single_line_offering_where": None,
    # Which lines have usage records, when the subscription table also holds other products (home
    # internet, devices): {"by": "table.column", "values": [...]} on a row the line references.
    "usage_lines": None,
    "plan_change_group": None,
    # Median data per session. Per day, a line uses about usage_events_per_day["data"] times this;
    # raise it for fixed broadband (households use several GB a day).
    "data_session_mb": 35.0,
    "tickets_per_customer_month": 0.08,
    "contact_propensity_spread": 1.0,
    "bill_jump_contact_multiplier": 2.0,
    "new_line_contact_multiplier": 3.0,
    "outage_ticket_multiplier": 6.0,
    "outages_per_element_month": 0.15,
    "outage_hours_median": 3.0,
    # Segment behaviour, matched to the customer's segment value by word: line count, plan tier
    # preference (>0 favours dearer plans), churn, and how much more often the segment pays by autopay.
    "segment_profiles": {
        "enterprise": {"subscriptions": 6.0, "plan_tier_preference": 1.5, "churn": 0.35, "autopay": 1.8, "discount_share": 0.45},
        "business": {"subscriptions": 2.4, "plan_tier_preference": 0.8, "churn": 0.6, "autopay": 1.4, "discount_share": 0.3},
        "consumer": {"subscriptions": 1.0, "plan_tier_preference": -0.3, "churn": 1.0, "autopay": 1.0, "discount_share": 0.12},
    },
    "discount_share_of_price": [0.1, 0.3],
    "contacts_before_churn_multiplier": 4.0,
    "contacts_before_churn_days": 45,
    # Share of line cancellations that start with a contact about the line 1 to 14 days before.
    "line_cancel_contact_share": 0.5,
    "roaming_traveller_share": 0.05,
    "roaming_trips": None,
    "subscriber_resources": None,
    "exclusive_supply": None,
    # Network contacts scale with (customer's share of usage on older-technology cells / the mean) ** exponent.
    "older_technology_coverage_exponent": 2.0,
    "roaming_charge_per_gb": 12.0,
    "roaming_charge_per_minute": 0.35,
    "overage_charge_per_gb": 10.0,
    "overage_cap": 150.0,
    "overage_billable_gb_max": 5.0,
    "extra_line_cancel_share": 0.03,
    # Optional exact active-time scaling after ordinary relationship admission.
    "subscription_cancellation_exposure": None,
    # Line cancellations of a customer holding two or more product lines, against one.
    "bundle_churn_factor": 0.5,
    "prepaid_churn_multiplier": 2.2,
    # Share of customers in each segment, and churn by tenure (under 1 year, 1-2 years, longer).
    "segment_mix": {"enterprise": 0.03, "business": 0.11, "consumer": 0.86},
    "tenure_churn": [1.6, 1.0, 0.75],
    # Tenure of customers who joined before the window grows by (segment churn) ** -exponent.
    "segment_tenure_exponent": 0.5,
    "first_months_churn": 0.45,
    "late_payer_churn_multiplier": 1.8,
    "newest_offerings": 2,
    # New plans replace retired ones: same allowance and payment type, slightly dearer.
    "successor_offerings": True,
    # Share of the older offerings withdrawn from sale before the window (SID ProductOffering
    # validFor end). Lines that started earlier stay on them as legacy plans.
    "retired_offering_share": 0.2,
    "plan_change_contact_share": 0.5,
    "bill_cycle_days": [1, 4, 8, 12, 16, 20, 24, 28],
    "mobile_line_share": 0.05,
    "newest_technology_since_year": 2019,
    "newest_technology_share_of_new_sites": 0.75,
    # Regions with more sites get more of it: share times (sites / mean sites per region) ** weight.
    "newest_technology_dense_region_weight": 0.5,
    "young_age": 30,
    "young_prepaid_preference": 2.0,
    "young_churn_multiplier": 1.3,
    "promo_discount_share_new_lines": 0.5,
    "overage_plan_contact_multiplier": 3.0,
    "roaming_contact_multiplier": 3.0,
    "prepaid_offering_share": 0.3,
    "prepaid_preference": {"consumer": 0.6, "business": 0.05, "enterprise": 0.0},
    "dormant_line_share": 0.04,
    "prepaid_dormancy_multiplier": 2.5,
    # Prepaid data stops when the month's bundle is used up (until the next month).
    "prepaid_data_stops_at_allowance": True,
    # Where lines are used: a few home cells, phones that cannot use the newest technology,
    # busy event days and degraded weeks on some cells.
    "home_cells_per_line": 3,
    "home_cell_share": 0.8,
    "newest_technology_capable_share": {"postpaid": 0.78, "prepaid": 0.45},
    "cell_event_days_per_cell": 1.5,
    "cell_event_visitor_share": 0.12,
    "degraded_cell_share": 0.12,
    "plan_change_share_per_quarter": 0.04,
    "zero_usage_share": 0.02,
    "newest_technology_volume_multiplier": 1.6,
    # Business lines travel more.
    "roaming_by_segment": {"consumer": 1.0, "business": 2.2, "enterprise": 3.5},
    "late_payer_billing_contact_multiplier": 1.5,
    # Resolution time: quick contacts and complex ones (median hours), and channel multipliers.
    "resolution_hours": {"quick": [2.0, 0.9], "complex": [40.0, 0.8], "complex_share": 0.3, "complex_share_outage": 0.7,
                         "complex_share_network": 0.55, "complex_share_billing": 0.08},
    "channel_resolution_multiplier": {"store": 0.6, "call": 0.8, "phone": 0.8, "chat": 1.0, "app": 1.7, "email": 2.2, "web": 1.7, "portal": 1.7, "mail": 2.5},
    "payment_method_channels": None,
    "payment_method_words": {
        "autopay": ["direct_debit", "bank_draft", "ach", "autopay", "debit"],
        "prompt": ["card", "credit", "online", "app", "portal"],
        "late": ["transfer", "voucher", "cash", "check", "cheque", "money_order", "store", "retail", "mail", "call"],
    },
}


def _short(name: str) -> str:
    return name.split(".")[-1].lower()


def _fk_to(table: dict[str, Any], target: str | None) -> str | None:
    if not target:
        return None
    for fk in table.get("foreign_keys", []):
        if fk["references_table"] == target and len(fk["columns"]) == 1:
            return fk["columns"][0]
    return None


def _refs(table: dict[str, Any]) -> list[str]:
    return [fk["references_table"] for fk in table.get("foreign_keys", []) if fk["references_table"] != table["name"]]


def _by_role(table: dict[str, Any], *roles: str, hint: str | None = None, strict: bool = False) -> str | None:
    columns = [c for c in table["columns"] if c.get("role") in roles]
    if hint:
        hinted = [c for c in columns if hint in c["name"].lower()]
        columns = hinted if (hinted or strict) else columns
    return columns[0]["name"] if columns else None


def _amount_column(table: dict[str, Any], *hints: str) -> str | None:
    for hint in hints:
        found = _by_role(table, "amount", hint=hint, strict=True)
        if found:
            return found
    return _by_role(table, "amount") if not hints else None


DATES = ("event_date", "created_at", "start_time", "end_time", "event_time")
AMOUNT = ("amount", "rate")
AMOUNT_EXCLUDE = ("tax", "discount", "promo", "paid", "balance", "credit", "refund", "fee_waived")


_LIFECYCLE_ROLES = {"created_at", "start_time", "end_time", "event_time", "status"}


def _find(table: dict[str, Any], roles: tuple[str, ...], hints: tuple[str, ...], *, exclude: tuple[str, ...] = ()) -> str | None:
    """The first column with one of ``roles`` whose name contains a hint, trying hints in order.

    A column whose name contains an ``exclude`` word is skipped unless the hint itself has it
    (``paid_amount`` is a payment's amount even though ``paid`` is excluded for invoice totals).
    """
    columns = [c["name"] for c in table["columns"] if c.get("role") in roles]
    for hint in hints:
        for name in columns:
            lowered = name.lower()
            if hint in lowered and not any(x in lowered and x not in hint for x in exclude):
                return name
    # Lifecycle and status fields are known by role whatever the column is called (SID names
    # such as valid_to, creation_date, resolution_date, state): take the first column in role order.
    if set(roles) <= _LIFECYCLE_ROLES:
        for role in roles:
            found = next((c["name"] for c in table["columns"] if c.get("role") == role
                          and not any(x in c["name"].lower() for x in exclude)), None)
            if found:
                return found
    return None


def _parents_of(table: dict[str, Any]) -> list[str]:
    return [fk["references_table"] for fk in table.get("foreign_keys", []) if fk["references_table"] != table["name"]]


def _reaches(tables: dict[str, dict[str, Any]], table: dict[str, Any], target: str, depth: int = 4) -> bool:
    """Whether a chain of references leads from ``table`` to ``target``."""
    if depth == 0:
        return False
    return any(r == target or (r in tables and _reaches(tables, tables[r], target, depth - 1)) for r in _parents_of(table))


def _has_lifetime(table: dict[str, Any]) -> bool:
    return any(c.get("role") in {"start_time", "created_at"} for c in table["columns"]) and \
        any(c.get("role") == "end_time" for c in table["columns"])


def _top_entity(tables: dict[str, dict[str, Any]], start: dict[str, Any], used: set[str]) -> dict[str, Any] | None:
    """Follow required references up from ``start`` to the table with no parent of its own."""
    current, seen = start, set()
    while current["name"] not in seen:
        seen.add(current["name"])
        required = [fk for fk in current.get("foreign_keys", []) if fk["references_table"] != current["name"]
                    and not all(next((c for c in current["columns"] if c["name"] == col), {}).get("nullable", True) for col in fk["columns"])]
        if not required:
            break
        current = tables[required[0]["references_table"]]
    if current is start or current["name"] in used or _catalog_like(current):
        return None
    return current


def _catalog_like(table: dict[str, Any]) -> bool:
    """A catalog or price table (product_offering, product_specification), not an inventory."""
    return any(w in _short(table["name"]) for w in ("offering", "specification", "spec", "catalog", "price", "rate", "tariff", "plan"))


def _not_inventory(table: dict[str, Any]) -> bool:
    """Catalogs, and business interactions (orders, tickets, bills): never the product inventory."""
    from .generate import is_entity
    return (_catalog_like(table) or not is_entity(table["name"])
            or len(table.get('primary_key', [])) != 1
            or not any(c['name'] not in table.get('primary_key', []) for c in table['columns']))


def draft_binding(spec: dict[str, Any]) -> dict[str, Any]:
    """Guess which table plays each telco concept and which columns carry its fields."""
    import copy
    defaults = copy.deepcopy(spec.get("generation", {}).get("binding", {}))
    infer_concepts = defaults.pop('infer_concepts', True)
    if type(infer_concepts) is not bool:
        raise ValueError('generation.binding.infer_concepts must be boolean')
    if not infer_concepts:
        return {"binding_version": "1.0", "concepts": {}, "parameters": {}, **defaults}
    tables = table_index(spec)
    used: set[str] = set()

    def find(concept: str, require=lambda t: True, among: list[str] | None = None) -> dict[str, Any] | None:
        names = among if among is not None else sorted(tables, key=lambda n: (len(_short(n)), n))
        for word in CONCEPT_WORDS[concept]:
            for name in names:
                if name not in used and name in tables and word in _short(name) and require(tables[name]):
                    used.add(name)
                    return tables[name]
        return None

    def pk(t: dict[str, Any]) -> str | None:
        return t["primary_key"][0] if len(t["primary_key"]) == 1 else None

    concepts: dict[str, dict[str, Any]] = {}

    def add(concept: str, table: dict[str, Any] | None, **fields: str | None) -> None:
        if table is not None:
            # One column plays one field: the first field that claims it (an outage's end is
            # not also its separate resolved time).
            columns: dict[str, str] = {}
            for field, column in fields.items():
                if column and column not in columns.values():
                    columns[field] = column
            concepts[concept] = {"table": table["name"], "columns": columns}

    customer = find("customer", lambda t: "account" not in _short(t["name"]) and len(t.get('primary_key', [])) == 1)
    invoice_line = find("invoice_line", lambda t: len(t.get('primary_key', [])) == 1 and bool(_amount_column(t)))
    invoice = find("invoice", lambda t: len(t.get('primary_key', [])) == 1 and bool(_amount_column(t))
                   and any(c['type'] in {'date', 'timestamp'} for c in t['columns'])
                   and (invoice_line is None or _fk_to(invoice_line, t['name']) is not None))
    if invoice_line and not invoice:
        used.discard(invoice_line["name"])
        invoice_line = None
    if invoice is None:
        # By structure: a dated table with an amount that a table of amounts references (a
        # statement and its lines) is a bill.
        for candidate in sorted(tables.values(), key=lambda t: t["name"]):
            if candidate["name"] in used or not _amount_column(candidate) or not any(c["type"] in {"date", "timestamp"} for c in candidate["columns"]):
                continue
            lines = [t for t in tables.values() if t["name"] not in used and t["name"] != candidate["name"]
                     and _fk_to(t, candidate["name"]) and _amount_column(t) and not any(w in _short(t["name"]) for w in CONCEPT_WORDS["payment"])
                     and not any(c["type"] in {"date", "timestamp"} for c in t["columns"])]
            if lines and any(w in _short(candidate["name"]) for w in ("statement", "bill", "invoice", "charge", "account")):
                invoice, invoice_line = candidate, lines[0]
                used.update({invoice["name"], invoice_line["name"]})
                break
    if invoice and invoice_line is None:
        # By structure: the undated table of amounts that references the bill is its lines.
        invoice_line = next((t for t in tables.values() if t["name"] not in used and _fk_to(t, invoice["name"]) and _amount_column(t)
                             and not any(w in _short(t["name"]) for w in CONCEPT_WORDS["payment"])
                             and not any(c.get("role") in {"created_at", "event_time"} for c in t["columns"])), None)
        if invoice_line:
            used.add(invoice_line["name"])
    if customer is None and invoice:
        # By structure when no name says "customer": the entity at the top of the bill's chain of
        # required references (bill -> agreement -> organization).
        customer = _top_entity(tables, invoice, used)
        if customer:
            used.add(customer["name"])
    account = None
    if invoice:
        owner = next((t for t in _refs(invoice) if customer and (t == customer["name"] or _fk_to(tables[t], customer["name"]))), None)
        if owner is None and customer:
            # A billing account under a customer account (bill -> billing account -> customer account -> customer).
            owner = next((t for t in _refs(invoice) if t in tables and t != invoice["name"] and _reaches(tables, tables[t], customer["name"], depth=3)
                          and _has_lifetime(tables[t])), None)
        account = tables[owner] if owner else customer
    subscription = None
    if invoice_line:
        subscription = find("subscription", lambda t: not _not_inventory(t), among=_refs(invoice_line))
        if subscription is None:
            # By structure: what the bill lines are for, a non-catalog table with a lifetime
            # (a circuit, a line, an installed product).
            subscription = next((tables[r] for r in _refs(invoice_line) if r not in used and invoice and r != invoice["name"]
                                 and not _not_inventory(tables[r]) and _has_lifetime(tables[r])), None)
            if subscription:
                used.add(subscription["name"])
    if subscription is None and customer:
        subscription = find("subscription", lambda t: not _not_inventory(t) and not any(w in _short(t["name"]) for w in ("invoice", "bill", "payment", "event", "outcome"))
                            and (bool(_fk_to(t, customer["name"])) or any(_fk_to(tables[r], customer["name"]) for r in _refs(t))))
    offering = None
    if subscription:
        offering = find("offering", among=_refs(subscription))
    rate = None
    if offering:
        # A price table for offerings: one the invoice lines point at, else one named like a rate.
        line_refs = _refs(invoice_line) if invoice_line else []
        rates = [t for t in tables.values() if t["name"] not in used and _fk_to(t, offering["name"]) and _amount_column(t)]
        rate = next((t for t in rates if t["name"] in line_refs), None)
        if rate is None and not _amount_column(offering, "price", "fee", "rate", "monthly"):
            rate = next((t for t in rates if any(w in _short(t["name"]) for w in ("rate", "price", "tariff"))), None)
        if rate:
            used.add(rate["name"])
    payment = find("payment", lambda t: "alloc" not in _short(t["name"]) and invoice is not None
                   and len(t.get('primary_key', [])) == 1 and bool(_amount_column(t))
                   and any(c['type'] in {'date', 'timestamp'} for c in t['columns'])
                   and not any(w in _short(t["name"]) for w in ("plan", "method", "arrangement", "schedule"))
                   and bool(_fk_to(t, invoice["name"]) or _fk_to(t, account["name"])))
    allocation = None
    if payment and invoice and not _fk_to(payment, invoice["name"]):
        allocation = find("payment_allocation", lambda t: bool(_fk_to(t, payment["name"]) and _fk_to(t, invoice["name"])))
    def canonical_usage(t):
        # A calculation or reconciliation ledger references source usage. It is not a
        # substitute for those source events, even when it also names the subscription.
        return not any(r in tables and r != t['name'] and
                       any(w in _short(r) for w in CONCEPT_WORDS['usage_event']) for r in _refs(t))

    usage = find("usage_event", lambda t: subscription is not None and canonical_usage(t)
                 and _fk_to(t, subscription["name"]) is not None)
    if usage is None and subscription:
        # By structure: a table of measured volumes per line, many rows each (daily traffic, readings).
        usage = next((t for t in tables.values() if t["name"] not in used and canonical_usage(t) and _fk_to(t, subscription["name"])
                      and any(c.get("role") == "measure" for c in t["columns"])
                      and (period_column(t) or any(w in _short(t["name"]) for w in ("usage", "daily", "traffic", "measurement", "reading", "record")))), None)
        if usage:
            used.add(usage["name"])
    usage_through = None
    if usage is None and subscription:
        # Through a table in between: usage on a customer-facing service of the product (SID).
        # Prefer an event table on the network (a cell or node reference), then one with a start.
        def usage_rank(t):
            element_ref = any(any(w in _short(r) for w in CONCEPT_WORDS["network_element"]) for r in _refs(t))
            return (not element_ref, not any(c.get("role") == "start_time" for c in t["columns"]), t["name"])
        for t in sorted(tables.values(), key=usage_rank):
            if t["name"] in used or not canonical_usage(t) or not any(w in _short(t["name"]) for w in CONCEPT_WORDS["usage_event"]):
                continue
            middle = next((tables[r] for r in _refs(t) if r != subscription["name"] and r not in used and r in tables
                           and _fk_to(tables[r], subscription["name"]) and not _catalog_like(tables[r])), None)
            if middle is not None:
                usage, usage_through = t, middle
                used.add(t["name"])
                break
    from .generate import NETWORK_WORDS
    served_by = set(_refs(subscription)) if subscription else set()

    def network_like(name: str) -> bool:
        """A network element by structure: a root table named like one, or a table the services
        run on that belongs to no customer (a beam, a cabinet, a port)."""
        t = tables[name]
        if name in used or _catalog_like(t) or (customer is not None and name == customer["name"]):
            return False
        if any(w in _short(name) for w in ("address", "location", "premise", "place")) or \
                any(c.get("role") in {"address", "geo"} for c in t["columns"]):
            return False
        if any(w in _short(name) for w in NETWORK_WORDS) and not _parents_of(t):
            return True
        return name in served_by and not (customer is not None and _reaches(tables, t, customer["name"]))

    outage = find("outage")
    if outage is None:
        # By structure: a table with a start and an end that references a network element.
        outage = next((t for t in sorted(tables.values(), key=lambda t: t["name"]) if t["name"] not in used and _has_lifetime(t)
                       and any(network_like(r) for r in _refs(t))), None)
        if outage:
            used.add(outage["name"])
    element = None
    if outage:
        element = find("network_element", among=_refs(outage))
        if element is None:
            # By structure: the element the outage happens on (a router, a cabinet, a beam).
            element = next((tables[r] for r in _refs(outage) if network_like(r)), None)
            if element:
                used.add(element["name"])
        if element is None:
            used.discard(outage["name"])
            outage = None
    ticket = find("ticket", lambda t: customer is not None and _fk_to(t, customer["name"]) is not None)

    if customer:
        add("customer", customer, id=pk(customer),
            start=_find(customer, ("start_time", "created_at"), ("activat", "joined", "start", "opened", "created")),
            end=_find(customer, ("end_time", "event_time"), ("churn", "closed", "terminat", "disconnect", "cancel", "end")),
            status=_find(customer, ("status",), ("status",)),
            segment=_find(customer, ("category",), ("segment", "customer_type", "customer_class", "tier")),
            birth=_find(customer, ("event_date",), ("birth", "dob")))
    if account and customer and account["name"] != customer["name"]:
        add("billing_account", account, id=pk(account))
    if offering:
        add("offering", offering, id=pk(offering), price=_find(offering, AMOUNT, ("price", "fee", "monthly", "rate"), exclude=("promo", "discount")),
            allowance=_find(offering, ("measure", "quantity"), ("allowance", "data_cap", "cap", "_gb", "limit")),
            payment_type=next((c["name"] for c in offering["columns"] if c.get("allowed_values")
                               and any("prepaid" in str(v).lower() or "pay_as_you_go" in str(v).lower() for v in c["allowed_values"])), None),
            name=_find(offering, ("name",), ("name",)),
            end=_find(offering, ("end_time",), ("retired", "withdrawn", "valid_to", "end", "expir")))
    if rate:
        add("offering_rate", rate, id=pk(rate), offering=_fk_to(rate, offering["name"]),
            amount=_find(rate, AMOUNT, ("list_price", "price", "rate", "amount"), exclude=("promo", "discount")),
            start=_find(rate, ("start_time", "event_date", "created_at"), ("effective_from", "start", "from")),
            end=_find(rate, ("end_time", "event_date"), ("effective_to", "end", "to")))
    if subscription:
        add("subscription", subscription, id=pk(subscription),
            customer=_fk_to(subscription, customer["name"]) if customer else None,
            offering=_fk_to(subscription, offering["name"]) if offering else None,
            start=_find(subscription, ("start_time", "created_at"), ("activat", "start", "created")),
            number=_find(subscription, ("phone", "identifier", "other"), ("msisdn", "phone_number", "mdn", "number")),
            end=_find(subscription, ("end_time", "event_time"), ("terminat", "disconnect", "cancel", "end")),
            status=_find(subscription, ("status",), ("status",)))
    if invoice:
        add("invoice", invoice, id=pk(invoice), account=_fk_to(invoice, account["name"]) if account else None,
            issued=_find(invoice, DATES, ("issue", "invoice_date", "bill_date", "statement_date", "produced", "generated", "raised", "created"))
            or _find(invoice, ("created_at",), ()),
            due=_find(invoice, DATES, ("due", "pay_by", "payable", "deadline")),
            period_start=_find(invoice, DATES, ("period_start", "from", "start")),
            period_end=_find(invoice, DATES + ("planned_end",), ("period_end", "to", "end")),
            subtotal=_find(invoice, AMOUNT, ("subtotal", "net_amount")),
            tax=_find(invoice, AMOUNT, ("tax",)),
            total=_find(invoice, AMOUNT, ("total_amount", "total", "billed", "amount_due", "invoice_amount", "gross"), exclude=("subtotal",))
            or _find(invoice, AMOUNT, ("amount", "charge"), exclude=AMOUNT_EXCLUDE + ("price_change",)),
            paid_amount=_find(invoice, AMOUNT, ("amount_paid", "paid_amount", "total_paid")),
            previous_balance=_find(invoice, AMOUNT, ("previous_balance", "balance_forward", "opening_balance", "prior_balance")),
            paid_in_full=_find(invoice, ("event_time", "event_date", "end_time"), ("paid_in_full", "settled", "paid_at")),
            status=_find(invoice, ("status",), ("status",)),
            type=_find(invoice, ("category",), ("invoice_type", "bill_type", "type")))
    if invoice_line and invoice:
        add("invoice_line", invoice_line, id=pk(invoice_line), invoice=_fk_to(invoice_line, invoice["name"]),
            subscription=_fk_to(invoice_line, subscription["name"]) if subscription else None,
            rate=_fk_to(invoice_line, rate["name"]) if rate else None,
            type=_find(invoice_line, ("category",), ("line_type", "charge_type", "item_kind", "type", "kind")),
            amount=_find(invoice_line, AMOUNT, ("line_amount", "extended", "charge_amount", "amount"), exclude=AMOUNT_EXCLUDE + ("unit",)),
            unit_price=_find(invoice_line, AMOUNT, ("unit_price", "unit_amount", "unit")),
            quantity=_find(invoice_line, ("quantity", "measure"), ("quantity", "qty", "units")),
            tax=_find(invoice_line, AMOUNT, ("tax",)),
            period_start=_find(invoice_line, DATES, ("period_start", "from", "start")),
            period_end=_find(invoice_line, DATES + ("planned_end",), ("period_end", "to", "end")),
            status=_find(invoice_line, ("status",), ("status",)))
    if payment and invoice:
        add("payment", payment, id=pk(payment), invoice=_fk_to(payment, invoice["name"]),
            account=_fk_to(payment, account["name"]) if account else None,
            paid_at=_find(payment, ("event_time", "created_at", "event_date"), ("paid", "posted", "payment_date", "received", "settled", "collected"))
            or _find(payment, ("event_time", "created_at"), ()),
            amount=_find(payment, AMOUNT, ("payment_amount", "paid_amount", "amount"), exclude=AMOUNT_EXCLUDE + ("unallocated",)),
            unallocated=_find(payment, AMOUNT, ("unallocated", "unapplied")),
            status=_find(payment, ("status",), ("status",)),
            method=_find(payment, ("category",), ("method", "instrument", "tender")),
            channel=_find(payment, ("category",), ("channel",)))
    if allocation:
        add("payment_allocation", allocation, payment=_fk_to(allocation, payment["name"]), invoice=_fk_to(allocation, invoice["name"]),
            amount=_find(allocation, AMOUNT, ("allocated", "applied", "amount")))
    if usage and subscription:
        add("usage_event", usage, id=pk(usage),
            subscription=_fk_to(usage, usage_through["name"]) if usage_through else _fk_to(usage, subscription["name"]),
            time=_find(usage, ("event_time", "start_time", "created_at"), ("start", "event", "time")) or period_column(usage),
            type=_find(usage, ("category",), ("event_type", "usage_type", "service_type", "type")),
            duration=_find(usage, ("duration",), ("duration", "seconds")),
            volume=_find(usage, ("measure",), ("download", "_mb", "_gb", "bytes", "volume", "data"), exclude=("mbps", "kbps", "peak", "speed")),
            roaming=_find(usage, ("flag",), ("roam",)),
            element=next((fk["columns"][0] for fk in usage.get("foreign_keys", []) if len(fk["columns"]) == 1
                          and any(w in _short(fk["references_table"]) for w in CONCEPT_WORDS["network_element"])), None))
    if usage_through and "usage_event" in concepts:
        concepts["usage_event"]["through"] = usage_through["name"]
    if element and outage:
        add("network_element", element, id=pk(element))
        add("outage", outage, id=pk(outage), element=_fk_to(outage, element["name"]),
            start=_find(outage, ("start_time", "event_time", "created_at"), ("start", "began", "detected")),
            end=_find(outage, ("end_time",), ("outage_end", "end", "restored", "cleared")),
            resolved=_find(outage, ("end_time",), ("resolved",)),
            duration=_find(outage, ("duration",), ("minutes", "duration")),
            status=_find(outage, ("status",), ("status",)))
    if ticket and customer:
        add("ticket", ticket, id=pk(ticket), customer=_fk_to(ticket, customer["name"]),
            opened=_find(ticket, ("created_at", "start_time", "event_time"), ("opened", "created", "start")),
            resolved=_find(ticket, ("end_time",), ("resolved", "closed", "end")),
            reason=_find(ticket, ("category",), ("reason", "category", "topic", "type")),
            channel=_find(ticket, ("category",), ("channel", "source", "medium")),
            status=_find(ticket, ("status",), ("status",)))
    binding = {"binding_version": "1.0", "concepts": concepts, "parameters": {}}
    concepts.update(defaults.pop("concepts", {}))
    binding.update(defaults)
    return binding


def binding_edges(binding: dict[str, Any]) -> list[tuple[str, str]]:
    """(table, table it must come after) pairs so packs see the rows they build from."""
    concepts = dict(binding.get("concepts", {}))
    if "billing_account" not in concepts and "customer" in concepts:
        concepts["billing_account"] = concepts["customer"]
    from .effects import effect_edges
    edges = list(effect_edges(binding))
    invoice = concepts.get('invoice', {}).get('table')
    for cfg in binding.get('behaviors', []):
        if invoice and cfg.get('kind') == 'charge_lines':
            edges.extend((invoice, schedule['table']) for schedule in cfg.get('schedules', []))
    risk = (binding.get("parameters") or {}).get("payer_risk")
    if risk:
        for concept in ("subscription", "invoice", "payment", "ticket", "interaction"):
            if concept in concepts and concepts[concept]["table"] != risk["table"]:
                edges.append((concepts[concept]["table"], risk["table"]))
    for concept, needs in NEEDS.items():
        if concept not in concepts:
            continue
        for need in needs:
            if need in concepts and concepts[need]["table"] != concepts[concept]["table"]:
                edges.append((concepts[concept]["table"], concepts[need]["table"]))
    from .collection_timeline import edges as collection_edges
    edges.extend(collection_edges(binding))
    return edges


# ----------------------------------------------------------------------------- builders


def _month_starts(start: date, end: date) -> list[date]:
    months, cursor = [], date(start.year, start.month, 1)
    while cursor <= end:
        months.append(cursor)
        cursor = date(cursor.year + cursor.month // 12, cursor.month % 12 + 1, 1)
    return months


def _alive(row: dict[str, Any], at: datetime) -> bool:
    return row["__start"] <= at and (row["__end"] is None or row["__end"] >= at)


HOURLY_USAGE = [1, 0.6, 0.4, 0.3, 0.3, 0.5, 1, 2, 3, 3.5, 3.5, 3.5, 4, 4, 3.5, 3.5, 4, 4.5, 5, 5.5, 5.5, 5, 4, 2]
CARE_HOURS = [2, 4, 6, 7, 7, 6, 6, 6, 6, 6, 5, 4, 3, 2, 1]  # 07:00 to 21:00


class Packs:
    """Row builders for bound tables, used by ``generate`` through ``skeletons_for`` and ``post``."""

    def __init__(self, binding: dict[str, Any], spec: dict[str, Any]):
        self.binding = binding
        self.params = {**DEFAULT_PARAMETERS, **binding.get("parameters", {})}
        self.concepts = dict(binding.get("concepts", {}))
        if "billing_account" not in self.concepts and "customer" in self.concepts:
            self.concepts["billing_account"] = self.concepts["customer"]
        self.by_table = {c["table"]: concept for concept, c in self.concepts.items() if concept in PARENT_CONCEPT}
        self.tables = table_index(spec)
        method_channels = self.params.get('payment_method_channels')
        if method_channels is not None:
            methods = self._allowed('payment', 'method')
            channels = self._allowed('payment', 'channel')
            if (not self.col('payment', 'method') or not self.col('payment', 'channel')
                    or not methods or not channels or not isinstance(method_channels, dict)
                    or set(method_channels) != set(methods)
                    or any(not isinstance(values, list) or not values
                           or any(value not in channels for value in values)
                           or len(values) != len(set(values))
                           for values in method_channels.values())):
                raise ValueError('payment_method_channels must map every allowed payment method to a nonempty distinct list of allowed channels')
        timeline = self.params.get("financial_timeline")
        if timeline is not None and (not isinstance(timeline, dict) or
                set(timeline) != {"history_months"} or
                type(timeline.get("history_months")) is not int or
                not 1 <= timeline["history_months"] <= 36):
            raise ValueError("financial_timeline requires history_months between 1 and 36")
        exposure = self.params.get('subscription_cancellation_exposure')
        if exposure is not None and exposure != 'admitted_time':
            raise ValueError('subscription_cancellation_exposure must be null or admitted_time')
        self._single_line_scope = None
        scope = self.params.get('single_line_offering_where')
        if scope is not None:
            columns = {c['name']: c for c in self.tables.get(self.table('offering'), {}).get('columns', [])}
            if (not isinstance(scope, dict) or not scope or
                    any(column not in columns or not isinstance(values, list) or not values
                        for column, values in scope.items())):
                raise ValueError('single_line_offering_where requires known direct offering columns and nonempty value lists')
            from .catalog_entries import _literal
            self._single_line_scope = {
                column: [_literal(columns[column], value) for value in values]
                for column, values in scope.items()}
        self.roaming_trips = None
        self._index: dict[str, dict[Any, dict[str, Any]]] = {}
        self._data = None
        self._world = None
        self._plan_changes: dict[int, list[datetime]] = defaultdict(list)
        self._elements_by_holder: dict[tuple[str, Any], dict[str, Any]] | None = None
        from .collection_timeline import CollectionTimeline
        self.collection_timeline = CollectionTimeline(self)

    def table(self, concept: str) -> str | None:
        entry = self.concepts.get(concept)
        return entry["table"] if entry else None

    def col(self, concept: str, field: str) -> str | None:
        entry = self.concepts.get(concept)
        return entry["columns"].get(field) if entry else None

    def key(self, concept: str) -> str | None:
        name = self.table(concept)
        return self.tables[name]["primary_key"][0] if name and len(self.tables[name]["primary_key"]) == 1 else None

    def through(self, concept: str) -> str | None:
        """The table a concept's ``subscription`` column points at when it is not the subscription
        table itself (usage on a customer-facing service that belongs to the product)."""
        entry = self.concepts.get(concept)
        return entry.get("through") if entry else None

    def _through_fk(self, concept: str) -> dict[str, Any] | None:
        through, sub_table = self.through(concept), self.table("subscription")
        if not through or through not in self.tables:
            return None
        return next((f for f in self.tables[through].get("foreign_keys", [])
                     if f["references_table"] == sub_table and len(f["columns"]) == 1), None)

    def usage_line_key(self, data) -> Callable[[dict[str, Any]], Any]:
        """Usage row -> the key of the subscription it belongs to."""
        column, fk = self.col("usage_event", "subscription"), self._through_fk("usage_event")
        if fk is None:
            return lambda event: event.get(column)
        through = self.through("usage_event")
        pk = self.tables[through]["primary_key"][0]
        line_of = {r.get(pk): r.get(fk["columns"][0]) for r in data.get(through, [])}
        return lambda event: line_of.get(event.get(column))

    def parent_table(self, name: str) -> str | None:
        if name == self.collection_timeline.table:
            return self.table("billing_account")
        concept = self.by_table.get(name)
        if concept == "usage_event" and self._through_fk("usage_event") is not None:
            return self.through("usage_event")
        if concept == "payment" and self.col("payment", "invoice"):
            return self.table("invoice")  # a payment that names its bill hangs from the bill
        if concept == "subscription" and not self.col("subscription", "customer"):
            account = self.table("billing_account")
            if account and account != self.table("customer") and _fk_to(self.tables[name], account):
                return account  # SID: product inventory under a customer account
        return self.table(PARENT_CONCEPT[concept]) if concept else None

    # ------------------------------------------------------------------ lookups across tables

    def _row(self, data, table_name: str, key_value: Any) -> dict[str, Any] | None:
        if table_name not in self._index or self._index[table_name].get("__size") != len(data.get(table_name, [])):
            pk = self.tables[table_name]["primary_key"]
            built: dict[Any, Any] = {r[pk[0]]: r for r in data.get(table_name, [])} if len(pk) == 1 else {}
            built["__size"] = len(data.get(table_name, []))
            self._index[table_name] = built
        return self._index[table_name].get(key_value)

    def owner(self, data, row: dict[str, Any], table_name: str, target: str, depth: int = 3) -> dict[str, Any] | None:
        """The row of ``target`` this row belongs to, following foreign keys up to ``depth`` hops."""
        if table_name == target:
            return row
        if depth == 0:
            return None
        for fk in self.tables[table_name].get("foreign_keys", []):
            if len(fk["columns"]) != 1 or fk["references_table"] == table_name or fk["references_table"] not in data:
                continue
            parent = self._row(data, fk["references_table"], row.get(fk["columns"][0]))
            if parent is None:
                continue
            found = self.owner(data, parent, fk["references_table"], target, depth - 1)
            if found is not None:
                return found
        return None

    def element_of(self, data, row: dict[str, Any], table_name: str) -> dict[str, Any] | None:
        """The network element a row is on: by its own references, else through the first line
        of service it holds (a customer is on the beam or cabinet their service runs on)."""
        element_table = self.table("network_element")
        if not element_table or element_table not in data:
            return None
        found = self.owner(data, row, table_name, element_table)
        if found is not None:
            return found
        sub_table = self.table("subscription")
        if self._elements_by_holder is None or not data.get(sub_table):
            self._elements_by_holder = {}
            for sub in data.get(sub_table, []) if sub_table else []:
                element = self.owner(data, sub, sub_table, element_table)
                if element is None:
                    continue
                for holder_table in {self.table("customer"), self.table("billing_account")} - {None}:
                    holder = self.owner(data, sub, sub_table, holder_table)
                    key = self.key("customer") if holder_table == self.table("customer") else self.key("billing_account")
                    if holder is not None:
                        self._elements_by_holder.setdefault((holder_table, holder[key]), element)
        key = self.tables[table_name]["primary_key"][0] if len(self.tables[table_name]["primary_key"]) == 1 else None
        return self._elements_by_holder.get((table_name, row.get(key))) if key else None

    # ------------------------------------------------------------------ segments and shaping

    def segment_profile(self, customer: dict[str, Any] | None) -> dict[str, float]:
        """The behaviour profile for a customer's segment value (enterprise, business or consumer)."""
        profiles = self.params["segment_profiles"]
        column = self.col("customer", "segment")
        value = str(customer.get(column) or "").lower() if customer is not None and column else ""
        if any(w in value for w in ("enterprise", "corporate", "large", "wholesale", "government")):
            return profiles["enterprise"]
        if any(w in value for w in ("business", "sme", "smb", "small", "commercial", "soho")):
            return profiles["business"]
        return profiles["consumer"]

    def _is_young(self, customer, world) -> bool:
        column = self.col("customer", "birth")
        born = customer.get(column) if customer is not None and column else None
        if born is None:
            return False
        return (world.start - (born.date() if isinstance(born, datetime) else born)).days / 365.25 < float(self.params["young_age"])

    def _segment_kind(self, profile: dict[str, float]) -> str:
        return next((k for k, v in self.params["segment_profiles"].items() if v is profile), "consumer")

    def is_prepaid(self, offering: dict[str, Any] | None) -> bool:
        column = self.col("offering", "payment_type")
        return bool(offering is not None and column and any(w in str(offering.get(column)).lower() for w in ("prepaid", "pay_as_you_go")))

    def is_one_time(self, offering):
        column = self.col('offering', 'payment_type')
        return bool(offering and column and str(offering.get(column)).lower() in ('one_time', 'one_off', 'upfront'))

    def _scheduled_plans(self, data):
        for cfg in self.binding.get('behaviors', []):
            if cfg.get('kind') == 'charge_lines' and cfg.get('table') == self.table('invoice_line'):
                for schedule in cfg.get('schedules', []):
                    for plan in data.get(schedule['table'], []):
                        yield schedule, plan

    def customer_of(self, data, row: dict[str, Any], table_name: str) -> dict[str, Any] | None:
        customer_table = self.table("customer")
        return self.owner(data, row, table_name, customer_table) if customer_table else None

    def prepare_identity_table(self, name, rows, data, world, rng):
        """Shape private customer plans once before required role reservations are published."""
        self._rng, self._data = rng, {**data, name: rows}
        if name == self.table('customer'):
            self._shape_customers(rows, world, rng)

    def after_table(self, name: str, data, world, rng, *, prepared=False) -> None:
        """Reshape a just-generated table that a later pack reads (customers, catalog, prices)."""
        self._rng = rng
        self._data = data
        if name == self.table("customer") and not prepared:
            self._shape_customers(data[name], world, rng)
        if name == self.table("offering"):
            self._world = world
            self._shape_offerings(data[name], rng)
        if name == self.table("offering_rate"):
            self._shape_rates(data, rng)
            self._names_follow_prices(data)
        if name == self.table("subscription"):
            self._align_plan_histories(data)
        if name == self.table("ticket"):
            self._field_work_takes_longer(data[name], world, rng)
        element_col = self.col("usage_event", "element")
        if element_col and self.table("usage_event"):
            fk = next((f for f in self.tables[self.table("usage_event")].get("foreign_keys", []) if f["columns"] == [element_col]), None)
            if fk and name == fk["references_table"]:
                self._shape_elements(data[name], self.tables[name], world, rng)
        from .effects import apply_factor_scales, apply_matches
        apply_matches(self, data, rng, table=name)  # before later tables pick these rows
        apply_factor_scales(self, data, name)  # after the pack's own shaping (prices by product line)
        self._conditional_nulls(data, (name,))

    def _conditional_nulls(self, data, names) -> None:
        """Reapply declared null rules after a complete shaping and match batch."""
        from .generate import apply_conditional_nulls
        for name in names:
            table = self.tables[name]
            if any(column.get('null_when') for column in table['columns']):
                for row in data[name]:
                    apply_conditional_nulls(table, row)

    def _align_plan_histories(self, data):
        """Keep plan changes inside the holding's final, relationship-resolved lifetime."""
        offering_table = self.table('offering')
        column = self.col('subscription', 'offering')
        if not offering_table or not column:
            return
        offers = {r[self.key('offering')]: r for r in data.get(offering_table, [])}
        for row in data[self.table('subscription')]:
            history = row.get('__meta', {}).get('plan_history')
            if not history or row['__start'] <= history[0][0]:
                continue
            start, end = row['__start'], row['__end']
            first = self.offering_at(row, start, column)
            offer = offers.get(first)
            # Another relationship can move activation beyond the original plan's sale period.
            # The current plan was already checked against that resolved activation time.
            if offer is None or not _alive(offer, start):
                first = row[column]
            points = [(start, first)]
            for at, value in history:
                if at > start and (end is None or at < end) and value != points[-1][1]:
                    points.append((at, value))
            row['__meta']['plan_history'] = points

    def _shape_customers(self, rows, world, rng) -> None:
        """Churn by segment: who leaves in the window, when, and the matching end date and status."""
        from .generate import _cast, _status_value

        window = (world.end - world.start).days + 1
        table = self.tables[self.table("customer")]
        columns = {c["name"]: c for c in table["columns"]}
        end_col, status_col, segment_col = self.col("customer", "end"), self.col("customer", "status"), self.col("customer", "segment")
        start_col = self.col("customer", "start")
        root = not table.get("foreign_keys")  # a customer under a party keeps its parent's dates
        segments = self._segment_values()
        leavers = 0
        for i, row in enumerate(rows):
            conditional = columns.get(segment_col, {}).get('weights_by')
            if segment_col and 'weights_by' in columns.get(segment_col, {}):
                from .identity_relationships import validate_conditional_value
                validate_conditional_value(self.tables, self._data, table['name'], row, segment_col, conditional)
            elif segment_col and segments:
                # Most customers are consumers; a few are businesses, fewer large enterprises.
                mix = self.params["segment_mix"]
                u, cursor, pick = rng.uniform("segment", i), 0.0, None
                for kind in ("enterprise", "business", "consumer"):
                    cursor += float(mix.get(kind, 0))
                    if u < cursor and segments.get(kind):
                        pick = rng.choice(segments[kind], "segment-value", i)
                        break
                row[segment_col] = pick or rng.choice(segments.get("consumer") or list(segments.values())[0], "segment-value", i)
            stretch = float(self.segment_profile(row)["churn"]) ** -float(self.params["segment_tenure_exponent"])
            if start_col and root and row["__start"] < world.start_ts and stretch != 1.0:
                # Segments that churn less have been customers for longer.
                days_before = min((world.start_ts - row["__start"]).days * stretch, 365 * world.history_years)
                row["__start"] = world.start_ts - timedelta(days=days_before)
                row[start_col] = _cast(columns[start_col], row["__start"])
            tenure_days = (world.start_ts - row["__start"]).days
            short, mid, long = self.params["tenure_churn"]
            # First months are held by contracts and onboarding; the rest of the first year churns most.
            tenure = float(self.params["first_months_churn"]) if tenure_days < 90 else float(short if tenure_days < 365 else mid if tenure_days < 730 else long)
            # Churn scales with the days the customer is with us inside the window.
            exposure = max(0.0, (world.end_ts - max(world.start_ts, row["__start"])).days + 1) / window
            payer = self.payer_profile(self._data, self.account_of(self._data, row)) if self._data is not None else None
            paying = float(self.params["late_payer_churn_multiplier"]) if payer in {"late", "non_payer"} else 1.0
            paying *= float(self.params["young_churn_multiplier"]) if self._is_young(row, world) else 1.0
            # A profile's closure (default: its churn) is how often the whole customer leaves; large accounts
            # rarely leave at once, they lose lines one by one.
            profile = self.segment_profile(row)
            closure = float(profile.get("closure", profile["churn"]))
            leaves = rng.uniform("customer-churn", i) < world.churn_share * window / 90 * exposure * closure * tenure * paying
            low = max(world.start_ts, row["__start"] + timedelta(days=1))
            ended = None
            if leaves and low <= world.end_ts:
                # Leavers spread evenly over the time they could leave in, so a small base does not
                # bunch its few closures into one month by chance.
                point = (rng.uniform("customer-churn-offset") + leavers * 0.6180339887498949) % 1.0
                leavers += 1
                days = (world.end_ts - low).days
                ended = min(world.end_ts, low + timedelta(days=int(point * (days + 1)),
                                                          hours=rng.integer(8, 19, "customer-churn-hour", i)))
            row["__end"] = ended
            if end_col:
                row[end_col] = _cast(columns[end_col], ended)
            if status_col:
                row[status_col] = _status_value(columns[status_col], ended is not None, rng, "customer-status", i)

    def _segment_values(self) -> dict[str, list[Any]]:
        values = self._allowed("customer", "segment")
        out: dict[str, list[Any]] = {"enterprise": [], "business": [], "consumer": []}
        for v in values:
            text = str(v).lower()
            kind = "enterprise" if any(w in text for w in ("enterprise", "corporate", "large", "wholesale", "government")) else \
                "business" if any(w in text for w in ("business", "sme", "smb", "small", "commercial", "soho")) else "consumer"
            out[kind].append(v)
        return {k: v for k, v in out.items() if v}

    def _shape_offerings(self, rows, rng) -> None:
        """A believable catalog: prices and allowances rise together, names say what the plan is."""
        rows = self._single_line_offerings(rows)
        if not rows:
            return
        table = self.tables[self.table("offering")]
        columns = {c["name"]: c for c in table["columns"]}
        price_col, allowance_col, name_col = self.col("offering", "price"), self.col("offering", "allowance"), self.col("offering", "name")
        ranked = sorted(range(len(rows)), key=lambda i: rng.uniform("offering-rank", i))
        # Allowance tiers: the column's own fixed list when it has one.
        allowances = sorted(columns[allowance_col]["allowed_values"]) if allowance_col and columns.get(allowance_col, {}).get("allowed_values") \
            else [1, 2, 5, 10, 15, 20, 30, 50, 75, 100, 150, 200, 300, 500]
        numeric = [c["name"] for c in table["columns"] if c.get("role") in {"measure", "quantity"} and c["name"] != allowance_col
                   and c["type"] in {"int", "long", "double"}]
        # Attributes with a fixed list (speed tiers) use the whole list, spread over the price ranks.
        sorted_values = {c: sorted(columns[c]["allowed_values"]) if columns[c].get("allowed_values")
                         else sorted(_nice(r[c]) for r in rows if r.get(c) is not None) for c in numeric}
        from .generate import TIER_WORDS
        start_col = next((c["name"] for c in table["columns"] if c.get("role") in ("start_time", "created_at")), None)
        lifecycle_owned = {i for i, row in enumerate(rows) if row.get('__meta', {}).get('records_lifecycle')}
        pack_lifetimes = [i for i in range(len(rows)) if i not in lifecycle_owned]
        newest = set(sorted(pack_lifetimes, key=lambda i: rng.uniform("newest-offering", i))[: int(self.params["newest_offerings"])])
        end_col = self.col("offering", "end")
        if end_col and self._world is not None:
            older = [i for i in pack_lifetimes if i not in newest and rows[i]["__end"] is None]
            for i in sorted(older, key=lambda i: rng.uniform("retire-offering", i))[: round(len(older) * float(self.params["retired_offering_share"]))]:
                withdrawn = self._world.start_ts - timedelta(days=rng.integer(30, 900, "retire-age", i))
                if withdrawn > rows[i]["__start"] + timedelta(days=90):
                    rows[i]["__end"] = withdrawn
                    rows[i][end_col] = withdrawn.date() if columns[end_col]["type"] == "date" else withdrawn
                    self._retire_offering_status(rows[i], columns, rng, i)
        for rank, i in enumerate(ranked):
            row = rows[i]
            if i in newest and self._world is not None and row["__end"] is None:
                # A couple of plans are new this year, launched no earlier than the rows they belong to.
                launched = max([self._world.start_ts - timedelta(days=rng.integer(60, 420, "launch-age", i))]
                               + self._parent_starts(table, row))
                row["__start"] = launched
                if start_col:
                    row[start_col] = launched.date() if columns[start_col]["type"] == "date" else launched
                    # Columns that must come after the launch move with it.
                    for earlier, later in table.get("temporal_order", []):
                        if earlier == start_col and row.get(later) is not None:
                            as_ts = lambda v: v if isinstance(v, datetime) else datetime.combine(v, time(0, 0))  # noqa: E731
                            if as_ts(row[later]) < launched:
                                moved = launched + timedelta(days=rng.integer(1, 30, "launch-later", i, later))
                                row[later] = moved.date() if columns[later]["type"] == "date" else moved
            if price_col:
                # Prices rise with rank across the offering_price_tiers range (consumer default
                # about 25 to 110 a month; set enterprise or wholesale tiers in binding.json).
                tiers = sorted(float(t) for t in self.params["offering_price_tiers"])
                share = rank / max(1, len(rows) - 1)
                price = tiers[0] * (tiers[-1] / tiers[0]) ** share if tiers[0] > 0 else tiers[0] + (tiers[-1] - tiers[0]) * share
                low = float(columns[price_col].get("minimum", 0) or 0)
                row[price_col] = max(low, _nice_price(price))
            gb = allowances[min(rank, len(allowances) - 1)]
            if allowance_col:
                row[allowance_col] = gb if columns[allowance_col]["type"] != "double" else float(gb)
            for c in numeric:
                values = sorted_values[c]
                if row.get(c) is not None and values:
                    row[c] = values[min(rank * len(values) // len(rows), len(values) - 1)]
            payment_col = self.col("offering", "payment_type")
            if payment_col:
                values = columns[payment_col].get("allowed_values") or []
                prepaid = next((v for v in values if "prepaid" in str(v).lower() or "pay_as_you_go" in str(v).lower()), None)
                other = next((v for v in values if v != prepaid), prepaid)
                # A fixed share of plans is prepaid, spread over the lower and middle tiers.
                lower = max(1, int(len(rows) * 0.75))
                count = max(1, round(len(rows) * float(self.params["prepaid_offering_share"])))
                chosen = sorted(range(lower), key=lambda r: rng.uniform("prepaid-plan", r))[:count]
                row[payment_col] = prepaid if rank in chosen else other
            if name_col and columns[name_col]["type"] == "string":
                word = TIER_WORDS[rank % len(TIER_WORDS)]
                kind = self._line_label(table, row) or table['name'].split('.')[-1].split('_')[-1].title()
                row[name_col] = f"{word} {gb}GB" if allowance_col else f"{word} {kind}"
        self._succeed_offerings(rows, newest, rng, excluded=lifecycle_owned)

    def _retire_offering_status(self, row, columns, rng, index) -> None:
        """Keep an unambiguous declared catalog lifecycle aligned with pack retirement."""
        off_sale_words = ("retired", "withdrawn", "obsolete")
        candidates = [(column, [value for value in column.get("allowed_values", [])
                                if is_final(value, off_sale_words)])
                      for column in columns.values() if column.get("role") == "status"]
        candidates = [(column, values) for column, values in candidates if values]
        if len(candidates) != 1:
            return
        column, values = candidates[0]
        current = row.get(column["name"])
        if is_final(current, table=self.tables[self.table("offering")]) or is_final(current, off_sale_words):
            return
        preferred = [value for value in values if is_final(value, ("retired", "withdrawn"))]
        row[column["name"]] = rng.choice(preferred or values, "offering-retirement-status", index)

    FIELD_WORDS = ("technician", "dispatch", "field", "visit", "truck_roll", "replaced", "repair")

    def _field_work_takes_longer(self, rows, world, rng) -> None:
        """A ticket resolved by field work (a technician dispatched, a device replaced) stays open for the
        complex resolution time: a visit has to be booked and done before it closes."""
        table = self.tables[self.table("ticket")]
        resolved_col, opened_col = self.col("ticket", "resolved"), self.col("ticket", "opened")
        outcome = next((c["name"] for c in table["columns"] if c.get("allowed_values") and c.get("role") in ("category", "status")
                        and any(w in str(v).lower() for v in c["allowed_values"] for w in self.FIELD_WORDS)
                        and c["name"] != self.col("ticket", "reason")), None)
        if not outcome or not resolved_col:
            return
        median, spread = self.params["resolution_hours"]["complex"]
        for i, row in enumerate(rows):
            if row.get(resolved_col) is None or not any(w in str(row.get(outcome)).lower() for w in self.FIELD_WORDS):
                continue
            hours = rng.lognormal(float(median), float(spread), "field-work", i)
            if (row["__end"] - row["__start"]).total_seconds() / 3600 >= hours:
                continue
            resolved = row["__start"] + timedelta(hours=hours)
            shift = resolved - row["__end"]
            ends = [c for c in table["columns"] if c.get("role") == "end_time" and row.get(c["name"]) is not None]
            if any(_ts(row[c["name"]]) + shift > world.end_ts for c in ends):
                continue
            for c in ends:  # resolved and closed move together
                moved = _ts(row[c["name"]]) + shift
                row[c["name"]] = moved.date() if c["type"] == "date" else moved
            row["__end"] = row["__end"] + shift

    def _line_label(self, table, row) -> str | None:
        """What a catalog row sells, from its parent's first fixed-list category (a specification's
        product line): 'Home Internet', 'Add-on'."""
        for fk in table.get("foreign_keys", []):
            parent_table = fk["references_table"]
            if len(fk["columns"]) != 1 or parent_table == table["name"] or not self._data or parent_table not in self._data:
                continue
            parent = self._row(self._data, parent_table, row.get(fk["columns"][0]))
            column = next((c["name"] for c in self.tables[parent_table]["columns"]
                           if c.get("role") == "category" and c.get("allowed_values")), None)
            if parent is not None and column and parent.get(column):
                label = str(parent[column]).replace("_", " ").title()
                return {"Add On": "Add-on"}.get(label, label)
        return None

    def _shape_elements(self, rows, table, world, rng) -> None:
        """Technology follows when a site was built: the newest only on sites built since
        ``newest_technology_since_year``, at ``newest_technology_share_of_new_sites``. Regions with more
        sites (big cities) are densified with more recent sites and carry the newest technology more
        often; a region with recent sites gets at least one."""
        tech_col = next((c for c in table["columns"] if c.get("role") == "category" and c.get("allowed_values")
                         and any(w in c["name"].lower() for w in ("technology", "tech", "rat", "generation"))), None)
        built_col = next((c for c in table["columns"] if c.get("role") in ("start_time", "created_at")), None)
        if not tech_col or not built_col:
            return
        values = sorted(str(v) for v in tech_col["allowed_values"])
        if len(values) < 2:
            return
        newest, older = values[-1], values[:-1]
        from .generate import _stem
        region_col = next((c["name"] for c in table["columns"] if _stem(c["name"]) == "region"), None)
        groups: dict[Any, list[int]] = defaultdict(list)
        for i, row in enumerate(rows):
            groups[row.get(region_col) if region_col else None].append(i)
        since, share = int(self.params["newest_technology_since_year"]), float(self.params["newest_technology_share_of_new_sites"])

        def year(i):
            built = rows[i].get(built_col["name"])
            return built.year if built is not None else None

        mean_size = len(rows) / max(1, len(groups))
        weight = float(self.params["newest_technology_dense_region_weight"])
        from .generate import _cast
        first_day = datetime(since, 1, 1)
        span = max(1, (world.start_ts - timedelta(days=30) - first_day).days)
        for region, members in sorted(groups.items(), key=lambda kv: str(kv[0])):
            density = (len(members) / mean_size) ** weight if region_col else 1.0
            if density > 1.0 and first_day < world.start_ts:
                # Big cities keep adding sites: some of their sites were built in recent years.
                for i in members:
                    if year(i) is not None and year(i) < since and rng.uniform("densify", i) < min(0.6, 0.5 * (density - 1.0)):
                        built = first_day + timedelta(days=rng.integer(0, span, "densify-day", i))
                        rows[i]["__start"] = built
                        rows[i][built_col["name"]] = _cast(built_col, built)
            recent = [i for i in members if year(i) is not None and year(i) >= since]
            # Regions with more sites (the big cities) get the newest technology first.
            region_share = min(0.95, share * density)
            for i in members:
                new = i in recent and rng.uniform("newest-tech", i) < region_share
                rows[i][tech_col["name"]] = newest if new else rng.choice(older, "older-tech", i)
            if recent and not any(rows[i][tech_col["name"]] == newest for i in recent):
                rows[max(recent, key=lambda i: rows[i][built_col["name"]])][tech_col["name"]] = newest

    def _parent_starts(self, table, row) -> list[datetime]:
        """Start times of the rows this row references, from tables already generated."""
        starts = []
        for fk in table.get("foreign_keys", []):
            parent = self._data.get(fk["references_table"]) if self._data is not None and fk["references_table"] != table["name"] else None
            if parent and len(fk["columns"]) == 1 and row.get(fk["columns"][0]) is not None:
                match = next((p for p in parent if p.get(fk["references_columns"][0]) == row[fk["columns"][0]]), None)
                if match is not None:
                    starts.append(match["__start"])
        return starts

    def _succeed_offerings(self, rows, newest, rng, excluded=()) -> None:
        """A new plan usually replaces one taken off sale (``successor_offerings``): an older plan
        becomes its predecessor, with the same allowance and payment type, a slightly lower price,
        and its retirement on the new plan's launch day. Plans still on sale keep their tiers."""
        if not self.params["successor_offerings"] or self._world is None:
            return
        table = self.tables[self.table("offering")]
        columns = {c["name"]: c for c in table["columns"]}
        price_col, allowance_col, name_col = self.col("offering", "price"), self.col("offering", "allowance"), self.col("offering", "name")
        end_col, payment_col = self.col("offering", "end"), self.col("offering", "payment_type")
        if not allowance_col or not end_col:
            return
        taken: set[int] = set()
        for i in sorted(newest, key=lambda k: rows[k]["__start"]):
            launched = rows[i]["__start"]
            # Predecessors come from plans already off sale, so the plans on sale keep every tier.
            candidates = [j for j in range(len(rows)) if j not in newest and j not in taken and j not in excluded and rows[j]["__end"] is not None
                          and rows[j]["__start"] + timedelta(days=180) < launched]
            if not candidates:
                continue
            j = min(candidates, key=lambda k: (abs((rows[k]["__end"] - launched).days), rng.uniform("predecessor", i, k)))
            taken.add(j)
            rows[j]["__end"] = launched
            rows[j][end_col] = launched.date() if columns[end_col]["type"] == "date" else launched
            self._retire_offering_status(rows[j], columns, rng, j)
            rows[j][allowance_col] = rows[i][allowance_col]
            if payment_col:
                rows[j][payment_col] = rows[i][payment_col]
            if price_col and rows[i].get(price_col) is not None:
                low = float(columns[price_col].get("minimum", 0) or 0)
                rows[j][price_col] = max(low, min(float(rows[i][price_col]), _nice_price(float(rows[i][price_col]) / (1.03 + 0.1 * rng.uniform("successor-price", i)))))
            if name_col and columns[name_col]["type"] == "string" and rows[i].get(name_col):
                # The new plan carries the old name with a plus: "Unlimited 75GB" -> "Unlimited+ 75GB".
                rows[j][name_col] = rows[i][name_col]
                first, _, rest = str(rows[i][name_col]).partition(" ")
                rows[i][name_col] = f"{first}+ {rest}".strip()

    def _shape_rates(self, data, rng) -> None:
        """Price rows follow their offering's price, a little lower for older rows."""
        amount_col, offering_col = self.col("offering_rate", "amount"), self.col("offering_rate", "offering")
        prices = {o[self.key("offering")]: o.get(self.col("offering", "price")) for o in data.get(self.table("offering") or "", [])}
        rate_table = self.tables[self.table("offering_rate")]
        # Rows of one price type move together (recurring prices; a one-time fee keeps its own amount).
        mapped = self._price_configuration()
        kind_col = mapped['kind'] if mapped else next((c["name"] for c in rate_table["columns"] if c.get("allowed_values")
                         and any("recurr" in str(v).lower() for v in c["allowed_values"])), None)
        by_offering: dict[Any, list[dict[str, Any]]] = defaultdict(list)
        for rate in data[self.table("offering_rate")]:
            by_offering[(rate.get(offering_col), rate.get(kind_col) if kind_col else None)].append(rate)
        for (offering, kind), rates in by_offering.items():
            if not amount_col:
                continue
            ordered = sorted(rates, key=lambda r: r["__start"], reverse=True)
            # With no price on the offering, the latest row's amount is the price; older rows were a little lower.
            use_offering_price = not mapped or kind == mapped.get('recurring_value', 'recurring')
            price = prices.get(offering) if use_offering_price and prices.get(offering) is not None else ordered[0].get(amount_col)
            if price is None:
                continue
            for age, rate in enumerate(ordered):
                rate[amount_col] = round(float(price) * (0.95 ** age), 2)

    PRICE_LADDER = ["Lite", "Basic", "Starter", "Essential", "Value", "Select", "Plus", "Pro", "Premium", "Max",
                    "Ultra", "Elite", "Unlimited", "Infinite"]

    def _names_follow_prices(self, data) -> None:
        """When prices live in their own table, plan names are given again after the prices exist:
        within each product line the cheapest plan gets the lowest tier word ("Lite Mobility") and
        the dearest the highest ("Infinite Mobility")."""
        offering_table = self.table("offering")
        name_col, amount_col = self.col("offering", "name"), self.col("offering_rate", "amount")
        offering_col = self.col("offering_rate", "offering")
        if self.col("offering", "price") or not name_col or not amount_col or not offering_col:
            return
        table = self.tables[offering_table]
        if next(c for c in table["columns"] if c["name"] == name_col)["type"] != "string":
            return
        rate_table = self.tables[self.table("offering_rate")]
        # The recurring price when rows carry a price type (not a one-time activation fee).
        mapped = self._price_configuration()
        kind_col = mapped['kind'] if mapped else next((c["name"] for c in rate_table["columns"] if c.get("allowed_values")
                         and any("recurr" in str(v).lower() for v in c["allowed_values"])), None)
        latest: dict[Any, dict[str, Any]] = {}
        for rate in data[self.table("offering_rate")]:
            if mapped and rate.get(kind_col) != mapped.get('recurring_value', 'recurring'):
                continue
            if not mapped and kind_col and "recurr" not in str(rate.get(kind_col)).lower():
                continue
            key = rate.get(offering_col)
            if rate.get(amount_col) is not None and (key not in latest or rate["__start"] >= latest[key]["__start"]):
                latest[key] = rate
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self._single_line_offerings(data[offering_table]):
            if row[self.key("offering")] in latest:
                groups[self._line_label(table, row) or ""].append(row)
        ladder = self.PRICE_LADDER
        for label, rows in groups.items():
            rows.sort(key=lambda r: float(latest[r[self.key("offering")]][amount_col]))
            kind = label or table["name"].split(".")[-1].split("_")[-1].title()
            used: set[str] = set()
            for rank, row in enumerate(rows):
                word = ladder[round(rank * (len(ladder) - 1) / max(1, len(rows) - 1))]
                # More plans than tier words: the dearer of two on the same word is its Plus.
                name = f"{word} {kind}" if f"{word} {kind}" not in used else f"{word} Plus {kind}"
                used.add(name)
                row[name_col] = name

    # ------------------------------------------------------------------ skeletons

    def extra_skeletons(self, name: str, data, world, rng) -> list[dict[str, Any]]:
        """Extra rows for table ``name`` from project behaviour code; none by default.

        Return skeletons ``{"__parent": row, "__start": datetime, "__preset": {column: value}}``.
        ``__parent`` is a row of the table's anchor parent: the table its volume in world.json is
        ``per``, or for a bound table the parent its concept hangs from. Tables generated earlier
        are in ``data`` (with their hidden ``__start`` and ``__end``). The generator fills every
        other column, picks the other parents (a preset foreign key is kept), moves the row
        inside every parent's lifetime or drops it if it cannot fit, and gives it a unique key.
        A parent's lifetime ends at its end time: a row preset to an order that completed before
        the row starts is dropped, because the compiled "not after its parent ended" check would
        fail on it. If such rows are normal (follow-ups after an install), link them to a longer-
        lived parent, or add a ``check_exceptions`` entry for that check first.
        Add rows here; never append to ``data`` in ``post``, where none of that happens.

        By default this applies the binding's ``follow_up`` effects (see ``effects.py``); project
        code that overrides it should call ``super().extra_skeletons(...)`` and add to the result.
        """
        from .effects import follow_up_skeletons, start_order_skeletons
        return follow_up_skeletons(self, name, data, world, rng) + start_order_skeletons(self, name, data, world, rng)

    def skeletons_for(self, name: str, data, world, rng) -> list[dict[str, Any]] | None:
        self._rng = rng
        if name == self.collection_timeline.table:
            return self.collection_timeline.skeletons(data, world, rng)
        concept = self.by_table.get(name)
        if concept is None or self.parent_table(name) not in data:
            return None
        if any(self.table(need) and self.table(need) not in data and self.table(need) != name for need in NEEDS[concept]):
            return None  # a needed table is not generated yet (a cycle); fall back to generic rows
        return getattr(self, f"_{concept}")(data, world, rng)

    @staticmethod
    def _skeleton(parent, start, end, index, preset=None, **meta) -> dict[str, Any]:
        return {"__parent": parent, "__start": start, "__end": end, "__i": index, "__preset": preset or {}, "__meta": meta}

    def _offering_mix(self, data, offerings):
        """``offering_mix``: the share of new lines by a column of a row the offering references
        (a product line). Returns an object with value(k) and share(value, profile), or None when not set."""
        mix = self.params.get("offering_mix") or None
        if not mix or not offerings:
            return None
        table, _, column = str(mix.get("by", "")).rpartition(".")
        if table not in data:
            return None
        offering_table = self.table("offering")
        value_of = []
        for o in offerings:
            related = o if table == offering_table else self.owner(data, o, offering_table, table)
            value_of.append(str(related.get(column)) if related is not None else None)
        shares = {str(k): float(v) for k, v in (mix.get("shares") or {}).items()}
        by_segment = {seg: {str(k): float(v) for k, v in vals.items()} for seg, vals in (mix.get("by_segment") or {}).items()}

        segment_kind = self._segment_kind
        attached_lines = {str(v) for v in mix.get("attached", [])} if "attached" in mix else None

        class Mix:
            @staticmethod
            def attached(value):
                """A line bought on top of a core one (an add-on, a device)."""
                if attached_lines is not None:
                    return str(value) in attached_lines
                return any(w in str(value).lower() for w in ("add_on", "addon", "add-on", "device", "accessor", "insurance"))

            @staticmethod
            def value(k):
                return value_of[k]

            @staticmethod
            def share(value, profile):
                table_shares = by_segment.get(segment_kind(profile), shares)
                return float(table_shares.get(value, shares.get(value, 0.0)))
        return Mix

    def _subscription(self, data, world, rng):
        offerings = self._single_line_offerings(data.get(self.table("offering") or "", []))
        if self.params.get('single_line_offering_where') is not None and not offerings:
            raise ValueError('single_line_offering_where leaves no eligible single-line offerings')
        offer_key, offer_col = self.key("offering"), self.col("subscription", "offering")
        weights = [1.0 / (k + 1) ** 0.7 for k in range(len(offerings))]
        prices = self._prices(data, world.start_ts)
        mapped = self._price_configuration()
        rates_of = self._rates_by_offering(data) if mapped else {}
        offer_prices = [prices.get(o[offer_key], 45.0) for o in offerings]
        median_price = sorted(offer_prices)[len(offer_prices) // 2] if offer_prices else 45.0
        allowance_col = self.col("offering", "allowance")
        base_gb = self._expected_monthly_gb()
        window = (world.end - world.start).days + 1
        out = []
        line_cancels = 0
        # Lines hang from the customer, or from the customer account when the inventory references
        # accounts (SID: Product inventory under a CustomerAccount).
        holder_table = self.parent_table(self.table("subscription"))
        mix_of = self._offering_mix(data, offerings)
        change_groups = {}
        if self.params.get('plan_change_group'):
            if not isinstance(self.params['plan_change_group'], str):
                raise ValueError('plan_change_group must name a mapped table.column')
            group_table, _, group_column = self.params['plan_change_group'].rpartition('.')
            if group_table not in self.tables or group_column not in {c['name'] for c in self.tables[group_table]['columns']}:
                raise ValueError('plan_change_group must name a mapped table.column')
            for offering in offerings:
                related = offering if group_table == self.table('offering') else self.owner(data, offering, self.table('offering'), group_table)
                if related is None:
                    raise ValueError('plan_change_group must be reachable from each offering')
                change_groups[offering[offer_key]] = related[group_column]
        for c_index, holder in enumerate(data[holder_table]):
            customer = holder if holder_table == self.table("customer") else (self.customer_of(data, holder, holder_table) or holder)
            profile = self.segment_profile(customer)
            young = self._is_young(customer, world)
            mean = float(self.params["subscriptions_per_customer"]) * float(profile["subscriptions"])
            if mean <= 1.6:
                n = 1 + sum(rng.uniform("sub-extra", c_index, k) < (mean - 1.0) / (k + 1) for k in range(3))
            else:
                n = max(1, min(60, int(rng.lognormal(mean, 0.6, "sub-count", c_index) + 0.5)))
            held = set()  # product lines the customer holds so far
            for j in range(n):
                heavy = rng.lognormal(0.75, 0.9, "usage-user", c_index, j)  # light and heavy lines, a long tail
                start = holder["__start"] if j == 0 else holder["__start"] + timedelta(days=rng.integer(20, 1400, "sub-start", c_index, j))
                if start > world.end_ts:
                    continue
                preset = {}
                if offer_col and offerings:
                    if mapped:
                        prices = self._prices(data, start, rates_of=rates_of)
                        offer_prices = [prices.get(o[offer_key], 45.0) for o in offerings]
                        median_price = sorted(offer_prices)[len(offer_prices) // 2]
                    # Offerings on sale when the subscription starts, and not retired since.
                    on_sale = [k for k, o in enumerate(offerings) if o["__start"] <= start and (o["__end"] is None or o["__end"] > start)] or \
                              [k for k, o in enumerate(offerings) if o["__end"] is None] or list(range(len(offerings)))

                    def fit(k):
                        # Dearer plans for business segments; a plan big enough for the line's usage is likelier.
                        w = weights[k] * (offer_prices[k] / median_price) ** float(profile["plan_tier_preference"])
                        cap = offerings[k].get(allowance_col) if allowance_col else None
                        if cap is not None and base_gb:
                            need = heavy * base_gb
                            # The smallest plan that fits is likeliest; much bigger plans are bought less.
                            w *= 3.0 * min(1.0, (need / float(cap)) ** 0.5) if float(cap) >= need else 0.4 if float(cap) >= 0.5 * need else 0.005
                        if self.is_prepaid(offerings[k]):
                            w *= float(self.params["prepaid_preference"].get(self._segment_kind(profile), 0.6))
                            if young:
                                w *= float(self.params["young_prepaid_preference"])
                        return w

                    if mix_of is not None:
                        # First the product line by its share for this segment, then a plan within it.
                        lines = sorted({mix_of.value(k) for k in on_sale} - {None})
                        if j == 0:
                            # The first line is a core service; add-ons and devices come on top of it.
                            lines = [v for v in lines if not mix_of.attached(v)] or lines
                        shares = [mix_of.share(v, profile) for v in lines]
                        if lines and sum(shares) > 0:
                            line = rng.choice(lines, "sub-line", c_index, j, weights=shares)
                            on_sale = [k for k in on_sale if mix_of.value(k) == line] or on_sale
                    pick = rng.choice(on_sale, "sub-offer", c_index, j, weights=[fit(k) for k in on_sale])
                    preset[offer_col] = offerings[pick][offer_key]
                end = holder["__end"]
                # A line can be cancelled on its own (extra lines more often than the main line);
                # business lines less often, prepaid and cheap plans more often.
                plan_churn = 1.0
                chosen = offerings[pick] if offer_col and offerings else None
                if chosen is not None:
                    if self.is_prepaid(chosen):
                        plan_churn *= float(self.params["prepaid_churn_multiplier"])
                    price = prices.get(chosen[offer_key], median_price)
                    plan_churn *= (median_price / max(price, 1.0)) ** 0.5
                cancel_share = float(self.params["extra_line_cancel_share"]) * (1.0 if j > 0 else 0.4)
                # A customer with more than one product line (mobile and home internet) keeps each line longer.
                line_of = mix_of.value(pick) if mix_of is not None and chosen is not None else None
                if line_of is not None:
                    held.add(line_of)
                if len(held) > 1:
                    cancel_share *= float(self.params["bundle_churn_factor"])
                cancellation = {}
                if self.params.get('subscription_cancellation_exposure') is not None and end is None:
                    cancellation['cancellation_exposure'] = {
                        'rate_90_days': cancel_share * float(profile['churn']) * plan_churn,
                        'key': (c_index, j), 'legacy_end': None}
                if end is None and rng.uniform("sub-ends", c_index, j) < cancel_share * window / 90 * float(profile["churn"]) * plan_churn:
                    # Any day between the line's start (or the window's) and the snapshot, spread evenly:
                    # a line started in March can still be cancelled in March.
                    low = max(start, world.start_ts)
                    point = (rng.uniform("sub-end-offset") + line_cancels * 0.6180339887498949) % 1.0
                    line_cancels += 1
                    end = low + timedelta(days=int(point * max(1, (world.end_ts - low).days)),
                                          hours=rng.integer(8, 20, "sub-end-hour", c_index, j),
                                          minutes=rng.integer(0, 59, "sub-end-min", c_index, j))
                    end = end if end <= world.end_ts else None
                if cancellation:
                    cancellation['cancellation_exposure']['legacy_end'] = end
                # Lines of accounts that stop paying are suspended a few weeks after the first missed bill.
                suspended = None
                if end is None and self.payer_profile(data, self.account_of(data, customer)) == "non_payer":
                    suspended = max(start, world.start_ts) + timedelta(days=rng.integer(35, 70, "suspend", c_index, j), hours=rng.integer(6, 12, "suspend-h", c_index, j))
                    suspended = suspended if suspended <= world.end_ts else None
                status_col = self.col("subscription", "status")
                values = self._allowed("subscription", "status")
                if status_col and values:
                    want = ("suspend", "barred", "blocked") if suspended else ("terminat", "cancel", "ceas", "disconnect", "closed", "inactive") if end else ("active", "live", "in_service", "in_use", "connected")
                    pick = self._pick(values, want)
                    if pick is not None:
                        preset[status_col] = pick
                end_columns = [self.col("subscription", "end")] if self.col("subscription", "end") else []
                number_col = self.col("subscription", "number")
                if number_col:
                    preset[number_col] = f"+1{rng.integer(201, 989, 'msisdn-a', c_index, j)}{rng.integer(2000000, 9999999, 'msisdn-b', c_index, j)}"
                # A plan change updates the line in place (this schema keeps the current plan only);
                # bills before the change are priced at the old plan.
                change = None
                if end is None and suspended is None and offer_col and offerings and \
                        rng.uniform("plan-change", c_index, j) < float(self.params["plan_change_share_per_quarter"]) * window / 90:
                    change = max(start, world.start_ts) + timedelta(days=rng.integer(1, window - 1, "plan-change-day", c_index, j), hours=rng.integer(9, 18, "plan-change-h", c_index, j))
                    change = change if change < world.end_ts else None
                history = None
                if change is not None:
                    current = next(k for k, o in enumerate(offerings) if o[offer_key] == preset[offer_col])
                    # Only plans on sale since the line started, so the current plan predates the line.
                    ranked = sorted((k for k in range(len(offerings)) if
                                     ((offerings[k]["__end"] is None and offerings[k]["__start"] <= start) or k == current) and
                                     (not change_groups or change_groups[offerings[k][offer_key]] == change_groups[offerings[current][offer_key]])),
                                    key=lambda k: offer_prices[k])
                    position = ranked.index(current)
                    up = rng.uniform("plan-change-up", c_index, j) < 0.6
                    target = ranked[min(len(ranked) - 1, position + 1)] if up else ranked[max(0, position - 1)]
                    if target != current:
                        history = [(start, preset[offer_col]), (change, offerings[target][offer_key])]
                        preset[offer_col] = offerings[target][offer_key]
                        self._plan_changes[c_index].append(change)
                out.append(self._skeleton(holder, start, end, f"{c_index}.{j}", preset, end_columns=end_columns, heavy=heavy,
                                          suspended=suspended, plan_history=history, **cancellation))
        return out
        return out

    def _single_line_offerings(self, rows):
        """Retain original order and identity for an optional mapped pack scope."""
        scope = self._single_line_scope
        if scope is None:
            return rows
        return [row for row in rows if all(row.get(column) in values for column, values in scope.items())]

    def single_line_reference_rows(self, table, rows, data):
        """Scope implicit standalone choices without hiding explicit catalog records.

        Return the original list when no scope applies. Its identity distinguishes
        unrestricted reference choices from owner-specific candidates in the core.
        """
        if self._single_line_scope is None:
            return rows
        if table == self.table('offering'):
            return self._single_line_offerings(rows)
        if table == self.table('offering_rate'):
            allowed = {row[self.key('offering')] for row in
                       self._single_line_offerings(data.get(self.table('offering'), []))}
            column = self.col('offering_rate', 'offering')
            return [row for row in rows if row.get(column) in allowed]
        return rows

    @staticmethod
    def offering_at(sub, at, column):
        """The plan a line was on at a moment: the current one unless it changed later."""
        history = sub.get("__meta", {}).get("plan_history")
        if history:
            return next((plan for since, plan in reversed(history) if since <= at), history[0][1])
        return sub.get(column) if column else None

    def _expected_monthly_gb(self) -> float | None:
        """Median monthly data of an average line, from the usage parameters (None without usage volumes)."""
        if not self.col("usage_event", "volume"):
            return None
        per_day = sum(float(v) for k, v in self.params["usage_events_per_day"].items() if any(w in k for w in ("data", "internet", "session")))
        return per_day * 35.0 * 2.66 * 30.4 / 1024 if per_day else None

    def _is_date(self, concept: str, field: str) -> bool:
        column = self.col(concept, field)
        return any(c["name"] == column and c["type"] == "date" for c in self.tables[self.table(concept)]["columns"])

    def _bill_cycles(self, data):
        """account -> (cycle row, day column, due-days column, (invoice column, cycle column)) when the
        billing account references a bill cycle table with a day column; else None."""
        account_table, invoice_table = self.table("billing_account"), self.table("invoice")
        if not account_table or account_table not in self.tables:
            return None
        fk = next((f for f in self.tables[account_table].get("foreign_keys", []) if len(f["columns"]) == 1
                   and "cycle" in _short(f["references_table"]) and f["references_table"] in data), None)
        if fk is None:
            return None
        cycle_table = self.tables[fk["references_table"]]
        ints = [c["name"] for c in cycle_table["columns"] if c["type"] in {"int", "long"}]
        day_col = next((c for c in ints if "day" in c.lower() and "due" not in c.lower()), None)
        if day_col is None:
            return None
        due_col = next((c for c in ints if "due" in c.lower()), None)
        invoice_fk = next(((f["columns"][0], f["references_columns"][0]) for f in self.tables[invoice_table].get("foreign_keys", [])
                           if f["references_table"] == fk["references_table"] and len(f["columns"]) == 1), None) if invoice_table else None
        rows = {r[fk["references_columns"][0]]: r for r in data[fk["references_table"]]}
        return lambda account: (lambda r: (r, day_col, due_col, invoice_fk) if r is not None else None)(rows.get(account.get(fk["columns"][0])))

    def _invoice(self, data, world, rng):
        due_days = int(self.params["invoice_due_days"])
        first = world.start - timedelta(days=31)  # the opening bill, issued just before the window
        if self.params.get("financial_timeline") is not None:
            first = _add_month(world.start.replace(day=1), -self.params["financial_timeline"]["history_months"])
        months = _month_starts(first, world.end)
        out = []
        billable = self._billable_subscriptions(data)
        account_key = self.key("billing_account")
        cycle_of = self._bill_cycles(data)
        offers = {o[self.key('offering')]: o for o in data.get(self.table('offering') or '', [])}
        scheduled = defaultdict(list)
        financed_products = set()
        for schedule, plan in self._scheduled_plans(data):
            scheduled[plan[schedule['account']]].append((schedule, plan))
            financed_products.add(plan[schedule['product']])
        for a_index, account in enumerate(data[self.table("billing_account")]):
            cycle_days = self.params["bill_cycle_days"]
            cycle_day = int(rng.choice(cycle_days, "cycle", a_index))
            account_due_days, cycle_preset = due_days, {}
            cycle = cycle_of(account) if cycle_of else None
            if cycle is not None:
                # The schema has bill cycles: bill on the account's cycle day, due after the cycle's terms.
                row, day_col, due_col, invoice_fk = cycle
                if row.get(day_col) is not None:
                    cycle_day = min(28, max(1, int(row[day_col])))
                if due_col and row.get(due_col) is not None:
                    account_due_days = int(row[due_col])
                if invoice_fk:
                    cycle_preset = {invoice_fk[0]: row[invoice_fk[1]]}
            final_done = False
            # An account with no postpaid lines (a spare account, a prepaid-only customer) gets no bills.
            lines = billable.get(account[account_key], []) if billable is not None else None
            previous_issue = None
            for month in months:
                issued = date(month.year, month.month, cycle_day)
                at = datetime.combine(issued, time(2, rng.integer(0, 59, "issue-min", a_index)))
                if issued < first or issued > world.end or account["__start"] > at - timedelta(days=1) or final_done:
                    continue
                final = account["__end"] is not None and account["__end"] < at
                if final:
                    # One final bill on the closing day, then nothing.
                    at, final_done = max(account["__start"], account["__end"]), True
                    issued = at.date()
                # Nothing to bill: every line on this account is prepaid or not yet started.
                # The statement covers the closed period up to the day before the bill (the final
                # bill: up to the closing day); usage and roaming on it come from that period.
                period_start = previous_issue or _add_month(date(month.year, month.month, cycle_day), -1)
                period_start = max(period_start, account["__start"].date())  # not before the account opened
                period_end = issued - timedelta(days=1) if not final else max(period_start, issued)
                usage_period = (period_start, period_end)
                if lines is not None:
                    ordinary = any(_alive(s, at) and (not self.is_one_time(offers.get(s.get(self.col('subscription', 'offering'))))
                                   or s[self.key('subscription')] not in financed_products
                                   and period_start <= s['__start'].date() <= period_end) for s in lines)
                    financing = False
                    from .behaviors import month_after, ts
                    for schedule, plan in scheduled.get(account[account_key], []):
                        start = ts(plan[schedule['start']])
                        dues = [month_after(start, n) for n in range(1, int(plan[schedule['term']]) + 1)]
                        dues = [d for d in dues if plan['__end'] is None or d <= plan['__end']]
                        if plan['__end'] is not None:
                            dues.append(plan['__end'])
                        financing |= any(period_start <= d.date() <= period_end for d in dues)
                    if not ordinary and not financing:
                        continue
                previous_issue = issued + timedelta(days=0 if not final else 1)
                preset = dict(cycle_preset)
                for field, value in (("issued", issued if self._is_date("invoice", "issued") else at),
                                     ("due", issued + timedelta(days=account_due_days)), ("period_start", period_start),
                                     ("period_end", period_end)):
                    if self.col("invoice", field):
                        preset[self.col("invoice", field)] = value
                kind = self._pick(self._allowed("invoice", "type"), ("final", "closing") if final else ("regular", "standard", "monthly", "recurring"))
                if kind is not None:
                    preset[self.col("invoice", "type")] = kind
                out.append(self._skeleton(account, at, None, f"{a_index}.{month:%Y%m}", preset,
                                          period=(period_start, period_end), usage_period=usage_period))
        return out

    def _billable_subscriptions(self, data) -> dict[Any, list[dict[str, Any]]] | None:
        """Postpaid subscriptions by billing account, or None when subscriptions are not bound."""
        if not self.table("subscription") or self.table("subscription") not in data:
            return None
        offering_col = self.col("subscription", "offering")
        offerings = {o[self.key("offering")]: o for o in data.get(self.table("offering") or "", [])}
        out: dict[Any, list[dict[str, Any]]] = {}
        for account_id, subs in self._subscriptions_by_account(data).items():
            out[account_id] = [s for s in subs if not self.is_prepaid(offerings.get(s.get(offering_col)) if offering_col else None)]
        return out

    def _price_configuration(self):
        """Reuse an explicit price-kind map only for the bound offering-rate table."""
        price = (self.params.get('commercial_promotions') or {}).get('price', {})
        if (price.get('table') == self.table('offering_rate') and price.get('kind')
                and price.get('offering') == self.col('offering_rate', 'offering')
                and price.get('amount') == self.col('offering_rate', 'amount')):
            return price
        return None

    def _rates_by_offering(self, data):
        rates = defaultdict(list)
        for row in data.get(self.table('offering_rate') or '', []):
            rates[row.get(self.col('offering_rate', 'offering'))].append(row)
        return rates

    def _catalog_rate_at(self, rates, at, *, one_time=False):
        """Select a mapped kind and public half-open interval, or use legacy selection."""
        price = self._price_configuration()
        if not price:
            live = [row for row in sorted(rates, key=lambda row: row['__start']) if _alive(row, at)]
            return live[-1] if live else None
        from .commercial_promotions import at as instant
        from decimal import Decimal
        import math
        proposal = (self.params.get('commercial_funnel') or {}).get('proposed_deals') or {}
        kind = proposal.get('one_time_value', 'one_time') if one_time else price.get('recurring_value', 'recurring')
        live = [row for row in rates if row.get(price['kind']) == kind
                and instant(row.get(price['start'])) is not None
                and instant(row[price['start']]) <= at
                and (row.get(price['end']) is None or at < instant(row[price['end']]))]
        if not live:
            return None
        latest = max(instant(row[price['start']]) for row in live)
        live = [row for row in live if instant(row[price['start']]) == latest]
        if len(live) != 1:
            raise ValueError('Mapped catalog price is ambiguous for its offering, kind and effective date')
        amount = live[0].get(price['amount'])
        if (type(amount) not in {int, float, Decimal} or not math.isfinite(float(amount))
                or amount < 0 or (not one_time and amount == 0)):
            raise ValueError('Mapped catalog price requires a finite positive recurring or nonnegative one-time amount')
        return live[0]

    def _prices(self, data, at=None, *, rates_of=None) -> dict[Any, float]:
        prices: dict[Any, float] = {}
        tiers = list(self.params["offering_price_tiers"])
        column = self.col("offering", "price")
        for i, offering in enumerate(data.get(self.table("offering") or "", [])):
            prices[offering[self.key("offering")]] = float(offering[column]) if column and offering.get(column) is not None else tiers[i % len(tiers)]
        if self._price_configuration():
            if at is not None:
                rates_of = self._rates_by_offering(data) if rates_of is None else rates_of
                for offering in data.get(self.table('offering') or '', []):
                    key = offering[self.key('offering')]
                    rate = self._catalog_rate_at(rates_of.get(key, []), at, one_time=self.is_one_time(offering))
                    if rate is not None:
                        prices[key] = float(rate[self.col('offering_rate', 'amount')])
        elif self.table("offering_rate") and self.col("offering_rate", "amount"):
            for rate in data.get(self.table("offering_rate"), []):
                prices[rate[self.col("offering_rate", "offering")]] = float(rate[self.col("offering_rate", "amount")])
        return prices

    def _subscriptions_by_account(self, data) -> dict[Any, list[dict[str, Any]]]:
        sub_table, account_table, customer_table = self.table("subscription"), self.table("billing_account"), self.table("customer")
        account_key = self.key("billing_account")
        by_account: dict[Any, list[dict[str, Any]]] = defaultdict(list)
        if not sub_table:
            return by_account
        first_account: dict[int, Any] = {}
        for account in data[account_table]:
            customer = self.owner(data, account, account_table, customer_table) if customer_table else None
            if customer is not None:
                first_account.setdefault(id(customer), account[account_key])
        for sub in data[sub_table]:
            account = self.owner(data, sub, sub_table, account_table)
            if account is not None:
                by_account[account[account_key]].append(sub)
            elif customer_table:
                customer = self.owner(data, sub, sub_table, customer_table)
                if customer is not None and id(customer) in first_account:
                    by_account[first_account[id(customer)]].append(sub)
        return by_account

    def _invoice_line(self, data, world, rng):
        sub_key, line_sub = self.key("subscription"), self.col("invoice_line", "subscription")
        prices, subs_by_account = self._prices(data), self._subscriptions_by_account(data)
        rates_of = self._rates_by_offering(data)
        rate_amount = self.col("offering_rate", "amount")
        offering_rows = {o[self.key('offering')]: o for o in data.get(self.table('offering') or '', [])} if self.table('offering') else {}

        def rate_at(offering, at):
            """The offering's price row in effect at ``at``: the latest one started and not ended."""
            return self._catalog_rate_at(rates_of.get(offering, []), at,
                                         one_time=self.is_one_time(offering_rows.get(offering)))
        offering_of_sub = self.col("subscription", "offering")
        types = self._allowed("invoice_line", "type")
        recurring = self._pick(types, ("recurring", "monthly", "plan", "subscription", "service")) or (types[0] if types else None)
        one_time = self._pick(types, ('one_time', 'one_off', 'upfront')) or recurring
        financed = {p[s['product']] for s, p in self._scheduled_plans(data)}
        tax = self._pick(types, ("tax",))
        extras = [t for t in types if t not in {recurring, tax} and not any(w in str(t).lower() for w in ("discount", "credit", "adjust", "refund"))]
        amount_col, type_col = self.col("invoice_line", "amount"), self.col("invoice_line", "type")
        unit_col, qty_col, line_tax = self.col("invoice_line", "unit_price"), self.col("invoice_line", "quantity"), self.col("invoice_line", "tax")
        tax_rate = float(self.params["tax_rate"])
        current_tax = tax_rate
        active = self._pick(self._allowed("invoice_line", "status"), ("active", "billed", "posted", "final"))
        account_col = self.col("invoice", "account") or self.key("billing_account")
        out = []

        def line(invoice, i_index, suffix, amount, kind, sub, offering=None):
            preset: dict[str, Any] = {}
            if amount_col:
                preset[amount_col] = round(amount, 2)
            if unit_col:
                preset[unit_col] = round(amount, 2)
            if qty_col:
                preset[qty_col] = 1
            if line_tax:
                tax_amount = round(amount * current_tax, 2) if kind != tax else 0.0
                floor = self._column_bound("invoice_line", "tax", "minimum")
                preset[line_tax] = max(float(floor), tax_amount) if floor is not None else tax_amount
            if type_col and kind is not None:
                preset[type_col] = kind
            if line_sub and sub is not None:
                preset[line_sub] = sub[sub_key]
            if self.col("invoice_line", "rate"):
                rate = rate_at(offering, invoice["__start"]) if offering is not None else None
                preset[self.col("invoice_line", "rate")] = rate[self.key("offering_rate")] if rate else None
            if active is not None:
                preset[self.col("invoice_line", "status")] = active
            period = invoice.get("__meta", {}).get("period")
            if period:
                for field, value in zip(("period_start", "period_end"), period):
                    if self.col("invoice_line", field):
                        preset[self.col("invoice_line", field)] = value
            out.append(self._skeleton(invoice, invoice["__start"], None, f"{i_index}.{suffix}", preset))

        discount = self._pick(types, ("discount", "loyalty", "promo", "credit"))
        amount_min = self._column_bound("invoice_line", "amount", "minimum")
        can_discount = discount is not None and (amount_min is None or float(amount_min) < 0)
        usage_daily = self._usage_by_subscription_day(data)
        usage_kind = self._pick(types, ("overage", "usage", "data"))
        # Roaming is a usage charge where the schema has no roaming charge type of its own.
        roaming_kind = self._pick(types, ("roaming", "international")) or usage_kind
        if usage_daily:
            # Usage and roaming charges come from the usage records, not from chance.
            extras = [t for t in extras if t not in {usage_kind, roaming_kind}]
        allowance_col = self.col("offering", "allowance")
        allowance_of = {o[self.key("offering")]: o.get(allowance_col) for o in data.get(self.table("offering") or "", [])} if allowance_col else {}
        sub_table = self.table("subscription")
        offering_rows = {o[self.key("offering")]: o for o in data.get(self.table("offering") or "", [])} if self.table("offering") else {}
        for i_index, invoice in enumerate(data[self.table("invoice")]):
            at = invoice["__start"]
            live = [s for s in subs_by_account.get(invoice.get(account_col), []) if _alive(s, at)
                    and not self.is_prepaid(offering_rows.get(s.get(offering_of_sub)) if offering_of_sub else None)]
            period = invoice.get("__meta", {}).get("usage_period") or invoice.get("__meta", {}).get("period")
            # Sales tax differs by where the customer lives.
            current_tax = tax_rate * self._tax_factor(data, live[0] if live else None, sub_table, rng)
            subtotal = 0.0
            for j, sub in enumerate(live):
                offering = self.offering_at(sub, at, offering_of_sub)
                rate = rate_at(offering, at) if offering is not None else None
                price = float(rate[rate_amount]) if rate is not None and rate_amount and rate.get(rate_amount) is not None else prices.get(offering, 45.0)
                if self.is_one_time(offering_rows.get(offering)):
                    if sub[sub_key] not in financed and period and period[0] <= sub['__start'].date() <= period[1]:
                        line(invoice, i_index, f'purchase{j}', price, one_time, sub, offering)
                        subtotal += price
                    continue
                line(invoice, i_index, f"r{j}", price, recurring, sub, offering)
                planner = getattr(self, 'commercial_promotions', None)
                if planner:
                    planner.register_bill(data, sub, offering, invoice, out[-1], discount)
                subtotal += price
                sub_id = sub[sub_key]
                if can_discount:
                    benefit = planner.discount(data, sub, offering, invoice, period, price) if planner else None
                    if benefit is not None:
                        if benefit > 0:
                            line(invoice, i_index, f"cp{j}", -benefit, discount, sub)
                            out[-1].setdefault('__meta', {})['commercial_discount_expected'] = -benefit
                            subtotal -= benefit
                    else:
                        profile = self.segment_profile(self.customer_of(data, sub, sub_table))
                        new_line = (at - sub["__start"]).days < 120
                        discount_share = float(self.params["promo_discount_share_new_lines"]) if new_line else float(profile["discount_share"])
                        if rng.uniform("discount", sub_id, "new" if new_line else "") < discount_share:
                            low, high = self.params["discount_share_of_price"]
                            share = float(low) + (float(high) - float(low)) * rng.uniform("discount-share", sub_id)
                            line(invoice, i_index, f"d{j}", -round(price * share, 2), discount, sub)
                            subtotal -= round(price * share, 2)
                if usage_daily and period:
                    days = usage_daily.get(sub_id, {})
                    used = [days[d] for d in days if period[0] <= d <= period[1]]
                    data_gb = sum(u[0] for u in used) / 1024
                    cap = allowance_of.get(self.offering_at(sub, datetime.combine(period[1], time(12, 0)), offering_of_sub) if period else offering)
                    if usage_kind is not None and cap is not None and data_gb > float(cap):
                        # Beyond a few billable GB the line is slowed down, not charged.
                        import math
                        scale = float(self.params["overage_billable_gb_max"])
                        billable_gb = scale * (1.0 - math.exp(-(data_gb - float(cap)) / scale))  # smooth, never more than the scale
                        charge = round(min(float(self.params["overage_cap"]), billable_gb * float(self.params["overage_charge_per_gb"])), 2)
                        if charge >= 0.5:
                            line(invoice, i_index, f"o{j}", charge, usage_kind, sub)
                            subtotal += charge
                    roam = sum(u[1] for u in used) / 1024 * float(self.params["roaming_charge_per_gb"]) + \
                        sum(u[2] for u in used) / 60 * float(self.params["roaming_charge_per_minute"])
                    if roaming_kind is not None and roam >= 0.5:
                        line(invoice, i_index, f"m{j}", round(roam, 2), roaming_kind, sub)
                        subtotal += round(roam, 2)
                if extras and rng.uniform("extra-line", i_index, j) < float(self.params["extra_line_probability"]):
                    amount = rng.lognormal(float(self.params["extra_line_median"]), 0.8, "extra-amount", i_index, j)
                    line(invoice, i_index, f"x{j}", amount, rng.choice(extras, "extra-type", i_index, j), sub)
                    subtotal += round(amount, 2)
            if tax is not None and subtotal > 0 and amount_col and not line_tax:
                line(invoice, i_index, "t", subtotal * current_tax, tax, live[0])
        return out

    def _tax_factor(self, data, sub, sub_table, rng) -> float:
        customer = self.customer_of(data, sub, sub_table) if sub is not None else None
        if customer is None:
            return 1.0
        places = ("state", "province", "region", "county", "city")
        table = self.tables[self.table("customer")]
        place = self._place_on_bill(data, sub, sub_table, places)
        if place is None:
            place = self._first_place(customer, self.table("customer"), places)
        if place is None:
            # Through the customer's area or address (SID: home_geographic_area_id -> state_code).
            for fk in table.get("foreign_keys", []):
                parent = self._row(data, fk["references_table"], customer.get(fk["columns"][0])) if len(fk["columns"]) == 1 and fk["references_table"] in data else None
                found = self._first_place(parent, fk["references_table"], places)
                if found is not None:
                    place = found
                    break
        # Each state taxes telecom at its own rate; government bodies are mostly exempt.
        factor = 0.6 + 0.8 * rng.uniform("tax-place", place) if place is not None else 1.0
        segment = str(customer.get(self.col("customer", "segment") or "") or "").lower()
        return factor * (0.15 if "government" in segment else 1.0)

    def _place_on_bill(self, data, sub, sub_table, places) -> Any:
        """The state on the line's billing account's address, where tax is charged (SID:
        product -> billing_account -> billing_address_id -> state_code)."""
        account_table = self.table("billing_account")
        account = self.owner(data, sub, sub_table, account_table) if account_table and account_table != self.table("customer") else None
        if account is None:
            return None
        for fk in self.tables[account_table].get("foreign_keys", []):
            if len(fk["columns"]) != 1 or fk["references_table"] not in data:
                continue
            parent = self._row(data, fk["references_table"], account.get(fk["columns"][0]))
            found = self._first_place(parent, fk["references_table"], places)
            if found is not None:
                return found
        return None

    def _first_place(self, row, table_name, places) -> Any:
        """The row's state (else province, region, county, city): tax is set by the state first."""
        from .generate import _stem
        if row is None:
            return None
        for place in places:
            value = next((row.get(c["name"]) for c in self.tables[table_name]["columns"] if _stem(c["name"]) == place and row.get(c["name"])), None)
            if value is not None:
                return value
        return None

    def _column_bound(self, concept: str, field: str, bound: str):
        column = self.col(concept, field)
        table = self.tables.get(self.table(concept) or "", {"columns": []})
        return next((c.get(bound) for c in table["columns"] if c["name"] == column), None)

    def _usage_by_subscription_day(self, data) -> dict[Any, dict[date, list[float]]]:
        """Per subscription and day: data MB, roaming data MB, roaming voice seconds."""
        table = self.table("usage_event")
        sub_col, time_col = self.col("usage_event", "subscription"), self.col("usage_event", "time")
        if not table or table not in data or not sub_col or not time_col:
            return {}
        volume_col, duration_col = self.col("usage_event", "volume"), self.col("usage_event", "duration")
        roaming_col, type_col = self.col("usage_event", "roaming"), self.col("usage_event", "type")
        to_mb = 1024.0 if volume_col and volume_col.lower().endswith("_gb") else 1.0
        # Without a roaming flag, a category saying the use was abroad or international counts
        # (SID: destination_type 'international').
        abroad = None if roaming_col else next(((c["name"], {v for v in c["allowed_values"] if any(w in str(v).lower() for w in ("roam", "international", "abroad"))})
                                                for c in self.tables[table]["columns"] if c.get("role") == "category" and c.get("allowed_values")
                                                and any(w in str(v).lower() for v in c["allowed_values"] for w in ("roam", "international", "abroad"))), None)
        line_key = self.usage_line_key(data)
        out: dict[Any, dict[date, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0.0]))
        for event in data[table]:
            when = event.get(time_col)
            if when is None:
                continue
            day = when.date() if isinstance(when, datetime) else when
            cell = out[line_key(event)][day]
            mb = float(event.get(volume_col) or 0) * to_mb if volume_col else 0.0
            cell[0] += mb
            if (roaming_col and event.get(roaming_col)) or (abroad and event.get(abroad[0]) in abroad[1]):
                cell[1] += mb
                is_voice = type_col and any(w in str(event.get(type_col)).lower() for w in ("voice", "call"))
                cell[2] += float(event.get(duration_col) or 0) if (duration_col and is_voice) else 0.0
        return out

    def account_of(self, data, customer: dict[str, Any]) -> dict[str, Any] | None:
        """The customer's billing account (the customer itself when bills go to customers)."""
        account_table = self.table("billing_account")
        if account_table == self.table("customer"):
            return customer
        accounts = data.get(account_table, [])
        if not accounts:
            return None
        identity = customer.get(self.key("customer"))
        index = getattr(self, "_accounts_by_customer", {})
        # A lookup can run before accounts or intermediate holders are generated.
        # Missing ownership must be retried when those inputs become available.
        if (getattr(self, "_accounts_by_customer_size", None) != len(accounts)
                or identity not in index):
            index = {}
            direct = _fk_to(self.tables[account_table], self.table("customer"))
            for account in accounts:
                if direct:
                    index.setdefault(account.get(direct), account)
                else:
                    holder = self.customer_of(data, account, account_table)
                    if holder is not None:
                        index.setdefault(holder.get(self.key("customer")), account)
            self._accounts_by_customer = index
            self._accounts_by_customer_size = len(accounts)
        return index.get(identity)

    def payer_profile(self, data, account: dict[str, Any] | None, at: datetime | None = None) -> str | None:
        """A keyed account propensity, optionally conditioned on risk known at ``at``."""
        if account is None:
            return None
        mix = self.params["payer_mix"]
        profiles = sorted(mix)
        customer = self.customer_of(data, account, self.table("billing_account"))
        autopay = float(self.segment_profile(customer)["autopay"])
        shift = {"autopay": autopay, "prompt": 1.0, "late": 1.0 / autopay, "non_payer": 1.0 / autopay}
        risk = self.params.get("payer_risk")
        if risk and customer is not None:
            factors = risk["factors"].get(str(self.risk_of(data, customer, at)), {})
            shift = {p: shift.get(p, 1.0) * float(factors.get(p, 1.0)) for p in profiles}
        account_id = account[self.key("billing_account")]
        return self._rng.choice(profiles, "payer", account_id, weights=[mix[p][0] * shift.get(p, 1.0) for p in profiles])

    def risk_of(self, data, customer: dict[str, Any], at: datetime | None = None) -> Any:
        """Opening assessment, or the latest effective assessment known at ``at`` in ledger mode."""
        risk = self.params["payer_risk"]
        table, column = risk["table"], risk["column"]
        if not data.get(table):
            return None
        if getattr(self, "_risk_index", None) is None:
            # The risk table references a row the customer sits under (its party).
            customer_table = self.table("customer")
            self._risk_fk = next((fk for fk in self.tables[table].get("foreign_keys", []) if len(fk["columns"]) == 1
                                  and self.owner(data, customer, customer_table, fk["references_table"], depth=4) is not None), None)
            self._risk_index = {}
            self._risk_history = defaultdict(list)
            if self._risk_fk:
                # The first assessment: the rating the account was opened on.
                for row in sorted(data[table], key=lambda r: r["__start"], reverse=True):
                    self._risk_index[row.get(self._risk_fk["columns"][0])] = row.get(column)
                    self._risk_history[row.get(self._risk_fk["columns"][0])].append(row)
        if not self._risk_fk:
            return None
        holder = self.owner(data, customer, self.table("customer"), self._risk_fk["references_table"], depth=4)
        if holder is None:
            return None
        identity = holder.get(self._risk_fk["references_columns"][0])
        if self.params.get("financial_timeline") is None or at is None:
            return self._risk_index.get(identity)
        assessed = _by_role(self.tables[table], "event_time")

        def known_at(row):
            value = row.get(assessed) if assessed else None
            return _ts(value) if value is not None else row["__start"]

        effective = [row for row in self._risk_history.get(identity, [])
                     if _alive(row, at) and known_at(row) <= at]
        key = self.tables[table].get("primary_key", [])
        latest = max(effective, key=lambda row: (known_at(row), tuple(str(row.get(k)) for k in key)), default=None)
        return latest.get(column) if latest else None

    def issued_at(self, invoice: dict[str, Any]) -> datetime:
        """When a bill was issued: its issue column, else the start of its row (a bill whose row
        starts at its period start is issued later)."""
        column = self.col("invoice", "issued")
        value = invoice.get(column) if column else None
        if value is None:
            return invoice["__start"]
        return value if isinstance(value, datetime) else datetime.combine(_day(value), time(0, 0))

    def _payment(self, data, world, rng):
        mix = self.params["payer_mix"]
        profiles = sorted(mix)
        account_col = self.col("invoice", "account") or self.key("billing_account")
        accounts = {a[self.key("billing_account")]: a for a in data[self.table("billing_account")]}
        out = []
        methods, channels = self._allowed("payment", "method"), self._allowed("payment", "channel")
        can_fail = self._pick(self._allowed("payment", "status"), ("failed", "declined", "returned", "bounced", "rejected")) is not None
        for i_index, invoice in enumerate(data[self.table("invoice")]):
            account_id = invoice.get(account_col)
            issued = self.issued_at(invoice)
            profile = self.payer_profile(data, accounts.get(account_id), issued) or "prompt"
            _, on_time, on_lo, on_hi, late_lo, late_hi = mix[profile]
            if account_id not in accounts:
                continue
            # A failed attempt (declined card, returned debit) comes a few days before the payment
            # that settles the bill; an account that stops paying only has the failed attempts.
            # Without a status that marks it failed, an attempt would read as a payment: none then.
            fails = can_fail and rng.uniform("pay-fails", i_index) < float(self.params["failed_payment_share"].get(profile, 0.0))
            if profile == "non_payer":
                if fails:
                    tried = datetime.combine(issued.date() + timedelta(days=rng.integer(3, 25, "fail-lag", i_index)),
                                             time(rng.integer(6, 21, "fail-hour", i_index), rng.integer(0, 59, "fail-min", i_index)))
                    if max(issued, invoice["__start"]) <= tried <= world.end_ts:
                        out.append(self._failed_payment(invoice, accounts[account_id], tried, i_index, account_id, profile, methods, channels, rng))
                continue
            on = rng.uniform("on-time", i_index) < on_time
            lag = rng.integer(on_lo, on_hi, "lag", i_index) if on else rng.integer(late_lo, late_hi, "lag", i_index)
            paid = datetime.combine(issued.date() + timedelta(days=lag),
                                    time(rng.integer(6, 21, "pay-hour", i_index), rng.integer(0, 59, "pay-min", i_index)))
            if paid > world.end_ts or paid < max(issued, invoice["__start"]):
                continue
            if fails:
                tried = paid - timedelta(days=rng.integer(1, 5, "fail-before", i_index))
                if tried >= max(issued, invoice["__start"]):
                    out.append(self._failed_payment(invoice, accounts[account_id], tried, i_index, account_id, profile, methods, channels, rng))
            preset = {self.col("payment", "invoice"): invoice[self.key("invoice")]} if self.col("payment", "invoice") else {}
            if self.col("payment", "paid_at"):
                preset[self.col("payment", "paid_at")] = paid
            preset.update(self._payment_way(account_id, profile, i_index, methods, channels, rng))
            posted = self._pick(self._allowed("payment", "status"), ("posted", "completed", "settled", "succeeded", "success", "cleared", "applied"))
            if posted is not None:
                preset[self.col("payment", "status")] = posted
            partial_share = float(self.params["partial_payment_probability"]) * {"autopay": 0.25, "prompt": 0.8, "late": 3.0}.get(profile, 1.0)
            partial = rng.uniform("partial", i_index) < partial_share
            parent = invoice if self.col("payment", "invoice") else accounts[account_id]
            out.append(self._skeleton(parent, paid, None, i_index, preset, invoice=invoice, partial=partial))
        return out

    def _payment_way(self, account_id, profile, i_index, methods, channels, rng) -> dict[str, Any]:
        """Autopay accounts pay by debit, prompt payers by card or online, late payers by hand."""
        preset = {}
        method_words = self.params["payment_method_words"]
        for field, values in (("method", methods), ("channel", channels)):
            if values and self.col("payment", field):
                words = method_words.get(profile, [])
                # A third of accounts pay some other way than their group usually does (a late payer
                # by card, a prompt payer by check), so a method alone does not mark a late payer.
                if profile in ("prompt", "late") and rng.uniform("method-other", account_id, field) < 0.35:
                    words = method_words.get("late" if profile == "prompt" else "prompt", words)
                pool = [v for w in words for v in values if w in str(v).lower()]
                pool = list(dict.fromkeys(pool)) or values
                habit = rng.uniform("method-habit", account_id, field) < 0.9  # most accounts keep their way of paying
                key = (account_id, field) if habit else (i_index, field)
                preset[self.col("payment", field)] = rng.choice(pool, "payment-method", *key, weights=[1.0 / (k + 1) for k in range(len(pool))])
        method_channels = self.params.get('payment_method_channels')
        if method_channels is not None:
            method = preset[self.col('payment', 'method')]
            channel = self.col('payment', 'channel')
            compatible = method_channels[method]
            if preset[channel] not in compatible:
                preset[channel] = rng.choice(compatible, 'payment-channel', account_id, method)
        return preset

    def _failed_payment(self, invoice, account, tried, i_index, account_id, profile, methods, channels, rng) -> dict[str, Any]:
        """A payment attempt that did not go through: it pays nothing and settles no bill."""
        preset = {self.col("payment", "invoice"): invoice[self.key("invoice")]} if self.col("payment", "invoice") else {}
        if self.col("payment", "paid_at"):
            preset[self.col("payment", "paid_at")] = tried
        preset.update(self._payment_way(account_id, "autopay" if profile == "non_payer" else profile, i_index, methods, channels, rng))
        failed = self._pick(self._allowed("payment", "status"), ("failed", "declined", "returned", "bounced", "rejected"))
        if failed is not None:
            preset[self.col("payment", "status")] = failed
        parent = invoice if self.col("payment", "invoice") else account
        return self._skeleton(parent, tried, None, f"{i_index}.failed", preset, invoice=invoice, failed=True)

    def _payment_allocation(self, data, world, rng):
        out = []
        for p_index, payment in enumerate(data[self.table("payment")]):
            invoice = payment.get("__meta", {}).get("invoice")
            if invoice is not None and not payment["__meta"].get("failed"):
                preset = {self.col("payment_allocation", "invoice"): invoice[self.key("invoice")]}
                out.append(self._skeleton(payment, payment["__start"], None, p_index, preset))
        return out

    def _usage_event(self, data, world, rng):
        types = self._allowed("usage_event", "type") or [None]
        rates = self.params["usage_events_per_day"]
        type_col, time_col = self.col("usage_event", "type"), self.col("usage_event", "time")
        days = (world.end - world.start).days + 1
        out = []
        # A daily table (key = line + day) gets one row per line per day with the day's totals.
        daily = period_column(self.tables[self.table("usage_event")]) == time_col and time_col is not None
        roaming_col = self.col("usage_event", "roaming")
        cells = self._cell_plan(data, world, rng)
        offering_col = self.col("subscription", "offering")
        offerings = {o[self.key("offering")]: o for o in data.get(self.table("offering") or "", [])} if self.table("offering") else {}
        # Usage bound through a table in between hangs from that row (the line's customer-facing service).
        through_fk = self._through_fk("usage_event")
        held_by: dict[Any, list[dict[str, Any]]] = defaultdict(list)
        if through_fk is not None:
            for row in data.get(self.through("usage_event"), []):
                held_by[row.get(through_fk["columns"][0])].append(row)
        line_filter = self.params.get("usage_lines") or None
        filter_table, _, filter_column = str((line_filter or {}).get("by", "")).rpartition(".")
        filter_values = {str(v) for v in (line_filter or {}).get("values", [])}
        for s_index, sub in enumerate(data[self.table("subscription")]):
            if line_filter and filter_table in data:
                related = self.owner(data, sub, self.table("subscription"), filter_table)
                if related is None or str(related.get(filter_column)) not in filter_values:
                    continue  # not a line with usage of this kind (a device, a home internet product)
            holder = sub
            if through_fk is not None:
                rows = held_by.get(sub.get(through_fk["references_columns"][0]))
                if not rows:
                    continue
                holder = rows[0]
            prepaid = self.is_prepaid(offerings.get(sub.get(offering_col)) if offering_col else None)
            dormant = float(self.params["dormant_line_share"]) * (float(self.params["prepaid_dormancy_multiplier"]) if prepaid else 1.0)
            if rng.uniform("dormant", s_index) < dormant:
                continue  # some lines are never used: spare SIMs, tablets in drawers, unused prepaid
            homes = cells.home_cells(sub, s_index, prepaid) if cells else None
            if cells:
                # A few lines are on the move all day (drivers, field staff): many more cells.
                cells.mobile = rng.uniform("mobile-line", s_index) < float(self.params["mobile_line_share"])
            heavy = sub.get("__meta", {}).get("heavy") or rng.lognormal(1.0, 0.6, "usage-user", s_index)
            suspended_at = sub.get("__meta", {}).get("suspended")
            room = self._bundle_room(sub, prepaid, offerings, offering_col)
            # A few lines travel: every event on the trip's days is roaming.
            trip = None
            customer = self.customer_of(data, sub, self.table("subscription"))
            travel = float(self.params["roaming_by_segment"].get(self._segment_kind(self.segment_profile(customer)), 1.0))
            if roaming_col and rng.uniform("traveller", s_index) < float(self.params["roaming_traveller_share"]) * travel:
                first = rng.integer(0, max(0, days - 3), "trip-start", s_index)
                trip = (first, first + rng.integer(3, 12, "trip-length", s_index))
            for d in range(-world.lookback_days(self.table('usage_event')), days):
                day = datetime.combine(world.start + timedelta(days=d), time(0, 0))
                if not _alive(sub, day + timedelta(hours=23, minutes=59)) and not _alive(sub, day):
                    continue
                totals: dict[str, float] = {}
                for kind in types:
                    mean = float(rates.get(str(kind), rates.get("data", 1.0) if kind is None else 1.0)) * heavy * (1.12 if day.weekday() >= 5 else 1.0)
                    count = int(rng.lognormal(mean, 0.5, "usage-n", s_index, d, kind)) if mean >= 1 else int(rng.uniform("usage-has", s_index, d, kind) < mean)
                    for k in range(count):
                        hour = rng.choice(list(range(24)), "usage-hour", s_index, d, kind, k, weights=HOURLY_USAGE)
                        at = day + timedelta(hours=hour, minutes=rng.integer(0, 59, "usage-min", s_index, d, kind, k),
                                             seconds=rng.integer(0, 59, "usage-s", s_index, d, kind, k))
                        if not _alive(sub, at) or (suspended_at and at >= suspended_at):
                            continue
                        # Lines about to be cancelled are used less in their last weeks.
                        if sub["__end"] is not None and (sub["__end"] - at).days < 30 and rng.uniform("fading", s_index, d, kind, k) < 0.55:
                            continue
                        preset = {type_col: kind} if type_col and kind is not None else {}
                        if time_col:
                            preset[time_col] = at
                        preset.update(self._usage_amounts("data" if kind is None else str(kind), rng, s_index, d, kind, k))
                        if daily:
                            if not room(preset, at):
                                continue
                            for field in ("volume", "duration"):
                                column = self.col("usage_event", field)
                                if column and preset.get(column) is not None:
                                    totals[column] = totals.get(column, 0.0) + float(preset[column])
                            continue
                        if roaming_col:
                            preset[roaming_col] = bool(trip and trip[0] <= d <= trip[1])
                        if homes:
                            preset[cells.column] = cells.pick(homes, s_index, d, kind, k, at)
                            # Sessions on the newest technology carry more data.
                            volume_col = self.col("usage_event", "volume")
                            if cells.newest and volume_col and preset.get(volume_col) and cells.tech_of.get(preset[cells.column]) == cells.newest:
                                preset[volume_col] = preset[volume_col] * float(self.params["newest_technology_volume_multiplier"])
                            # Failed calls and signalling-only sessions record zero, more often on a degraded cell.
                            zero_share = float(self.params["zero_usage_share"]) * (5.0 if cells.is_degraded(preset[cells.column], at) else 1.0)
                            if kind is not None and str(kind) != "sms" and rng.uniform("zero-usage", s_index, d, kind, k) < zero_share:
                                for field in ("duration", "volume"):
                                    column = self.col("usage_event", field)
                                    if column and preset.get(column) is not None:
                                        preset[column] = 0
                        if not room(preset, at):
                            continue
                        out.append(self._skeleton(holder, at, None, f"{s_index}.{d}.{kind}.{k}", preset))
                if daily:
                    if totals:
                        at = max(day, sub["__start"])
                        out.append(self._skeleton(holder, at, None, f"{s_index}.{d}", {time_col: at.date(), **totals}))
                    continue
                # Visitors on a cell's event day (a match, a concert) add a burst of data sessions.
                if homes and str(types[0]) is not None:
                    for cell_key in cells.events_on(world.start + timedelta(days=d)):
                        # Visitors come from the cell's region, on phones that can use the cell.
                        if cell_key not in cells.usable_keys:
                            continue
                        if heavy >= 0.5 and rng.uniform("visitor", s_index, d, cell_key) < float(self.params["cell_event_visitor_share"]) and _alive(sub, day + timedelta(hours=19)):
                            for k in range(rng.integer(4, 10, "visitor-n", s_index, d)):
                                at = day + timedelta(hours=rng.integer(17, 22, "visitor-h", s_index, d, k), minutes=rng.integer(0, 59, "visitor-m", s_index, d, k))
                                kind = next((t for t in types if t is not None and "data" in str(t).lower()), types[0])
                                preset = {type_col: kind} if type_col and kind is not None else {}
                                if time_col:
                                    preset[time_col] = at
                                preset.update(self._usage_amounts(str(kind), rng, s_index, d, "visit", k))
                                if roaming_col:
                                    preset[roaming_col] = False
                                preset[cells.column] = cell_key
                                if room(preset, at):
                                    out.append(self._skeleton(holder, at, None, f"{s_index}.{d}.visit.{cell_key}.{k}", preset))
        return out

    def _bundle_room(self, sub, prepaid, offerings, offering_col):
        """A check for each data session of a line: False once a prepaid line has used its plan's
        allowance in that calendar month (``prepaid_data_stops_at_allowance``)."""
        allowance_col, volume_col = self.col("offering", "allowance"), self.col("usage_event", "volume")
        if not (prepaid and allowance_col and volume_col and self.params["prepaid_data_stops_at_allowance"]):
            return lambda preset, at: True
        to_mb = 1024.0 if volume_col.lower().endswith("_gb") else 1.0
        used: dict[tuple[int, int], float] = defaultdict(float)

        def room(preset, at):
            volume = preset.get(volume_col)
            if not volume:
                return True
            plan = offerings.get(self.offering_at(sub, at, offering_col))
            cap = plan.get(allowance_col) if plan else None
            if cap is None:
                return True
            month = (at.year, at.month)
            if used[month] + float(volume) * to_mb > float(cap) * 1024.0:
                return False
            used[month] += float(volume) * to_mb
            return True
        return room

    def _cell_plan(self, data, world, rng):
        column = self.col("usage_event", "element")
        if not column:
            return None
        fk = next(fk for fk in self.tables[self.table("usage_event")]["foreign_keys"] if fk["columns"] == [column])
        rows = [r for r in data.get(fk["references_table"], []) if r["__end"] is None]
        if not rows:
            return None
        return _CellPlan(self, data, world, rng, rows, fk["references_table"], fk["references_columns"][0], column)

    def _usage_amounts(self, kind: str, rng, *key) -> dict[str, Any]:
        """Voice has a duration, data has a volume and a session length, messages have neither."""
        duration_col, volume_col = self.col("usage_event", "duration"), self.col("usage_event", "volume")
        kind = kind.lower()
        is_voice = any(w in kind for w in ("voice", "call", "minute"))
        is_data = any(w in kind for w in ("data", "internet", "session", "broadband"))
        values: dict[str, Any] = {}
        # A measure that does not apply (data volume of a call) is empty, as in real records,
        # unless the column requires a value.
        def missing(field):
            return None if self._column_nullable("usage_event", field) else 0
        if duration_col:
            seconds = rng.lognormal(95.0, 1.0, "dur", *key) if is_voice else rng.lognormal(600.0, 1.2, "dur", *key) if is_data else None
            values[duration_col] = max(1, int(seconds)) if seconds else missing("duration")
        if volume_col:
            mb = rng.lognormal(float(self.params["data_session_mb"]), 1.4, "mb", *key) if is_data else None
            values[volume_col] = (mb / 1024 if volume_col.lower().endswith("_gb") else mb) if mb is not None else missing("volume")
        # Long tails stay inside the column's limits (a session of at most a day).
        for field in ("duration", "volume"):
            column, top = self.col("usage_event", field), self._column_bound("usage_event", field, "maximum")
            if column and top is not None and values.get(column) is not None and values[column] > top:
                values[column] = type(values[column])(top)
        return values

    def _column_nullable(self, concept: str, field: str) -> bool:
        column = self.col(concept, field)
        table = self.tables.get(self.table(concept) or "", {"columns": []})
        return next((c.get("nullable", True) for c in table["columns"] if c["name"] == column), True)

    def _outage(self, data, world, rng):
        days = (world.end - world.start).days + 1
        rate = float(self.params["outages_per_element_month"]) * days / 30.4
        out = []
        for e_index, element in enumerate(data[self.table("network_element")]):
            expected = rate * rng.lognormal(1.0, 0.8, "fragile", e_index)  # some elements fail far more often
            n = int(expected) + int(rng.uniform("outage-extra", e_index) < expected - int(expected))
            for k in range(n):
                start = world.start_ts + timedelta(minutes=rng.integer(0, days * 1440 - 1, "outage-start", e_index, k))
                if not _alive(element, start):
                    continue
                end = start + timedelta(hours=max(0.25, rng.lognormal(float(self.params["outage_hours_median"]), 0.9, "outage-hours", e_index, k)))
                end = end if end <= world.end_ts else None
                preset = {}
                if self.col("outage", "start"):
                    preset[self.col("outage", "start")] = start
                if self.col("outage", "end"):
                    preset[self.col("outage", "end")] = end
                if self.col("outage", "resolved"):
                    preset[self.col("outage", "resolved")] = end + timedelta(minutes=rng.integer(5, 90, "resolve", e_index, k)) if end else None
                    if preset[self.col("outage", "resolved")] and preset[self.col("outage", "resolved")] > world.end_ts:
                        preset[self.col("outage", "resolved")] = None
                if self.col("outage", "duration"):
                    preset[self.col("outage", "duration")] = int((end - start).total_seconds() // 60) if end else None
                out.append(self._skeleton(element, start, end, f"{e_index}.{k}", preset,
                                          end_columns=[c for c in (self.col("outage", "end"),) if c]))
        return out

    def _ticket(self, data, world, rng):
        days = (world.end - world.start).days + 1
        daily = float(self.params["tickets_per_customer_month"]) / 30.4
        lift = float(self.params["outage_ticket_multiplier"])
        customer_table, element_table, outage_table = self.table("customer"), self.table("network_element"), self.table("outage")
        outage_days: dict[Any, set[date]] = defaultdict(set)
        if outage_table and element_table:
            element_col = self.col("outage", "element")
            for o in data.get(outage_table, []):
                day = o["__start"].date()
                while day <= (o["__end"] or o["__start"]).date():
                    outage_days[o.get(element_col)].add(day)
                    day += timedelta(days=1)
        reasons = self._reason_values(data)
        network_words = ("outage", "network", "coverage", "technical", "no_service", "connectivity", "signal", "repair", "service_issue")
        leaving_words = ("billing", "bill", "plan", "cancel", "disconnect", "retention", "price", "complaint", "account", "payment")
        network_reasons = [r for r in reasons if any(w in str(r).lower() for w in network_words)]
        leaving_reasons = [r for r in reasons if any(w in str(r).lower() for w in leaving_words) and r not in network_reasons]
        other_reasons = [r for r in reasons if r not in network_reasons] or reasons
        lead_days = int(self.params["contacts_before_churn_days"])
        lead = float(self.params["contacts_before_churn_multiplier"])
        billing_reasons = [r for r in reasons if any(w in str(r).lower() for w in ("billing", "bill", "payment", "charge"))]
        late_lift = float(self.params["late_payer_billing_contact_multiplier"])
        channels = self._allowed("ticket", "channel")
        resolution = self.params["resolution_hours"]
        channel_speed = self.params["channel_resolution_multiplier"]
        out = []
        jumps = self._bill_jumps(data)
        new_lines = self._new_line_days(data)
        over_days, roam_days = self._usage_signals(data)
        older_share = self._older_technology_share(data)
        line_ends = self._line_ends(data, world)
        sub_fk = next((fk["columns"][0] for fk in self.tables[self.table("ticket")].get("foreign_keys", [])
                       if self.table("subscription") and fk["references_table"] == self.table("subscription") and len(fk["columns"]) == 1), None)
        mean_older = sum(older_share.values()) / len(older_share) if older_share else None
        coverage_exponent = float(self.params["older_technology_coverage_exponent"])
        plan_reasons = [r for r in reasons if any(w in str(r).lower() for w in ("plan", "upgrade", "tariff"))]
        for c_index, customer in enumerate(data[customer_table]):
            late_payer = self.payer_profile(data, self.account_of(data, customer)) in {"late", "non_payer"}
            # Some customers call far more than others.
            propensity = rng.lognormal(1.0, float(self.params["contact_propensity_spread"]), "contact-propensity", c_index) / 1.65
            account = self.account_of(data, customer)
            jump_days = jumps.get(account[self.key("billing_account")]) if account is not None else None
            starts = new_lines.get(customer[self.key("customer")], [])
            # Many plan changes start with a call about the plan.
            changes = [c.date() for c in self._plan_changes.get(c_index, [])]
            for n_change, change_day in enumerate(changes):
                if plan_reasons and rng.uniform("pc-contact", c_index, n_change) < float(self.params["plan_change_contact_share"]):
                    opened = datetime.combine(change_day - timedelta(days=rng.integer(1, 10, "pc-lead", c_index, n_change)),
                                              time(rng.integer(9, 19, "pc-h", c_index, n_change), rng.integer(0, 59, "pc-m", c_index, n_change)))
                    if opened >= world.start_ts and _alive(customer, opened):
                        preset = {}
                        if self.col("ticket", "opened"):
                            preset[self.col("ticket", "opened")] = opened
                        resolved = opened + timedelta(hours=max(0.2, rng.lognormal(3.0, 1.0, "pc-res", c_index, n_change)))
                        if self.col("ticket", "resolved"):
                            preset[self.col("ticket", "resolved")] = resolved if resolved <= world.end_ts else None
                        preset[self.col("ticket", "reason")] = rng.choice(plan_reasons, "pc-reason", c_index, n_change)
                        if channels:
                            preset[self.col("ticket", "channel")] = rng.choice(channels, "pc-channel", c_index, n_change)
                        out.append(self._skeleton(customer, opened, resolved if resolved <= world.end_ts else None, f"{c_index}.pc{n_change}", preset,
                                                  end_columns=[c for c in (self.col("ticket", "resolved"),) if c]))
            over = over_days.get(customer[self.key("customer")], set())
            roamed = roam_days.get(customer[self.key("customer")], set())
            element = self.element_of(data, customer, customer_table) if element_table else None
            down = outage_days.get(element[self.key("network_element")], set()) if element is not None else set()
            # Customers who are mostly on older-technology cells (rural areas, older phones) raise
            # more network contacts.
            older = older_share.get(customer[self.key("customer")])
            network_share = 0.15 if older is None or not mean_older else min(0.6, 0.15 * (older / mean_older) ** coverage_exponent)
            # Most line cancellations start with a contact about the line, a few days before.
            for n_end, (end_day, line) in enumerate(line_ends.get(customer[self.key("customer")], [])):
                if not leaving_reasons or rng.uniform("cancel-contact", c_index, n_end) >= float(self.params["line_cancel_contact_share"]):
                    continue
                opened = datetime.combine(end_day - timedelta(days=rng.integer(1, 14, "cancel-lead", c_index, n_end)),
                                          time(rng.integer(9, 19, "cancel-h", c_index, n_end), rng.integer(0, 59, "cancel-m", c_index, n_end)))
                if opened < world.start_ts or opened < line["__start"] or not _alive(customer, opened):
                    continue
                resolved = opened + timedelta(hours=max(0.2, rng.lognormal(2.0, 1.0, "cancel-res", c_index, n_end)))
                preset = {self.col("ticket", "reason"): rng.choice(leaving_reasons, "cancel-reason", c_index, n_end)}
                if self.col("ticket", "opened"):
                    preset[self.col("ticket", "opened")] = opened
                if self.col("ticket", "resolved"):
                    preset[self.col("ticket", "resolved")] = resolved if resolved <= world.end_ts else None
                if channels:
                    preset[self.col("ticket", "channel")] = rng.choice(channels, "cancel-channel", c_index, n_end)
                if sub_fk:
                    preset[sub_fk] = line[self.key("subscription")]  # the contact is about the line being cancelled
                out.append(self._skeleton(customer, opened, resolved if resolved <= world.end_ts else None, f"{c_index}.cancel{n_end}", preset,
                                          end_columns=[c for c in (self.col("ticket", "resolved"),) if c]))
            for d in range(days):
                day = world.start + timedelta(days=d)
                # Customers about to leave call more, mostly about bills, plans and cancelling.
                leaving = customer["__end"] is not None and 0 <= (customer["__end"].date() - day).days <= lead_days
                bill_shock = bool(jump_days) and any(0 <= (day - j).days <= 14 for j in jump_days)
                onboarding = any(0 <= (day - s0).days <= 30 for s0 in starts)
                over_allowance = any(0 <= (day - o).days <= 20 for o in over)  # after an overage bill
                after_trip = any(0 <= (day - t).days <= 14 for t in roamed)
                rate = daily * propensity * (lift if day in down else 1.0) * (lead if leaving else 1.0) * (late_lift if late_payer else 1.0) \
                    * (float(self.params["bill_jump_contact_multiplier"]) if bill_shock else 1.0) \
                    * (float(self.params["new_line_contact_multiplier"]) if onboarding else 1.0) * (0.45 if day.weekday() >= 5 else 1.0) \
                    * (float(self.params["overage_plan_contact_multiplier"]) if over_allowance else 1.0) \
                    * (float(self.params["roaming_contact_multiplier"]) if after_trip else 1.0)
                if rng.uniform("ticket", c_index, d) >= rate:
                    continue
                opened = datetime.combine(day, time(rng.choice(list(range(7, 22)), "t-hour", c_index, d, weights=CARE_HOURS),
                                                    rng.integer(0, 59, "t-min", c_index, d), rng.integer(0, 59, "t-s", c_index, d)))
                if not _alive(customer, opened):
                    continue
                channel = rng.choice(channels, "t-channel", c_index, d, weights=[1.0 / (i + 1) ** 0.5 for i in range(len(channels))]) if channels else None
                complex_share = float(resolution["complex_share_outage"] if day in down else resolution["complex_share"])
                median, spread = resolution["complex" if rng.uniform("t-complex", c_index, d) < complex_share else "quick"]
                speed = next((float(m) for w, m in channel_speed.items() if channel is not None and w in str(channel).lower()), 1.0)
                hours = rng.lognormal(float(median) * speed, float(spread), "t-res", c_index, d)
                resolved = opened + timedelta(hours=max(0.1, hours))
                if resolved > world.end_ts:
                    resolved = None  # still open at the snapshot
                preset = {}
                if self.col("ticket", "opened"):
                    preset[self.col("ticket", "opened")] = opened
                if self.col("ticket", "resolved"):
                    preset[self.col("ticket", "resolved")] = resolved
                if channel is not None:
                    preset[self.col("ticket", "channel")] = channel
                if reasons:
                    # During an outage most contacts are about the network; otherwise few are.
                    pool = network_reasons if network_reasons and rng.uniform("t-net", c_index, d) < (0.8 if day in down else network_share) else other_reasons
                    if leaving and leaving_reasons and rng.uniform("t-leaving", c_index, d) < 0.6:
                        pool = leaving_reasons
                    elif (late_payer or bill_shock) and billing_reasons and rng.uniform("t-late", c_index, d) < 0.6:
                        pool = billing_reasons
                    elif over_allowance and plan_reasons and rng.uniform("t-over", c_index, d) < 0.6:
                        pool = plan_reasons
                    elif after_trip and billing_reasons and rng.uniform("t-trip", c_index, d) < 0.5:
                        pool = billing_reasons
                    elif onboarding and rng.uniform("t-new", c_index, d) < 0.6:
                        new_words = ("plan", "device", "activation", "setup", "install", "sim", "port")
                        pool = [r for r in reasons if any(w in str(r).lower() for w in new_words)] or pool
                    preset[self.col("ticket", "reason")] = rng.choice(pool, "t-reason", c_index, d, weights=[1.0 / (i + 1) ** 0.6 for i in range(len(pool))])
                    # A network fault often needs work in the field; a billing question rarely does.
                    reason = preset[self.col("ticket", "reason")]
                    kind = "network" if reason in network_reasons else "billing" if reason in billing_reasons else None
                    if kind and day not in down and f"complex_share_{kind}" in resolution:
                        median, spread = resolution["complex" if rng.uniform("t-complex", c_index, d) < float(resolution[f"complex_share_{kind}"]) else "quick"]
                        resolved = opened + timedelta(hours=max(0.1, rng.lognormal(float(median) * speed, float(spread), "t-res", c_index, d)))
                        resolved = resolved if resolved <= world.end_ts else None
                        if self.col("ticket", "resolved"):
                            preset[self.col("ticket", "resolved")] = resolved
                out.append(self._skeleton(customer, opened, resolved, f"{c_index}.{d}", preset, during_outage=day in down,
                                          end_columns=[c for c in (self.col("ticket", "resolved"),) if c]))
        return out

    def _bill_jumps(self, data) -> dict[Any, list[date]]:
        """Bill dates where an account's bill rose more than 30% over its previous bill."""
        line_table, inv_table = self.table("invoice_line"), self.table("invoice")
        amount, invoice_col = self.col("invoice_line", "amount"), self.col("invoice_line", "invoice")
        if not line_table or line_table not in data or not amount or not invoice_col:
            return {}
        totals: dict[Any, float] = defaultdict(float)
        for line in data[line_table]:
            totals[line.get(invoice_col)] += float(line.get(amount) or 0)
        account_col = self.col("invoice", "account") or self.key("billing_account")
        by_account: dict[Any, list[tuple[datetime, float]]] = defaultdict(list)
        for invoice in data[inv_table]:
            by_account[invoice.get(account_col)].append((self.issued_at(invoice), totals.get(invoice[self.key("invoice")], 0.0)))
        out: dict[Any, list[date]] = {}
        for account, bills in by_account.items():
            bills.sort()
            out[account] = [b[0].date() for a, b in zip(bills, bills[1:]) if a[1] > 0 and b[1] > 1.3 * a[1]]
        return out

    def _usage_signals(self, data) -> tuple[dict[Any, set[date]], dict[Any, set[date]]]:
        """Per customer: dates of bills with an overage line, and days with roaming usage."""
        over: dict[Any, set[date]] = defaultdict(set)
        roam: dict[Any, set[date]] = defaultdict(set)
        if self.roaming_trips is not None:
            for customer, days in self.roaming_trips.exposure(data).items():
                roam[customer].update(days)
        sub_table = self.table("subscription")
        sub_customer = self.col("subscription", "customer")
        if not sub_table or sub_table not in data or not sub_customer:
            return over, roam
        customer_of_sub = {s[self.key("subscription")]: s.get(sub_customer) for s in data[sub_table]}
        line_table, line_sub, line_type = self.table("invoice_line"), self.col("invoice_line", "subscription"), self.col("invoice_line", "type")
        if line_table in data and line_sub and line_type:
            usage_kind = self._pick(self._allowed("invoice_line", "type"), ("overage", "usage", "data"))
            invoices = {i[self.key("invoice")]: i for i in data[self.table("invoice")]}
            for line in data[line_table]:
                if line.get(line_type) == usage_kind:
                    invoice = invoices.get(line.get(self.col("invoice_line", "invoice")))
                    if invoice is not None:
                        over[customer_of_sub.get(line.get(line_sub))].add(self.issued_at(invoice).date())
        usage_table, roam_col, time_col = self.table("usage_event"), self.col("usage_event", "roaming"), self.col("usage_event", "time")
        if usage_table in data and roam_col and time_col:
            line_key = self.usage_line_key(data)
            for event in data[usage_table]:
                if event.get(roam_col):
                    roam[customer_of_sub.get(line_key(event))].add(event[time_col].date())
        return over, roam

    def _line_ends(self, data, world) -> dict[Any, list[tuple[date, dict[str, Any]]]]:
        """Per customer: (day, line) for each subscription that ends inside the window."""
        table, col = self.table("subscription"), self.col("subscription", "customer")
        out: dict[Any, list[tuple[date, dict[str, Any]]]] = defaultdict(list)
        if table and col and table in data:
            for sub in data[table]:
                if sub["__end"] is not None and world.start_ts <= sub["__end"] <= world.end_ts:
                    out[sub.get(col)].append((sub["__end"].date(), sub))
        return out

    def _older_technology_share(self, data) -> dict[Any, float]:
        """Per customer: the share of usage records on cells that do not carry the newest technology."""
        usage_table, element_col = self.table("usage_event"), self.col("usage_event", "element")
        sub_table, sub_customer = self.table("subscription"), self.col("subscription", "customer")
        if not usage_table or usage_table not in data or not element_col or not sub_table or not sub_customer:
            return {}
        fk = next((f for f in self.tables[usage_table].get("foreign_keys", []) if f["columns"] == [element_col]), None)
        if fk is None or fk["references_table"] not in data:
            return {}
        cells = self.tables[fk["references_table"]]
        tech_col = next((c for c in cells["columns"] if c.get("role") == "category" and c.get("allowed_values")
                         and any(w in c["name"].lower() for w in ("technology", "tech", "rat", "generation"))), None)
        if tech_col is None or len(tech_col["allowed_values"]) < 2:
            return {}
        newest = sorted(str(v) for v in tech_col["allowed_values"])[-1]
        is_older = {r[fk["references_columns"][0]]: str(r.get(tech_col["name"])) != newest for r in data[fk["references_table"]]}
        customer_of_sub = {s[self.key("subscription")]: s.get(sub_customer) for s in data[sub_table]}
        line_key = self.usage_line_key(data)
        older: dict[Any, int] = defaultdict(int)
        total: dict[Any, int] = defaultdict(int)
        for event in data[usage_table]:
            cell = event.get(element_col)
            if cell is None:
                continue
            customer = customer_of_sub.get(line_key(event))
            total[customer] += 1
            older[customer] += is_older.get(cell, False)
        return {c: older[c] / n for c, n in total.items() if n}

    def _new_line_days(self, data) -> dict[Any, list[date]]:
        table, col = self.table("subscription"), self.col("subscription", "customer")
        out: dict[Any, list[date]] = defaultdict(list)
        if table and col and table in data:
            for sub in data[table]:
                out[sub.get(col)].append(sub["__start"].date())
        return out

    def _reason_values(self, data) -> list[Any]:
        """A ticket's reason: allowed values, or the keys of the code table it references."""
        name, column = self.table("ticket"), self.col("ticket", "reason")
        if not name or not column:
            return []
        for fk in self.tables[name].get("foreign_keys", []):
            if fk["columns"] == [column]:
                return [r[fk["references_columns"][0]] for r in data.get(fk["references_table"], []) if r["__end"] is None]
        return self._allowed("ticket", "reason")

    # ------------------------------------------------------------------ cross-table facts

    def post(self, data, rng) -> None:
        """Invoice totals are the sum of their lines; payments pay them; statuses follow."""
        from .effects import apply_matches, apply_scales
        apply_matches(self, data, rng)
        self._conditional_nulls(data, data)
        self._post_body(data, rng)
        self._collections_follow_unpaid(data, rng)
        apply_scales(self, data)

    COLLECTION_STAGES = ((45, ("reminder", "notice", "dunning")), (75, ("soft", "restrict")), (105, ("hard", "suspend", "barred")),
                         (10**6, ("agency", "external", "debt")))

    def _collection_value(self, values, words):
        """Try specific lifecycle terms before shared words such as suspend."""
        opposite = "soft" if "hard" in words else "hard" if "soft" in words else None
        values = [value for value in values if opposite is None or opposite not in str(value).lower()]
        return next((value for word in words
                     if (value := self._pick(values, (word,))) is not None), None)

    def _payment_ledger(self, data):
        """Successful, allocated cash by invoice, retaining each payment's posting time."""
        invoice_key = self.key("invoice")
        amount_col, invoice_col = self.col("payment", "amount"), self.col("payment", "invoice")
        payment_key, status_col = self.key("payment"), self.col("payment", "status")
        paid_at = self.col("payment", "paid_at")
        allocations = defaultdict(list)
        alloc_table = self.table("payment_allocation")
        alloc_payment, alloc_invoice = self.col("payment_allocation", "payment"), self.col("payment_allocation", "invoice")
        alloc_amount = self.col("payment_allocation", "amount")
        if alloc_payment and alloc_invoice and alloc_amount:
            for row in data.get(alloc_table, []):
                allocations[row.get(alloc_payment)].append((row.get(alloc_invoice), row.get(alloc_amount)))
        ledger = defaultdict(list)
        for payment in data.get(self.table("payment"), []):
            meta = payment.get("__meta", {})
            state = str(payment.get(status_col) or "").lower()
            if meta.get("failed") or any(word in state for word in (
                    "fail", "declin", "return", "bounc", "reject", "revers", "cancel",
                    "pending", "scheduled", "processing", "initiated", "authoriz", "authoris")):
                continue
            at = payment.get(paid_at) if paid_at else None
            if not isinstance(at, datetime):
                at = payment.get("__start") or (datetime.combine(at, time()) if at else None)
            if at is None:
                continue
            allocated = allocations.get(payment.get(payment_key))
            if allocated:
                entries = allocated
            else:
                identity = meta.get("invoice", {}).get(invoice_key)
                if identity is None:
                    identity = payment.get(invoice_col)
                entries = [(identity, payment.get(amount_col))]
            for identity, amount in entries:
                if identity is not None and amount is not None and float(amount) > 0:
                    ledger[identity].append((at, int(round(float(amount) * 100))))
        return ledger

    def _opening_balances(self, data, totals):
        """Debt on earlier statements when each new statement was issued, in integer cents.

        Unallocated credit is not silently applied to another invoice. Payments
        posted after an issue date cannot reduce that statement's opening debt.
        """
        ledger = self._payment_ledger(data)
        history = {}
        for identity, entries in ledger.items():
            entries = sorted(entries)
            dates, cumulative, paid = [], [], 0
            for at, amount in entries:
                paid += amount
                dates.append(at)
                cumulative.append(paid)
            history[identity] = (dates, cumulative)
        account_col = self.col("invoice", "account") or self.key("billing_account")
        inv_key = self.key("invoice")
        by_account = defaultdict(list)
        for invoice in data[self.table("invoice")]:
            by_account[invoice.get(account_col)].append(invoice)
        balances = {}
        for invoices in by_account.values():
            previous = []
            for invoice in sorted(invoices, key=self.issued_at):
                issued, owed = self.issued_at(invoice), 0
                for prior in previous:
                    if self.issued_at(prior) >= issued:
                        continue
                    identity = prior[inv_key]
                    dates, cumulative = history.get(identity, ([], []))
                    index = bisect_right(dates, issued) - 1
                    paid = cumulative[index] if index >= 0 else 0
                    owed += max(0, int(round(totals.get(identity, 0.0) * 100)) - paid)
                balances[invoice[inv_key]] = owed / 100.0
                previous.append(invoice)
        return balances

    def _collections_follow_unpaid(self, data, rng) -> None:
        """Collection cases go to the accounts that owe money: an account with a bill unpaid more than
        30 days past its due date at the snapshot has an open case (a few days late is not collections), at a stage set by how late it is
        (reminder, then soft and hard suspension, then an agency). Existing case rows are moved there;
        the rest stay as closed cases from the past."""
        if self.collection_timeline.table is not None:
            self.collection_timeline.update_account_states(data, self._world)
            return
        account_table, inv_table = self.table("billing_account"), self.table("invoice")
        due_col, status_col, account_col = self.col("invoice", "due"), self.col("invoice", "status"), self.col("invoice", "account")
        total_col = self.col("invoice", "total")
        if not account_table or not inv_table or inv_table not in data or not due_col or not status_col or not account_col or self._world is None:
            return
        case_table = next((n for n in data if "collection" in n.split(".")[-1].lower() and n in self.tables
                           and _fk_to(self.tables[n], account_table)), None)
        if case_table is None or not data[case_table]:
            return
        from .generate import _cast
        table = self.tables[case_table]
        account_ref = _fk_to(table, account_table)
        columns = {c["name"]: c for c in table["columns"]}
        opened_col = next((c["name"] for c in table["columns"] if c.get("role") in ("start_time", "created_at")), None)
        closed_col = next((c["name"] for c in table["columns"] if c.get("role") == "end_time"), None)
        amount_col = next((c["name"] for c in table["columns"] if c.get("role") == "amount"), None)
        stage_col = next((c["name"] for c in table["columns"] if c.get("allowed_values") and any(
            w in str(v).lower() for v in c["allowed_values"] for _, words in self.COLLECTION_STAGES for w in words)), None)
        outcome_col = next((c["name"] for c in table["columns"] if c.get("allowed_values") and "open" in c["allowed_values"] and c["name"] != stage_col), None)
        snapshot = self._world.end_ts
        as_ts = lambda v: v if isinstance(v, datetime) else datetime.combine(v, time(12, 0))  # noqa: E731
        settled = ("settled", "closed", "written")
        owed: dict[Any, list[tuple[datetime, float]]] = defaultdict(list)
        ledger_mode = self.params.get("financial_timeline") is not None
        paid_col = self.col("invoice", "paid_amount")
        ledger = self._payment_ledger(data) if ledger_mode and not paid_col else {}
        for invoice in data[inv_table]:
            due = invoice.get(due_col)
            state = str(invoice.get(status_col)).lower()
            paid = "paid" in state and "unpaid" not in state
            if due is None or ("partial" not in state and (paid or any(w in state for w in settled))):
                continue
            if as_ts(due) + timedelta(days=30) < snapshot:
                amount = float(invoice.get(total_col) or 0)
                if ledger_mode:
                    received = (float(invoice.get(paid_col) or 0) if paid_col else
                                sum(cents for at, cents in ledger.get(invoice[self.key("invoice")], []) if at <= snapshot) / 100.0)
                    amount = round(max(0.0, amount - received), 2)
                if amount > 0:
                    owed[invoice.get(account_col)].append((as_ts(due), amount))
        accounts = {a[self.key("billing_account")]: a for a in data[account_table]}
        overdue = sorted((min(d for d, _ in v), k, sum(x for _, x in v)) for k, v in owed.items()
                         if k in accounts and _alive(accounts[k], snapshot))
        # An account is in collections only when it has an open case.
        status = next(((c["name"], v) for c in self.tables[account_table]["columns"] if c.get("role") == "status"
                       for v in c.get("allowed_values") or [] if "collection" in str(v).lower()), None)
        if status:
            calm = self._pick(next(c for c in self.tables[account_table]["columns"] if c["name"] == status[0])["allowed_values"], ("active", "open", "good"))
            for account in data[account_table]:
                if account.get(status[0]) == status[1] and calm is not None:
                    account[status[0]] = calm
        # Cases opened in the window move first; older ones stay as past, closed cases.
        cases = sorted(data[case_table], key=lambda r: r["__start"], reverse=True)
        for (first_due, account_id, amount), case in zip(overdue, cases):
            opened = min(snapshot - timedelta(hours=1), first_due + timedelta(days=rng.integer(30, 40, "collect-open", account_id)))
            opened = max(opened, accounts[account_id]["__start"])
            case[account_ref] = account_id
            case["__start"], case["__end"] = opened, None
            if opened_col:
                case[opened_col] = _cast(columns[opened_col], opened)
            if closed_col:
                case[closed_col] = None
            if amount_col:
                case[amount_col] = round(amount, 2)
            days = (snapshot - first_due).days
            if stage_col:
                words = next(w for limit, w in self.COLLECTION_STAGES if days < limit)
                case[stage_col] = self._collection_value(columns[stage_col]["allowed_values"], words) or case[stage_col]
            if outcome_col:
                case[outcome_col] = "open"
            # The account's own status says it is in collections when it has a value for that.
            account = accounts[account_id]
            for c in self.tables[account_table]["columns"]:
                value = next((v for v in c.get("allowed_values") or [] if "collection" in str(v).lower()), None)
                if c.get("role") == "status" and value is not None:
                    account[c["name"]] = value

        # Unassigned rows describe completed historical processes. A terminal
        # outcome determines the terminal stage, while dates retain their source
        # lifetime. Only cases backed by current overdue bills remain open.
        stage_values = columns[stage_col]["allowed_values"] if stage_col else []
        outcome_values = columns[outcome_col]["allowed_values"] if outcome_col else []
        writeoff_words = ("written_off", "write_off", "writeoff", "charged_off", "bad_debt")
        writeoff_stage = self._collection_value(stage_values, writeoff_words)
        writeoff_outcome = self._collection_value(outcome_values, writeoff_words)
        resolved_stage = self._collection_value(stage_values, ("resolved", "closed", "settled", "complete", "paid"))
        terminal_outcomes = [value for value in outcome_values if str(value).lower() != "open"]
        # An open-only enum cannot describe a completed process. Leave those
        # historical rows alone rather than invent a state outside the schema.
        if outcome_col and not terminal_outcomes:
            return
        weights = columns[outcome_col].get("value_weights", {}) if outcome_col else {}
        terminal_weights = [float(weights.get(str(value), 1.0)) for value in terminal_outcomes]
        if not any(terminal_weights):
            terminal_weights = None
        case_key = table["primary_key"][0] if len(table.get("primary_key", [])) == 1 else None
        for case in cases[min(len(overdue), len(cases)):]:
            identity = case.get(case_key) if case_key else (case.get(account_ref), case["__start"])
            outcome = case.get(outcome_col) if outcome_col else None
            if outcome_col and outcome not in terminal_outcomes:
                outcome = (writeoff_outcome if writeoff_outcome is not None and writeoff_stage is not None and case.get(stage_col) == writeoff_stage
                           else rng.choice(terminal_outcomes, "collect-outcome", identity, weights=terminal_weights))
                if outcome is not None:
                    case[outcome_col] = outcome
            if stage_col:
                written_off = (writeoff_outcome is not None and outcome == writeoff_outcome) if outcome_col else (
                    writeoff_stage is not None and case.get(stage_col) == writeoff_stage)
                terminal_stage = writeoff_stage if written_off else resolved_stage
                if terminal_stage is not None:
                    case[stage_col] = terminal_stage
            account = accounts.get(case.get(account_ref))
            limit = min(snapshot, account["__end"]) if account and account.get("__end") is not None else snapshot
            closed = case.get(closed_col) if closed_col else None
            closed = as_ts(closed) if closed is not None else case.get("__end")
            if closed is None:
                closed = case["__start"] + timedelta(hours=max(0.1, rng.lognormal(36, 1.1, "collect-close", identity)))
            closed = max(case["__start"], min(limit, closed))
            case["__end"] = closed
            if closed_col:
                case[closed_col] = _cast(columns[closed_col], closed)

    def _post_body(self, data, rng) -> None:
        inv_table, line_table = self.table("invoice"), self.table("invoice_line")
        total_col, inv_key = self.col("invoice", "total"), self.key("invoice")
        line_amount, line_invoice = self.col("invoice_line", "amount"), self.col("invoice_line", "invoice")
        if not inv_table or inv_table not in data:
            return
        if line_table in data and total_col and line_amount and line_invoice:
            net: dict[Any, float] = defaultdict(float)
            taxes: dict[Any, float] = defaultdict(float)
            line_tax, line_type = self.col("invoice_line", "tax"), self.col("invoice_line", "type")
            for line in data[line_table]:
                amount = float(line[line_amount] or 0)
                if line_type and "tax" in str(line.get(line_type)).lower():
                    taxes[line[line_invoice]] += amount
                else:
                    net[line[line_invoice]] += amount
                if line_tax:
                    taxes[line[line_invoice]] += float(line.get(line_tax) or 0)
            subtotal_col, tax_col = self.col("invoice", "subtotal"), self.col("invoice", "tax")
            # Tax kept on the bill only (net lines and a bill tax column): charge it on the net.
            bill_level_tax = bool(tax_col) and not taxes
            for invoice in data[inv_table]:
                n, t = round(net.get(invoice[inv_key], 0.0), 2), round(taxes.get(invoice[inv_key], 0.0), 2)
                if bill_level_tax:
                    t = round(max(0.0, n) * float(self.params["tax_rate"]), 2)
                if subtotal_col:
                    invoice[subtotal_col] = n
                if tax_col:
                    invoice[tax_col] = t
                # Without a separate tax column the total carries tax lines too.
                invoice[total_col] = _same_type(invoice[total_col], round(n + t, 2))
        pay_table, pay_amount = self.table("payment"), self.col("payment", "amount")
        if not (pay_table in data and total_col and pay_amount):
            return
        totals = {i[inv_key]: float(i[total_col] or 0) for i in data[inv_table]}
        paid: dict[Any, float] = defaultdict(float)
        for index, payment in enumerate(data[pay_table]):
            meta = payment.get("__meta", {})
            if "invoice" not in meta:
                continue
            invoice_id = meta["invoice"][inv_key]
            amount = totals.get(invoice_id, 0.0)
            if meta.get("partial"):
                amount *= 0.3 + 0.5 * rng.uniform("partial-share", index)
            payment[pay_amount] = max(0.0, round(amount, 2))
            if not meta.get("failed"):
                paid[invoice_id] += payment[pay_amount]
        # A bill with nothing to pay gets no payment.
        kept = [p for p in data[pay_table] if not ("invoice" in p.get("__meta", {}) and float(p.get(pay_amount) or 0) <= 0)]
        if len(kept) != len(data[pay_table]):
            dropped = {p[self.key("payment")] for p in data[pay_table]} - {p[self.key("payment")] for p in kept}
            data[pay_table][:] = kept
            alloc_payment = self.col("payment_allocation", "payment")
            if self.table("payment_allocation") in data and alloc_payment:
                data[self.table("payment_allocation")][:] = [a for a in data[self.table("payment_allocation")] if a.get(alloc_payment) not in dropped]
        alloc_table, alloc_amount = self.table("payment_allocation"), self.col("payment_allocation", "amount")
        if alloc_table in data and alloc_amount:
            by_payment = {p[self.key("payment")]: p for p in data[pay_table]}
            for allocation in data[alloc_table]:
                payment = by_payment.get(allocation.get(self.col("payment_allocation", "payment")))
                if payment is not None:
                    allocation[alloc_amount] = payment[pay_amount]
        last_paid: dict[Any, datetime] = {}
        for payment in data[pay_table]:
            meta = payment.get("__meta", {})
            if "invoice" in meta and not meta.get("failed"):
                invoice_id = meta["invoice"][inv_key]
                last_paid[invoice_id] = max(last_paid.get(invoice_id, payment["__start"]), payment["__start"])
        if self.params.get("financial_timeline") is not None and self._world is not None:
            # Snapshot balances and settlement timestamps use the same posted,
            # allocated cash as opening debt. A later receipt cannot close an
            # earlier snapshot, and an authorization is not received cash.
            paid, last_paid = defaultdict(float), {}
            for invoice_id, entries in self._payment_ledger(data).items():
                total_cents = int(round(totals.get(invoice_id, 0.0) * 100))
                received = 0
                for at, cents in sorted(entries):
                    if at > self._world.end_ts:
                        continue
                    received += cents
                    if total_cents > 0 and received >= total_cents and invoice_id not in last_paid:
                        last_paid[invoice_id] = at
                paid[invoice_id] = received / 100.0
        if self.col("payment", "unallocated"):
            for payment in data[pay_table]:
                payment[self.col("payment", "unallocated")] = 0.0
        paid_col, full_col, balance_col = self.col("invoice", "paid_amount"), self.col("invoice", "paid_in_full"), self.col("invoice", "previous_balance")
        account_col = self.col("invoice", "account") or self.key("billing_account")
        open_balance: dict[Any, float] = defaultdict(float)
        opening = self._opening_balances(data, totals) if self.params.get("financial_timeline") is not None else None
        for invoice in sorted(data[inv_table], key=lambda i: i["__start"]):
            invoice_id = invoice[inv_key]
            got = round(paid.get(invoice_id, 0.0), 2)
            if paid_col:
                invoice[paid_col] = got
            if full_col:
                settled = totals.get(invoice_id, 0.0) > 0 and got >= totals[invoice_id] - 0.005
                when = last_paid.get(invoice_id) if settled else None
                invoice[full_col] = when.date() if when is not None and self._is_date("invoice", "paid_in_full") else when
            if balance_col:
                invoice[balance_col] = opening[invoice_id] if opening is not None else round(open_balance[invoice.get(account_col)], 2)
            open_balance[invoice.get(account_col)] = max(0.0, totals.get(invoice_id, 0.0) - got)
        self._account_payment_method(data)
        status_col, values = self.col("invoice", "status"), self._allowed("invoice", "status")
        if not (status_col and values):
            return
        as_of = max((i["__start"] for i in data[inv_table]), default=None)
        if self.params.get("financial_timeline") is not None and self._world is not None:
            as_of = self._world.end_ts
        due_col = self.col("invoice", "due")
        for invoice in data[inv_table]:
            total, got = totals.get(invoice[inv_key], 0.0), paid.get(invoice[inv_key], 0.0)
            due = invoice.get(due_col) if due_col else None
            overdue = due is not None and as_of is not None and _day(due) < as_of.date()
            if total > 0 and got >= total - 0.005:
                words = ("paid", "settled", "closed")
            elif got > 0:
                words = ("partial", "overdue", "open", "issued")
            elif overdue:
                words = ("overdue", "past_due", "delinquent", "open")
            else:
                words = ("open", "issued", "unpaid", "due", "sent")
            if self.params.get("financial_timeline") is not None:
                choice = None
                for word in words:
                    choice = next((v for v in values if str(v).lower() == word), None) or \
                        next((v for v in values if word in str(v).lower()), None)
                    if choice is not None:
                        break
            else:
                choice = next((v for w in words for v in values if str(v).lower() == w), None) or \
                    next((v for w in words for v in values if w in str(v).lower()), None)
            if choice is not None:
                invoice[status_col] = choice

    def _account_payment_method(self, data) -> None:
        """An account's stored payment method (billing_account.payment_method) is the way it pays most."""
        account_table, method_col = self.table("billing_account"), self.col("payment", "method")
        if not (account_table and method_col and self.table("payment") in data):
            return
        column = next((c for c in self.tables[account_table]["columns"] if c["name"] == method_col and c.get("allowed_values")), None)
        if column is None:
            return
        allowed = {str(v): v for v in column["allowed_values"]}
        account_fk = self.col("payment", "account") or self.key("billing_account")
        used: dict[Any, Counter] = defaultdict(Counter)
        for payment in data[self.table("payment")]:
            if str(payment.get(method_col)) in allowed and not payment.get("__meta", {}).get("failed"):
                used[payment.get(account_fk)][str(payment[method_col])] += 1
        for account in data[account_table]:
            counts = used.get(account.get(self.key("billing_account")))
            if counts:
                account[method_col] = allowed[counts.most_common(1)[0][0]]

    def _allowed(self, concept: str, field: str) -> list[Any]:
        name, column = self.table(concept), self.col(concept, field)
        if not name or not column:
            return []
        return list(next((c.get("allowed_values") or [] for c in self.tables[name]["columns"] if c["name"] == column), []))

    @staticmethod
    def _pick(values: list[Any], words: tuple[str, ...]) -> Any:
        """The first value equal to one of the words, else the first that contains one
        (``active`` before ``pending_active``). A step on the way (``pending_terminate``) comes after
        the state itself (``terminated``)."""
        exact = next((v for w in words for v in values if str(v).lower() == w), None)
        if exact is not None:
            return exact
        found = [v for v in values if any(w in str(v).lower() for w in words)]
        steps = ("pending", "awaiting", "pre_", "requested")
        return next((v for v in found if not str(v).lower().startswith(steps)), found[0] if found else None)


class _CellPlan:
    """Which cells a line uses: home cells in its region, limited by what its phone supports,
    with event-day bursts and weeks when a cell is degraded and its neighbours take the load."""

    def __init__(self, packs, data, world, rng, rows, table, key, column):
        from .generate import _stem
        self.packs, self.data, self.rng, self.column, self.key = packs, data, rng, column, key
        self.mobile = False
        self.params = packs.params
        columns = packs.tables[table]["columns"]
        self.tech_col = next((c["name"] for c in columns if c.get("role") == "category"
                              and any(w in c["name"].lower() for w in ("technology", "tech", "rat", "generation"))), None)
        region_col = next((c["name"] for c in columns if _stem(c["name"]) == "region"), None)
        techs = sorted({str(r.get(self.tech_col)) for r in rows if self.tech_col and r.get(self.tech_col) is not None})
        self.newest = techs[-1] if len(techs) > 1 else None
        self.tech_of = {r[key]: str(r.get(self.tech_col)) for r in rows} if self.tech_col else {}
        self.rows = rows
        self.by_region: dict[Any, list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            self.by_region[r.get(region_col) if region_col else None].append(r)
        customer_table = packs.table("customer")
        self.customer_region_col = next((c["name"] for c in packs.tables[customer_table]["columns"] if _stem(c["name"]) == "region"), None) if customer_table else None
        days = (world.end - world.start).days + 1
        lookback = world.lookback_days(packs.table('usage_event'))
        self.event_days: dict[date, list[Any]] = defaultdict(list)
        self.degraded: dict[Any, tuple[date, date, Any]] = {}
        for i, r in enumerate(rows):
            n = int(float(self.params["cell_event_days_per_cell"])) + int(rng.uniform("cell-events", i) < float(self.params["cell_event_days_per_cell"]) % 1)
            for k in range(n):
                day = world.start + timedelta(days=rng.integer(0, days - 1, "cell-event-day", i, k))
                if r[key] not in self.event_days[day]:
                    self.event_days[day].append(r[key])
            if lookback:
                # Match the reporting period's daily event frequency without changing its keys.
                expected = float(self.params["cell_event_days_per_cell"]) * lookback / days
                earlier = int(expected) + int(rng.uniform("cell-lookback-events", i) < expected % 1)
                for k in range(earlier):
                    day = world.start - timedelta(days=rng.integer(1, lookback, "cell-lookback-day", i, k))
                    if r[key] not in self.event_days[day]:
                        self.event_days[day].append(r[key])
            if rng.uniform("cell-degraded", i) < float(self.params["degraded_cell_share"]):
                first = world.start + timedelta(days=rng.integer(0, max(0, days - 6), "degraded-start", i))
                neighbours = [n for n in self.by_region.get(r.get(region_col) if region_col else None, []) if n is not r] or [x for x in rows if x is not r]
                self.degraded[r[key]] = (first, first + timedelta(days=rng.integer(10, 30, "degraded-days", i)), neighbours[0][key] if neighbours else r[key])

    def home_cells(self, sub, s_index, prepaid) -> list[Any]:
        customer = self.packs.customer_of(self.data, sub, self.packs.table("subscription"))
        region = customer.get(self.customer_region_col) if customer is not None and self.customer_region_col else None
        capable_share = self.params["newest_technology_capable_share"]["prepaid" if prepaid else "postpaid"]
        capable = self.rng.uniform("capable", s_index) < float(capable_share)
        pool = list(self.by_region.get(region) or self.rows)
        if len(pool) < 4:
            # A region with few sites is also served by neighbouring sites.
            others = sorted((r for r in self.rows if r not in pool), key=lambda r: self.rng.uniform("neighbour", str(region), r[self.key]))
            pool += others[: 4 - len(pool)]
        usable = [r for r in pool if capable or self.newest is None or str(r.get(self.tech_col)) != self.newest] or pool
        order = sorted(usable, key=lambda r: self.rng.uniform("home-cell", s_index, r[self.key]))
        self.usable_keys = {r[self.key] for r in usable}
        # Away from home, a line mostly uses other cells of its own region; elsewhere only rarely.
        self._region_pool = usable
        # A line's regular away cells (work, school, a friend's place), few and fixed.
        self._away = [r[self.key] for r in order[int(self.params["home_cells_per_line"]): int(self.params["home_cells_per_line"]) + 3]]
        self._roam_pool = [r for r in self.rows if capable or self.newest is None or str(r.get(self.tech_col)) != self.newest] or self.rows
        return [r[self.key] for r in order[: int(self.params["home_cells_per_line"])]] + [None]

    def pick(self, homes, s_index, d, kind, k, at) -> Any:
        home = [h for h in homes if h is not None]
        if self.rng.uniform("on-home", s_index, d, kind, k) < float(self.params["home_cell_share"]):
            weights = [1.0 / (i + 1) ** 1.2 for i in range(len(home))]
            cell = self.rng.choice(home, "home-pick", s_index, d, kind, k, weights=weights)
        elif self.mobile and self.rng.uniform("on-the-move", s_index, d, kind, k) < 0.5:
            cell = self.rng.choice(self._region_pool if self.rng.uniform("move-far", s_index, d) < 0.8 else self._roam_pool, "move-cell", s_index, d, kind, k)[self.key]
        elif self.rng.uniform("excursion-day", s_index, d) < 0.03:
            # A day out (another town, a trip): away use that day is on one other cell.
            pool = self._roam_pool if self.rng.uniform("excursion-far", s_index, d) < 0.5 else self._region_pool
            cell = self.rng.choice(pool, "excursion-cell", s_index, d)[self.key]
        elif self._away:
            cell = self.rng.choice(self._away, "away-cell", s_index, d, kind, k)
        else:
            cell = self.rng.choice(self._region_pool, "region-pick", s_index, d, kind, k)[self.key]
        window = self.degraded.get(cell)
        if window and window[0] <= at.date() <= window[1] and window[2] in self.usable_keys and self.rng.uniform("degraded-move", s_index, d, kind, k) < 0.8:
            cell = window[2]  # the degraded cell drops sessions; the neighbour carries them
        return cell

    def is_degraded(self, cell, at) -> bool:
        window = self.degraded.get(cell)
        return bool(window and window[0] <= at.date() <= window[1])

    def events_on(self, day: date) -> list[Any]:
        return self.event_days.get(day, [])


def _nice_price(value: float) -> float:
    """A list price as catalogs print it: 24.99, 149.00, 4,950.00."""
    if value < 1:
        return round(value, 2)
    if value < 100:
        return round(value) - 0.01
    step = 10 if value < 1000 else 50 if value < 10000 else 500
    return float(round(value / step) * step)


def _add_month(day: date, months: int = 1) -> date:
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    return date(year, month, min(day.day, 28))


def _nice(value: Any) -> Any:
    """A value rounded to two significant digits, keeping its type (25.37 -> 25.0, 1234 -> 1200)."""
    if value is None or value == 0:
        return value
    import math
    digits = 1 - int(math.floor(math.log10(abs(float(value)))))
    rounded = round(float(value), digits)
    return int(rounded) if isinstance(value, int) else rounded


def _day(value: Any) -> date:
    return value.date() if isinstance(value, datetime) else value


def _same_type(old: Any, new: float) -> Any:
    return int(round(new)) if isinstance(old, int) and not isinstance(old, bool) else new


def _ts(value):
    return value if isinstance(value, datetime) else datetime.combine(value, time(0, 0))
