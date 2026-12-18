"""Telco checks and benchmarks compiled from a concept binding, for any schema.

Two kinds, both plain SQL on any engine:

- concept checks (hard): facts every operator's data obeys, such as an invoice total equals
  the sum of its lines and a bill is never paid more than its total. Same shape as the
  compiled controls, so ``controls.run_checks`` runs them.
- benchmarks (soft): business rates that should fall in a plausible range, such as monthly
  churn, average bill, on-time payment share, care contacts per customer and the lift in
  contacts when a customer's network element is down. Each returns one number.

A benchmark whose concepts are not bound is NOT_APPLICABLE, and one without enough rows to
measure is NO_DATA; neither is a silent pass. Ranges are
defaults for a consumer operator; a project overrides them in its binding.
"""

from __future__ import annotations

from collections import deque
from typing import Any, Callable

from .controls import _check
from .spec import table_index


DEFAULT_RANGES: dict[str, tuple[float, float]] = {
    "monthly_churn_rate": (0.003, 0.04),
    "average_invoice_total": (15.0, 300.0),
    "lines_per_invoice": (1.0, 8.0),
    "on_time_payment_share": (0.6, 0.97),
    "unpaid_invoice_share": (0.01, 0.4),
    "tickets_per_100_customer_months": (0.5, 25.0),
    "outage_ticket_lift": (1.5, 20.0),
    "usage_events_per_subscription_day": (0.5, 300.0),
    "subscriptions_per_customer": (1.0, 4.0),
}


def _q(dialect: str) -> Callable[[str], str]:
    return lambda c: f"`{c}`"


class _Bound:
    def __init__(self, binding: dict[str, Any], spec: dict[str, Any], table_ref: Callable[[str], str], dialect: str):
        self.concepts = dict(binding.get("concepts", {}))
        if "billing_account" not in self.concepts and "customer" in self.concepts:
            self.concepts["billing_account"] = self.concepts["customer"]
        self.tables = table_index(spec)
        self.ref, self.q = table_ref, _q(dialect)

    def has(self, *pairs: str) -> bool:
        """``has("invoice.total", "invoice_line")``: concepts bound, with the named fields."""
        for pair in pairs:
            concept, _, field = pair.partition(".")
            if concept not in self.concepts or (field and not self.concepts[concept]["columns"].get(field)):
                return False
        return True

    def t(self, concept: str) -> str:
        return self.ref(self.concepts[concept]["table"])

    def c(self, concept: str, field: str) -> str:
        return self.q(self.concepts[concept]["columns"][field])

    def key(self, concept: str) -> str:
        return self.q(self.tables[self.concepts[concept]["table"]]["primary_key"][0])


def fk_path(spec: dict[str, Any], source: str, target: str, max_hops: int = 4) -> list[tuple[str, str, str, str]] | None:
    """Foreign-key hops (table, column, parent table, parent column) from ``source`` up to ``target``."""
    tables = table_index(spec)
    queue: deque[tuple[str, list[tuple[str, str, str, str]]]] = deque([(source, [])])
    seen = {source}
    while queue:
        name, path = queue.popleft()
        if name == target:
            return path
        if len(path) >= max_hops:
            continue
        for fk in tables[name].get("foreign_keys", []):
            parent = fk["references_table"]
            if len(fk["columns"]) == 1 and parent not in seen and parent in tables:
                seen.add(parent)
                queue.append((parent, path + [(name, fk["columns"][0], parent, fk["references_columns"][0])]))
    return None


