"""A small local server that behaves like an Epicor Kinetic REST v2 endpoint.

It is a stand-in for testing and demos, not a copy of Epicor. It follows the
publicly documented shape of the v2 API closely enough to exercise a real
client:

* URLs look like ``/{instance}/api/v2/odata/{company}/{Service}/{EntitySet}``
  for business-object services and
  ``/{instance}/api/v2/odata/{company}/BaqSvc/{BaqID}/Data`` for BAQs.
* Every request needs an API key in the ``X-API-Key`` header and HTTP Basic
  credentials.
* Responses are OData JSON: ``{"@odata.context": ..., "value": [...]}``.
* A subset of OData query options works: ``$select``, ``$filter`` (``eq ne gt
  ge lt le`` joined by ``and``/``or``, no parentheses), ``$orderby``,
  ``$top``, ``$skip`` and ``$count``.
* Business-object services page on the server side and return
  ``@odata.nextLink``. BAQs return whatever ``$top``/``$skip`` asks for, so a
  client has to page them itself.
* Optional fault injection returns 429 and 503 responses at a set rate so
  retry logic can be tested.
"""

from __future__ import annotations

import base64
import json
import random
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from .generate import COMPANY, generate

# Business-object services: (service, entity set) -> source table
BO_SETS: dict[tuple[str, str], str] = {
    ("Erp.BO.CustomerSvc", "Customers"): "Customer",
    ("Erp.BO.PartSvc", "Parts"): "Part",
    ("Erp.BO.EmpBasicSvc", "EmpBasics"): "EmpBasic",
    ("Erp.BO.ResourceGroupSvc", "ResourceGroups"): "ResourceGroup",
    ("Erp.BO.JobEntrySvc", "JobEntries"): "JobHead",
    ("Erp.BO.SalesOrderSvc", "SalesOrders"): "OrderHed",
}


@dataclass(frozen=True)
class Baq:
    """A BAQ: one driving table plus optional joined tables, columns named Table_Field."""

    tables: tuple[str, ...]
    build: Callable[[dict[str, list[dict]]], list[dict]]


def _prefix(table: str, row: dict) -> dict:
    return {f"{table}_{k}": v for k, v in row.items() if k != "Company"}


def _baq_single(table: str) -> Baq:
    return Baq((table,), lambda t: [_prefix(table, r) for r in t[table]])


def _baq_order_releases(t: dict[str, list[dict]]) -> list[dict]:
    hed = {r["OrderNum"]: r for r in t["OrderHed"]}
    dtl = {(r["OrderNum"], r["OrderLine"]): r for r in t["OrderDtl"]}
    out = []
    for rel in t["OrderRel"]:
        h, d = hed[rel["OrderNum"]], dtl[(rel["OrderNum"], rel["OrderLine"])]
        row = {"OrderHed_OrderNum": h["OrderNum"], "OrderHed_CustNum": h["CustNum"],
               "OrderHed_OrderDate": h["OrderDate"], "OrderHed_PONum": h["PONum"],
               "OrderDtl_OrderLine": d["OrderLine"], "OrderDtl_PartNum": d["PartNum"],
               "OrderDtl_UnitPrice": d["UnitPrice"], "OrderDtl_OrderQty": d["OrderQty"]}
        row.update({f"OrderRel_{k}": v for k, v in rel.items()
                    if k not in ("Company", "OrderNum", "OrderLine", "PartNum")})
        out.append(row)
    return out


def _baq_shipments(t: dict[str, list[dict]]) -> list[dict]:
    head = {r["PackNum"]: r for r in t["ShipHead"]}
    out = []
    for d in t["ShipDtl"]:
        h = head[d["PackNum"]]
        row = {"ShipHead_PackNum": h["PackNum"], "ShipHead_ShipDate": h["ShipDate"],
               "ShipHead_CustNum": h["CustNum"], "ShipHead_ShipViaCode": h["ShipViaCode"]}
        row.update({f"ShipDtl_{k}": v for k, v in d.items() if k not in ("Company", "PackNum")})
        out.append(row)
    return out


BAQS: dict[str, Baq] = {
    "TK-OrderReleases": Baq(("OrderHed", "OrderDtl", "OrderRel"), _baq_order_releases),
    "TK-JobDemand": _baq_single("JobProd"),
    "TK-JobOperations": _baq_single("JobOper"),
    "TK-JobMaterials": _baq_single("JobMtl"),
    "TK-LaborDetail": _baq_single("LaborDtl"),
    "TK-Shipments": Baq(("ShipHead", "ShipDtl"), _baq_shipments),
    "TK-PartTran": _baq_single("PartTran"),
    "TK-OnHand": _baq_single("PartWhse"),
}


# ---- OData $filter subset -------------------------------------------------

_TOKEN = re.compile(
    r"\s*(?:(?P<str>'(?:[^']|'')*')|(?P<dt>\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?Z?)?)"
    r"|(?P<num>-?\d+(?:\.\d+)?)|(?P<word>[A-Za-z_][A-Za-z0-9_]*))"
)
_OPS = {"eq", "ne", "gt", "ge", "lt", "le"}


