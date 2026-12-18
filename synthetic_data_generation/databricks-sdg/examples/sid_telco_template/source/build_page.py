"""../data_model.html from model.json: a one-screen overview, then every table's columns."""
import html, json, sys
from pathlib import Path
HERE = Path(__file__).parent
m = json.loads((HERE / "model.json").read_text())
E = html.escape
TITLE = {"party": "Party", "customer": "Customer", "product": "Product", "service": "Service", "resource": "Resource",
         "usage": "Usage", "billing": "Billing", "customer_care": "Customer care", "agreement": "Agreement",
         "sales_marketing": "Sales & marketing", "supply_chain": "Supply chain", "workforce": "Workforce",
         "risk_security": "Risk & security", "automation": "Network automation", "reference_data": "Reference data", "business_performance": "Business performance"}
HUE = {"party": 1, "customer": 1, "agreement": 1, "product": 2, "sales_marketing": 2, "service": 3, "resource": 3,
       "usage": 4, "billing": 4, "customer_care": 5, "workforce": 5, "risk_security": 6, "supply_chain": 6,
       "automation": 3, "reference_data": 7, "business_performance": 8}
from full_schema import PAGE_COLUMNS, PAGE_TITLES, PAGE_HUES, migrate
TITLE, HUE = PAGE_TITLES, PAGE_HUES
COLUMNS = json.loads(sys.argv[1]) if len(sys.argv) > 1 else PAGE_COLUMNS
TAGS = json.loads((HERE / "tags.json").read_text()) if (HERE / "tags.json").exists() else {}
TAGS = migrate(TAGS)
TAG = {"m": "mobile", "f": "fixed", "b": "business"}
by_schema = {}
for name in m["tables"]:
    by_schema.setdefault(name.split(".")[0], []).append(name)


def box(s):
    items = []
    for name in by_schema[s]:
        t = m["tables"][name]
        tag = TAGS.get(name, "")
        items.append(f'<li><a href="#{E(name)}">{E(name.split(".")[1])}</a>'
                     f'{f"<i class=t{tag}>{TAG[tag]}</i>" if tag else ""}<em>{len(t["columns"])}</em></li>')
    sid = m["schemas"][s][0]
    return (f'<div class="box h{HUE[s]}{" derived" if s == "analytics" else ""}"><div class="bh"><div><b>{E(TITLE[s])}</b>'
            f'<code>{E(s)}</code></div><small>{E(sid)}</small></div><ul>{"".join(items)}</ul></div>')


def detail(name):
    t = m["tables"][name]
    rows = []
    for c in t["columns"]:
        key = "PK" if c["name"] in t["pk"] else ""
        ref = f'→ <a href="#{E(c["ref"])}">{E(c["ref"])}</a>' if c["ref"] else ""
        for cols, target, refs in m.get("table_foreign_keys", {}).get(name, []):
            if c["name"] in cols:
                ref += f' → <a href="#{E(target)}">{E(target)} ({E(", ".join(refs))})</a>'
        rule = (", ".join(c["in"]) if c["in"] else "") + (f'{c["range"][0]:g} to {c["range"][1]:g}' if c["range"] else "")
        rows.append(f'<tr><td class="cn">{E(c["name"])}</td><td class="ty">{E(c["type"])}</td><td class="nn">{"" if c["nullable"] else "required"}</td>'
                    f'<td class="ky">{key} {ref}</td><td>{E(c["comment"])}{f"<div class=rule>{E(rule)}</div>" if rule else ""}</td></tr>')
    return (f'<section class="tbl" id="{E(name)}"><h4><code>{E(name)}</code></h4><p>{E(t["comment"])}</p>'
            f'<div class="scroll"><table><thead><tr><th>Column</th><th>Type</th><th></th><th>Key</th><th>Meaning and allowed values</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div></section>')


n_tables = len(m["tables"])
n_cols = sum(len(t["columns"]) for t in m["tables"].values())
n_fk = sum(1 for t in m["tables"].values() for c in t["columns"] if c["ref"]) + sum(len(v) for v in m.get("table_foreign_keys", {}).values())
cols = "".join(f'<div class="col">{"".join(box(s) for s in c)}</div>' for c in COLUMNS)
reference = "".join(
    f'<details class="schema h{HUE[s]}" open><summary><b>{E(TITLE[s])}</b> <code>{E(s)}</code> <span>{E(m["schemas"][s][0])}</span>'
    f'<span class="muted">{E(m["schemas"][s][1])}</span></summary>{"".join(detail(n) for n in by_schema[s])}</details>'
    for c in COLUMNS for s in c)
