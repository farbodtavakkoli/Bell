"""Generate a consistent synthetic world directly into a schema spec.

The generator is schema-driven: it reads the completed spec and a world spec, and produces
rows for every table such that the compiled hard checks hold by construction:

- keys are unique, opaque and deterministic;
- every foreign key points at a generated parent row;
- rows respect parent lifetimes, with explicit mappings for historical references and
  processes that continue after their initiating event; columns inside a row stay ordered;
- statuses agree with end times; values respect allowed values and ranges.

Telco behaviour (churn, billing cycles, usage, care triggered by outages) is layered on top
by behaviour packs that bind to tables by concept. This module is the portable core: plain
Python with keyed randomness, so the same seed gives the same world on any engine.
"""

from __future__ import annotations

from functools import lru_cache

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import hashlib
import math
import re
from time import monotonic
from typing import Any, Callable

from .spec import DONE_WORDS, EVENT_WORDS, FINAL_WORDS, dependency_order, is_entity, is_final, end_group, period_column, period_is_month, table_index


# ----------------------------------------------------------------------------- randomness


class KeyedRandom:
    """Deterministic draws from a seed plus a semantic key; no hidden state."""

    def __init__(self, seed: int):
        self.seed = int(seed)

    def uniform(self, *parts: object) -> float:
        payload = "|".join([str(self.seed), *(str(p) for p in parts)]).encode()
        return int.from_bytes(hashlib.blake2b(payload, digest_size=8).digest(), "big") / 2**64

    def integer(self, low: int, high: int, *parts: object) -> int:
        return low + int(self.uniform(*parts) * (high - low + 1))

    def lognormal(self, median: float, spread: float, *parts: object) -> float:
        u1 = max(self.uniform(*parts, "a"), 1e-12)
        u2 = self.uniform(*parts, "b")
        z = math.sqrt(-2 * math.log(u1)) * math.cos(2 * math.pi * u2)
        return median * math.exp(spread * z)

    def choice(self, values: list[Any], *parts: object, weights: list[float] | None = None) -> Any:
        if not values:
            return None
        weights = weights or [1.0] * len(values)
        cursor = self.uniform(*parts) * sum(weights)
        for value, weight in zip(values, weights):
            cursor -= weight
            if cursor < 0:
                return value
        return values[-1]


# ----------------------------------------------------------------------------- world spec


@dataclass
class World:
    seed: int
    start: date
    end: date
    customers: int
    volumes: dict[str, dict[str, Any]]
    churn_share: float = 0.06
    history_years: float = 6.0
    net_growth_share: float = 0.01  # customers added per 90 days beyond replacing those who leave

    def lookback_days(self, table: str) -> int:
        value = self.volumes.get(table, {}).get('lookback_days', 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f'{table}: lookback_days must be a nonnegative integer')
        return value

    def to_dict(self) -> dict[str, Any]:
        return {"seed": self.seed, "start": self.start.isoformat(), "end": self.end.isoformat(), "customers": self.customers,
                "churn_share": self.churn_share, "history_years": self.history_years,
                "net_growth_share": self.net_growth_share, "volumes": self.volumes}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "World":
        return cls(seed=int(data["seed"]), start=date.fromisoformat(str(data["start"])), end=date.fromisoformat(str(data["end"])),
                   customers=int(data["customers"]), volumes=data.get("volumes", {}),
                   churn_share=float(data.get("churn_share", 0.06)), history_years=float(data.get("history_years", 6.0)),
                   net_growth_share=float(data.get("net_growth_share", 0.01)))

    @property
    def start_ts(self) -> datetime:
        return datetime.combine(self.start, time(0, 0))

    @property
    def end_ts(self) -> datetime:
        return datetime.combine(self.end, time(23, 59, 59))


REFERENCE_WORDS = ("type", "code", "reason", "model", "plan", "product", "catalog", "tariff", "rate", "cause",
                   "outcome", "category", "status", "channel", "region", "headend", "node", "cell", "site",
                   "technician", "agent", "bundle", "offer", "supplier", "partner", "depot", "location")
# Contacts that last minutes: calls, chats, care interactions, sessions.
CONTACT_WORDS = ("interaction", "contact", "call", "chat", "session")

def _parents(table: dict[str, Any]) -> list[dict[str, Any]]:
    return [fk for fk in table.get("foreign_keys", []) if fk["references_table"] != table["name"]]