class FilterError(ValueError):
    pass


def _literal(kind: str, text: str) -> Any:
    if kind == "str":
        return text[1:-1].replace("''", "'")
    if kind == "dt":
        value = text.rstrip("Z")
        return value if "T" in value else value + "T00:00:00"
    if kind == "num":
        return float(text) if "." in text else int(text)
    if text in ("true", "false"):
        return text == "true"
    if text == "null":
        return None
    raise FilterError(f"unexpected token {text!r}")


def parse_filter(expr: str) -> Callable[[dict], bool]:
    """Parse ``A eq 1 and B ge 2026-01-01T00:00:00Z or C eq 'x'`` into a predicate.

    ``and`` binds tighter than ``or``. Timestamps compare as ISO strings,
    which is what the generated data stores.
    """
    tokens: list[tuple[str, str]] = []
    pos = 0
    expr = expr.strip()
    while pos < len(expr):
        m = _TOKEN.match(expr, pos)
        if not m or m.end() == pos:
            raise FilterError(f"cannot parse $filter near {expr[pos:]!r}")
        kind = m.lastgroup or "word"
        tokens.append((kind, m.group(kind)))
        pos = m.end()

    clauses: list[list[tuple[str, str, Any]]] = [[]]
    i = 0
    while i < len(tokens):
        if i + 2 >= len(tokens):
            raise FilterError("incomplete comparison in $filter")
        (fk, field_name), (ok, op), (lk, lit) = tokens[i], tokens[i + 1], tokens[i + 2]
        if fk != "word" or ok != "word" or op not in _OPS:
            raise FilterError(f"expected 'Field op value' in $filter, got {field_name} {op}")
        clauses[-1].append((field_name, op, _literal(lk, lit)))
        i += 3
        if i < len(tokens):
            joiner = tokens[i][1]
            if joiner == "or":
                clauses.append([])
            elif joiner != "and":
                raise FilterError(f"expected 'and' or 'or', got {joiner!r}")
            i += 1

    def compare(row: dict, f: str, op: str, v: Any) -> bool:
        if f not in row:
            raise FilterError(f"unknown field {f!r}")
        x = row[f]
        if op == "eq":
            return x == v
        if op == "ne":
            return x != v
        if x is None or v is None:
            return False
        return {"gt": x > v, "ge": x >= v, "lt": x < v, "le": x <= v}[op]

    def predicate(row: dict) -> bool:
        return any(all(compare(row, *c) for c in clause) for clause in clauses)

    return predicate


# ---- server ----------------------------------------------------------------

@dataclass
class ServerConfig:
    instance: str = "BWFLive"
    company: str = COMPANY
    api_key: str = "demo-api-key"
    username: str = "report.user"
    password: str = "demo-password"
    bo_page_size: int = 250  # server-side page size for business-object services
    baq_max_rows: int = 2000  # most rows one BAQ call will return
    fault_rate: float = 0.0  # share of requests answered with 429/503
    fault_seed: int = 7
    seed: int | None = None  # data seed; None uses the generator default


@dataclass
class ServerState:
    config: ServerConfig
    tables: dict[str, list[dict]]
    rng: random.Random
    lock: threading.Lock = field(default_factory=threading.Lock)
    requests: int = 0
    faults: int = 0
    baq_cache: dict[str, list[dict]] = field(default_factory=dict)

    def rows_for_baq(self, baq_id: str) -> list[dict]:
        if baq_id not in self.baq_cache:
            self.baq_cache[baq_id] = BAQS[baq_id].build(self.tables)
        return self.baq_cache[baq_id]