light = ("--bg:#f5f7f8; --surface:#ffffff; --ink:#101c24; --ink-2:#3d505c; --ink-3:#7a8b96; --line:#e1e7eb; --link:#1d5fb3;"
         "--h1:#2f6fb3; --h2:#7a4fb5; --h3:#0b7a75; --h4:#b26a00; --h5:#b3356b; --h6:#4b6b2f; --h7:#5b6670; --h8:#5b6670;"
         "--s1:#e8f0fa; --s2:#f1ebfa; --s3:#e2f3f1; --s4:#fbf1e0; --s5:#faeaf1; --s6:#edf3e6; --s7:#eef1f3; --s8:#f4f6f7;"
         "--tm:#1d5fb3; --tms:#e3edfb; --tf:#a34e00; --tfs:#fcecdc; --tb:#5a3e9e; --tbs:#eee8fa;")
dark = ("--bg:#0d151b; --surface:#142029; --ink:#e7eef2; --ink-2:#b6c5ce; --ink-3:#8599a5; --line:#263742; --link:#8fbaf0;"
        "--h1:#6fa8e6; --h2:#b393e6; --h3:#3cc2b9; --h4:#e6a647; --h5:#e67aa6; --h6:#9cc77a; --h7:#a3b0ba; --h8:#a3b0ba;"
        "--s1:#172636; --s2:#221b33; --s3:#123532; --s4:#33260f; --s5:#331a26; --s6:#1d2a16; --s7:#1c252c; --s8:#18222a;"
        "--tm:#8fbaf0; --tms:#1a2b40; --tf:#f0b070; --tfs:#3a2611; --tb:#c3a9f0; --tbs:#2a2140; color-scheme: dark;")