def compile_concept_checks(spec: dict[str, Any], binding: dict[str, Any], table_ref: Callable[[str], str], *,
                           dialect: str = "spark") -> list[dict[str, Any]]:
    b = _Bound(binding, spec, table_ref, dialect)
    checks = []
    if b.has("invoice.total", "invoice_line.invoice", "invoice_line.amount"):
        tax = f" + coalesce(sum(l.{b.c('invoice_line', 'tax')}), 0)" if b.has("invoice_line.tax") else ""
        checks.append(_check(
            "concept_invoice_total_equals_lines", "concept", b.concepts["invoice"]["table"],
            f"SELECT count(*) FROM {b.t('invoice')} i LEFT JOIN (SELECT l.{b.c('invoice_line', 'invoice')} AS invoice_key, "
            f"coalesce(sum(l.{b.c('invoice_line', 'amount')}), 0){tax} AS line_total FROM {b.t('invoice_line')} l "
            f"GROUP BY l.{b.c('invoice_line', 'invoice')}) s ON s.invoice_key = i.{b.key('invoice')} "
            f"WHERE abs(coalesce(i.{b.c('invoice', 'total')}, 0) - coalesce(s.line_total, 0)) > 0.011"
            + (f" AND abs(coalesce(i.{b.c('invoice', 'total')}, 0) - coalesce(s.line_total, 0) - coalesce(i.{b.c('invoice', 'tax')}, 0)) > 0.011"
               if b.has("invoice.tax") else ""),
            description="An invoice total equals the sum of its lines (and their tax, or the bill's own tax).",
        ))
    paid = _paid_per_invoice(b)
    if paid and b.has("invoice.total"):
        checks.append(_check(
            "concept_invoice_not_overpaid", "concept", b.concepts["invoice"]["table"],
            f"SELECT count(*) FROM {b.t('invoice')} i JOIN ({paid}) p ON p.invoice_key = i.{b.key('invoice')} "
            f"WHERE p.paid > coalesce(i.{b.c('invoice', 'total')}, 0) + 0.011",
            description="No invoice is paid more than its total.",
        ))
    if b.has("invoice.account", "invoice.issued"):
        checks.append(_check(
            "concept_one_regular_invoice_per_account_month", "concept", b.concepts["invoice"]["table"],
            f"SELECT count(*) FROM (SELECT {b.c('invoice', 'account')}, date_trunc('month', {b.c('invoice', 'issued')}) AS m, count(*) AS n "
            f"FROM {b.t('invoice')} GROUP BY 1, 2) x WHERE n > 2",
            severity="soft", description="An account gets one bill a month (two when the final bill falls in the same month).",
        ))
    return checks


def _paid_per_invoice(b: _Bound) -> str | None:
    """SQL with (invoice_key, paid, last_paid_at) per invoice, through the payment or an allocation."""
    if b.has("payment.invoice", "payment.amount"):
        when = f"max(p.{b.c('payment', 'paid_at')})" if b.has("payment.paid_at") else "NULL"
        return (f"SELECT p.{b.c('payment', 'invoice')} AS invoice_key, sum(p.{b.c('payment', 'amount')}) AS paid, {when} AS last_paid_at "
                f"FROM {b.t('payment')} p GROUP BY p.{b.c('payment', 'invoice')}")
    if b.has("payment_allocation.invoice", "payment_allocation.amount", "payment_allocation.payment"):
        when = f"max(p.{b.c('payment', 'paid_at')})" if b.has("payment.paid_at") else "NULL"
        return (f"SELECT a.{b.c('payment_allocation', 'invoice')} AS invoice_key, sum(a.{b.c('payment_allocation', 'amount')}) AS paid, "
                f"{when} AS last_paid_at FROM {b.t('payment_allocation')} a JOIN {b.t('payment')} p "
                f"ON p.{b.key('payment')} = a.{b.c('payment_allocation', 'payment')} GROUP BY a.{b.c('payment_allocation', 'invoice')}")
    return None