def draft_volumes(spec: dict[str, Any], customers: int) -> dict[str, dict[str, Any]]:
    """A first guess at how many rows each table holds; the agent reviews and edits it."""
    tables = table_index(spec)
    volumes: dict[str, dict[str, Any]] = {}
    for name in dependency_order(spec):
        table = tables[name]
        short = name.split(".")[-1].lower()
        parents = _parents(table)
        required_parents = [fk for fk in parents if not all(_column(table, c).get("nullable", True) for c in fk["columns"])]
        # Schemas without NOT NULL still say who owns a row: anchor on an optional reference
        # to an entity (a SIM card belongs to a subscription) rather than treat the table as a root.
        if not required_parents and parents and not any(word in short for word in REFERENCE_WORDS):
            owners = [fk for fk in parents if not any(w in fk["references_table"].split(".")[-1].lower() for w in REFERENCE_WORDS)]
            required_parents = owners[:1]
        if not required_parents:
            if any(word in short for word in NETWORK_WORDS):
                volumes[name] = {"rows": max(10, customers // 50)}  # many customers share one element
            elif any(word in short for word in REFERENCE_WORDS):
                small = any(w in short for w in ("type", "code", "reason", "cause", "outcome", "category", "status", "channel"))
                catalog = any(w in short for w in ("plan", "product", "tariff", "bundle", "offer"))
                volumes[name] = {"rows": 8 if small else 14 if catalog else 40}
            else:
                volumes[name] = {"rows": customers}
            continue
        anchor = required_parents[0]
        if _is_root_entity(short):
            # The primary entity carries the customer count, spread across its required parent.
            volumes[name] = {"per": anchor["references_table"], "via": anchor["columns"], "total": customers}
            continue
        per = 1.2
        if any(word in short for word in EVENT_WORDS) and "account" not in short:
            per = 6.0 if any(w in short for w in ("usage", "reading", "event", "cdr", "session", "log", "measurement")) else 3.0
        volumes[name] = {"per": anchor["references_table"], "via": anchor["columns"], "mean": per}
    # A primary entity that requires a parent (a household needs an address) needs at least
    # as many of those parents. Tables above that parent group many of them (a fibre cabinet
    # or a cell serves many addresses), so they get far fewer rows.
    primary = {name for name, volume in volumes.items() if "total" in volume}
    for name in reversed(dependency_order(spec)):
        # Identity parents of the primary entity (a customer is a party role of a party) carry
        # the customer count too; other parents (cabinets, cells, areas) group many rows.
        parent = volumes.get(name, {}).get("per")
        if name in primary and parent and _is_identity(parent.split(".")[-1].lower()):
            primary.add(parent)
        volume = volumes.get(name, {})
        if "total" not in volume:
            continue
        parent = volume["per"]
        parent_volume = volumes.get(parent, {})
        if name not in primary:
            if "rows" in parent_volume:
                volumes[parent] = {"rows": max(10, int(volume["total"]) // 50)}
            continue
        if "rows" in parent_volume:
            volumes[parent] = {"rows": max(parent_volume["rows"], int(volume["total"] * 1.1))}
        elif "per" in parent_volume:
            volumes[parent] = {**{k: v for k, v in parent_volume.items() if k != "mean"}, "total": int(volume["total"] * 1.1)}
    volumes.update(__import__("copy").deepcopy(spec.get("generation", {}).get("volumes", {})))
    for name, volume in volumes.items():
        if 'per_customer' in volume:
            ratio = volume.pop('per_customer')
            if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not math.isfinite(ratio) or ratio < 0:
                raise ValueError(f'{name}: per_customer must be a finite nonnegative number')
            volume['total' if 'per' in volume else 'rows'] = round(customers * ratio)
    return volumes


def _column(table: dict[str, Any], name: str) -> dict[str, Any]:
    return next(c for c in table["columns"] if c["name"] == name)


# ----------------------------------------------------------------------------- values


FIRST = ["Ana", "Ben", "Chloe", "Dev", "Elena", "Femi", "Grace", "Hiro", "Isla", "Jamal", "Kira", "Luis", "Maya",
         "Noah", "Omar", "Priya", "Quinn", "Rosa", "Sam", "Tara", "Uma", "Victor", "Wen", "Xavier", "Yara", "Zane"]
LAST = ["Garcia", "Smith", "Okafor", "Nguyen", "Patel", "Kim", "Rossi", "Silva", "Cohen", "Khan", "Novak", "Haddad",
        "Murphy", "Tanaka", "Moreau", "Schmidt", "Lopez", "Ali", "Brown", "Ivanova"]
TERMINAL_WORDS = FINAL_WORDS
# The state a live row spends most of its life in. Other live states (created, pending, prospect,
# reserved, on hold) are short steps on the way and hold few rows at any time.
STEADY_STATUSES = ("active", "in_service", "launched", "open", "live", "enabled", "connected", "operational", "in_use", "current", "installed", "deployed")
STEADY_SHARE = 0.85
# The usual way a row ends; other final states (aborted, rejected, written off) are rarer.
SUCCESS_WORDS = ("confirmed", "accepted", "approved", "processed", "posted", "successful", "success", "captured", "applied")
USUAL_FINAL_STATUSES = ("terminated", "closed", "completed", "resolved", "settled", "succeeded", "paid", "delivered", "fulfilled",
                        "billed", "received", "retired", "expired", "installed", "deployed", "confirmed", "accepted", "processed", "posted")
USUAL_FINAL_SHARE = 0.85
# Events that never close (a ticket left open, an order stuck on hold).
OWN_END_SHARE = 0.15
STUCK_SHARE = 0.03


def _key_value(column: dict[str, Any], rng: KeyedRandom, *parts: object) -> Any:
    """A unique-looking key in the column's own type."""
    kind = column['type']
    if kind in {"int", "long", "double"} or kind.startswith('decimal'):
        digest = hashlib.blake2b("|".join([str(rng.seed), *(str(p) for p in parts)]).encode(), digest_size=6).digest()
        if kind.startswith('decimal'):
            precision, scale = map(int, re.findall(r'\d+', kind))
            # Keep integer-valued decimal keys exactly representable by the
            # native generator's float representation, including narrow types.
            digits = min(7, precision - scale)
            divisor = 10 ** min(scale, 2) if digits == 0 else 1
            ceiling = (10 ** (min(scale, 2) if digits == 0 else digits) - 1) / divisor
            low = float(column.get('minimum', 0))
            high = float(column.get('maximum', ceiling))
            return round(low + (int.from_bytes(digest, 'big') % 1_000_003) / 1_000_003 * (high - low), min(scale, 2))
        if kind in {'int', 'long'} and 'minimum' not in column and 'maximum' not in column:
            return 100000 + int.from_bytes(digest, 'big') % (2_000_000_000 if kind == 'int' else 10**15)
        low = math.ceil(column.get('minimum', 100000))
        high = math.floor(column.get('maximum', 2_000_000_000 if kind == 'int' else 10**12))
        if high < low:
            if 'minimum' not in column:
                low = min(0, high - 100000)
            elif 'maximum' not in column:
                high = low + 100000
            else:
                raise ValueError(f"{column['name']}: numeric key bounds contain no integer value")
        value = low + int.from_bytes(digest, 'big') % (high - low + 1)
        return float(value) if kind == 'double' else value
    return _opaque_id(_prefix(column["name"]), rng, *parts)


def _opaque_id(prefix: str, rng: KeyedRandom, *parts: object) -> str:
    digest = hashlib.blake2b("|".join([str(rng.seed), *(str(p) for p in parts)]).encode(), digest_size=6).hexdigest().upper()
    return f"{prefix}{digest}"


def _prefix(column: str) -> str:
    stem = re.sub(r"_id$", "", column.lower())
    letters = "".join(part[0] for part in stem.split("_") if part)[:3].upper() or "ID"
    return letters + "-"


def _ranked_weights(values: list[Any], rng: KeyedRandom, key: str, column: dict[str, Any] | None = None) -> list[float]:
    """Uneven, Zipf-like weights in a keyed order, so categories are never uniform. A column's
    ``value_weights`` (relative frequency per value) replace them for the values it lists."""
    order = sorted(range(len(values)), key=lambda i: rng.uniform(key, "rank", values[i]))
    weights = [0.0] * len(values)
    for rank, index in enumerate(order):
        weights[index] = 1.0 / (rank + 1) ** 0.9
    given = (column or {}).get("value_weights") or {}
    if given:
        default = sum(weights) / len(weights)
        total = sum(float(given.get(str(v), default)) for v in values) or 1.0
        weights = [float(given.get(str(v), default)) / total for v in values]
    return weights


def _quota_value(values: list[Any], weights: list[float], index: int, rng: KeyedRandom, *parts: object) -> Any:
    """The value for row ``index`` so that any first n rows hold each value in proportion to its weight
    (a low-discrepancy walk over the cumulative weights, started at a keyed offset)."""
    total = sum(weights) or 1.0
    point = (rng.uniform(*parts, "quota-offset") + index * 0.6180339887498949) % 1.0
    cursor = 0.0
    for value, weight in zip(values, weights):
        cursor += weight / total
        if point < cursor:
            return value
    return values[-1]


def _status_value(column: dict[str, Any], ended: bool, rng: KeyedRandom, *parts: object, end_column: str | None = None,
                  table: dict[str, Any] | None = None) -> Any:
    values = column.get("allowed_values")
    if not values:
        return "closed" if ended else "active"
    terminal = [v for v in values if is_final(v, TERMINAL_WORDS, table=table)]
    if not any(is_final(v, DONE_WORDS, table=table) for v in values):
        # No completed or closed value: a success word is how these rows end (a top-up is
        # confirmed, a quote accepted). Where a completed value exists, confirmed is a step before it.
        terminal += [v for v in values if is_final(v, SUCCESS_WORDS, table=table) and v not in terminal]
    live = [v for v in values if v not in terminal]
    group = end_group(end_column)
    if group:
        # An end named for one outcome (completed_at): rows with it take that outcome; rows
        # without it are in progress or ended the other way (cancelled, failed).
        matching = [v for v in terminal if is_final(v, group, table=table)]
        pool = (matching or terminal or values) if ended else (live + [v for v in terminal if v not in matching] or values)
    else:
        pool = (terminal or values) if ended else (live or values)
    weights = _ranked_weights(pool, rng, column["name"], column)
    words, share = (USUAL_FINAL_STATUSES, USUAL_FINAL_SHARE) if ended else (STEADY_STATUSES, STEADY_SHARE)
    steady = next((v for w in words for v in pool if str(v).lower() == w), None)
    if steady is not None and len(pool) > 1 and not column.get("value_weights"):
        rest = sum(w for v, w in zip(pool, weights) if v != steady) or 1.0
        weights = [share if v == steady else (1 - share) * w / rest for v, w in zip(pool, weights)]
    return rng.choice(pool, *parts, weights=weights)


def _amount(column: dict[str, Any], rng: KeyedRandom, *parts: object) -> float:
    name = column["name"].lower()
    median = 55.0
    if any(w in name for w in ("fee", "price", "rate", "monthly")):
        median = 45.0
    if any(w in name for w in ("contract_value", "acv", "annual")):
        median = 60000.0
    tax_only = "tax" in name and not any(term in name for term in ("tax_excluded", "tax_included"))
    if any(w in name for w in ("line", "discount", "credit")) or tax_only:
        median = 12.0
    value = _inside(column, median, rng, *parts)
    value = rng.lognormal(median, 0.45, *parts) if value is None else value
    if "minimum" in column:
        value = max(value, float(column["minimum"]))
    if "maximum" in column:
        value = min(value, float(column["maximum"]))
    if "discount" in name or "credit" in name:
        value = -value if column.get("minimum", -1) < 0 else value
    return round(value, 2)


def _inside(column: dict[str, Any], median: float, rng: KeyedRandom, *parts: object) -> float | None:
    """A value spread over the column's own range (a credit score 300-850, a 0-10 score) when the
    usual size for its role falls outside that range, so values do not pile up at one limit."""
    if "minimum" not in column or "maximum" not in column:
        return None
    low, high = float(column["minimum"]), float(column["maximum"])
    if high <= low or low <= median <= high:
        return None
    return low + (high - low) * (rng.uniform(*parts, "in-a") + rng.uniform(*parts, "in-b")) / 2


def _percent(column: dict[str, Any], rng: KeyedRandom, *parts: object) -> float | None:
    """A share on a 0-100 scale (availability_pct, utilisation), or None if the column is not one."""
    name = column["name"].lower()
    scaled = float(column.get("maximum", 0) or 0) == 100 or name.endswith(("_pct", "_percent", "_percentage")) or "percent" in name
    if not scaled:
        return None
    if any(w in name for w in ("availab", "uptime", "success", "on_time", "completion", "delivery", "sla")):
        value = 100.0 - rng.lognormal(0.15, 1.3, *parts)  # mostly 99.x, a tail of bad days
    elif any(w in name for w in ("utili", "load", "occupan", "usage", "capacity")):
        value = rng.lognormal(38.0, 0.45, *parts)
    else:
        value = rng.lognormal(12.0, 0.8, *parts)
    return min(float(column.get("maximum", 100.0)), max(float(column.get("minimum", 0.0) or 0.0), value))


def _number(column: dict[str, Any], rng: KeyedRandom, *parts: object) -> float:
    role, name = column.get("role"), column["name"].lower()
    share = _percent(column, rng, *parts)
    if share is not None:
        return share
    if role == "duration":
        median = 180.0 if "second" in name else 25.0
    elif role == "measure":
        median = 350.0 if name.endswith("_mb") else 40.0 if name.endswith("_gb") else 25.0
    elif role == "quantity":
        median = 3.0
    elif role == "rate":
        median = 0.12
    else:
        median = 20.0
    inside = _inside(column, median, rng, *parts)
    value = rng.lognormal(median, 0.8, *parts) if inside is None else inside
    low = float(column.get("minimum", 0.0))
    value = max(value, low)
    if "maximum" in column:
        value = min(value, float(column["maximum"]))
    return value


def _cast(column: dict[str, Any], value: Any) -> Any:
    if value is None:
        return None
    kind = column["type"]
    if kind in {"int", "long"}:
        return int(round(float(value)))
    if kind == "double":
        return round(float(value), 4)
    if kind.startswith("decimal"):
        return round(float(value), 2)
    if kind == "date":
        return value.date() if isinstance(value, datetime) else value
    if kind == "timestamp":
        return value if isinstance(value, datetime) else datetime.combine(value, time(9, 0))
    if kind == "boolean":
        return bool(value)
    return str(value)


# ----------------------------------------------------------------------------- generation


def _lifetime(row: dict[str, Any]) -> tuple[datetime, datetime | None]:
    return row["__start"], row["__end"]


def _business_time(day: datetime, rng: KeyedRandom, *parts: object) -> datetime:
    """A plausible time of day: mostly business hours, some evenings."""
    hour = rng.choice(list(range(7, 23)), *parts, "hour",
                      weights=[2, 4, 6, 7, 7, 6, 6, 6, 6, 6, 5, 4, 4, 3, 2, 1])
    return datetime.combine(day.date(), time(hour, rng.integer(0, 59, *parts, "minute"), rng.integer(0, 59, *parts, "second")))


def generate(spec: dict[str, Any], world: World, binding: dict[str, Any] | None = None, *,
             diagnostics: dict[str, Any] | None = None,
             progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Rows for every table, keyed by table name.

    With a binding, telco behaviour packs build the rows of bound tables (see ``packs.py``);
    every other table is generated generically from its keys, roles and volumes.
    Optional ``progress`` receives metadata after each table's local processing, before
    whole-world finalization and after successful validation. No rows or identifiers are supplied.
    """
    started_at = monotonic() if progress is not None else None
    from .packs import Packs, binding_edges
    from .behavior_expanded_lifetime import selected_intervals

    from .behaviors import Behaviors, edges as behavior_edges, validate as validate_behaviors
    from .snapshot_states import apply as apply_snapshot_states, validate as validate_snapshot_states
    from .evidence import lookup_edges, validate_dependencies, validate_readback
    from .identity_relationships import (IdentityPlanner, group_edges as identity_edges,
                                         validate as validate_identities)
    from .identity_profiles import IdentityProfiles, validate as validate_identity_profiles, group_edges as identity_profile_edges

    rng = KeyedRandom(world.seed)
    from .contained_references import ContainedReferences
    contained_references = ContainedReferences(spec, binding, rng)
    tables = table_index(spec)
    for configured_table in tables.values():
        offset_columns(configured_table)
    from .subtype_partitions import SubtypePartitions
    subtype_partitions = SubtypePartitions(spec, binding)
    from .row_calculations import RowCalculations
    row_calculations = RowCalculations(spec, binding)
    from .encoded_temporals import EncodedTemporals
    encoded_temporals = EncodedTemporals(spec, binding)
    from .bill_cashflow import BillCashflow
    bill_cashflow = BillCashflow(spec, binding, world, rng)
    from .portfolio_billing import PortfolioBilling
    portfolio_billing = PortfolioBilling(spec, binding, world, rng, bill_cashflow)
    from .association_children import AssociationChildren
    association_children = AssociationChildren(spec, binding, world, rng)
    from .association_events import AssociationEvents
    association_events = AssociationEvents(spec, binding, world, rng)
    from .associated_reference_weights import AssociatedReferenceWeights
    associated_reference_weights = AssociatedReferenceWeights(spec, binding, world, rng)
    from .associated_followups import AssociatedFollowups
    associated_followups = AssociatedFollowups(spec, binding, world, rng)
    from .associated_references import AssociatedReferences
    associated_references = AssociatedReferences(spec, binding, rng)
    from .record_attachments import RecordAttachments
    record_attachments = RecordAttachments(spec, binding, world, rng)
    from .category_preferences import CategoryPreferences
    category_preferences = CategoryPreferences(tables, binding)
    from .reference_eligibility import ReferenceEligibility, validate as validate_reference_eligibility
    reference_problems = validate_reference_eligibility(spec, binding)
    if reference_problems:
        raise ValueError('reference eligibility: ' + '; '.join(reference_problems))
    from . import repair_feedback
    feedback_errors = repair_feedback.validate(spec, binding)
    if feedback_errors:
        raise ValueError('repair feedback: ' + '; '.join(feedback_errors))
    eligibility = ReferenceEligibility(spec, binding, diagnostics)
    from .reporting_intervals import validate as validate_reporting, apply as apply_reporting
    reporting_errors = validate_reporting(spec)
    if reporting_errors:
        raise ValueError('reporting intervals: ' + '; '.join(reporting_errors))
    from .contract_terms import validate as validate_contract_terms, validate_readback as validate_term_readback
    term_errors = validate_contract_terms(spec, binding)
    if term_errors:
        raise ValueError('contract terms: ' + '; '.join(term_errors))
    from .catalog_entries import validate_catalog_entries, catalog_skeletons, validate_catalog_readback
    catalog_problems = validate_catalog_entries(spec, world.volumes, binding)
    if catalog_problems:
        raise ValueError('catalog entries: ' + '; '.join(catalog_problems))
    if binding:
        from .effects import validate_effects
        problems = (validate_effects(spec, binding) + validate_behaviors(spec, binding)
                    + validate_snapshot_states(spec, binding) + validate_dependencies(spec, binding)
                    + validate_identities(spec, binding) + validate_identity_profiles(spec, binding))
        if problems:
            raise ValueError("binding effects: " + "; ".join(problems))
    credit_ledger = None
    if (binding or {}).get('parameters', {}).get('credit_posting') is not None:
        from .credit_posting import CreditPosting
        credit_ledger = CreditPosting(spec, binding, world).cfg['ledger']['table']
    packs = Packs(binding, spec) if binding else None
    from .roaming_trips import RoamingTrips
    roaming_trips = RoamingTrips(spec, binding, world, rng)
    from .commercial_promotions import CommercialPromotions
    commercial_promotions = CommercialPromotions(spec, binding, world, rng)
    from .commercial_funnel import CommercialFunnel
    commercial_funnel = CommercialFunnel(spec, binding, world, rng, commercial_promotions)
    from .exclusive_supply import ExclusiveSupply
    exclusive_supply = ExclusiveSupply(spec, binding, world)
    from .subscriber_resources import SubscriberResources
    subscriber_resources = SubscriberResources(spec, binding, world, rng)
    if packs:
        packs.roaming_trips = roaming_trips
        packs.commercial_promotions = commercial_promotions
        packs.commercial_funnel = commercial_funnel
        packs.subscriber_resources = subscriber_resources
    behaviors = Behaviors(spec, binding, packs)
    behaviors.associated_references = associated_references
    from .field_completion import FieldCompletion
    field_completion = FieldCompletion(tables, binding)
    identity_profiles = IdentityProfiles(spec, binding)
    evidence_diagnostics = {}
    behaviors.evidence_diagnostics = evidence_diagnostics
    if packs:
        packs.evidence_diagnostics = evidence_diagnostics
    identities = IdentityPlanner(spec, binding)
    for name, cfg in behaviors.by_table.items():
        if cfg.get('kind') != 'records' or not cfg.get('augment'):
            continue
        volume = world.volumes.get(name, {})
        if volume.get('exact'):
            raise ValueError(f'{name}: records augmentation does not support exact volumes')
        if packs is None or name not in packs.by_table:
            parent_column = cfg.get('parent_column') or behaviors.fk(name, cfg['parent'])
            if (volume.get('per') != cfg['parent'] or volume.get('via') != [parent_column]
                    or 'rows' in volume):
                raise ValueError(f'{name}: generic records augmentation requires the same explicit volume anchor')
    line_table = packs.table("subscription") if packs else None
    # Tables a line references, and what they hang from, up to the customer (a line's billing account
    # and that account's customer account): none of them closes on its own while the customer stays.
    line_parents: set[str] = set()
    if line_table in tables:
        stop = {line_table, packs.table("customer")}
        frontier = [fk["references_table"] for fk in tables[line_table].get("foreign_keys", [])]
        while frontier:
            name = frontier.pop()
            if name in stop or name in line_parents or name not in tables:
                continue
            line_parents.add(name)
            frontier += [fk["references_table"] for fk in tables[name].get("foreign_keys", [])]
    order = dependency_order(spec, (binding_edges(binding) if binding else []) + behavior_edges(binding)
                             + lookup_edges(binding) + identity_edges(spec, binding) + identity_profile_edges(spec, binding) + roaming_trips.edges
                             + commercial_promotions.edges + commercial_funnel.edges + exclusive_supply.edges + subscriber_resources.edges
                             + field_completion.edges + bill_cashflow.edges + portfolio_billing.edges + association_children.edges + association_events.edges + associated_reference_weights.edges + associated_followups.edges + record_attachments.edges + associated_references.edges)
    field_completion.check_order(order)
    bill_cashflow.check_order(order)
    portfolio_billing.check_order(order)
    association_children.check_order(order)
    association_events.check_order(order)
    associated_reference_weights.check_order(order)
    associated_followups.check_order(order)
    associated_references.check_order(order)
    category_preferences.check_order(order)
    roaming_trips.check_order(order)
    identity_profiles.check_order(order)
    commercial_promotions.check_order(order)
    commercial_funnel.check_order(order)
    exclusive_supply.check_order(order)
    subscriber_resources.check_order(order)
    routed_tables: set[str] = set()
    for effect in (binding or {}).get("effects", []):
        if effect.get("type") == "follow_up" and "via" in effect:
            routed_tables.add(effect["from"])
            for hop in effect["via"]:
                owner, _, column = hop.rpartition(".")
                routed_tables.add(owner)
                routed_tables.update(fk["references_table"] for fk in tables[owner].get("foreign_keys", [])
                                     if fk["columns"] == [column])
    settled_references: set[str] = set()
    routed_rows: set[int] = set()
    position = {name: i for i, name in enumerate(order)}
    for name in eligibility.by_table:
        if any(position.get(fk['references_table'], -1) > position[name] for fk in _parents(tables[name])):
            raise ValueError(f'{name}: reference eligibility does not support deferred cyclic references')
    for name, table in tables.items():
        if table.get('reporting_intervals') and any(position.get(fk['references_table'], -1) > position[name]
                                                   for fk in _parents(table)):
            raise ValueError(f'{name}: reporting intervals do not support deferred cyclic references')
    data: dict[str, list[dict[str, Any]]] = {}
    pending: list[tuple[str, int, dict[str, Any]]] = []
    window_days = (world.end - world.start).days + 1
    value_index: dict[tuple[str, str], dict[Any, list[dict[str, Any]]]] = {}

    def rows_with(table_name: str, column: str, value: Any) -> list[dict[str, Any]]:
        index_key = (table_name, column)
        if index_key not in value_index:
            built: dict[Any, list[dict[str, Any]]] = defaultdict(list)
            for r in data.get(table_name, []):
                built[r.get(column)].append(r)
            value_index[index_key] = built
        return value_index[index_key].get(value, [])

    def path_value(table: dict[str, Any], row: dict[str, Any], path: str,
                   parents: dict[str, dict[str, Any] | None] | None = None) -> Any:
        """A column of the row (``severity``) or of a row it references, through one or more
        references (``service_level_agreement_id.metric``, ``customer_facing_service_id.service_specification_id.service_type``)."""
        first, _, rest = path.partition(".")
        if not rest:
            return row.get(first)
        fk = next((f for f in table.get("foreign_keys", []) if f["columns"] == [first]), None)
        if fk is None or row.get(first) is None:
            return None
        parent = (parents or {}).get(first)
        if parent is None or parent.get(fk["references_columns"][0]) != row.get(first):
            found = rows_with(fk["references_table"], fk["references_columns"][0], row.get(first))
            parent = found[0] if found else None
        return path_value(tables[fk["references_table"]], parent, rest) if parent is not None else None

    def holds(table: dict[str, Any], row: dict[str, Any], condition: dict[str, list[Any]]) -> bool:
        """Whether a row has the listed values: ``{column: [values]}``, or ``{"fk_column.column": [...]}``
        for a column of a row it references (the path can go through several references)."""
        for key, values in condition.items():
            if str(path_value(table, row, key)) not in {str(v) for v in values}:
                return False
        return True

    def excluded_parent(table, row, volume):
        """Any explicit exclusion disqualifies a parent, including missing references."""
        return any(holds(table, row, {path: values}) for path, values in volume['where_not'].items())

    def standalone_choices(table_name, rows):
        rows = packs.single_line_reference_rows(table_name, rows, data) if packs else rows
        if commercial_funnel.enabled:
            rows = commercial_funnel.requests.generic_references(table_name, rows)
        return rows

    def pick_parent(fk: dict[str, Any], anchor_parent: dict[str, Any] | None, anchor_fk: dict[str, Any] | None,
                    at: datetime, key: tuple[Any, ...], salt: int,
                    exclude: set[Any] | None = None) -> dict[str, Any] | None:
        target_table = fk["references_table"]
        candidates = standalone_choices(target_table, data.get(target_table, []))
        global_candidates = candidates
        if anchor_parent is not None and anchor_fk is not None:
            anchor_table = anchor_fk["references_table"]
            # The anchor parent points at this target directly (household -> service_address), or
            # through one row (an agreement's party is its customer's party, via the party role).
            for afk in tables[anchor_table].get("foreign_keys", []):
                if afk["references_table"] == target_table and anchor_parent.get(afk["columns"][0]) is not None:
                    direct = rows_with(target_table, afk["references_columns"][0], anchor_parent[afk["columns"][0]])
                    if (direct and standalone_choices(target_table, direct)
                            and direct[0].get(fk['references_columns'][0]) not in (exclude or ())):
                        return direct[0]
            for afk in tables[anchor_table].get("foreign_keys", []):
                middle = afk["references_table"]
                if len(afk["columns"]) != 1 or middle in (anchor_table, target_table) or middle not in tables:
                    continue
                for xfk in tables[middle].get("foreign_keys", []):
                    if xfk["references_table"] != target_table or len(xfk["columns"]) != 1:
                        continue
                    via = rows_with(middle, afk["references_columns"][0], anchor_parent.get(afk["columns"][0]))
                    direct = rows_with(target_table, xfk["references_columns"][0], via[0].get(xfk["columns"][0])) if via else []
                    if (direct and standalone_choices(target_table, direct)
                            and direct[0].get(fk['references_columns'][0]) not in (exclude or ())):
                        return direct[0]
            # Target rows belong to the anchor parent (accounts of this household), directly or
            # through one table in between (billing accounts of this customer's accounts).
            owned = None
            owned_references = [] if tables[target_table].get('shared_reference', False) else tables[target_table].get('foreign_keys', [])
            for tfk in owned_references:
                if tfk["references_table"] == anchor_table:
                    owned = rows_with(target_table, tfk["columns"][0], anchor_parent.get(tfk["references_columns"][0]))
                    break
            if owned is None:
                for tfk in owned_references:
                    middle = tfk["references_table"]
                    if middle in (target_table, anchor_table) or middle not in tables or len(tfk["columns"]) != 1:
                        continue
                    mfk = next((f for f in tables[middle].get("foreign_keys", []) if f["references_table"] == anchor_table and len(f["columns"]) == 1), None)
                    if mfk is None:
                        continue
                    middles = rows_with(middle, mfk["columns"][0], anchor_parent.get(mfk["references_columns"][0]))
                    owned = [r for m in middles for r in rows_with(target_table, tfk["columns"][0], m.get(tfk["references_columns"][0]))]
                    break
            if owned is None and packs is not None and not tables[target_table].get('shared_reference', False):
                # Neither points at the other: take target rows of the same customer (a ticket's
                # credit goes on that customer's billing account).
                owned = same_owner(anchor_table, anchor_parent, target_table)
            if owned is not None:
                candidates = owned
        nullable = all(_column(tables[name_of[id(fk)]], c).get("nullable", True) for c in fk["columns"])
        declared_catalog = bool(world.volumes.get(target_table, {}).get('catalog_entries'))
        if nullable and not is_entity(target_table) and anchor_fk is not None and not declared_catalog:
            # An optional link to an event (a work order's ticket, an adjustment's ticket) is set only
            # when the row has a related event from the last weeks; otherwise it stays empty.
            if candidates is global_candidates:
                return None
            candidates = [c for c in candidates if c["__start"] <= at and (at - c["__start"]).days <= 30]
        if not candidates:
            return None
        # Prefer parents that share an attribute with the row's owner (a usage record's cell is
        # in its subscriber's home region), most of the time.
        if anchor_parent is not None and anchor_fk is not None:
            for target_col, value in affinity(anchor_fk["references_table"], anchor_parent, target_table):
                near = ([c for c in rows_with(target_table, target_col, value) if c in candidates]
                        if candidates is not global_candidates else
                        standalone_choices(target_table, rows_with(target_table, target_col, value)))
                if near and rng.uniform(*key, target_table, "near") < 0.85:
                    candidates = near
                break
        candidates = standalone_choices(target_table, candidates)
        if exclude:
            candidates = [c for c in candidates if c.get(fk['references_columns'][0]) not in exclude]
            if not candidates:
                return None
        nullable = all(_column(tables[name_of[id(fk)]], c).get("nullable", True) for c in fk["columns"])
        for attempt in range(8):
            pick = candidates[rng.integer(0, len(candidates) - 1, *key, target_table, salt, attempt)]
            if pick["__start"] <= at and (pick["__end"] is None or pick["__end"] >= at):
                return pick
        if len(candidates) <= 64:
            # A few candidates (a customer's accounts): look at all of them before giving up.
            alive = [c for c in candidates if c["__start"] <= at and (c["__end"] is None or c["__end"] >= at)]
            if alive:
                return alive[rng.integer(0, len(alive) - 1, *key, target_table, salt, "alive")]
        if nullable:
            return None  # an optional reference stays empty rather than point at a closed parent
        if len(candidates) <= 64:
            # The one that opened first (or closest to the row's time) moves the row least.
            return min(candidates, key=lambda c: (c["__start"] > at, abs((c["__start"] - at).total_seconds())))
        return candidates[rng.integer(0, len(candidates) - 1, *key, target_table, salt, "any")]

    owner_index: dict[tuple[str, str], dict[int, list[dict[str, Any]]]] = {}

    def same_owner(anchor_table: str, anchor_row: dict[str, Any], target_table: str) -> list[dict[str, Any]] | None:
        """Rows of ``target_table`` that belong to the same customer as ``anchor_row``."""
        owner_table = packs.table("customer")
        if not owner_table or owner_table not in data or tables[target_table].get('shared_reference', False):
            return None
        owner = anchor_row if anchor_table == owner_table else packs.owner(data, anchor_row, anchor_table, owner_table)
        if owner is None:
            return None
        if target_table == owner_table:
            return [owner]
        if (target_table, owner_table) not in owner_index or len(data.get(target_table, [])) != owner_index[(target_table, owner_table)].get(-1):
            index: dict[int, list[dict[str, Any]]] = defaultdict(list)
            for r in data.get(target_table, []):
                o = packs.owner(data, r, target_table, owner_table)
                if o is not None:
                    index[id(o)].append(r)
            index[-1] = len(data.get(target_table, []))  # type: ignore[assignment]
            owner_index[(target_table, owner_table)] = index
        index = owner_index[(target_table, owner_table)]
        # No owner mapping means the table can be shared. A mapped table with no rows
        # for this owner must stay empty rather than borrow another owner's inventory.
        return index.get(id(owner), []) if len(index) > 1 else None

    name_of = {id(fk): t["name"] for t in spec["tables"] for fk in t.get("foreign_keys", [])}
    affinity_plans: dict[tuple[str, str], list[tuple[str, tuple[str, ...]]]] = {}

    def attribute_columns(table: dict[str, Any]) -> dict[str, str]:
        keys = set(table.get("primary_key", [])) | {c for fk in table.get("foreign_keys", []) for c in fk["columns"]}
        return {_stem(c["name"]): c["name"] for c in table["columns"]
                if c.get("role") in {"category", "other"} and c["name"] not in keys and c["type"] == "string"}

    def affinity(anchor_table: str, anchor_row: dict[str, Any], target_table: str) -> list[tuple[str, Any]]:
        """(target column, value) pairs the target should match, from the anchor or its parents."""
        plan_key = (anchor_table, target_table)
        if plan_key not in affinity_plans:
            wanted = attribute_columns(tables[target_table])
            plan: list[tuple[str, tuple[str, ...]]] = []
            for stem, column in attribute_columns(tables[anchor_table]).items():
                if stem in wanted and stem in VOCABULARY:
                    plan.append((wanted[stem], (column,)))
            for afk in tables[anchor_table].get("foreign_keys", []):
                parent = afk["references_table"]
                if len(afk["columns"]) != 1 or parent == target_table or parent not in tables:
                    continue
                for stem, column in attribute_columns(tables[parent]).items():
                    if stem in wanted and stem in VOCABULARY and all(p[0] != wanted[stem] for p in plan):
                        plan.append((wanted[stem], (afk["columns"][0], parent, afk["references_columns"][0], column)))
            affinity_plans[plan_key] = plan
        pairs = []
        for target_col, path in affinity_plans[plan_key]:
            if len(path) == 1:
                value = anchor_row.get(path[0])
            else:
                owner = rows_with(path[1], path[2], anchor_row.get(path[0]))
                value = owner[0].get(path[3]) if owner else None
            if value is not None:
                pairs.append((target_col, value))
        return pairs

    catalogs = {n for n, t in tables.items() if _is_catalog(t)} | ({packs.table("offering")} - {None} if packs else set())

    def repeat_rows(name: str, table: dict[str, Any], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Follow-ups from a table to itself (a customer calls again about the same thing): a copy of
        the source row later on, with a new key, its times moved, the effect's preset applied and its
        ``redraw`` columns drawn again. Copies whose parents have ended by then are dropped."""
        out: list[dict[str, Any]] = []
        times = [c for c in table["columns"] if c["type"] in {"date", "timestamp"} and c["name"] not in table.get("primary_key", [])]
        pk = table.get("primary_key", [])
        for e_index, effect in enumerate(packs.binding.get("effects", [])):
            if effect.get("type") != "follow_up" or effect.get("from") != name or effect.get("to") != name:
                continue
            low, high = (float(h) for h in effect.get("after_hours", [0, 24]))
            for s_index, source in enumerate(rows):
                if not all(str(source.get(c)) in {str(v) for v in vals} for c, vals in effect.get("where", {}).items()):
                    continue
                if rng.uniform("repeat", e_index, s_index) >= float(effect.get("share", 1.0)):
                    continue
                shift = timedelta(hours=low + (high - low) * rng.uniform("repeat-delay", e_index, s_index))
                at = source["__start"] + shift
                if at > world.end_ts or (source["__end"] is not None and source["__end"] + shift > world.end_ts):
                    continue
                gone = False
                for fk in _parents(table):
                    if len(fk["columns"]) != 1 or source.get(fk["columns"][0]) is None:
                        continue
                    parent = rows_with(fk["references_table"], fk["references_columns"][0], source[fk["columns"][0]])
                    if parent and not alive_at(parent[0], at):
                        gone = True
                        break
                if gone:
                    continue
                row = dict(source)
                key = (name, f"repeat{e_index}.{s_index}")
                for column in pk:
                    row[column] = _key_value(_column(table, column), rng, name, column, key[1])
                for column in times:
                    if row.get(column["name"]) is not None:
                        row[column["name"]] = _cast(column, _as_ts(row[column["name"]]) + shift)
                row["__start"] = at
                row["__end"] = source["__end"] + shift if source["__end"] is not None else None
                for column, value in effect.get("preset", {}).items():
                    row[column] = value
                for column_name in effect.get("redraw", []):
                    column = _column(table, column_name)
                    values = column.get("allowed_values") or []
                    if values:
                        row[column_name] = rng.choice(values, *key, column_name, weights=_ranked_weights(values, rng, _stem(column_name), column))
                out.append(row)
        return out

    def alive_at(row: dict[str, Any], at: datetime | None) -> bool:
        return at is None or (row["__start"] <= at and (row["__end"] is None or row["__end"] >= at))

    def agree_references(only: set[str] | None = None) -> None:
        """References in one row agree with each other, after every table exists.

        A reference to a specification follows what the row's customer has (an SLA covers a service
        type the customer uses), and a row that references two things sharing a specification takes
        a matching pair (an SLA violation is on one of that customer's services of the SLA's type).
        Tables a pack builds keep the pack's choices.
        """
        bound = {c["table"] for c in packs.concepts.values()}
        matched_columns = {(effect['table'], effect['column'])
                           for index, effect in enumerate(packs.binding.get('effects', []))
                           if effect.get('type') == 'match' and effect.get('attribute')
                           and index in packs.__dict__.get('_matched', set())}
        from .effects import history_match_references
        matched_columns.update(history_match_references(packs))
        # Price lists: tables of prices or rates under a catalog row (an offering's prices).
        priced = {n for n, t in tables.items() if any(w in n.split(".")[-1] for w in ("price", "rate", "tariff"))
                  and any(f["references_table"] in catalogs for f in _parents(t))}
        roots = {n for n, t in tables.items() if not _parents(t)}
        owner_table = packs.table("customer")
        holding = packs.table("subscription")
        # What a customer has: tables that hang off their subscriptions (the services on a product).
        held_tables = {t for t, tt in tables.items() if any(f["references_table"] == holding for f in _parents(tt))} if holding else set()
        for name in order:
            if (name in settled_references or (only is not None and name not in only)
                    or name in bound or name in roots or name == owner_table or not data.get(name)):
                continue
            table = tables[name]
            single = [f for f in _parents(table) if len(f["columns"]) == 1 and f["references_table"] in data]
            # 1. a specification the customer has
            for fk in single:
                target = fk["references_table"]
                if (fk['columns'][0] in table.get('primary_key', [])
                        or eligibility.managed(name, fk['columns'][0])
                        or (name, fk['columns'][0]) in matched_columns
                        or target not in roots or target in catalogs or target == owner_table or name in held_tables
                        or _is_identity(target.split(".")[-1].lower())):
                    continue
                users = [(t, f) for t in sorted(held_tables) if t != name and t in data
                         for f in _parents(tables[t]) if len(f["columns"]) == 1 and f["references_table"] == target]
                if not users:
                    continue
                for r_index, row in enumerate(data[name]):
                    if id(row) in routed_rows:
                        continue
                    for user, ufk in users:
                        held = same_owner(name, row, user)
                        ids = {h.get(ufk["columns"][0]) for h in held or []} - {None}
                        if not ids:
                            continue
                        if row.get(fk["columns"][0]) not in ids:
                            options = [r for i in sorted(ids, key=str) for r in rows_with(target, fk["references_columns"][0], i)
                                       if alive_at(r, row.get("__start"))]
                            if options:
                                row[fk["columns"][0]] = rng.choice(options, name, r_index, "agree-pick")[fk["references_columns"][0]]
                        break
            # 2. two references that share a specification take a matching pair
            for first in single:
                for second in single:
                    if first is second or first["references_table"] == second["references_table"]:
                        continue
                    if (second['columns'][0] in table.get('primary_key', [])
                            or eligibility.managed(name, second['columns'][0])
                            or (name, second['columns'][0]) in matched_columns):
                        continue
                    a_table, b_table = first["references_table"], second["references_table"]
                    shared = [(fa, fb) for fa in _parents(tables[a_table]) for fb in _parents(tables[b_table])
                              if len(fa["columns"]) == 1 and len(fb["columns"]) == 1 and fa["references_table"] == fb["references_table"]
                              and (fa["references_table"] in roots or fa["references_table"] in catalogs)
                              and fa["references_table"] != owner_table]
                    if not shared:
                        continue
                    catalog_shared = [(left, right) for left, right in shared
                                      if left['references_table'] in catalogs]
                    first_optional = all(_column(table, c).get('nullable', True) for c in first['columns'])
                    second_optional = all(_column(table, c).get('nullable', True) for c in second['columns'])
                    if catalog_shared and first_optional and not second_optional:
                        # Optional context never reassigns the required business parent.
                        continue
                    fa, fb = shared[0]
                    for r_index, row in enumerate(data[name]):
                        if id(row) in routed_rows:
                            continue
                        a = rows_with(a_table, first["references_columns"][0], row.get(first["columns"][0]))
                        if not a or row.get(second["columns"][0]) is None:
                            continue
                        want = a[0].get(fa["columns"][0])
                        b = rows_with(b_table, second["references_columns"][0], row.get(second["columns"][0]))
                        if catalog_shared and not first_optional and second_optional:
                            from .catalog_context import compatible_context
                            scopes = [(left['columns'][0], right['columns'][0]) for left, right in catalog_shared]
                            context_start = next((c['name'] for role in ('created_at', 'start_time')
                                                  for c in tables[b_table]['columns']
                                                  if c.get('role') == role and c['type'] in {'date', 'timestamp'}), None)
                            context_end = next((c['name'] for c in tables[b_table]['columns']
                                                if c.get('role') == 'end_time' and c['type'] in {'date', 'timestamp'}), None)
                            if not b or not compatible_context(a[0], b[0], scopes, row,
                                                               admission_only=True, start_column=context_start,
                                                               end_column=context_end):
                                row[second['columns'][0]] = None
                            continue
                        if b and b[0].get(fb["columns"][0]) == want:
                            continue
                        # The same customer's rows, or for a catalog (a plan's prices) any row of it.
                        pool = same_owner(name, row, b_table) or (rows_with(b_table, fb["columns"][0], want) if b_table in priced else [])
                        options = [r for r in standalone_choices(b_table, pool)
                                   if r.get(fb["columns"][0]) == want and alive_at(r, row.get("__start"))]
                        if options:
                            row[second["columns"][0]] = rng.choice(options, name, r_index, "pair")[second["references_columns"][0]]
            # 3. a price taken from a price list carries that price (a product's price is its plan's)
            amounts = [c["name"] for c in table["columns"] if c.get("role") == "amount"]
            for fk in single:
                if fk["references_table"] not in priced:
                    continue
                listed = {c["name"] for c in tables[fk["references_table"]]["columns"] if c.get("role") == "amount"}
                for column in (c for c in amounts if c in listed):
                    for row in data[name]:
                        source = rows_with(fk["references_table"], fk["references_columns"][0], row.get(fk["columns"][0]))
                        if source and source[0].get(column) is not None:
                            row[column] = source[0][column]

    # Optional references a row often lacks: {table: {id(fk): share of rows left empty}}.
    optional_share: dict[str, dict[int, float]] = {}
    for tname, t in tables.items():
        shares: dict[int, float] = {}
        fks = _parents(t)
        for fk in fks:
            cols = [_column(t, c) for c in fk["columns"]]
            if not all(c.get("nullable", True) for c in cols):
                continue
            target_short = fk["references_table"].split(".")[-1].lower()
            if cols[0].get("null_share") is not None:
                shares[id(fk)] = float(cols[0]["null_share"])
            elif (fk["columns"][0].lower() != f"{target_short}_id"
                  and any(f is not fk and f["references_table"] == fk["references_table"]
                          and f["columns"][0].lower() == f"{target_short}_id" for f in fks)):
                shares[id(fk)] = 0.6  # trade_in_device_id beside device_id
        optional_share[tname] = shares

    # Name/value characteristic tables: a definition table lists the characteristics of each
    # specification (download speed for home internet), from its "characteristics" setting; a value
    # table holds one row per characteristic of each product or service on that specification.
    plans: dict[str, dict[str, Any] | None] = {}

    def characteristic_plan(name: str) -> dict[str, Any] | None:
        if name in plans:
            return plans[name]
        table, plan = tables[name], None
        if table.get("characteristics"):
            setting = table["characteristics"]
            spec_fk = next((f for f in _parents(table) if len(f["columns"]) == 1), None)
            if spec_fk is not None:
                plan = {"kind": "definition", "setting": setting, "fk": spec_fk,
                        "items": setting.get("items", []), "by": setting.get("by")}
        else:
            for fk in _parents(table):
                definition = tables.get(fk["references_table"])
                if len(fk["columns"]) != 1 or not definition or not definition.get("characteristics"):
                    continue
                keys = set(table.get("primary_key", [])) | {c for f in _parents(table) for c in f["columns"]}
                value_col = next((c["name"] for c in table["columns"] if c["type"] == "string" and "value" in c["name"].lower()
                                  and c["name"] not in keys), None)
                instance_fk = next((f for f in _parents(table) if f is not fk and len(f["columns"]) == 1
                                    and not _column(table, f["columns"][0]).get("nullable", True)), None)
                if value_col and instance_fk:
                    plan = {"kind": "values", "definition": fk["references_table"], "def_fk": fk,
                            "instance_fk": instance_fk, "value_col": value_col}
                break
        plans[name] = plan
        return plan

    def spec_path(instance_table: str, spec_table: str) -> list[dict[str, Any]] | None:
        """Foreign keys from an instance (a product) to its specification, at most two hops."""
        for fk in _parents(tables[instance_table]):
            if len(fk["columns"]) == 1 and fk["references_table"] == spec_table:
                return [fk]
        for fk in _parents(tables[instance_table]):
            middle = fk["references_table"]
            if len(fk["columns"]) != 1 or middle not in tables:
                continue
            for mfk in _parents(tables[middle]):
                if len(mfk["columns"]) == 1 and mfk["references_table"] == spec_table:
                    return [fk, mfk]
        return None

    def follow(row: dict[str, Any] | None, path: list[dict[str, Any]]) -> list[dict[str, Any] | None]:
        """The rows reached along ``path`` from ``row``, one per hop."""
        reached: list[dict[str, Any] | None] = []
        for fk in path:
            found = rows_with(fk["references_table"], fk["references_columns"][0], row.get(fk["columns"][0])) if row else []
            row = found[0] if found else None
            reached.append(row)
        return reached

    def characteristic_skeletons(name: str, anchor_fk: dict[str, Any] | None) -> list[dict[str, Any]]:
        plan, table = characteristic_plan(name), tables[name]
        out: list[dict[str, Any]] = []
        if plan["kind"] == "definition":
            fk, by = plan["fk"], plan["by"]
            if anchor_fk is not fk:
                return out
            columns = {c["name"].lower(): c["name"] for c in table["columns"]}
            name_col = next((c["name"] for c in table["columns"] if c.get("role") == "name"), columns.get("name"))
            for p_index, parent in enumerate(data[fk["references_table"]]):
                for k, item in enumerate(plan["items"]):
                    if item.get("for") and str(parent.get(by)) not in {str(v) for v in item["for"]}:
                        continue
                    preset: dict[str, Any] = {name_col: item["name"], "__item": item}
                    for lower, real in columns.items():
                        if lower == "value_type":
                            preset[real] = item.get("value_type", "string")
                        elif "unit" in lower:
                            preset[real] = item.get("unit")
                        elif lower == "allowed_values":
                            preset[real] = "|".join(str(v) for v in item.get("values", []))
                        elif "configurable" in lower:
                            preset[real] = bool(item.get("configurable", False))
                        elif lower in ("characteristic_value", "default_value", "value") and item.get("values"):
                            preset[real] = str(item.get("default", item["values"][0]))
                    out.append({"__parent": parent, "__start": parent["__start"], "__end": None, "__i": f"{p_index}.c{k}",
                                "__preset": preset})
            return out
        definition, def_fk, instance_fk = plan["definition"], plan["def_fk"], plan["instance_fk"]
        if anchor_fk is not instance_fk:
            return out
        spec_fk = characteristic_plan(definition)["fk"]
        path = spec_path(instance_fk["references_table"], spec_fk["references_table"])
        if path is None:
            return out
        from .characteristic_lifetimes import implicit_value_lifecycle
        inherited_value = implicit_value_lifecycle(table) is not None
        for p_index, instance in enumerate(data[instance_fk["references_table"]]):
            spec_row = follow(instance, path)[-1]
            if spec_row is None:
                continue
            for k, d in enumerate(rows_with(definition, spec_fk["columns"][0], spec_row.get(spec_fk["references_columns"][0]))):
                out.append({"__parent": instance, "__start": instance["__start"], "__end": None, "__i": f"{p_index}.c{k}",
                            "__preset": {def_fk["columns"][0]: d[def_fk["references_columns"][0]]}})
                if inherited_value:
                    out[-1]['__characteristic_lifecycle'] = True
        return out

    def characteristic_values() -> None:
        """Each value row's value, from its characteristic's values: shared by every product on one
        plan unless the characteristic is set per product; an ordered one (a speed tier) rises with
        the plan's price."""
        for name in order:
            plan = characteristic_plan(name)
            if not plan or plan["kind"] != "values" or name not in data:
                continue
            definition, def_fk, instance_fk = plan["definition"], plan["def_fk"], plan["instance_fk"]
            spec_fk = characteristic_plan(definition)["fk"]
            path = spec_path(instance_fk["references_table"], spec_fk["references_table"]) or []
            catalog_fk = path[0] if len(path) == 2 else None
            prices = catalog_prices(catalog_fk["references_table"]) if catalog_fk else {}
            # A service on a specification of its own (a fiber service) reaches its priced plan
            # through the product it realises: an ordered value (a speed tier) ranks by that plan.
            via = None
            if catalog_fk is None:
                for fk in _parents(tables[instance_fk["references_table"]]):
                    middle = fk["references_table"]
                    if len(fk["columns"]) != 1 or middle not in tables or (path and fk is path[0]):
                        continue
                    cfk = next((m for m in _parents(tables[middle]) if len(m["columns"]) == 1 and m["references_table"] in catalogs
                                and catalog_prices(m["references_table"])), None)
                    if cfk is not None:
                        via, prices = [fk, cfk], catalog_prices(cfk["references_table"])
                        break
            ranks: dict[int, dict[Any, float]] = {}
            for r_index, row in enumerate(data[name]):
                found = rows_with(definition, def_fk["references_columns"][0], row.get(def_fk["columns"][0]))
                item = found[0].get("__item") if found else None
                if not item or not item.get("values"):
                    continue
                values = [str(v) for v in item["values"]]
                instance = rows_with(instance_fk["references_table"], instance_fk["references_columns"][0], row.get(instance_fk["columns"][0]))
                catalog = follow(instance[0], path)[0] if instance and catalog_fk else None
                ckey = catalog.get(catalog_fk["references_columns"][0]) if catalog else None
                if via is not None and item.get("ordered") and instance:
                    reached = follow(instance[0], via)[-1]
                    vkey = reached.get(via[1]["references_columns"][0]) if reached else None
                    if vkey is not None:
                        if id(item) not in ranks:
                            # Plans of the services with this characteristic, cheapest first.
                            middle = sorted(prices.values())[len(prices) // 2] if prices else 0.0
                            keys = sorted({k for k in (
                                (lambda r: r.get(via[1]["references_columns"][0]) if r else None)(follow(i, via)[-1])
                                for d in data[definition] if d.get("__item") is item
                                for i in rows_with(instance_fk["references_table"], (path[0] if path else spec_fk)["columns"][0], d.get(spec_fk["columns"][0])))
                                if k is not None}, key=lambda k: (prices.get(k, middle), str(k)))
                            ranks[id(item)] = {k: i / max(1, len(keys)) for i, k in enumerate(keys)}
                        position = ranks[id(item)].get(vkey, 0.5)
                        row[plan["value_col"]] = values[min(len(values) - 1, int(position * len(values)))]
                        continue
                if item.get("ordered") and ckey is not None and prices:
                    if id(item) not in ranks:
                        # Plans on a specification with this characteristic, cheapest first.
                        specs = {d.get(spec_fk["columns"][0]) for d in data[definition] if d.get("__item") is item}
                        mfk = path[1]
                        keys = [c.get(catalog_fk["references_columns"][0]) for c in standalone_choices(
                                catalog_fk["references_table"], data[catalog_fk["references_table"]])
                                if c.get(mfk["columns"][0]) in specs]
                        middle = sorted(prices.values())[len(prices) // 2] if prices else 0.0
                        keys.sort(key=lambda k: (prices.get(k, middle), str(k)))
                        ranks[id(item)] = {k: i / max(1, len(keys)) for i, k in enumerate(keys)}
                    position = ranks[id(item)].get(ckey, 0.5)
                    row[plan["value_col"]] = values[min(len(values) - 1, int(position * len(values)))]
                    continue
                weights = [float(w) for w in item.get("weights", [])] or None
                owner_key = ckey if ckey is not None and not item.get("per_instance") else (name, r_index)
                row[plan["value_col"]] = rng.choice(values, "characteristic", item["name"], owner_key, weights=weights)

    price_cache: dict[str, dict[Any, float]] = {}

    def catalog_prices(catalog_table: str) -> dict[Any, float]:
        """Current price per catalog row (a plan's latest recurring price), from a table of its prices."""
        if catalog_table in price_cache:
            return price_cache[catalog_table]
        found: dict[Any, float] = {}
        # A table named for prices first (offering prices), before others with amounts (agreement items).
        for tname, t in sorted(tables.items(), key=lambda kv: "price" not in kv[0].split(".")[-1]):
            fk = next((f for f in _parents(t) if f["references_table"] == catalog_table and len(f["columns"]) == 1), None)
            amount = next((c["name"] for c in t["columns"] if c.get("role") == "amount"), None)
            if fk is None or amount is None or not data.get(tname):
                continue
            # The recurring price when rows carry a price type (not a one-time activation fee).
            kind = next((c["name"] for c in t["columns"] if c.get("allowed_values")
                         and any("recurr" in str(v).lower() for v in c["allowed_values"])), None)
            latest: dict[Any, dict[str, Any]] = {}
            for r in standalone_choices(tname, data[tname]):
                if not (isinstance(r.get(amount), (int, float)) or hasattr(r.get(amount), "__float__")):
                    continue
                if kind and "recurr" not in str(r.get(kind)).lower():
                    continue
                k = r.get(fk["columns"][0])
                if k not in latest or r.get("__start", datetime.min) >= latest[k].get("__start", datetime.min):
                    latest[k] = r
            found = {k: float(r[amount]) for k, r in latest.items()}
            break
        price_cache[catalog_table] = found
        return found
    for completed_index, name in enumerate(order, 1):
        table = tables[name]
        volume = {"rows": 0} if name == credit_ledger else world.volumes.get(name) or {"rows": 10}
        parents = [fk for fk in _parents(table) if position.get(fk["references_table"], 10**9) < position[name]]
        back_refs = [fk for fk in _parents(table) if position.get(fk["references_table"], -1) > position[name]]
        anchor = next((fk for fk in parents if fk["references_table"] == volume.get("per")), parents[0] if parents else None)
        if name == roaming_trips.table:
            anchor = next((fk for fk in parents if fk['references_table'] == roaming_trips.parent
                           and fk['columns'] == roaming_trips.anchor['columns']), None)
            if anchor is None:
                raise ValueError('roaming_trips: configured parent is unavailable in dependency order')
        if 'where_not' in volume:
            from .volume_filters import validate_where_not
            validate_where_not(tables, anchor['references_table'] if anchor else None, volume)
            if 'rows' in volume:
                raise ValueError(f'{name}: volume where_not requires parent-based generation')

        # 1. one skeleton per row: its anchor parent and its lifetime
        skeletons: list[dict[str, Any]] = []
        pk_cols = table.get("primary_key", [])
        coded_key = _column(table, pk_cols[0]).get("allowed_values") if len(pk_cols) == 1 else None
        resource_override = subscriber_resources.enabled and name in subscriber_resources.replaced
        if packs and name == packs.collection_timeline.table:
            # Freeze financial relationships before planning cash-backed native
            # episodes. A final readback checks the resulting financial facts.
            agree_references(packs.collection_timeline.dependencies)
            settled_references.update(packs.collection_timeline.dependencies)
            value_index.clear()
            owner_index.clear()
        from_pack = packs.skeletons_for(name, data, world, rng) if packs and not resource_override else None
        behavior_data = subscriber_resources.behavior_data(name, data)
        behavior_rows = behaviors.build(name, behavior_data, world, rng) if not resource_override else None
        behavior_cfg = behaviors.by_table.get(name) if not resource_override else None
        generic_additions = None
        if behavior_rows is not None:
            if behavior_cfg.get('kind') == 'records' and behavior_cfg.get('augment') and from_pack is None:
                generic_additions = behavior_rows
            elif behavior_cfg.get("augment"):
                excluded = behavior_cfg.get("exclude_types", [])
                type_col = packs.col("invoice_line", "type") if packs else None
                from_pack = [r for r in (from_pack or []) if r.get("__preset", {}).get(type_col) not in excluded] + behavior_rows
            else:
                from_pack = behavior_rows
        partition_parent = subtype_partitions.parent(name)
        if partition_parent is not None:
            from_pack = subtype_partitions.skeletons(name, data, rng)
        portfolio_rows = portfolio_billing.skeletons(name, data)
        if portfolio_rows is not None:
            from_pack = portfolio_rows
        attachment_rows = record_attachments.skeletons(name, data)
        if attachment_rows is not None:
            from_pack = attachment_rows
        component_rows = association_children.skeletons(name, data)
        if component_rows is not None:
            from_pack = component_rows
        cash_rows = bill_cashflow.skeletons(name, data)
        if cash_rows is not None:
            from_pack = cash_rows
        if from_pack is not None:
            parent_table = name if cash_rows is not None or portfolio_rows is not None or component_rows is not None or attachment_rows is not None else partition_parent or (behavior_cfg["parent"] if behavior_cfg else packs.parent_table(name))
            anchor = next((fk for fk in parents if fk["references_table"] == parent_table
                           and (not behavior_cfg or not behavior_cfg.get("parent_column")
                                or fk["columns"] == [behavior_cfg["parent_column"]])), None)
            skeletons = from_pack if anchor is not None or parent_table == name else []
            if anchor is None and cash_rows is None and portfolio_rows is None and component_rows is None and attachment_rows is None:
                from_pack = None  # the parent is not referenced in this order; generate generically
        child_churn = None
        if anchor is not None and 'rows' not in volume and 'churn_share' in volume:
            child_churn = volume['churn_share']
            if (isinstance(child_churn, bool) or not isinstance(child_churn, (int, float))
                    or not math.isfinite(child_churn) or not 0 <= child_churn <= 1):
                raise ValueError(f'{name}: churn_share requires a finite share between zero and one')
            if from_pack is not None:
                raise ValueError(f'{name}: parented churn_share requires generic generation')
            for policy in ('end_share', 'expiry', 'durations'):
                if table.get(policy) is not None:
                    raise ValueError(f'{name}: churn_share cannot combine with table {policy}')
            child_end_cols = [c for c in table['columns'] if c.get('role') == 'end_time'
                              and c['type'] in {'date', 'timestamp'}]
            if not child_end_cols or any(not column.get('nullable', True) for column in child_end_cols):
                raise ValueError(f'{name}: parented churn_share requires nullable lifecycle end columns')
        if from_pack is not None:
            pass
        elif anchor is None and len(pk_cols) == 1 and _column(table, pk_cols[0]).get("type") == "date":
            # A table keyed by a date alone (a calendar) has one row per day of the window.
            for d in range(window_days):
                day = world.start_ts + timedelta(days=d)
                skeletons.append({"__parent": None, "__start": day, "__end": None, "__i": d,
                                  "__preset": {pk_cols[0]: day.date()}})
        elif anchor is None or "rows" in volume:
            count = int(volume.get("rows", world.customers))
            if coded_key:
                count = min(count, len(coded_key))  # a code table holds exactly its codes
            if 'churn_share' in volume and table.get('end_share') is not None:
                raise ValueError(f'{name}: root churn_share cannot combine with table end_share')
            root_churn = volume.get('churn_share', world.churn_share)
            if (isinstance(root_churn, bool) or not isinstance(root_churn, (int, float))
                    or not math.isfinite(root_churn) or not 0 <= root_churn <= 1):
                raise ValueError(f'{name}: churn_share requires a finite share between zero and one')
            joiners = 0
            for i in range(count):
                is_root_entity = count >= max(50, world.customers // 2)
                if is_root_entity:
                    # Long-lived entities: most joined before the window, some during it. Tenure falls
                    # off gently (a truncated exponential), so about as many joined in the months just
                    # before the window as join during it, and none pile up at the oldest date.
                    cap, scale = 365 * world.history_years, 365 * world.history_years * 1.4
                    u = rng.uniform(name, i, "tenure")
                    days_before = int(-scale * math.log(1 - u * (1 - math.exp(-cap / scale))))
                    joined = world.start_ts - timedelta(days=min(days_before, int(cap)))
                    # New customers join at about the rate others leave, plus modest growth.
                    if rng.uniform(name, i, "joins-in-window") < (world.churn_share + world.net_growth_share) * window_days / 90:
                        # Spread evenly over the window (a low-discrepancy sequence), so one month does
                        # not get twice the joins of the next by chance.
                        point = (rng.uniform(name, "join-offset") + joiners * 0.6180339887498949) % 1.0
                        joined = world.start_ts + timedelta(days=int(point * window_days))
                        joiners += 1
                    ended = None
                    if rng.uniform(name, i, "leaves") < root_churn * window_days / 90:
                        leave = world.start_ts + timedelta(days=rng.integer(0, window_days - 1, name, i, "leave-day"),
                                                           hours=rng.integer(8, 20, name, i, "leave-hour"),
                                                           minutes=rng.integer(0, 59, name, i, "leave-minute"))
                        ended = max(leave, joined + timedelta(days=1))
                        if ended > world.end_ts:
                            ended = None
                else:
                    # Network sites are built over decades; catalogs and code lists are younger.
                    oldest = 7300 if any(w in name.split(".")[-1].lower() for w in NETWORK_WORDS) else 2000
                    joined = world.start_ts - timedelta(days=rng.integer(200, oldest, name, i, "ref-age"))
                    ended = None
                if volume.get('in_window'):
                    if 'age_days' in volume:
                        raise ValueError(f'{name}: in_window cannot combine with age_days')
                    joined = world.start_ts + timedelta(days=rng.integer(0, window_days - 1, name, i, 'window-day'))
                    ended = None
                if 'age_days' in volume:
                    ages = volume['age_days']
                    if (not isinstance(ages, (list, tuple)) or len(ages) != 2 or
                        not all(isinstance(v, int) and not isinstance(v, bool) for v in ages) or
                        ages[0] < 0 or ages[1] < ages[0]):
                        raise ValueError(f'{name}: age_days requires a nonnegative ordered integer pair')
                    low, high = ages
                    joined = world.start_ts - timedelta(days=rng.integer(low, high, name, i, 'age-days'))
                skeletons.append({"__parent": None, "__start": _business_time(joined, rng, name, i), "__end": ended, "__i": i,
                                  "__root_churn_planned": 'churn_share' in volume})
        elif period_is_month(table):
            # One row per parent per month it is alive for the whole month start (monthly summaries).
            months = sorted({date(d.year, d.month, 1) for d in (world.start + timedelta(days=k) for k in range(window_days))
                             if date(d.year, d.month, 1) >= world.start})
            period = period_column(table)
            for p_index, parent in enumerate(data[anchor["references_table"]]):
                if 'where_not' in volume and excluded_parent(tables[anchor['references_table']], parent, volume):
                    continue
                p_start, p_end = _lifetime(parent)
                for m_index, first in enumerate(months):
                    day = datetime.combine(first, time(0, 0))
                    if p_start <= day and (p_end is None or p_end >= day):
                        skeletons.append({"__parent": parent, "__start": day, "__end": None, "__i": f"{p_index}.m{m_index}",
                                          "__preset": {period: first}})
        elif period_column(table):
            # One row per parent per day it is alive in the window (daily usage, readings), for the
            # parents the volume's where allows (broadband use on internet services only).
            for p_index, parent in enumerate(data[anchor["references_table"]]):
                if volume.get("where") and not holds(tables[anchor["references_table"]], parent, volume["where"]):
                    continue
                if 'where_not' in volume and excluded_parent(tables[anchor['references_table']], parent, volume):
                    continue
                p_start, p_end = _lifetime(parent)
                for d in range(-world.lookback_days(name), window_days):
                    day = world.start_ts + timedelta(days=d)
                    if p_start < day + timedelta(days=1) and (p_end is None or p_end >= day):
                        skeletons.append({"__parent": parent, "__start": max(day, p_start), "__end": None, "__i": f"{p_index}.{d}"})
        elif characteristic_plan(name) is not None:
            skeletons = characteristic_skeletons(name, anchor)
        else:
            parent_rows = data[anchor["references_table"]]
            if volume.get("where"):
                # Only some parents have these rows (SLAs on business agreements, not consumer terms).
                parent_rows = [p for p in parent_rows if holds(tables[anchor["references_table"]], p, volume["where"])]
            if 'where_not' in volume:
                parent_rows = [p for p in parent_rows if not excluded_parent(tables[anchor['references_table']], p, volume)]
            exact_counts = None
            if volume.get("exact"):
                target = volume.get("total")
                if not isinstance(target, int) or isinstance(target, bool) or target < 0:
                    raise ValueError(f"{name}: exact volume requires a nonnegative integer total")
                if volume.get("spread") or volume.get("scale_by"):
                    raise ValueError(f"{name}: exact volume cannot combine spread or scale_by")
                entity = is_entity(name)
                earliest = (world.start_ts - timedelta(days=int(365 * world.history_years)) if entity and not volume.get('in_window') else
                            world.start_ts - timedelta(days=365 * 3) if target / max(1, len(parent_rows)) <= 2
                            and not volume.get("in_window") else world.start_ts)
                parent_rows = [p for p in parent_rows if max(p['__start'], earliest) < min(p['__end'] or world.end_ts, world.end_ts)]
                if target and not parent_rows:
                    raise ValueError(f"{name}: no eligible parents for exact total {target}")
                quotient, remainder = divmod(target, max(1, len(parent_rows)))
                ranked = sorted(range(len(parent_rows)), key=lambda i: rng.uniform(name, i, "exact-count"))
                selected = set(ranked[:remainder])
                exact_counts = [quotient + int(i in selected) for i in range(len(parent_rows))]
            lead = anchor["references_table"] in catalogs
            mean = float(volume["total"]) / max(1, len(parent_rows)) if "total" in volume else float(volume.get("mean", 1.2))
            entity = is_entity(name)
            scale_by = volume.get("scale_by")
            base_mean = mean
            for p_index, parent in enumerate(parent_rows):
                p_start, p_end = _lifetime(parent)
                if scale_by:
                    # More children for some parents: a severe incident hits more services.
                    factor = scale_by["factors"].get(str(path_value(tables[anchor["references_table"]], parent, scale_by["by"])))
                    mean = base_mean * float(factor if factor is not None else 1.0)
                # Children only exist while the parent does. Entities carry history from the
                # parent's start; frequent events fall inside the window.
                if entity and not volume.get('in_window'):
                    low = max(p_start, world.start_ts - timedelta(days=int(365 * world.history_years)))
                elif base_mean <= 2 and not volume.get("in_window"):
                    low = max(p_start, world.start_ts - timedelta(days=365 * 3))
                else:
                    low = max(p_start, world.start_ts)
                high = min(p_end or world.end_ts, world.end_ts)
                if name == roaming_trips.table:
                    trip_interval = roaming_trips.interval(data, parent)
                    if trip_interval is None:
                        continue
                    low, high = max(low, trip_interval[0]), min(high, trip_interval[1])
                if high <= low:
                    continue
                # Events spread over the last years under something that started inside them (a
                # customer who joined last month): the first comes as it starts (the order that
                # brought the customer), and later ones only in proportion to the time it has had.
                # Otherwise a new customer's orders crowd into its few weeks and pile up at the end.
                spread_from = world.start_ts - timedelta(days=365 * 3)
                recent = (not entity and base_mean <= 2 and not volume.get("in_window") and not volume.get("spread")
                          and is_entity(anchor["references_table"]) and p_start > spread_from)
                if exact_counts is not None:
                    n = exact_counts[p_index]
                elif volume.get("spread"):
                    # Some parents have many more than others (a few customers call care again and
                    # again): a Poisson count around a per-parent rate drawn with this spread.
                    sigma = float(volume["spread"])
                    rate = rng.lognormal(mean * math.exp(-sigma * sigma / 2), sigma, name, p_index, "rate")
                    n, u, term = 0, rng.uniform(name, p_index, "count"), math.exp(-rate)
                    total = term
                    while u > total and n < 1000:
                        n += 1
                        term *= rate / n
                        total += term
                else:
                    n = max(0, int(rng.lognormal(mean, 0.6, name, p_index, "children") + 0.5)) if mean > 1.5 else (
                        1 + (rng.uniform(name, p_index, "extra") < mean - 1) if mean >= 1 else int(rng.uniform(name, p_index, "has") < mean))
                if recent and n > 1 and exact_counts is None:
                    share = (high - low) / (world.end_ts - spread_from)
                    n = 1 + sum(rng.uniform(name, p_index, k, "recent") < share for k in range(n - 1))
                for j in range(n):
                    span = (high - low).total_seconds()
                    if (entity or recent) and j == 0:
                        # The first account, subscription or address opens soon after its parent.
                        start = low + timedelta(days=min(span / 86400, rng.lognormal(3.0, 1.5, name, p_index, "opens")))
                    else:
                        # A step of something that ends (an order's work, an incident's alarms) starts
                        # soon after it starts, not anywhere in its life: otherwise each level down an
                        # order chain gets half the time left.
                        early = 3 if p_end is not None and not is_entity(anchor["references_table"]) else 1
                        start = low + timedelta(seconds=span * rng.uniform(name, p_index, j, "start") ** early)
                    if start >= high:
                        # An entity's ordinary opening delay can exceed a short-lived parent.
                        # Sample inside the available interval instead of opening at its end.
                        start = low + (high - low) * rng.uniform(name, p_index, j, "start-within-lifetime")
                        if start >= high:  # a submicrosecond draw may round to the endpoint
                            start = low
                    unsnapped = start
                    start = _business_time(start, rng, name, p_index, j) if start.date() != low.date() else max(start, low)
                    # Business-hour snapping is a preference, not permission to outlive the parent.
                    start = start if low <= start < high else unsnapped
                    skeletons.append({"__parent": parent, "__start": start, "__end": None, "__i": f"{p_index}.{j}",
                                      **({"__lead": True} if lead and j == 0 else {}),
                                      **({"__fixed_start": True} if name == roaming_trips.table else {})})

        if 'catalog_entries' in volume:
            if from_pack is not None:
                raise ValueError(f'{name}: catalog_entries cannot augment a behavior or pack builder')
            skeletons.extend(catalog_skeletons(table, volume, world))

        if generic_additions is not None:
            for addition in generic_additions:
                addition['__records_addition'] = True
            skeletons.extend(generic_additions)

        # Rows that project behaviour code adds (follow-up contacts, repeat visits) go through
        # the same steps as generated rows, so they stay inside their parents' lifetimes.
        if packs:
            for k, extra in enumerate(packs.extra_skeletons(name, data, world, rng) or []):
                skeletons.append({"__end": None, "__preset": {}, **extra, "__i": f"extra.{k}.{extra.get('__i', '')}", "__extra": True})

        skeletons = association_events.extend(name, skeletons, data)
        skeletons = associated_reference_weights.extend(name, skeletons, data)
        skeletons = associated_followups.extend(name, skeletons, data)
        skeletons = associated_references.extend(name, skeletons, data, anchor=anchor)
        skeletons = commercial_promotions.prepare_skeletons(name, skeletons, data, anchor)

        def source_admission(skeleton):
            # Bound optional paid purchases by the core holding's mandatory public
            # relationships before sampling an opportunity. Ordinary core rows keep
            # their original keys and parent-selection draws.
            chosen = {}
            preset = skeleton.get('__preset', {})
            key = (name, skeleton['__i'])
            for i, fk in enumerate(parents):
                if all(_column(table, column).get('nullable', True) for column in fk['columns']):
                    chosen[i] = None
                elif fk is anchor and skeleton.get('__parent') is not None:
                    chosen[i] = skeleton['__parent']
                elif all(column in preset for column in fk['columns']):
                    pool = rows_with(fk['references_table'], fk['references_columns'][0], preset[fk['columns'][0]])
                    chosen[i] = next((row for row in pool if all(row.get(parent) == preset[child]
                        for child, parent in zip(fk['columns'], fk['references_columns']))), None)
                else:
                    chosen[i] = pick_parent(fk, skeleton.get('__parent'), anchor, skeleton['__start'], key, 0)
                if chosen[i] is None and not all(_column(table, column).get('nullable', True) for column in fk['columns']):
                    return None
            historical = behavior_cfg.get('historical_references', []) if behavior_cfg else []
            intervals, admission = selected_intervals(parents, chosen,
                skeleton.get('__meta', {}).get('expanded_lifetime'),
                skeleton.get('__meta', {}).get('records_reference_policies'))
            start = max([skeleton['__start']] + [intervals[i][0] for i, row in chosen.items()
                if row is not None and parents[i]['references_table'] not in historical])
            ends = [skeleton.get('__end')]
            for i, row in chosen.items():
                if row is None or parents[i]['references_table'] in historical:
                    continue
                if intervals[i][1] is not None and start >= intervals[i][1]:
                    return None
                if i not in admission and parents[i]['references_table'] not in catalogs and parents[i]['references_table'] not in table.get('completion_independent_of', []):
                    ends.append(intervals[i][1])
            end = min((value for value in ends if value is not None), default=None)
            if start > world.end_ts or end is not None and end <= start:
                return None
            references = {child: chosen[i][parent] for i, fk in enumerate(parents) if chosen[i] is not None
                for child, parent in zip(fk['columns'], fk['references_columns'])}
            return {'start': start, 'end': end, 'references': references}

        skeletons = commercial_funnel.prepare(name, skeletons, data, anchor, source_admission=source_admission)
        skeletons = exclusive_supply.prepare(name, skeletons, data, anchor)
        if name != subscriber_resources.usage_table:
            skeletons = subscriber_resources.prepare(name, skeletons, data)
        skeletons = behaviors.temporal(name, skeletons, anchor, data)
        if name == subscriber_resources.usage_table:
            skeletons = subscriber_resources.prepare(name, skeletons, data)

        # 2. columns
        pk = table.get("primary_key", [])
        rows: list[dict[str, Any]] = []
        unique_sets = [(columns, set()) for columns in
                       ([table['primary_key']] if table.get('primary_key') else []) + table.get('unique_keys', [])]
        by_role: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for column in table["columns"]:
            by_role[column.get("role", "other")].append(column)
        end_cols = [c for c in table["columns"] if c.get("role") == "end_time" and c["type"] in {"date", "timestamp"}]
        ordered_pairs = table.get("temporal_order", [])

        used_keys: set[tuple[Any, ...]] = set()
        # A subtype table's key is its parent's key (an individual is a party): one row per parent.
        subtype = bool(pk) and any(set(fk["columns"]) == set(pk) for fk in parents)
        seen_subtype_keys: set[tuple[Any, ...]] = set()
        fk_key_columns = {c for fk in parents for c in fk["columns"]}
        composite_fk_key = len(pk) > 1 and any(c in fk_key_columns for c in pk)
        period = period_column(table)
        for s in skeletons:
            key = (name, s["__i"])
            row: dict[str, Any] = {}
            anchor_parent = s["__parent"]
            start: datetime = s["__start"]

            # Foreign keys: the anchor parent first, then parents a pack chose, then other
            # parents consistent with the anchor (a subscription's account belongs to the same
            # household).
            preset: dict[str, Any] = s.get("__preset", {})
            inherited_followup = s.get('__meta', {}).get('followup_inherited', False)
            planned = from_pack is not None or s.get('__records_addition', False) or inherited_followup
            row_behavior_cfg = (None if generic_additions is not None and not s.get('__records_addition')
                                else behavior_cfg)
            chosen: dict[int, dict[str, Any] | None] = {}
            for attempt in range(6 if composite_fk_key else 1):
                chosen = {}
                for fk_index, fk in enumerate(parents):
                    if len(fk['columns']) == 1 and eligibility.managed(name, fk['columns'][0]):
                        if fk is anchor:
                            raise ValueError(f'{name}: an eligibility-managed reference cannot anchor events')
                        chosen[fk_index] = None
                    elif fk is anchor and anchor_parent is not None:
                        chosen[fk_index] = anchor_parent
                    elif all(c in preset for c in fk["columns"]):
                        value = preset[fk["columns"][0]]
                        found = rows_with(fk["references_table"], fk["references_columns"][0], value) if value is not None else []
                        found = [r for r in found if all(r.get(pc) == preset.get(cc) for cc, pc in zip(fk["columns"], fk["references_columns"]))]
                        chosen[fk_index] = found[0] if found else None
                    else:
                        chosen[fk_index] = pick_parent(fk, anchor_parent, anchor, start, key, attempt)
                if not composite_fk_key:
                    break
                combo = tuple(
                    _as_ts(preset.get(c, s["__start"])).date() if c == period else
                    next((chosen[i][fk["references_columns"][fk["columns"].index(c)]] for i, fk in enumerate(parents)
                          if c in fk["columns"] and chosen[i] is not None), None)
                    for c in pk
                )
                if combo not in used_keys:
                    used_keys.add(combo)
                    break
            else:
                continue  # no unique combination of parents left for this composite key

            missing_distinct = False
            for fk_index, fk in enumerate(parents):
                if len(fk['columns']) != 1:
                    continue
                column = _column(table, fk['columns'][0])
                other = column.get('different_from')
                if other is None:
                    continue
                excluded = {chosen[j][f['references_columns'][0]] for j, f in enumerate(parents)
                            if f['columns'] == [other] and chosen[j] is not None}
                target = chosen[fk_index]
                if target is not None and target[fk['references_columns'][0]] in excluded:
                    if column['name'] in preset:
                        raise ValueError(f"{name}.{column['name']}: preset violates different_from {other}")
                    chosen[fk_index] = pick_parent(fk, anchor_parent, anchor, start, key, 0, exclude=excluded)
                if chosen[fk_index] is None and not column.get('nullable', True):
                    missing_distinct = True
            if missing_distinct or any(chosen[i] is None and
                                       any(not _column(table, column).get('nullable', True) for column in fk['columns'])
                                       for i, fk in enumerate(parents)):
                continue  # a required related record is unavailable; never borrow another owner's inventory

            assigned_value_fields = None
            if s.get('__characteristic_lifecycle'):
                from .characteristic_lifetimes import assigned_value_references
                assigned_value_fields, chosen = assigned_value_references(
                    table, parents, chosen, preset, anchor, optional_share[name], rng, key)
                if any(chosen[i] is None and any(not _column(table, c).get('nullable', True) for c in fk['columns'])
                       for i, fk in enumerate(parents)):
                    raise ValueError(f'{name}: implicit characteristic lost a required reference during assignment')

            # The row lives inside every parent's lifetime. A catalog row's end (a plan withdrawn
            # from sale) stops new rows on it but does not end the rows already on it.
            historical = row_behavior_cfg.get("historical_references", []) if row_behavior_cfg else []
            linked = [t for i, t in chosen.items() if t is not None and parents[i]["references_table"] not in historical]
            independent = table.get('completion_independent_of', [])
            interval_policy = s.get('__meta', {}).get('expanded_lifetime')
            intervals, admission = selected_intervals(parents, chosen, interval_policy,
                s.get('__meta', {}).get('records_reference_policies'))
            lasting = [t for i, t in chosen.items() if t is not None and i not in admission
                       and parents[i]["references_table"] not in catalogs
                       and parents[i]["references_table"] not in historical
                       and parents[i]["references_table"] not in independent]
            start = max([start] + [intervals[i][0] for i, t in chosen.items() if t is not None
                and parents[i]['references_table'] not in historical])
            if s.get("__fixed_start") and start != s["__start"]:
                continue  # relationship routing was resolved at this time; do not move it to another one
            parent_end = min([intervals[i][1] for i, t in chosen.items() if t is not None
                and t in lasting and intervals[i][1] is not None], default=None)
            sale_end = min([t["__end"] for i, t in chosen.items() if t is not None and t["__end"] is not None
                            and parents[i]["references_table"] not in historical
                            and not (row_behavior_cfg and parents[i]["references_table"] in catalogs)], default=None)
            if any(intervals[i][1] is not None and start >= intervals[i][1] for i in admission):
                raise ValueError(f'{name}: expanded record starts outside its admission interval')
            limit = min(parent_end or world.end_ts, world.end_ts)
            if name == roaming_trips.table:
                trip_window = roaming_trips.window(data, anchor_parent)
                if trip_window is None or not trip_window[0] <= start < trip_window[1]:
                    continue
                limit = min(limit, trip_window[1])
                parent_end = min(parent_end or limit, limit)
            if start > limit or (sale_end is not None and start > sale_end):
                continue
            if period and start.date() != s["__start"].date():
                continue  # a daily row moved to another day would repeat that day
            if planned and start > s["__start"] and any(v == s["__start"] or v == s["__start"].date() for v in preset.values()):
                continue  # a pack row pinned to a time its parents do not cover is dropped, not moved
            p_end = parent_end

            # The routed activation and all parent limits are now known. Apply
            # optional subscription exposure before validating its planned end.
            if packs and name == packs.table('subscription') and packs.params.get('subscription_cancellation_exposure') is not None:
                from .subscription_exposure import admitted_cancellation
                s['__end'] = admitted_cancellation(packs, s, start, parent_end, world, rng)

            # Lifecycle end for entities with an end column: some end inside the window.
            ended: datetime | None = s["__end"]
            if planned and end_cols and ended is not None and ended < start:
                # Reference routing can move activation beyond an already planned
                # actual closure. That lifecycle has no overlap with its owner.
                # Omit it instead of inventing a later closure during row ordering.
                continue
            # Rows a pack planned keep the pack's end; follow-ups and other extra rows end like
            # generated rows (a follow-up ticket is resolved after hours or days).
            if planned and (not s.get("__extra") or inherited_followup):
                if p_end is not None and p_end <= world.end_ts and (ended is None or ended > p_end):
                    ended = p_end  # a pack row ends no later than its parents
                for column in s.get("__meta", {}).get("end_columns", []):
                    preset = {**preset, column: ended}
                if ended != s["__end"] and (end_cols or s.get("__meta", {}).get("end_columns")):
                    # A public lifecycle end follows a closing parent. A point event's private
                    # lifetime limit does not change its explicit outcome (a payment can fail).
                    status_cols = {c["name"] for c in table["columns"] if c.get("role") == "status"}
                    preset = {k: v for k, v in preset.items() if k not in status_cols}
            elif s.get('__characteristic_lifecycle'):
                # One implicit value represents its owner's characteristic throughout the
                # applicable noncatalog parent interval, without an independent churn draw.
                ended = p_end
            elif end_cols and ended is None and not s.get('__catalog_entry') and not s.get('__root_churn_planned'):
                if child_churn is not None:
                    # Explicit independent closure uses actual admitted exposure.
                    low, high = max(start, world.start_ts), min(limit, world.end_ts)
                    days = max(0.0, (high - low).total_seconds() / 86400)
                    if rng.uniform(*key, 'independent-churn') < child_churn * days / 90:
                        ended = low + (high - low) * rng.uniform(*key, 'independent-churn-at')
                elif table.get("end_share") is not None:
                    # A set share of rows has ended at some time since it started (a consent later withdrawn).
                    if rng.uniform(*key, "end-share") < float(table["end_share"]):
                        ended = start + (world.end_ts - start) * rng.uniform(*key, "end-share-at")
                elif name.split(".")[-1].lower().split("_")[-1] in CONTACT_WORDS:
                    # A call, chat or session lasts minutes and always ends.
                    ended = start + timedelta(minutes=max(0.5, rng.lognormal(7.0, 0.8, *key, "duration")))
                elif p_end is not None and p_end <= world.end_ts and not is_entity(name):
                    # An event under a parent that ends (a problem on a service later cancelled) lasts its
                    # own hours to days, or until the parent ends if that comes first.
                    ended = min(p_end, start + timedelta(hours=rng.lognormal(36, 1.1, *key, "duration")))
                elif p_end is not None and p_end <= world.end_ts:
                    ended = p_end if rng.uniform(*key, "ends-with-parent") < 0.9 else None
                elif is_entity(name) or not linked:
                    # Tables with no parent (customers, catalogs, code lists) never get event lifetimes.
                    # Entities end like customers churn: a few, at any time in the window. One under a
                    # living parent (an account of a customer who stays) mostly closes with that parent,
                    # so it closes on its own far less often; otherwise closures stack up the chain.
                    # A row that lines reference (their billing account, their service address) does not
                    # close on its own while its parent stays: a line cannot outlive it, so closing it
                    # would end every line on it (an enterprise account with eight lines).
                    own = (0.0 if name in line_parents else OWN_END_SHARE) if lasting else 1.0
                    if rng.uniform(*key, "ends") < world.churn_share * own * window_days / 90:
                        ended = max(start, world.start_ts) + timedelta(days=rng.integer(0, window_days - 1, *key, "end-day"),
                                                                       hours=rng.integer(8, 19, *key, "end-hour"))
                elif rng.uniform(*key, "stuck") >= STUCK_SHARE:
                    # An event lasts hours to days and has ended unless that is after the snapshot; a
                    # few stay open (stuck tickets, orders on hold).
                    ended = start + timedelta(hours=rng.lognormal(36, 1.1, *key, "duration"))
                    if ended > world.end_ts:
                        ended = None
                if ended is not None and ended > limit:
                    ended = limit if p_end is not None else None
                if ended is not None and ended < start:
                    ended = start
            if not planned and ended is None and p_end is not None and p_end <= world.end_ts and end_cols:
                ended = p_end
            if not planned and ended is None and end_cols and any(
                    is_final(preset.get(c["name"]), table=table) for c in table["columns"] if c.get("role") == "status"):
                # A row preset to a final status (a completed order) has ended: hours to days after it started.
                ended = max(start, min(limit, start + timedelta(hours=rng.lognormal(36, 1.1, *key, "preset-end"))))
            s["__end"] = ended

            if assigned_value_fields is not None:
                row.update(assigned_value_fields)
            else:
                for fk_index, fk in enumerate(parents):
                    target = chosen[fk_index]
                    for child_col, parent_col in zip(fk["columns"], fk["references_columns"]):
                        row[child_col] = target[parent_col] if target else None
                # Optional links a row often lacks (a trade-in device beside the device bought) are empty for
                # a share of rows: the column's null_share, else 60% for a second optional reference to a
                # table another column already references.
                for fk in parents:
                    share = optional_share[name].get(id(fk))
                    if share and fk is not anchor and rng.uniform(*key, fk["columns"][0], "optional") < share:
                        for c in fk["columns"]:
                            row[c] = None
                row.update(preset)
                # References of which a row has exactly one (an alarm is on a radio cell or an access
                # node, not both). Rows under the same parent take the same one: an incident's alarms are
                # all on the mobile network or all on the fixed one.
                for group in table.get("one_of", []):
                    columns = [c for c in group["columns"] if c in row]
                    present = [c for c in columns if row.get(c) is not None]
                    if len(present) < 2:
                        continue
                    salt = row.get(anchor["columns"][0]) if anchor is not None and len(anchor["columns"]) == 1 else key
                    pick = rng.choice(columns, name, "one-of", str(salt), weights=[float(w) for w in group.get("weights") or [1.0] * len(columns)])
                    pick = pick if row.get(pick) is not None else present[0]
                    for column in columns:
                        if column != pick:
                            row[column] = None
            if s.get("__meta"):
                row["__meta"] = s["__meta"]
            if s.get('__characteristic_lifecycle'):
                from .characteristic_lifetimes import capture_value_lifecycle
                receipt = capture_value_lifecycle(table, row, start, ended,
                    [(fk, chosen[i]) for i, fk in enumerate(parents)], tables)
                row.setdefault('__meta', {})['characteristic_lifecycle'] = receipt
            if s.get("__lead"):
                row["__lead"] = True

            if subtype:
                subtype_key = tuple(row.get(c) for c in pk)
                if subtype_key in seen_subtype_keys:
                    continue
                seen_subtype_keys.add(subtype_key)
            by_column = {fk["columns"][0]: chosen[i] for i, fk in enumerate(parents) if len(fk["columns"]) == 1}
            resolve = lambda path: path_value(table, row, path, by_column)  # noqa: E731
            finalize_row(table, row, start=start, ended=ended, limit=limit, key=key, index=len(rows),
                         rng=rng, snapshot=world.end_ts, parents=by_column, resolve=resolve,
                         preset=preset, catalog_entry=s.get('__catalog_entry', False),
                         category_preference=lambda current: category_preferences.apply(
                             name, current, rng, resolve, set(preset))
                         if name in category_preferences.by_table else None)
            if name == roaming_trips.table:
                roaming_trips.finalize_event(row, limit)
            if s.get('__catalog_entry') and any(
                    tuple(existing.get(column) for column in pk) == tuple(row.get(column) for column in pk)
                    for existing in rows):
                raise ValueError(f'{name}: catalog entry collides with an existing primary key')
            if not commercial_promotions.prepare_generated_row(name, row, data, packs):
                continue
            # A nullable alternate key follows SQL UNIQUE semantics: a tuple with
            # any unknown component does not reserve a value. Keep relationships
            # and source values intact when a requested combination repeats.
            unique_values = [tuple(row.get(column) for column in columns)
                             for columns, _ in unique_sets]
            if any(all(value is not None for value in values) and values in seen
                   for values, (_, seen) in zip(unique_values, unique_sets)):
                continue
            for values, (_, seen) in zip(unique_values, unique_sets):
                if all(value is not None for value in values):
                    seen.add(values)
            rows.append(row)
            if s.get("__fixed_start"):
                routed_rows.add(id(row))

        # References to the same table (a product inside a bundle, an area inside a state) point
        # at an earlier row that is alive at the time, for some rows; the rest stay empty.
        # With an owner (a customer's products), the earlier row is the same owner's. A column's
        # set_when / target_when ({"product_offering_id.offering_type": ["add_on"]}) say which rows have
        # one and which rows they point at (an add-on hangs off a plan).
        for fk in (f for f in table.get("foreign_keys", []) if f["references_table"] == name and len(f["columns"]) == 1):
            column, target_col = fk["columns"][0], fk["references_columns"][0]
            setting = _column(table, column)
            nullable = setting.get("nullable", True)
            owner_col = anchor["columns"][0] if anchor is not None and len(anchor["columns"]) == 1 else None
            groups: dict[Any, list[dict[str, Any]]] = defaultdict(list)
            for row in rows:
                if setting.get("target_when") is None or holds(table, row, setting["target_when"]):
                    groups[row.get(owner_col) if owner_col else None].append(row)
            for index, row in enumerate(rows):
                target = None
                wanted = holds(table, row, setting["set_when"]) if setting.get("set_when") is not None \
                    else index and (not nullable or rng.uniform(name, index, column, "self-ref") < 0.3)
                if wanted:
                    pool = [r for r in groups.get(row.get(owner_col) if owner_col else None, [])
                            if r is not row and r["__start"] <= row["__start"] and (r["__end"] is None or r["__end"] >= row["__start"])]
                    if pool:
                        target = pool[rng.integer(0, len(pool) - 1, name, index, column, "pick")]
                row[column] = target[target_col] if target else (None if nullable else row.get(target_col))

        if packs:
            rows += repeat_rows(name, table, rows)
        rows = record_attachments.extend(name, rows, data)
        if volume.get("exact") and from_pack is None and len(rows) != volume.get("total"):
            raise ValueError(f"{name}: exact total {volume.get('total')} could not be generated within its relationships and lifetimes (produced {len(rows)})")
        if identities.active(name):
            # These rows are private plans. No role consumer can run before this group completes.
            if packs:
                packs.prepare_identity_table(name, rows, data, world, rng)
            identity_profiles.prepare(name, rows, data, rng)
            identities.publish_plan(name, rows, data, world, rng, finalize_row)
            value_index.clear()
            owner_index.clear()
            behaviors.cache.clear()
        for fk in back_refs:
            for index, row in enumerate(rows):
                pending.append((name, index, fk))
        data[name] = rows
        behaviors.cache.clear()
        if packs:
            packs.after_table(name, data, world, rng, prepared=identities.active(name))
            if name in routed_tables:
                # Finalise dependencies before downstream events read them. A later reference
                # reconciliation must not change the route that produced an incident impact.
                agree_references({name})
                settled_references.add(name)
                value_index.clear()
                owner_index.clear()
        if table.get('reporting_intervals'):
            if packs:
                agree_references({name})
                settled_references.add(name)
            data[name] = [row for row in data[name] if apply_reporting(
                table, row, lambda path: path_value(table, row, path), rng,
                (name, tuple(row[column] for column in table['primary_key'])), world.end_ts)]
            value_index.clear()
            owner_index.clear()
        eligibility.apply(name, data, rng)
        field_completion.prepare(name, data, world, catalogs)
        field_completion.finish(name, data, world)
        row_calculations.apply(name, data[name])
        encoded_temporals.apply(name, data[name])
        bill_cashflow.prepare(name, data)
        bill_cashflow.capture(name, data)
        portfolio_billing.capture(name, data)
        association_children.capture(name, data)
        association_events.capture(name, data)
        associated_reference_weights.capture(name, data)
        associated_followups.capture(name, data)
        associated_references.capture(name, data)
        if field_completion.configs:
            value_index.clear()
            owner_index.clear()
            behaviors.cache.clear()
        if name in eligibility.by_table:
            value_index.clear()
            owner_index.clear()
        if progress is not None:
            progress({"phase": "table_complete", "table_index": completed_index,
                      "table_count": len(order), "table": name,
                      "row_count": len(data[name]), "elapsed_seconds": monotonic() - started_at})

    if progress is not None:
        progress({"phase": "finalization_started", "table_count": len(order),
                  "elapsed_seconds": monotonic() - started_at})
    # Back-references in cyclic schemas, filled once every table exists.
    for name, index, fk in pending:
        row = data[name][index]
        candidates = standalone_choices(fk["references_table"], data[fk["references_table"]])
        nullable = all(_column(tables[name], c).get("nullable", True) for c in fk["columns"])
        target = None
        for attempt in range(8):
            pick = candidates[rng.integer(0, len(candidates) - 1, name, index, fk["references_table"], attempt)] if candidates else None
            if pick and pick["__start"] <= row["__start"] and (pick["__end"] is None or pick["__end"] >= row["__start"]):
                target = pick
                break
        if target is None and not nullable and candidates:
            target = min(candidates, key=lambda r: r["__start"])
        for child_col, parent_col in zip(fk["columns"], fk["references_columns"]):
            row[child_col] = target[parent_col] if target else None
    characteristic_values()
    if packs:
        agree_references()
        packs.post(data, rng)
    apply_snapshot_states(binding, data, world.end_ts, rng)
    status_histories(tables, data, rng)
    finish_at_last_visit(tables, data, rng)
    if any(cfg.get('kind') == 'visits' and cfg.get('execution') is not None
           for cfg in (binding or {}).get('behaviors', [])):
        from .visit_execution import validate as validate_visit_execution
        validate_visit_execution(tables, data, binding)
    repair_feedback.append_feedback(spec, binding, data, world, rng, diagnostics)
    if packs:
        packs.collection_timeline.validate(data, world)
        if diagnostics is not None and packs.collection_timeline.table is not None:
            diagnostics['collection_timeline'] = dict(packs.collection_timeline.diagnostics)
    validate_term_readback(spec, data, world.end_ts)
    catalog_readback = validate_catalog_readback(spec, world.volumes, data)
    if catalog_readback:
        raise ValueError('; '.join(catalog_readback))
    if lookup_edges(binding):
        validate_readback(data, tables)
    if getattr(behaviors, 'observation_expected', None):
        from .resource_observations import validate_readback as validate_observations
        validate_observations(behaviors, data, world, rng)
    if diagnostics is not None:
        if evidence_diagnostics or lookup_edges(binding):
            diagnostics['latest_available'] = {name: dict(counts) for name, counts in sorted(evidence_diagnostics.items())}
        if hasattr(behaviors, 'observation_diagnostics'):
            diagnostics['resource_observations'] = dict(sorted(behaviors.observation_diagnostics.items()))
    if any(c.get('kind') == 'network_load' for c in (binding or {}).get('behaviors', [])):
        from .network_load import validate_readback as validate_network_load
        validate_network_load(behaviors, data, world, rng)
    roaming_trips.validate_readback(data)
    commercial_promotions.validate_readback(data)
    commercial_funnel.validate_readback(data)
    exclusive_supply.validate_readback(data)
    from .start_order_routes import validate_readback as validate_start_order_readback
    validate_start_order_readback(data)
    subscriber_resources.validate_readback(data)
    identities.validate_readback(data)
    identity_profiles.validate_readback(data)
    if diagnostics is not None and identities.reports:
        diagnostics['identity_relationships'] = identities.reports
    if diagnostics is not None and identity_profiles.reports:
        diagnostics['identity_profiles'] = dict(identity_profiles.reports)
    from .behavior_records import validate_inherited_lifecycle
    lifecycle_readback = validate_inherited_lifecycle(data)
    from .characteristic_lifetimes import validate_value_lifecycles
    lifecycle_readback += validate_value_lifecycles(data)
    if lifecycle_readback:
        raise ValueError('; '.join(lifecycle_readback))
    if packs:
        from .effects import validate_history_match_readback
        validate_history_match_readback(packs, data)
    repair_feedback.validate_readback(spec, binding, data, world, rng)
    field_completion.validate_readback(data)
    category_preferences.validate_readback(data)
    subtype_partitions.validate_readback(data)
    row_calculations.validate_readback(data)
    encoded_temporals.validate_readback(data)
    bill_cashflow.validate(data)
    portfolio_billing.validate(data)
    association_children.validate(data)
    association_events.validate(data)
    associated_reference_weights.validate(data)
    associated_followups.validate(data)
    if diagnostics is not None and associated_followups.configs:
        diagnostics['associated_followups'] = {'skipped_missing_accounts': dict(associated_followups.skipped_accounts)}
    associated_references.validate(data)
    from .behavior_reference_ownership import validate_ownership_readback
    ownership_readback = validate_ownership_readback(behaviors, binding, data)
    if ownership_readback:
        raise ValueError('; '.join(ownership_readback))
    record_attachments.validate(data)
    from .record_processing import validate_readback as validate_processing_readback
    validate_processing_readback(data)
    from .behavior_records import validate_parent_links
    validate_parent_links(data)
    contained_references.append(data)
    contained_references.validate(data)
    if progress is not None:
        progress({"phase": "generation_complete", "table_count": len(data),
                  "row_count": sum(len(rows) for rows in data.values()),
                  "elapsed_seconds": monotonic() - started_at})
    return data


def finalize_row(table, row, *, start, ended, limit, key, index, rng, snapshot, parents,
                 resolve, preset, catalog_entry=False, category_preference=None):
    """Ordinary row finalization shared by generated rows and prepublication role plans."""
    finish_row(table, row, start=start, ended=ended, limit=limit, key=key, index=index, rng=rng, snapshot=snapshot)
    if category_preference is not None:
        category_preference(row)
    apply_ranges(table, row, parents, rng, key, resolve, protected=set(preset))
    if not catalog_entry:
        _spec_name(table, row)
    causal_fields = set(row.get('__meta', {}).get('start_order_copies', {}))
    apply_durations(table, row, rng, key, limit, resolve, snapshot=snapshot, protected=causal_fields)
    apply_offsets(table, row, rng, key, limit,
                  protected=causal_fields | set(row.get('__meta', {}).get('commercial_funnel_fields', [])))
    apply_terms(table, row, snapshot)
    apply_expiry(table, row, snapshot, rng, key)
    apply_conditional_nulls(table, row)
    apply_usage_caps(table, row, rng, key)
    inherit_places(table, row, parents, preset)
    row.pop('__lead', None)
    return row


def finish_at_last_visit(tables: dict[str, dict[str, Any]], data: dict[str, list[dict[str, Any]]], rng: KeyedRandom) -> None:
    """A job done in visits (a work order and its appointments) is finished during its last completed
    visit: its completion falls inside that visit's slot, not hours or days after it. Only when no other
    row under the job is later."""
    for name, table in tables.items():
        slot_end = next((c["name"] for c in table["columns"] if c.get("role") == "planned_end"), None)
        slot_start = next((c["name"] for c in table["columns"] if c.get("role") == "start_time"), None)
        status = next((c for c in table["columns"] if c.get("role") == "status" and c.get("allowed_values")), None)
        fk = next((f for f in table.get("foreign_keys", []) if len(f["columns"]) == 1
                   and next((c for c in tables[f["references_table"]]["columns"] if c.get("role") == "end_time"), None)), None)
        if not (slot_end and slot_start and status and fk) or not data.get(name):
            continue
        parent_name = fk["references_table"]
        parent_table = tables[parent_name]
        end_col = next(c for c in parent_table["columns"] if c.get("role") == "end_time")
        start_col = next((c["name"] for c in parent_table["columns"] if c.get("role") in {"created_at", "start_time"}), None)
        parent_status = next((c["name"] for c in parent_table["columns"] if c.get("role") == "status"), None)
        key = fk["references_columns"][0]
        visits: dict[Any, list[dict[str, Any]]] = defaultdict(list)
        for row in data[name]:
            if is_final(row.get(status["name"]), DONE_WORDS, table=table) and row.get(slot_end) is not None:
                visits[row.get(fk["columns"][0])].append(row)
        # The latest time of any other row under each job, which the new completion must not precede.
        latest: dict[Any, datetime] = {}
        for other, t in tables.items():
            for f in t.get("foreign_keys", []):
                if f["references_table"] != parent_name or len(f["columns"]) != 1 or not data.get(other):
                    continue
                times = [c["name"] for c in t["columns"] if c.get("role") in ("created_at", "start_time", "event_time") and c["type"] in {"date", "timestamp"}]
                for r in data[other]:
                    for c in times:
                        if r.get(c) is not None and (other != name or r not in visits.get(r.get(f["columns"][0]), [])):
                            v = _as_ts(r[c])
                            k = r.get(f["columns"][0])
                            latest[k] = max(latest.get(k, v), v)
        for i, parent in enumerate(data[parent_name]):
            if parent.get('__meta', {}).get('visit_execution'):
                continue  # The visits builder already supplied causal actual execution.
            done = visits.get(parent.get(key))
            if not done or parent.get(end_col["name"]) is None or not is_final(parent.get(parent_status), DONE_WORDS, table=parent_table):
                continue
            last = max(done, key=lambda r: _as_ts(r[slot_start]))
            begin, close = _as_ts(last[slot_start]), _as_ts(last[slot_end])
            finished = begin + (close - begin) * (0.4 + 0.55 * rng.uniform(parent_name, i, "visit-finish"))
            arrived = [_as_ts(last[c["name"]]) for c in table["columns"]
                       if c.get("role") in {"start_time", "event_time"} and last.get(c["name"]) is not None]
            finished = max([finished] + [min(close, a + timedelta(minutes=20)) for a in arrived])
            if start_col and parent.get(start_col) is not None and finished < _as_ts(parent[start_col]):
                continue
            if parent.get(key) in latest and latest[parent[key]] > finished:
                continue
            parent[end_col["name"]] = _cast(end_col, finished)
            parent["__end"] = finished


def status_histories(tables: dict[str, dict[str, Any]], data: dict[str, list[dict[str, Any]]], rng: KeyedRandom) -> None:
    """A status history (one row per status change of a ticket or account) walks the parent's path in
    time order: it opens in the first live state, is worked on, and ends in the parent's own status
    (resolved, then closed). A table's ``reopen_share`` is the share of resolved parents that were
    reopened once (resolved, back in progress, resolved again)."""
    for name, table in tables.items():
        short = name.split(".")[-1].lower()
        if "history" not in short or not data.get(name):
            continue
        status = next((c for c in table["columns"] if c.get("role") == "status" and c.get("allowed_values")), None)
        at = next((c["name"] for c in table["columns"] if c.get("role") in {"event_time", "created_at", "start_time"}
                   and c["type"] in {"date", "timestamp"}), None)
        fk = next((f for f in table.get("foreign_keys", []) if len(f["columns"]) == 1
                   and short.startswith(f["references_table"].split(".")[-1].lower())), None)
        if status is None or at is None or fk is None or fk["references_table"] not in data:
            continue
        parent_table = tables[fk["references_table"]]
        parent_status = next((c["name"] for c in parent_table["columns"] if c.get("role") == "status"), None)
        if parent_status is None:
            continue
        values = list(status["allowed_values"])
        done = sorted((v for v in values if is_final(v, DONE_WORDS, table=parent_table)),
                      key=lambda v: next(i for i, w in enumerate(DONE_WORDS) if is_final(v, (w,))))
        live = [v for v in values if not is_final(v, table=parent_table)]
        opening = next((v for v in live if not str(v).lower().startswith(("pending", "held", "on_hold"))), live[0] if live else None)
        working = next((v for v in live if any(w in str(v).lower() for w in ("progress", "working", "assigned", "active"))), opening)
        waits = [v for v in live if v not in (opening, working)]
        parents = {r[fk["references_columns"][0]]: r for r in data[fk["references_table"]]}
        children: dict[Any, list[dict[str, Any]]] = defaultdict(list)
        for row in data[name]:
            children[row.get(fk["columns"][0])].append(row)
        reopen = float(table.get("reopen_share", 0.0))
        for key, rows in children.items():
            parent = parents.get(key)
            if parent is None or opening is None:
                continue
            rows.sort(key=lambda r: (_as_ts(r[at]) if r.get(at) is not None else datetime.max))
            final = parent.get(parent_status)
            if final in values and is_final(final, table=parent_table):
                # Done parents pass through each done step up to theirs (resolved before closed).
                tail = done[: done.index(final) + 1] if final in done else [final]
            else:
                tail = [final] if final in values else []
            path = [opening, working] + tail
            if tail and tail[0] in done and rng.uniform(name, key, "reopen") < reopen:
                path = [opening, working, tail[0], working] + tail
            middle = [rng.choice(waits, name, key, i, "wait") if waits and rng.uniform(name, key, i, "waits") < 0.3 else working
                      for i in range(max(0, len(rows) - len(path)))]
            path = path[:2] + middle + path[2:] if middle else path
            # Fewer rows than steps: the last steps are kept (the history ends in the parent's status).
            path = path[-len(rows):]
            for row, value in zip(rows, path):
                row[status["name"]] = value


ROOT_WORDS = ("household", "customer", "subscriber", "party", "person", "member")
# Network elements: many customers share one, so a root table of them is small.
NETWORK_WORDS = ("cell", "site", "node", "tower", "headend", "element", "cabinet", "olt", "exchange", "splitter", "resource",
                 "router", "switch", "pop", "pe_", "bng", "dslam", "mast", "gateway", "beam", "satellite", "transponder",
                 "teleport", "base_station", "hub", "access_point")


def apply_ranges(table: dict[str, Any], row: dict[str, Any], parents: dict[str, dict[str, Any] | None],
                 rng: KeyedRandom, key: tuple[Any, ...], resolve: Callable[[str], Any] | None = None,
                 protected: set[str] | None = None) -> None:
    """Values whose usual range depends on a category.

    A column's ``ranges`` setting, ``{"by": "metric", "values": {"availability_pct": [99.5, 99.99], ...}}``,
    draws a number in the range for the row's category; ``weights_by``, ``{"by": "survey_type",
    "values": {"csat": {"1": 0.05, ..., "5": 0.4}, ...}}``, draws a value with that category's weights.
    ``by`` names a column of the row, or a path through its references (``fk_column.column``,
    ``fk_column.fk_column.column``): a violation's SLA metric, a reading's service type. A list of
    two names keys values by both, ``"technical|mobile_voice"``, and falls back to the first alone."""
    def lookup(values: dict[str, Any], by: str | list[str]) -> Any:
        if isinstance(by, str):
            return values.get(str(category(by)))
        first = str(category(by[0]))
        return values.get("|".join([first, *(str(category(b)) for b in by[1:])])) or values.get(first)

    def category(by: str) -> Any:
        if resolve is not None:
            return resolve(by)
        if "." in by:
            fk_column, _, parent_column = by.partition(".")
            parent = parents.get(fk_column)
            return parent.get(parent_column) if parent else None
        return row.get(by)

    for column in table["columns"]:
        if column['name'] in (protected or ()):
            continue
        if row.get(column["name"]) is None and column.get("nullable", True):
            continue
        setting = column.get("ranges")
        if setting:
            bounds = lookup(setting["values"], setting["by"])
            if bounds:
                low, high = float(bounds[0]), float(bounds[1])
                row[column["name"]] = _cast(column, low + (high - low) * rng.uniform(*key, column["name"], "range"))
        setting = column.get("weights_by")
        if setting:
            weights = lookup(setting["values"], setting["by"])
            if weights:
                values = list(weights)
                picked = rng.choice(values, *key, column["name"], "weights-by", weights=[float(weights[v]) for v in values])
                row[column["name"]] = _cast(column, picked)


@lru_cache(maxsize=1024)
def _offset_order(pairs):
    pending = dict(pairs)
    ordered = []
    while pending:
        ready = [name for name, source in pending.items() if source == name or source not in pending]
        if not ready:
            raise ValueError('cyclic temporal offsets')
        for name in ready:
            ordered.append(name)
            del pending[name]
    return tuple(ordered)


def offset_columns(table):
    columns = {c['name']: c for c in table['columns'] if c.get('offset')}
    try:
        names = _offset_order(tuple((name, col['offset']['from']) for name, col in columns.items()))
    except ValueError as error:
        raise ValueError(f"{table['name']}: {error}") from error
    return [columns[name] for name in names]


def apply_offsets(table: dict[str, Any], row: dict[str, Any], rng: KeyedRandom, key: tuple[Any, ...], limit: datetime,
                  protected: set[str] | None = None) -> None:
    """Times set relative to another time of the row: a column's ``offset`` setting, ``{"from": "slot_start",
    "minutes": [-10, 25], "tail": {"share": 0.1, "minutes": [30, 150]}}`` (a technician arrives around the
    slot start, a few late), or ``"hours"`` / ``"days"`` instead of ``"minutes"``. An end column stays within ``limit``."""
    for column in offset_columns(table):
        if column["name"] in (protected or set()):
            continue
        setting = column.get("offset")
        if not setting or row.get(column["name"]) is None or row.get(setting["from"]) is None:
            continue
        unit = "days" if "days" in setting else "hours" if "hours" in setting else "minutes"
        low, high = (float(v) for v in setting[unit])
        tail = setting.get("tail")
        if tail and rng.uniform(*key, column["name"], "offset-tail") < float(tail["share"]):
            low, high = (float(v) for v in tail[unit])
        amount = low + (high - low) * rng.uniform(*key, column["name"], "offset")
        value = _as_ts(row[setting["from"]]) + timedelta(**{unit: amount})
        if column.get("role") == "end_time":
            value = min(value, limit)
            row["__end"] = value
        row[column["name"]] = _cast(column, value)


def apply_expiry(table: dict[str, Any], row: dict[str, Any], snapshot: datetime,
                 rng: KeyedRandom, key: tuple[Any, ...]) -> None:
    """Keep configured pending and expired states consistent with a planned expiry."""
    setting = table.get('expiry')
    if not setting or row.get(setting['at']) is None:
        return
    at = row[setting['at']]
    # A date-only offer remains valid through the end of that date in UTC.
    deadline = datetime.combine(at, time(23, 59, 59)) if isinstance(at, date) and not isinstance(at, datetime) else at
    current = row.get(setting['status'])
    if deadline < snapshot and current in setting['open_values']:
        row[setting['status']] = setting['expired']
    elif deadline >= snapshot and current == setting['expired']:
        row[setting['status']] = rng.choice(setting['open_values'], *key, 'expiry-state')


def apply_terms(table: dict[str, Any], row: dict[str, Any], snapshot: datetime) -> None:
    """A contract's planned end is its start plus its term, once the term has its own weights. Past
    that end, a contract that renews itself rolls on by whole terms and stays live; one that does not
    has expired. A live status past the end becomes the expired one, and the reverse."""
    if table.get('contract_terms'):
        from .contract_terms import apply
        apply(table, row, snapshot)
        return
    if not is_entity(table["name"]) or row.get("__start") is None:
        return
    columns = table["columns"]
    end = next((c for c in columns if c.get("role") == "planned_end"), None)
    term = next((row.get(c["name"]) for c in columns if c["type"] in {"int", "long"}
                 and any(w in c["name"].lower() for w in ("term", "months", "duration")) and row.get(c["name"])), None)
    if end is None or not term:
        return
    step = timedelta(days=round(30.44 * int(term)))
    planned = _as_ts(row["__start"]) + step
    if next((row.get(c["name"]) for c in columns if c.get("role") == "flag" and "renew" in c["name"].lower()), False):
        while planned <= snapshot:
            planned += step
    status = next((c for c in columns if c.get("role") == "status"), None)
    values = (status or {}).get("allowed_values") or []
    expired = next((v for v in values if "expir" in str(v).lower()), None)
    live = next((v for v in values if str(v).lower() in STEADY_STATUSES), None)
    # A row with its own end time (a line's termination) keeps the status that end gave it.
    own_end = any(c.get("role") == "end_time" for c in columns)
    if status is not None and expired is not None and live is not None and not own_end:
        if planned <= snapshot and row.get(status["name"]) == live:
            row[status["name"]] = expired
        elif planned > snapshot and row.get(status["name"]) == expired:
            row[status["name"]] = live
    row[end["name"]] = _cast(end, planned)


def apply_durations(table: dict[str, Any], row: dict[str, Any], rng: KeyedRandom, key: tuple[Any, ...], limit: datetime,
                    resolve: Callable[[str], Any], snapshot: datetime | None = None,
                    protected: set[str] | None = None) -> None:
    """How long a row lasts by category: the table's ``durations`` setting, ``{"by": "root_cause_category",
    "hours": {"fiber_cut": [3, 20], "software": [0.3, 4]}, "scale": {"by": "severity", "factors": {"sev1": 0.6}}}``
    (``scale`` is optional). Most rows fall near the low end with a tail to the high end (a quarter of
    the way up is the median), as repair times do. Only rows that have ended change; the end stays within ``limit``.
    A row whose duration runs past the ``snapshot`` has not finished: its ends are empty and its status a live one
    (an order placed in the last days is still in progress, not completed at the snapshot)."""
    if any(c['name'] in (protected or set()) and c.get('role') == 'end_time'
           for c in table['columns']):
        return
    setting = table.get("durations")
    ends = [c for c in table["columns"] if c.get("role") == "end_time" and c["type"] in {"date", "timestamp"} and row.get(c["name"]) is not None]
    if not setting or not ends:
        return
    bounds = setting["hours"].get(str(resolve(setting["by"])))
    if not bounds:
        return
    low, high = float(bounds[0]), float(bounds[1])
    scale = setting.get("scale")
    factor = float(scale["factors"].get(str(resolve(scale["by"])), 1.0)) if scale else 1.0
    raw = row["__start"] + timedelta(hours=factor * (low + (high - low) * rng.uniform(*key, "duration-by") ** 2))
    planned = ("request", "planned", "due", "target", "promised", "expected")
    actual = [c for c in ends if not any(w in c["name"].lower() for w in planned)]
    if snapshot is not None and raw > snapshot and actual and all(c.get("nullable", True) for c in actual):
        for column in actual:
            row[column["name"]] = None
        for column in (c for c in table["columns"] if c.get("role") == "status"):
            row[column["name"]] = _status_value(column, False, rng, *key, "unfinished", table=table)
        # A planned end (the requested completion) still bounds the rows under it, as checks compare.
        planned_end = next((row[c["name"]] for c in ends if row.get(c["name"]) is not None), None)
        row["__end"] = None
        if isinstance(planned_end, datetime):
            row["__end"] = max(row["__start"], planned_end)
        elif planned_end is not None:
            row["__end"] = max(row["__start"], datetime.combine(planned_end, time(23, 59, 59)))
        return
    end = max(min(limit, raw), row["__start"])
    # Every end moves by the same amount, so a second end (a requested date beside the actual one)
    # keeps its gap.
    shift = end - (row["__end"] or end)
    for column in ends:
        if column['type'] == 'date':
            # Date fields preserve calendar-day gaps, without subtracting an unseen clock time.
            days = end.date() - (row['__end'] or end).date()
            moved = max(row['__start'].date(), min(limit.date(), row[column['name']] + days))
        else:
            moved = max(row["__start"], min(limit, _as_ts(row[column["name"]]) + shift))
        row[column["name"]] = _cast(column, moved)
    row["__end"] = end


PLACE_COLUMNS = ("state", "state_code", "province", "country", "country_code", "region")


def inherit_places(table: dict[str, Any], row: dict[str, Any], parents: dict[str, dict[str, Any] | None], preset: dict[str, Any]) -> None:
    """A place column (state_code) takes the value of the same column on a row it references: an
    address is in its area's state, not a random one."""
    for column in table["columns"]:
        name = column["name"]
        if name.lower() not in PLACE_COLUMNS or name in preset or column.get('role') == 'status':
            continue
        for fk in table.get("foreign_keys", []):
            parent = parents.get(fk["columns"][0]) if len(fk["columns"]) == 1 else None
            if (parent is not None and parent.get(name) is not None and fk["references_table"] != table["name"]
                    and (not column.get('allowed_values') or parent[name] in column['allowed_values'])):
                row[name] = parent[name]
                break


def _used_and_total(name: str) -> tuple[str, str] | None:
    """('used', stem) for a count of things in use (ports_in_use, used_capacity_mbps), ('total', stem)
    for the count it is part of (port_count, total_capacity_mbps, max_capacity_mbps)."""
    name = name.lower()
    for kind, pattern in (("used", r"^(.+?)_(?:in_use|used)$"), ("used", r"^used_(.+)$"),
                          ("total", r"^(.+?)_(?:count|total|capacity)$"), ("total", r"^(?:total|max)_(.+)$")):
        m = re.match(pattern, name)
        if m:
            return kind, m.group(1).rstrip("s")
    return None


def apply_usage_caps(table: dict[str, Any], row: dict[str, Any], rng: KeyedRandom, key: tuple[Any, ...]) -> None:
    """A count in use is a share of its total: ports_in_use is 30% to 95% of port_count."""
    numbers = [c for c in table["columns"] if c["type"] in {"int", "long", "double"} or c["type"].startswith("decimal")]
    totals = {}
    for c in numbers:
        found = _used_and_total(c["name"])
        if found and found[0] == "total":
            totals[found[1]] = c["name"]
    for c in numbers:
        found = _used_and_total(c["name"])
        if not found or found[0] != "used" or found[1] not in totals:
            continue
        total = row.get(totals[found[1]])
        if total is None or row.get(c["name"]) is None:
            continue
        share = 0.3 + 0.65 * rng.uniform(*key, c["name"], "in-use")
        value = float(total) * share
        row[c["name"]] = int(round(value)) if c["type"] in {"int", "long"} else round(value, 2)


END_NAME_WORDS = ("released", "ended", "removed", "deactivated", "decommissioned", "revoked")


def _names_an_end(name: str) -> bool:
    return any(re.search(rf"(?:^|_){w}(?:_|$)", name.lower()) for w in END_NAME_WORDS)


def _add_months(day: datetime, months: int) -> datetime:
    month = day.month - 1 + months
    return day.replace(year=day.year + month // 12, month=month % 12 + 1, day=1)


DATE_PARTS = {
    "year": lambda d: d.year, "calendar_year": lambda d: d.year,
    "quarter": lambda d: (d.month - 1) // 3 + 1, "quarter_of_year": lambda d: (d.month - 1) // 3 + 1,
    "month": lambda d: d.month, "month_of_year": lambda d: d.month, "month_number": lambda d: d.month,
    "day": lambda d: d.day, "day_of_month": lambda d: d.day,
    "day_of_week": lambda d: d.isoweekday(), "weekday": lambda d: d.isoweekday(),
    "week": lambda d: d.isocalendar()[1], "week_of_year": lambda d: d.isocalendar()[1], "iso_week": lambda d: d.isocalendar()[1],
    "is_weekend": lambda d: d.weekday() >= 5, "weekend": lambda d: d.weekday() >= 5,
    "day_name": lambda d: d.strftime("%A"), "month_name": lambda d: d.strftime("%B"),
}


def _date_parts(table: dict[str, Any], row: dict[str, Any]) -> None:
    """A calendar's year, month, quarter, weekday and weekend flag come from the row's own date:
    the date in its key, else its only date column."""
    pk = table.get("primary_key", [])
    dates = [c["name"] for c in table["columns"] if c["type"] in {"date", "timestamp"}]
    source = next((c for c in dates if c in pk), None) or (dates[0] if len(dates) == 1 else None)
    value = row.get(source) if source else None
    if value is None:
        return
    day = value.date() if isinstance(value, datetime) else value
    for column in table["columns"]:
        part = DATE_PARTS.get(column["name"].lower())
        if part and column["name"] != source and column["type"] not in {"date", "timestamp"}:
            row[column["name"]] = part(day)


def _is_identity(short: str) -> bool:
    """A table of the parties behind customers: party, party_role, individual, person."""
    return _is_root_entity(short) or short in ("party_role", "individual", "organization", "organisation") or short.endswith("_party")


def _is_root_entity(short: str) -> bool:
    """The table that carries the customer count: named like a customer (customer, retail_customer,
    subscribers), not a table about one (customer_account, customer_bill)."""
    return any(short == w or short.endswith("_" + w) or short == w + "s" for w in ROOT_WORDS)


def apply_conditional_nulls(table: dict[str, Any], row: dict[str, Any]) -> None:
    """Apply state-dependent nulls after conditional values and preserve optional-link semantics."""
    if table.get('lifecycle_states') is not None:
        state = next((row.get(c['name']) for c in table['columns'] if c.get('role') == 'status'), None)
        for column in table['columns']:
            group = end_group(column['name']) if column.get('role') == 'end_time' else None
            if group and column.get('nullable', True) and not is_final(state, group, table=table):
                row[column['name']] = None
    for column in table['columns']:
        rule = column.get('null_when')
        if rule and column.get('nullable', True) and all(row.get(c) in values for c, values in rule.items()):
            row[column['name']] = None
    # Columns that describe an optional link go empty with it: no trade-in credit without a trade-in device.
    for fk in table.get("foreign_keys", []):
        column = fk["columns"][0]
        target_short = fk["references_table"].split(".")[-1].lower()
        prefix = column.lower()[: -len(f"{target_short}_id")] if column.lower().endswith(f"{target_short}_id") else ""
        if len(fk["columns"]) != 1 or not prefix or row.get(column) is not None:
            continue
        for other in table["columns"]:
            if other["name"] != column and other["name"].lower().startswith(prefix) and other.get("nullable", True):
                row[other["name"]] = None


def finish_row(table: dict[str, Any], row: dict[str, Any], *, start: datetime, ended: datetime | None, limit: datetime,
               key: tuple[Any, ...], index: int, rng: KeyedRandom, snapshot: datetime | None = None) -> dict[str, Any]:
    """Fill every column a pack or the skeleton did not set, then enforce the row's guarantees.

    Values follow column roles; in-row ordering, required columns and types are enforced; the
    tracked lifetime follows the row's own lifecycle columns, which the checks compare.
    """
    name = table["name"]
    pk = table.get("primary_key", [])
    end_cols = [c for c in table["columns"] if c.get("role") == "end_time" and c["type"] in {"date", "timestamp"}]
    ordered_pairs = table.get("temporal_order", [])
    reporting_outputs = {cfg[side] for cfg in table.get('reporting_intervals', []) for side in ('start', 'end')}
    deferred: list[dict[str, Any]] = []
    # Names last, so a name can say what kind of row it is (a party's type, a channel's type).
    for column in sorted(table["columns"], key=lambda c: c.get("role") == "name"):
        cname = column["name"]
        if cname in row:
            continue
        role = column.get("role", "other")
        value: Any
        if table.get('contract_terms') and cname in {
                table['contract_terms']['current_start'], table['contract_terms']['scheduled_end']}:
            value = None  # The explicit calendar-term policy fills these after the source columns.
        elif cname in reporting_outputs:
            value = start
        elif cname in pk and column.get("allowed_values"):
            value = (column['allowed_values'][index % len(column['allowed_values'])] if len(pk) == 1 else
                     rng.choice(column['allowed_values'], *key, cname, 'key-enum'))
        elif cname in pk and column["type"] in {"date", "timestamp"}:
            value = start  # the day or time a row of a daily or periodic table covers
        elif cname in pk:
            value = _key_value(column, rng, name, cname, key[1])
        elif role in {"created_at", "start_time"}:
            value = start
        elif role == "end_time":
            value = ended
        elif role == "planned_end" and not is_entity(name):
            # An event's planned end (an appointment slot, a maintenance window) is hours after its start.
            value = start + timedelta(hours=min(8.0, max(1.0, rng.lognormal(3.0, 0.4, *key, cname))))
        elif role == "planned_end":
            # Start plus the row's term: a term column (term_months, contract_months) when it has one.
            term = next((row.get(c["name"]) for c in table["columns"] if c["type"] in {"int", "long"}
                         and any(w in c["name"].lower() for w in ("term", "months", "duration")) and row.get(c["name"])), None)
            months = int(term) if term else rng.choice([12, 24, 36], *key, cname)
            value = start + timedelta(days=round(30.44 * months))
        elif role in {"event_time", "event_date"} and _names_an_end(cname):
            # A time named for the row's end (released_at, valid_until) is its end, empty while it lasts.
            value = ended if ended is None or column["type"] == "timestamp" else ended.date()
        elif role == "event_time":
            value = start
        elif role == "ingested_at":
            value = start + timedelta(minutes=rng.integer(1, 240, *key, cname))
        elif role == "event_date" and any(w in cname.lower() for w in ("birth", "dob")):
            # People are 18 to 85, most in middle age.
            years = min(85.0, max(18.0, rng.lognormal(42.0, 0.3, *key, cname)))
            value = (start - timedelta(days=int(years * 365.25))).date() if isinstance(start, datetime) else start
        elif role == "event_date":
            value = start
        elif role == "status":
            # An event with no end column (an appointment, a delivery) that is days in the past has
            # happened: it takes a final status (completed, sometimes cancelled or failed).
            done = ended is not None or (not end_cols and not is_entity(name) and start <= (snapshot or limit) - timedelta(days=2))
            outcomes = {end_group(c['name']) for c in end_cols} - {None}
            value = _status_value(column, done, rng, *key, cname,
                                  end_column=end_cols[0]['name'] if end_cols and len(outcomes) <= 1 else None,
                                  table=table)
        elif role == "category" or column.get("allowed_values"):
            stem = _stem(cname)
            values = column.get("allowed_values") or VOCABULARY.get(stem) or [f"{stem}_{i}" for i in range(1, 6)]
            # Weights keyed by the stem, so home_region and region share one distribution.
            weights = _ranked_weights(values, rng, stem, column)
            if row.get("__lead") and column.get("value_weights"):
                # A catalog row's first child takes the usual value (an offering's first price is its
                # monthly recurring price), so no plan lacks one.
                value = values[max(range(len(values)), key=lambda i: weights[i])]
            elif column.get("value_weights") and not table.get("foreign_keys"):
                # A small root table (a catalog) gets its weights in proportion, not by luck: 12% of 30
                # specifications is 4 rows, never 0. Rows are spread over the values in a keyed order.
                value = _quota_value(values, weights, index, rng, name, cname)
            else:
                value = rng.choice(values, *key, cname, weights=weights)
        elif role == "amount":
            value = _amount(column, rng, *key, cname)
        elif role in {"quantity", "duration", "measure", "rate"}:
            value = _number(column, rng, *key, cname)
        elif role == "flag" or column["type"] == "boolean":
            # value_weights {"true": 0.03, "false": 0.97} set the share of true values (default 12%).
            weights = {str(k).lower(): float(v) for k, v in (column.get("value_weights") or {}).items()}
            share = weights.get("true", 0.12) / ((weights.get("true", 0.12) + weights.get("false", 0.88)) or 1.0)
            value = rng.uniform(*key, cname) < share
        elif role == "name":
            value = _name_value(table, column, index, rng, *key, row=row)
        elif role == "email":
            value = f"{rng.choice(FIRST, *key, 'f').lower()}.{rng.choice(LAST, *key, 'l').lower()}{rng.integer(1, 99, *key, 'n')}@example.com"
        elif role == "phone":
            value = f"+1{rng.integer(201, 989, *key, cname, 'a')}{rng.integer(2000000, 9999999, *key, cname, 'b')}"
        elif role == "geo":
            value = (39.5 + rng.uniform(*key, cname) * 3) if "lat" in cname.lower() else (-77 + rng.uniform(*key, cname) * 4)
        elif role == "address":
            value = f"{rng.integer(1, 9800, *key, 'no')} {rng.choice(['Oak', 'Maple', 'Cedar', 'Pine', 'Elm', 'Birch', 'Lake', 'Hill'], *key, 'st')} {rng.choice(['St', 'Ave', 'Rd', 'Ln'], *key, 'sfx')}"
        elif role == "identifier":
            value = _key_value(column, rng, name, cname, key[1])
        elif column["type"] in {"date", "timestamp"}:
            value = start
        elif column["type"] in {"int", "long"} and _is_year(cname):
            # A year something was built or made: mostly recent, some decades old.
            age = min(40, int(rng.lognormal(8.0, 0.8, *key, cname)))
            value = max(int(column.get("minimum", 0)), min(int(column.get("maximum", 9999)), start.year - age))
        elif column["type"] in {"int", "long", "double"} or column["type"].startswith("decimal"):
            value = _number(column, rng, *key, cname)
        else:
            stem = _stem(cname)
            pool = VOCABULARY.get(stem) or VOCABULARY.get(stem.split("_")[-1]) \
                or (COMPANIES if any(w in cname.lower() for w in ORGANIZATION_WORDS) else None)
            if pool:
                value = rng.choice(pool, *key, cname, weights=_ranked_weights(pool, rng, stem))
            elif column["type"] == "string" and (text := _text_value(cname, start, rng, *key)) is not None:
                value = text
            elif column["type"] == "string" and _is_dependent_text(cname):
                deferred.append(column)
                continue
            else:
                value = f"{cname}-{rng.integer(100, 999, *key, cname)}"
        row[cname] = value
    # Text that describes the row (a contact's address by its medium, a charge's description).
    for column in deferred:
        row[column["name"]] = _dependent_text(table, column["name"], row, rng, *key)

    # A row whose planned end (a contract's expiry) has passed without the row ending is often
    # shown as expired or out of term; many roll on, so only some are.
    planned = [c["name"] for c in table["columns"] if c.get("role") == "planned_end"]
    status_col = next((c for c in table["columns"] if c.get("role") == "status" and c.get("allowed_values")), None)
    # An explicit expiry policy owns pending/expired transitions and preserves decisions.
    if planned and status_col and ended is None and not table.get('expiry') and not table.get('contract_terms'):
        lapsed = [v for v in status_col["allowed_values"] if any(w in str(v).lower() for w in ("expir", "lapsed", "out_of_term", "rolling"))]
        when = row.get(planned[0])
        if lapsed and when is not None and _as_ts(when) < limit and rng.uniform(*key, "lapsed") < 0.6:
            row[status_col["name"]] = lapsed[0]

    # Explicit relative times are applied after ordinary finalization. Generic
    # ordering must not move their source clock to fit a temporary sampled value.
    columns_by_name = {column['name']: column for column in table['columns']}
    ordered_pairs = [(earlier, later) for earlier, later in ordered_pairs
                     if columns_by_name.get(earlier, {}).get('offset', {}).get('from') != later
                     and columns_by_name.get(later, {}).get('offset', {}).get('from') != earlier]
    # A period (period_start, period_end) is a calendar month; another pair of equal times gets a gap.
    for earlier, later in ordered_pairs:
        a, b = row.get(earlier), row.get(later)
        reporting_pair = any(cfg['start'] == earlier and cfg['end'] == later
                             for cfg in table.get('reporting_intervals', []))
        processing_clock = later in row.get("__meta", {}).get("records_processing", {}).get("values", {})
        if reporting_pair or processing_clock or a is None or b is None or a != b or later in {c["name"] for c in end_cols}:
            continue
        if "period" in earlier.lower() and "period" in later.lower():
            first_day = _as_ts(a).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            row[earlier] = first_day
            row[later] = _add_months(first_day, 1) - timedelta(days=1)
        else:
            row[later] = _as_ts(b) + (timedelta(days=rng.integer(1, 21, *key, later, "gap")) if not isinstance(b, datetime)
                                      else timedelta(hours=1 + rng.lognormal(20.0, 1.0, *key, later, "gap")))
    # A second end (closed after resolved) comes hours to days after the first.
    for column in end_cols[1:]:
        first, value = row.get(end_cols[0]["name"]), row.get(column["name"])
        if first is not None and value == first:
            row[column["name"]] = min(limit, _as_ts(first) + timedelta(hours=1 + rng.lognormal(20.0, 1.0, *key, column["name"], "after")))
    # Ordered pairs inside the row: a later column is moved after its earlier one.
    for earlier, later in ordered_pairs:
        a, b = row.get(earlier), row.get(later)
        if a is not None and b is not None and _as_ts(a) > _as_ts(b):
            gap = timedelta(days=rng.integer(0, 21, *key, earlier, later))
            row[later] = _as_ts(a) + gap
    # Required columns are never empty.
    for column in table["columns"]:
        if not column.get("nullable", True) and row.get(column["name"]) is None:
            if column.get("role") == "end_time" or column["type"] in {"date", "timestamp"}:
                row[column["name"]] = max(start, min(limit, start + timedelta(days=rng.integer(1, 30, *key, column["name"], "fill"))))
            elif column["type"] == "boolean":
                row[column["name"]] = False
            elif column["type"] in {"double"} or column["type"].startswith("decimal"):
                row[column["name"]] = _number(column, rng, *key, column["name"], "fill")
            else:
                row[column["name"]] = _key_value(column, rng, name, column["name"], key[1])
    apply_conditional_nulls(table, row)
    _date_parts(table, row)
    for column in table["columns"]:
        row[column["name"]] = _cast(column, row.get(column["name"]))
    # Re-check ordering after casting: a timestamp and a date compare by day.
    for earlier, later in ordered_pairs:
        a, b = row.get(earlier), row.get(later)
        if a is None or b is None:
            continue
        mixed = isinstance(a, datetime) != isinstance(b, datetime)
        a_cmp, b_cmp = (_as_ts(a).date(), _as_ts(b).date()) if mixed else (_as_ts(a), _as_ts(b))
        if a_cmp > b_cmp:
            fixed = _as_ts(a) + timedelta(days=rng.integer(0, 21, *key, earlier, later, "cast"))
            row[later] = _cast(_column(table, later), fixed)
    # The tracked lifetime follows the row's own lifecycle columns, which checks compare.
    # Same priority as the check compiler: created_at, then start_time.
    first_start = next((row[c["name"]] for role in ("created_at", "start_time") for c in table["columns"]
                        if c.get("role") == role and c["type"] in {"date", "timestamp"} and row.get(c["name"]) is not None), None)
    first_end = next((row[c["name"]] for c in end_cols if row.get(c["name"]) is not None), None)
    dated = any(c["type"] in {"date", "timestamp"} for c in table["columns"])
    # A row with no dates at all (an address) has no lifetime of its own, so it never moves the rows under it.
    row["__start"] = _as_ts(first_start) if first_start is not None else start if dated or snapshot is None else datetime(1970, 1, 1)
    row["__end"] = _as_ts(first_end) if first_end is not None else ended
    if first_end is not None and isinstance(first_end, date) and not isinstance(first_end, datetime):
        row["__end"] = datetime.combine(first_end, time(23, 59, 59))
    if row.get('__meta', {}).get('expanded_lifetime') or row.get('__meta', {}).get('records_reference_policies') is not None:
        # Internal effective boundaries are exact half-open instants. DATE public
        # columns retain inclusive dates without rounding the planned interval.
        row['__start'], row['__end'] = start, ended
    return row


VOCABULARY: dict[str, list[str]] = {
    "region": ["North", "South", "East", "West", "Central", "Metro", "Coastal", "Highlands"],
    "city": ["Riverton", "Lakeside", "Fairview", "Springfield", "Greenville", "Madison", "Clinton", "Franklin", "Georgetown", "Salem"],
    "state": ["CA", "TX", "NY", "FL", "IL", "PA", "OH", "GA", "NC", "MI"],
    "country": ["US", "CA", "MX", "GB", "DE", "FR", "ES", "IT"],
    "technology": ["4G", "5G", "LTE", "Fiber", "DOCSIS 3.1", "Fixed Wireless"],
    "language": ["en", "es", "fr", "zh", "vi", "pt"],
    "currency": ["USD"],
    "segment": ["consumer", "small_business", "enterprise"],
    "channel": ["online", "retail", "call_center", "app", "partner"],
    "vendor": ["Nokia", "Ericsson", "Samsung", "Cisco", "Juniper", "Huawei"],
    "manufacturer": ["Apple", "Samsung", "Google", "Motorola", "Nokia", "Arris", "Technicolor"],
    "device": ["smartphone", "tablet", "router", "modem", "set_top_box", "hotspot"],
    "timezone": ["America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles"],
}
# Columns that name a firm (an installer, a dealer, a carrier): a few firms do most of the work.
ORGANIZATION_WORDS = ("company", "vendor", "partner", "installer", "contractor", "supplier", "provider", "carrier",
                      "dealer", "agency", "retailer", "firm", "distributor", "reseller", "operator_name")
COMPANIES = ["Apex Field Services", "Northline Installations", "Clearpath Technical", "Summit Network Services",
             "Prairie Connect", "Ridgeway Contractors", "Horizon Install Co", "Bluewater Telecom Services"]


def _digits(n: int, rng: KeyedRandom, *parts: object) -> str:
    return "".join(str(rng.integer(0, 9, *parts, i)) for i in range(n))


def _text_value(cname: str, start: datetime, rng: KeyedRandom, *key: object) -> str | None:
    """Telco identifiers and codes in their real formats, by column name; None when the name says nothing."""
    n = cname.lower()
    if n.endswith("imei") or "_imei" in n:
        return "35" + _digits(13, rng, *key, cname)
    if n.endswith("imsi"):
        return "310260" + _digits(9, rng, *key, cname)
    if n.endswith("iccid"):
        return "8901260" + _digits(12, rng, *key, cname)
    if n == "eid" or n.endswith("_eid"):
        return "89049032" + _digits(24, rng, *key, cname)
    if "msisdn" in n:
        return "1" + str(rng.integer(201, 989, *key, cname)) + _digits(7, rng, *key, cname)
    if "mac_address" in n:
        return ":".join(f"{rng.integer(0, 255, *key, cname, i):02X}" for i in range(6))
    if n.endswith("masked"):
        return "***-**-" + _digits(4, rng, *key, cname) if "tax" in n or "ssn" in n else "****" + _digits(4, rng, *key, cname)
    if "postal" in n or n in {"post_code", "postcode"} or n.endswith("zip") or "zip_code" in n:
        return f"{rng.integer(10001, 99950, *key, cname):05d}"
    if n in {"authorization_code", "authorisation_code"}:
        return _digits(6, rng, *key, cname)
    if n == "tracking_code":
        return _digits(12, rng, *key, cname)
    if "serial" in n:
        return "SN" + "".join(rng.choice(list("ABCDEFGHJKLMNPRSTUVWXYZ0123456789"), *key, cname, i) for i in range(10))
    if n.endswith("_number") or n.endswith("_no") or n.endswith("_reference"):
        prefix = "".join(w[0] for w in n.split("_")[:-1]).upper() or "N"
        return f"{prefix}-{start.year}-{_digits(7, rng, *key, cname)}"
    if "fiscal_period" in n or n.endswith("fiscal_month"):
        return f"FY{start.year}-P{start.month:02d}"
    if "industry" in n:
        return rng.choice(INDUSTRIES, *key, cname, weights=_ranked_weights(INDUSTRIES, rng, "industry"))
    if "authority" in n or "issuer" in n:
        return rng.choice(["State DMV", "U.S. Department of State", "Secretary of State", "IRS"], *key, cname)
    if n == "model" or n.endswith("_model"):
        return rng.choice(DEVICE_MODELS, *key, cname, weights=_ranked_weights(DEVICE_MODELS, rng, "model"))
    return None


def _is_dependent_text(cname: str) -> bool:
    n = cname.lower()
    return n in ("description", "notes", "comment", "comments", "remarks") or n.endswith("_description") or n.endswith("contact_value") \
        or n == "value" or n.endswith("_value")


def _dependent_text(table: dict[str, Any], cname: str, row: dict[str, Any], rng: KeyedRandom, *key: object) -> str:
    """Text built from the row's other columns: a contact value in the form its medium needs, a
    description from the row's name and categories."""
    categories = [str(row[c["name"]]) for c in table["columns"]
                  if c.get("role") in {"category", "status"} and row.get(c["name"]) is not None]
    kinds = " ".join(categories).lower()
    if cname.lower().endswith("value") and ("email" in kinds or "phone" in kinds or "postal" in kinds or "address" in kinds):
        if "email" in kinds:
            return f"{rng.choice(FIRST, *key, 'f').lower()}.{rng.choice(LAST, *key, 'l').lower()}{rng.integer(1, 99, *key, 'n')}@example.com"
        if "phone" in kinds or "landline" in kinds:
            return f"+1{rng.integer(201, 989, *key, cname, 'a')}{rng.integer(2000000, 9999999, *key, cname, 'b')}"
        return f"{rng.integer(1, 9800, *key, 'no')} {rng.choice(['Oak', 'Maple', 'Cedar', 'Pine', 'Elm', 'Birch'], *key, 'st')} St"
    name = next((str(row[c["name"]]) for c in table["columns"] if c.get("role") == "name" and row.get(c["name"])), None)
    words = [w.replace("_", " ") for w in categories if w.lower() not in {"active", "inactive", "true", "false"}]
    noun = table["name"].split(".")[-1].replace("_", " ")
    text = ", ".join(([name] if name else []) + words[:2])
    return (text[0].upper() + text[1:]) if text else noun.capitalize()


INDUSTRIES = ["Retail", "Healthcare", "Construction", "Professional Services", "Manufacturing", "Hospitality",
              "Transportation", "Education", "Finance", "Real Estate", "Government", "Agriculture"]
DEVICE_MODELS = ["iPhone 16", "iPhone 15", "Galaxy S25", "Galaxy A35", "Pixel 9", "moto g 5G", "iPad 10th Gen",
                 "Galaxy Tab A9", "Apple Watch Series 10", "Nokia FastMile 5G Gateway", "Arcadyan KVD21",
                 "Nokia XS-010X-Q ONT", "eero Pro 6E", "Netgear Nighthawk M6", "Calix GigaSpire"]


def _is_year(name: str) -> bool:
    name = name.lower()
    return name == "year" or name.endswith("_year") or name.startswith("year_")


STEM_PREFIXES = ("home_", "billing_", "service_", "primary_", "preferred_", "current_", "origin_", "destination_",
                 "customer_", "account_", "site_", "network_", "access_", "device_", "contact_")
PERSON_TABLE_WORDS = ("subscriber", "customer", "household", "agent", "technician", "person", "party", "employee",
                      "user", "member", "contact", "holder", "representative", "rep")
CATALOG_TABLE_WORDS = ("plan", "product", "tariff", "bundle", "offer", "package", "catalog")
TIER_WORDS = ["Lite", "Starter", "Essential", "Basic", "Plus", "Value", "Select", "Premium", "Unlimited", "Max",
              "Ultra", "Pro", "Elite", "Infinite", "Family", "Business"]


def _is_catalog(table: dict[str, Any]) -> bool:
    """A root table of things on sale (plans, products, tariffs)."""
    return not _parents(table) and any(w in table["name"].split(".")[-1].lower() for w in CATALOG_TABLE_WORDS)


def _stem(column: str) -> str:
    name = column.lower()
    for prefix in STEM_PREFIXES:
        if name.startswith(prefix) and len(name) > len(prefix):
            name = name[len(prefix):]
    return re.sub(r"_(code|name|type|id)$", "", name)


ORGANIZATION_WORDS = ("organization", "organisation", "company", "business", "enterprise", "government", "corporate",
                      "partner", "vendor", "supplier", "carrier", "dealer", "manufacturer", "operator", "contractor")
COMPANY_SUFFIXES = ["Communications", "Networks", "Logistics", "Group", "Holdings", "Systems", "Partners", "Services",
                    "Technologies", "Field Services", "Telecom", "Solutions"]


def _is_organization(table: dict[str, Any], row: dict[str, Any] | None) -> bool:
    """An organization's row: its table is one (organization, partner, vendor), or a category of the
    row says so (a party whose type is organization)."""
    short = table["name"].split(".")[-1].lower()
    if any(w in short.split("_") for w in ORGANIZATION_WORDS):
        return True
    return any(c.get("role") == "category" and str((row or {}).get(c["name"])).lower() in ORGANIZATION_WORDS
               for c in table["columns"])


SPEC_NAME_SKIP = ("status", "lifecycle", "value_type", "unit", "technology", "currency", "channel")
SPEC_NAME_QUIET = {"main", "standard", "default", "other", "none", "general", "unknown"}


def _spec_name(table: dict[str, Any], row: dict[str, Any]) -> None:
    """A specification is named for what it is, from its own values once they exist: its maker and
    model ("Apple iPhone 16"), else its brand and line or type ("Business Mobility",
    "Fiber Broadband Customer Facing"), never a town or a company name."""
    short = table["name"].split(".")[-1].lower()
    if not (short.endswith("specification") or short.endswith("_spec")):
        return
    name_col = next((c for c in table["columns"] if c.get("role") == "name" and c["type"] == "string"
                     and c["name"].lower() in {"name", f"{short}_name", "display_name"}), None)
    if name_col is None:
        return
    maker = next((row.get(c["name"]) for c in table["columns"] if c["name"].lower() in {"manufacturer", "vendor", "make"}), None)
    model = next((row.get(c["name"]) for c in table["columns"] if c["name"].lower() in {"model", "model_name"}), None)
    if maker and model:
        row[name_col["name"]] = model if str(model).lower().startswith(str(maker).lower()) else f"{maker} {model}"
        return
    words = []
    columns = [c for c in table["columns"] if c.get("allowed_values") and row.get(c["name"]) is not None
               and not any(w in c["name"].lower() for w in SPEC_NAME_SKIP)]
    # Brand first, then the line or type, then the kind of specification (customer facing).
    columns.sort(key=lambda c: 0 if "brand" in c["name"].lower() or "family" in c["name"].lower()
                 else 2 if "specification" in c["name"].lower() or "category" in c["name"].lower() else 1)
    for c in columns:
        value = str(row[c["name"]]).lower().removesuffix("_brand")
        if value not in SPEC_NAME_QUIET:
            words.append(value.replace("_", " ").title())
    # A word already inside a later one is dropped ("Business" before "Business Connectivity").
    words = [w for i, w in enumerate(words) if not any(w in later.split() for later in words[i + 1:])]
    if words:
        row[name_col["name"]] = " ".join(dict.fromkeys(words))


def _name_value(table: dict[str, Any], column: dict[str, Any], index: int, rng: KeyedRandom, *key: object,
                row: dict[str, Any] | None = None) -> Any:
    """Person names for people, company names for organizations, product names for catalogs,
    place-like names for everything else."""
    if column["type"] != "string":
        return None
    cname, short = column["name"].lower(), table["name"].split(".")[-1].lower()
    if _is_organization(table, row) and not any(w in cname for w in ("first", "last", "given", "family", "contact")):
        return f"{rng.choice(LAST, *key, cname, 'co')} {rng.choice(COMPANY_SUFFIXES, *key, cname, 'suffix')}"
    if "first" in cname or "last" in cname:
        return rng.choice(LAST if "last" in cname else FIRST, *key, cname)
    if any(w in short for w in CATALOG_TABLE_WORDS) and not any(w in cname for w in ("contact", "customer", "owner")):
        noun = short.split("_")[-1].title()
        return f"{TIER_WORDS[index % len(TIER_WORDS)]} {noun}" + (f" {index // len(TIER_WORDS) + 1}" if index >= len(TIER_WORDS) else "")
    if any(w in short for w in PERSON_TABLE_WORDS) or any(w in cname for w in ("contact", "customer", "person", "holder")):
        return f"{rng.choice(FIRST, *key, cname, 'f')} {rng.choice(LAST, *key, cname, 'l')}"
    if any(w in short.split("_") for w in AREA_TABLE_WORDS):
        # An area is named for its town, one town per row, with what kind of area it is.
        place = PLACES[index % len(PLACES)] + (f" {('North', 'South', 'East', 'West')[(index // len(PLACES) - 1) % 4]}" if index >= len(PLACES) else "")
        kind = next((AREA_KINDS[str(v).lower()] for v in (row or {}).values() if str(v).lower() in AREA_KINDS), "")
        return f"{place}{kind}"
    place = PLACES[int(rng.uniform(*key, cname, "place") * len(PLACES))]
    # What kind of row it is, from its first category ("Riverton Authorized Dealer"), else its table.
    kind = next((str(row[c["name"]]) for c in table["columns"] if c.get("role") == "category" and row and row.get(c["name"]) is not None), None)
    return f"{place} {(kind or short).replace('_', ' ').title()}"


AREA_TABLE_WORDS = ("area", "region", "market", "zone", "territory", "district")
AREA_KINDS = {"county": " County", "market": " Metro", "region": " Region", "state": " State", "district": " District"}
PLACES = ["Riverton", "Lakeside", "Fairview", "Springfield", "Greenville", "Madison", "Clinton", "Franklin", "Georgetown",
          "Salem", "Ashland", "Bristol", "Burlington", "Camden", "Carrollton", "Centerville", "Chester", "Dayton", "Dover",
          "Easton", "Fayette", "Glendale", "Hamilton", "Hanover", "Hudson", "Jackson", "Kingston", "Lebanon", "Lexington",
          "Manchester", "Marion", "Milford", "Monroe", "Newport", "Oakland", "Oxford", "Plymouth", "Princeton", "Quincy",
          "Richmond", "Riverside", "Rochester", "Shelby", "Troy", "Union", "Vernon", "Warren", "Waverly", "Winchester", "Auburn"]


def _as_ts(value: Any) -> datetime:
    return value if isinstance(value, datetime) else datetime.combine(value, time(0, 0))


def placeholder_columns(spec: dict[str, Any], data: dict[str, list[dict[str, Any]]]) -> list[tuple[str, str, float, str]]:
    """Columns the generator filled with placeholders because no setting describes them
    (``characteristic_value-123``, ``speed_1``): (table, column, share of values, an example)."""
    from .evaluate.profile import placeholder_pattern
    found = []
    for table in spec["tables"]:
        rows = data.get(table["name"]) or []
        for column in table["columns"]:
            if column["type"] != "string" or not rows:
                continue
            pattern = re.compile(placeholder_pattern(column["name"]))
            values = [r.get(column["name"]) for r in rows if r.get(column["name"]) is not None]
            hits = [v for v in values if pattern.match(str(v))]
            if values and len(hits) / len(values) >= 0.05:
                found.append((table["name"], column["name"], len(hits) / len(values), str(hits[0])))
    return found


def suspicious_columns(spec: dict[str, Any], data: dict[str, list[dict[str, Any]]]) -> list[str]:
    """Columns whose values look made up rather than measured, found from the rows alone:

    - a number piled at one limit of its range, or with one value only (every credit score 300);
    - a status almost always a failure word (every usage record rejected);
    - a second time column equal to the row's first one (an arrival time that is always the slot start).
    """
    found = []
    failure = ("reject", "fail", "cancel", "error", "declin", "abandon")
    for table in spec["tables"]:
        rows = public_rows(data.get(table["name"], []))
        if len(rows) < 30:
            continue
        times = [c["name"] for c in table["columns"] if c["type"] in {"date", "timestamp"} and c.get("role") not in {"created_at", "updated_at", "ingested_at"}]
        for column in table["columns"]:
            name = column["name"]
            values = [r.get(name) for r in rows if r.get(name) is not None]
            if len(values) < 30 or name.lower() in DATE_PARTS:
                continue
            if column["type"] in {"int", "long", "double"} or column["type"].startswith("decimal"):
                if column.get("role") in {"identifier", "foreign_key"}:
                    continue
                numbers = [float(v) for v in values]
                distinct = len(set(numbers))
                for limit in ("minimum", "maximum"):
                    if limit in column:
                        share = sum(v == float(column[limit]) for v in numbers) / len(numbers)
                        if share >= 0.5:
                            found.append(f"{table['name']}.{name}: {share:.0%} of values at its {limit} {column[limit]}")
                if distinct == 1 and not any(f"{table['name']}.{name}:" in f for f in found):
                    found.append(f"{table['name']}.{name}: one value only ({numbers[0]:g})")
            elif column.get("role") == "status":
                top, count = Counter(values).most_common(1)[0]
                if count / len(values) >= 0.8 and any(w in str(top).lower() for w in failure):
                    found.append(f"{table['name']}.{name}: {count / len(values):.0%} of rows are {top!r}")
        for first, second in ((a, b) for i, a in enumerate(times) for b in times[i + 1:]):
            pairs = [(r.get(first), r.get(second)) for r in rows if r.get(first) is not None and r.get(second) is not None]
            if len(pairs) >= 30 and sum(a == b for a, b in pairs) / len(pairs) >= 0.95:
                found.append(f"{table['name']}.{second}: equal to {first} on {sum(a == b for a, b in pairs) / len(pairs):.0%} of rows")
    return found


def history_heavy_tables(spec: dict[str, Any], world: World, data: dict[str, list[dict[str, Any]]]) -> list[tuple[str, float]]:
    """Event tables whose rows mostly fall before the window (a mean of 2 or less is spread over three
    years unless the volume says in_window): (table, share of rows in the window)."""
    found = []
    for table in spec["tables"]:
        name, rows = table["name"], data.get(table["name"]) or []
        volume = world.volumes.get(name, {})
        dated = any(c["type"] in {"date", "timestamp"} for c in table["columns"])
        if len(rows) < 20 or not dated or is_entity(name) or "mean" not in volume or volume.get("in_window") or volume.get("history"):
            continue
        inside = sum(1 for r in rows if r.get("__start") is not None and r["__start"] >= world.start_ts) / len(rows)
        if inside < 0.3:
            found.append((name, inside))
    return found


def public_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in row.items() if not k.startswith("__")} for row in rows]