class Handler(BaseHTTPRequestHandler):
    server_version = "MockKinetic/0.1"
    state: ServerState  # set on the subclass made per server

    def log_message(self, *args: Any) -> None:  # keep test output quiet
        pass

    # -- helpers --
    def _send(self, status: int, body: dict, headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(body, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; odata.metadata=minimal")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _error(self, status: int, message: str, headers: dict[str, str] | None = None) -> None:
        self._send(status, {"error": {"code": str(status), "message": message}}, headers)

    def _authorized(self) -> bool:
        cfg = self.state.config
        if self.headers.get("X-API-Key") != cfg.api_key:
            self._error(401, "Missing or invalid API key.")
            return False
        auth = self.headers.get("Authorization", "")
        expected = base64.b64encode(f"{cfg.username}:{cfg.password}".encode()).decode()
        if auth != f"Basic {expected}":
            self._error(401, "Invalid user name or password.")
            return False
        return True

    def _maybe_fault(self) -> bool:
        st = self.state
        with st.lock:
            st.requests += 1
            roll = st.rng.random()
            if roll >= st.config.fault_rate:
                return False
            st.faults += 1
            throttle = st.rng.random() < 0.4
        if throttle:
            self._error(429, "Too many requests.", {"Retry-After": "1"})
        else:
            self._error(503, "Service temporarily unavailable.")
        return True

    # -- routing --
    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        cfg = self.state.config
        parts = urlsplit(self.path)
        segs = [s for s in parts.path.split("/") if s]
        query = {k: v[-1] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}

        if len(segs) < 5 or segs[0] != cfg.instance or segs[1:4] != ["api", "v2", "odata"]:
            return self._error(404, "Not found.")
        if not self._authorized():
            return
        if self._maybe_fault():
            return
        company, rest = segs[4], segs[5:]
        if company != cfg.company:
            return self._error(404, f"Company {company!r} not found.")

        base = f"/{cfg.instance}/api/v2/odata/{company}"
        if len(rest) == 3 and rest[0] == "BaqSvc" and rest[2] == "Data":
            baq_id = rest[1]
            if baq_id not in BAQS:
                return self._error(404, f"BAQ {baq_id!r} not found.")
            rows = self.state.rows_for_baq(baq_id)
            context = f"{base}/BaqSvc/{baq_id}/$metadata#Results"
            return self._serve(rows, query, context, next_base=None,
                               max_rows=cfg.baq_max_rows)
        if len(rest) == 2 and (rest[0], rest[1]) in BO_SETS:
            table = BO_SETS[(rest[0], rest[1])]
            rows = [{k: v for k, v in r.items()} for r in self.state.tables[table]]
            context = f"{base}/{rest[0]}/$metadata#{rest[1]}"
            return self._serve(rows, query, context, next_base=f"{base}/{rest[0]}/{rest[1]}",
                               max_rows=cfg.bo_page_size)
        return self._error(404, "Service or entity set not found.")

    def _serve(self, rows: list[dict], query: dict[str, str], context: str,
               next_base: str | None, max_rows: int) -> None:
        try:
            if "$filter" in query:
                pred = parse_filter(query["$filter"])
                rows = [r for r in rows if pred(r)]
            if "$orderby" in query:
                for term in reversed([t.strip() for t in query["$orderby"].split(",")]):
                    name, _, direction = term.partition(" ")
                    if rows and name not in rows[0]:
                        raise FilterError(f"unknown field {name!r} in $orderby")
                    rows = sorted(rows, key=lambda r: (r[name] is None, r[name]),
                                  reverse=direction.strip().lower() == "desc")
            total = len(rows)
            skip = int(query.get("$skip", "0"))
            top = int(query["$top"]) if "$top" in query else None
        except (FilterError, ValueError, TypeError) as exc:
            return self._error(400, str(exc))

        window = rows[skip:] if top is None else rows[skip:skip + top]
        page = window[:max_rows]
        if "$select" in query:
            cols = [c.strip() for c in query["$select"].split(",") if c.strip()]
            if page and any(c not in page[0] for c in cols):
                return self._error(400, "Unknown column in $select.")
            page = [{c: r.get(c) for c in cols} for r in page]

        body: dict[str, Any] = {"@odata.context": context}
        if query.get("$count") == "true":
            body["@odata.count"] = total
        body["value"] = page
        if next_base and len(window) > len(page):
            nxt = dict(query)
            nxt["$skip"] = str(skip + len(page))
            if top is not None:
                nxt["$top"] = str(top - len(page))
            body["@odata.nextLink"] = f"{next_base}?{urlencode(nxt, quote_via=quote)}"
        self._send(200, body)


class MockKineticServer:
    """Run the mock server on a background thread: ``with MockKineticServer() as srv: ...``."""

    def __init__(self, config: ServerConfig | None = None, host: str = "127.0.0.1", port: int = 0,
                 tables: dict[str, list[dict]] | None = None):
        self.config = config or ServerConfig()
        data = tables if tables is not None else (
            generate(self.config.seed) if self.config.seed is not None else generate())
        self.state = ServerState(self.config, data, random.Random(self.config.fault_seed))
        handler = type("BoundHandler", (Handler,), {"state": self.state})
        self.httpd = ThreadingHTTPServer((host, port), handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}/{self.config.instance}"

    @property
    def tables(self) -> dict[str, list[dict]]:
        return self.state.tables

    def start(self) -> "MockKineticServer":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def __enter__(self) -> "MockKineticServer":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()


def main() -> None:
    import argparse

    p = argparse.ArgumentParser(description="Run the mock Epicor-style server.")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--fault-rate", type=float, default=0.0)
    args = p.parse_args()
    srv = MockKineticServer(ServerConfig(fault_rate=args.fault_rate), port=args.port)
    cfg = srv.config
    print(f"Mock server at {srv.base_url}  company={cfg.company}  "
          f"api key={cfg.api_key}  user={cfg.username}/{cfg.password}  (Ctrl+C to stop)")
    try:
        srv.httpd.serve_forever()
    except KeyboardInterrupt:
        srv.stop()


if __name__ == "__main__":
    main()