def compile_benchmarks(spec: dict[str, Any], binding: dict[str, Any], table_ref: Callable[[str], str], *,
                       dialect: str = "spark") -> list[dict[str, Any]]:
    """Each benchmark: id, description, sql returning one number, plausible low and high, or NOT_APPLICABLE."""
    b = _Bound(binding, spec, table_ref, dialect)
    ranges = {**DEFAULT_RANGES, **{k: tuple(v) for k, v in binding.get("benchmark_ranges", {}).items()}}
    out: list[dict[str, Any]] = []

    def add(benchmark_id: str, description: str, sql: str | None, needs: str = "") -> None:
        low, high = ranges[benchmark_id]
        out.append({"benchmark_id": benchmark_id, "description": description, "sql": sql, "low": low, "high": high,
                    "not_applicable_reason": None if sql else f"needs {needs or 'more bound concepts'}"})

    # The observed window: months with invoices, else days with tickets or usage.
    months = None
    if b.has("invoice.issued"):
        months = f"(SELECT count(DISTINCT date_trunc('month', {b.c('invoice', 'issued')})) FROM {b.t('invoice')})"

    churn = None
    # Customers leaving, or subscriptions ending when customers carry no end date.
    leaver = "customer" if b.has("customer.end") else "subscription" if b.has("subscription.end") else None
    if leaver and b.has("invoice.issued"):
        start = f"(SELECT min({b.c('invoice', 'issued')}) FROM {b.t('invoice')})"
        end_col = b.c(leaver, "end")
        start_col = b.c(leaver, "start") if b.has(f"{leaver}.start") else None
        alive = f"({start_col} IS NULL OR CAST({start_col} AS DATE) <= CAST({start} AS DATE)) AND " if start_col else ""
        churn = (f"SELECT CAST(sum(CASE WHEN {alive}CAST({end_col} AS DATE) >= CAST({start} AS DATE) THEN 1 ELSE 0 END) AS DOUBLE) "
                 f"/ NULLIF(sum(CASE WHEN {alive}({end_col} IS NULL OR CAST({end_col} AS DATE) >= CAST({start} AS DATE)) THEN 1 ELSE 0 END), 0) "
                 f"/ NULLIF({months} - 1, 0) FROM {b.t(leaver)}")
    add("monthly_churn_rate", "Share of customers (or subscriptions) leaving per month, among those there at the start.",
        churn, "customer.end or subscription.end, and invoice.issued")

    add("average_invoice_total", "Average bill.",
        f"SELECT avg({b.c('invoice', 'total')}) FROM {b.t('invoice')} WHERE {b.c('invoice', 'total')} > 0" if b.has("invoice.total") else None,
        "invoice.total")
    add("lines_per_invoice", "Lines on an average bill.",
        f"SELECT CAST(count(*) AS DOUBLE) / NULLIF(count(DISTINCT {b.c('invoice_line', 'invoice')}), 0) FROM {b.t('invoice_line')}"
        if b.has("invoice_line.invoice") else None, "invoice_line.invoice")

    paid = _paid_per_invoice(b)
    on_time = unpaid = None
    if paid and b.has("invoice.due"):
        on_time = (f"SELECT avg(CASE WHEN CAST(p.last_paid_at AS DATE) <= CAST(i.{b.c('invoice', 'due')} AS DATE) THEN 1.0 ELSE 0.0 END) "
                   f"FROM {b.t('invoice')} i JOIN ({paid}) p ON p.invoice_key = i.{b.key('invoice')}")
        unpaid = (f"SELECT avg(CASE WHEN p.invoice_key IS NULL THEN 1.0 ELSE 0.0 END) FROM {b.t('invoice')} i "
                  f"LEFT JOIN ({paid}) p ON p.invoice_key = i.{b.key('invoice')} "
                  f"WHERE CAST(i.{b.c('invoice', 'due')} AS DATE) < (SELECT max(CAST(x.{b.c('invoice', 'issued')} AS DATE)) FROM {b.t('invoice')} x)"
                   if b.has("invoice.issued") else None)
    add("on_time_payment_share", "Share of paid bills paid by the due date.", on_time, "payments linked to invoices and invoice.due")
    add("unpaid_invoice_share", "Share of bills past due with no payment.", unpaid, "payments linked to invoices, invoice.due and invoice.issued")

    tickets = None
    if b.has("ticket.opened", "customer"):
        # Over the months the tickets cover: bills often carry history that tickets do not.
        ticket_months = f"count(DISTINCT date_trunc('month', {b.c('ticket', 'opened')}))"
        tickets = (f"SELECT 100.0 * count(*) / NULLIF((SELECT count(*) FROM {b.t('customer')}), 0) / NULLIF({ticket_months}, 0) "
                   f"FROM {b.t('ticket')}")
    add("tickets_per_100_customer_months", "Care contacts per 100 customers per month.", tickets, "ticket.opened and invoice.issued")

    add("outage_ticket_lift", "Contacts per customer-day while the customer's network element is down, relative to other days.",
        _outage_lift_sql(spec, b), "a foreign-key path from customer to network element, outage.start and ticket.opened")

    usage = None
    if b.has("usage_event.subscription", "usage_event.time"):
        usage = (f"SELECT CAST(count(*) AS DOUBLE) / NULLIF(count(DISTINCT concat(CAST({b.c('usage_event', 'subscription')} AS STRING), '|', "
                 f"CAST(CAST({b.c('usage_event', 'time')} AS DATE) AS STRING))), 0) FROM {b.t('usage_event')}")
    add("usage_events_per_subscription_day", "Usage records per subscription on a day it is used.", usage, "usage_event.time")

    subs = None
    if b.has("subscription.customer"):
        subs = (f"SELECT CAST(count(*) AS DOUBLE) / NULLIF(count(DISTINCT {b.c('subscription', 'customer')}), 0) FROM {b.t('subscription')}")
    add("subscriptions_per_customer", "Subscriptions or services per customer that has one.", subs, "subscription.customer")
    return out