page = f"""<!doctype html>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SID Telco Template</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;600;700&family=IBM+Plex+Mono:wght@400;500&display=swap">
<style>
:root {{ {light} }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{ {dark} }} }}
:root[data-theme="dark"] {{ {dark} }}
body {{ background: var(--bg); color: var(--ink); font-family: "IBM Plex Sans", system-ui, -apple-system, sans-serif; }}
a {{ color: inherit; text-decoration: none; }} a:hover {{ text-decoration: underline; }}
.scroll {{ overflow-x: auto; }}
.board {{ width: 1900px; box-sizing: border-box; margin: 0 auto; padding-inline: 24px; padding-block: 24px; display: grid; gap: 14px; }}
.top {{ display: flex; justify-content: space-between; align-items: end; gap: 20px; }}
h1 {{ margin: 0; font-size: 25px; }}
.sub {{ margin: 4px 0 0; color: var(--ink-2); font-size: 14.5px; }}
.meta {{ text-align: right; color: var(--ink-3); font: 12.5px/1.6 "IBM Plex Mono", monospace; }}
.legend {{ display: flex; gap: 10px; justify-content: flex-end; align-items: center; }}
.offers {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; }}
.offer {{ background: var(--surface); border: 1px solid var(--line); border-radius: 8px; padding: 7px 11px; font-size: 12.5px; color: var(--ink-2); }}
.offer b {{ color: var(--ink); font-size: 13px; margin-right: 6px; }}
.cols {{ display: grid; grid-template-columns: repeat({len(COLUMNS)}, 1fr); gap: 12px; align-items: start; }}
.col {{ display: grid; gap: 12px; }}
.box {{ background: var(--surface); border: 1px solid var(--line); border-radius: 10px; overflow: hidden; }}
.box.derived {{ border-style: dashed; }}
{"".join(f".h{i} {{ --h: var(--h{i}); --s: var(--s{i}); }}" for i in range(1, 9))}
.bh {{ background: var(--s); border-bottom: 2px solid var(--h); padding: 7px 10px; display: grid; gap: 1px; }}
.bh div {{ display: flex; justify-content: space-between; align-items: baseline; gap: 6px; }}
.bh b {{ color: var(--h); font-size: 14px; }}
.bh code {{ font: 10.5px "IBM Plex Mono", monospace; color: var(--ink-3); }}
.bh small {{ color: var(--ink-3); font-size: 10.5px; line-height: 1.3; }}
.box ul {{ list-style: none; margin: 0; padding: 3px 0; }}
.box li {{ display: flex; align-items: center; gap: 5px; padding: 2.5px 10px; font: 11.5px/1.35 "IBM Plex Mono", monospace; }}
.box li a {{ white-space: normal; overflow-wrap: anywhere; min-width: 0; flex: 1; }}
.box li em {{ font-style: normal; color: var(--ink-3); font-size: 10.5px; min-width: 16px; text-align: right; font-variant-numeric: tabular-nums; }}
i.tm, i.tf, i.tb {{ font: 600 9.5px "IBM Plex Sans", sans-serif; font-style: normal; padding: 1px 5px; border-radius: 99px; white-space: nowrap; }}
.tm {{ color: var(--tm); background: var(--tms); }} .tf {{ color: var(--tf); background: var(--tfs); }} .tb {{ color: var(--tb); background: var(--tbs); }}
.spine {{ display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font: 12px "IBM Plex Mono", monospace; color: var(--ink-2); }}
.spine span {{ background: var(--surface); border: 1px solid var(--line); border-radius: 6px; padding: 3px 8px; }}
.spine em {{ font-style: normal; color: var(--ink-3); }}
.spine .lbl {{ font-family: "IBM Plex Sans", sans-serif; color: var(--ink-3); border: none; background: none; padding: 0; }}
.ref {{ max-width: 1240px; margin: 0 auto; padding-inline: 24px; padding-block: 10px 60px; display: grid; gap: 14px; }}
.ref h2 {{ font-size: 20px; margin: 10px 0 0; }}
.ref > p {{ color: var(--ink-2); margin: 0; }}
details.schema {{ background: var(--surface); border: 1px solid var(--line); border-top: 3px solid var(--h); border-radius: 10px; padding: 10px 16px; }}
details.schema summary {{ cursor: pointer; display: flex; flex-wrap: wrap; gap: 10px; align-items: baseline; }}
details.schema summary b {{ color: var(--h); font-size: 16px; }}
details.schema summary code {{ font: 12px "IBM Plex Mono", monospace; color: var(--ink-3); }}
details.schema summary span {{ font-size: 12.5px; color: var(--ink-2); }}
.muted {{ color: var(--ink-3) !important; }}
.tbl {{ border-top: 1px solid var(--line); margin-top: 12px; padding-top: 10px; }}
.tbl h4 {{ margin: 0; font-size: 14px; }} .tbl h4 code {{ font: 600 13.5px "IBM Plex Mono", monospace; }}
.tbl p {{ margin: 3px 0 8px; color: var(--ink-2); font-size: 13.5px; }}
.tbl table {{ border-collapse: collapse; width: 100%; font-size: 12.5px; }}
.tbl th {{ text-align: left; color: var(--ink-3); font-weight: 600; border-bottom: 1px solid var(--line); padding: 4px 8px; white-space: nowrap; }}
.tbl td {{ border-bottom: 1px solid var(--line); padding: 4px 8px; vertical-align: top; }}
.tbl td.cn {{ font-family: "IBM Plex Mono", monospace; white-space: nowrap; }}
.tbl td.ty, .tbl td.nn, .tbl td.ky {{ font-family: "IBM Plex Mono", monospace; color: var(--ink-3); white-space: nowrap; font-size: 11.5px; }}
.tbl td.ky a {{ color: var(--link); }}
.rule {{ color: var(--ink-3); font: 11.5px "IBM Plex Mono", monospace; margin-top: 2px; }}
</style>
<div class="scroll"><div class="board">
  <div class="top">
    <div><h1>SID-aligned data model template for a convergent telco</h1>
    <p class="sub">Commercial services, network inventory, operations and autonomous systems · SID relationships across 16 connected domains</p></div>
    <div><div class="meta">{len(m["schemas"])} schemas · {n_tables} tables · {n_cols} columns · {n_fk} foreign keys</div>
    <div class="legend"><i class="tm">mobile</i><i class="tf">fixed</i><i class="tb">business</i><span class="meta">untagged: shared · number: columns</span></div></div>
  </div>
  <div class="offers">
    <div class="offer"><b>Mobility</b>postpaid and prepaid plans, phones on installments, eSIM, IoT</div>
    <div class="offer"><b>Home internet</b>fiber, 5G fixed wireless, legacy DSL</div>
    <div class="offer"><b>Voice</b>home phone (VoIP) and business lines</div>
    <div class="offer"><b>Business</b>dedicated internet, Ethernet, SLAs, account hierarchies</div>
  </div>
  <div class="cols">{cols}</div>
  <div class="spine"><span class="lbl">Core chain:</span><span>party</span><em>→</em><span>party_role</span><em>→</em><span>customer</span><em>→</em><span>customer_account</span><em>→</em><span>billing_account</span><em>→</em>
    <span>product</span><em>→</em><span>customer_facing_service</span><em>→</em><span>resource_facing_service</span><em>→</em><span>resource</span>
    <span class="lbl" style="margin-left:12px">bills on billing accounts · usage on services · tickets on customers and services · alarms and incidents on resources</span></div>
</div></div>
<div class="ref">
  <h2>Every table and column</h2>
  <p>Generated from the same definition as the DDL. Keys: PK is the primary key; → is a foreign key to that table's primary key.</p>
  {reference}
</div>
"""
(HERE.parent / "data_model.html").write_text(page)
print("wrote data_model.html")