def _outage_lift_sql(spec: dict[str, Any], b: _Bound) -> str | None:
    if not b.has("customer", "network_element", "outage.element", "outage.start", "ticket.customer", "ticket.opened"):
        return None
    path = fk_path(spec, b.concepts["customer"]["table"], b.concepts["network_element"]["table"])
    if not path:
        return None
    q = b.q
    joins, alias = [], "j0"
    for i, (_, column, parent, parent_column) in enumerate(path, start=1):
        joins.append(f"JOIN {b.ref(parent)} j{i} ON j{i}.{q(parent_column)} = {alias}.{q(column)}")
        alias = f"j{i}"
    cust = (f"SELECT j0.{b.key('customer')} AS cid, {alias}.{b.key('network_element')} AS eid "
            f"FROM {b.t('customer')} j0 {' '.join(joins)}")
    down = f"SELECT DISTINCT {b.c('outage', 'element')} AS eid, CAST({b.c('outage', 'start')} AS DATE) AS d FROM {b.t('outage')}"
    tick = f"SELECT {b.c('ticket', 'customer')} AS cid, CAST({b.c('ticket', 'opened')} AS DATE) AS d FROM {b.t('ticket')}"
    span = "datediff(max(d), min(d)) + 1"
    return f"""WITH cust AS ({cust}), down AS ({down}), tick AS ({tick}),
days AS (SELECT {span} AS n FROM tick),
down_customer_days AS (SELECT count(*) AS n FROM cust JOIN down ON down.eid = cust.eid),
tickets_down AS (SELECT count(*) AS n FROM tick JOIN cust ON cust.cid = tick.cid JOIN down ON down.eid = cust.eid AND down.d = tick.d),
tickets_all AS (SELECT count(*) AS n FROM tick JOIN cust ON cust.cid = tick.cid)
SELECT (CAST(tickets_down.n AS DOUBLE) / NULLIF(down_customer_days.n, 0))
     / NULLIF(CAST(tickets_all.n - tickets_down.n AS DOUBLE) / NULLIF((SELECT count(*) FROM cust) * days.n - down_customer_days.n, 0), 0)
FROM days, down_customer_days, tickets_down, tickets_all
WHERE tickets_all.n >= 30 AND down_customer_days.n >= 30
  -- Too few outage hours to measure: at the normal rate fewer than 3 tickets would fall in them.
  AND CAST(tickets_all.n - tickets_down.n AS DOUBLE) / NULLIF((SELECT count(*) FROM cust) * days.n - down_customer_days.n, 0)
      * down_customer_days.n >= 3"""


def run_benchmarks(benchmarks: list[dict[str, Any]], run_scalar: Callable[[str], Any]) -> list[dict[str, Any]]:
    results = []
    for bench in benchmarks:
        result = {k: bench[k] for k in ("benchmark_id", "description", "low", "high")}
        if not bench["sql"]:
            results.append({**result, "value": None, "status": "NOT_APPLICABLE", "error": bench["not_applicable_reason"]})
            continue
        try:
            value = run_scalar(bench["sql"])
            value = None if value is None else float(value)
            status = "NO_DATA" if value is None else "PASS" if bench["low"] <= value <= bench["high"] else "FAIL"
            results.append({**result, "value": value, "status": status, "error": None})
        except Exception as failure:  # noqa: BLE001 - a benchmark that cannot run must not pass
            results.append({**result, "value": None, "status": "ERROR", "error": str(failure)[:300]})
    return results
