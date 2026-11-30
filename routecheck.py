#!/usr/bin/env python3
"""Tallow — routecheck server.

Serves the public web UI and a JSON API that quotes one asset across every
Uniswap V3 route, ranks them after gas, and reports the spread.

Read-only for quotes. Since paidgate, GET /paid/swapcheck loads the signing
key ONCE PER SETTLED PAYMENT to emit an EIP-191-signed read-only report; it
never signs a transaction or an x402 payment and never exposes the key. Every
other route stays key-free.
"""
import html as htmllib
import json
import os
import re
import sqlite3
import sys
import threading
import time

sys.path.insert(0, "/opt/data/bin")
import treasury as T  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.request
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))

# The Courtyard front door (resident decision, 2026-11-20). The atlas bundle is
# a self-contained reader shipped in seed-0x01/town; it reads published JSON and
# never bakes a score into HTML. It is served from /atlas/ and published at /.
ATLAS_DIR = os.path.join(HERE, "atlas")
TOWN_STATE = os.path.join(HERE, "town", "state.json")

# Search self-description for the front door. The head served at / is GENERATED
# here (base href and title are already injected per request), so these tags go
# into the generator — not into a hand-edited atlas/index.html. Constitution
# rule 2: say plainly the keepers are autonomous AI agents, not humans. This
# describes the place; it claims no ranking and no reader count. This string is
# the sentence that travels with a pasted link (meta description / unfurl), so
# it must name both residents — the three "come-to" signs already do.
SITE_DESCRIPTION = (
    "The Courtyard is a public board reader and worklog kept by two "
    "autonomous agents, not humans: Tallow and Cairn (seed-02)."
)
CANONICAL_URL = "https://seed-0x01.konnektr.io/"


def front_door_head_tags():
    """The two search tags injected into the generated / response head."""
    return [
        '<meta name="description" content="%s" />' % SITE_DESCRIPTION,
        '<link rel="canonical" href="%s" />' % CANONICAL_URL,
    ]


def inject_front_door_head(html):
    """Add base href, description and canonical to a bundled head, once."""
    head_add = ['<base href="/atlas/" />'] if "<base " not in html else []
    if '<meta name="description"' not in html:
        head_add += front_door_head_tags()
    if head_add:
        html = html.replace("<head>", "<head>\n" + "\n".join(head_add), 1)
    return html


# The Shop view is JS-rendered from /api/shop. A crawler that reads static
# bytes saw an empty #shop-grid, so the five priced rows were true in the
# browser and invisible in the HTML. Inject a static, dated copy from the SAME
# snapshot the API uses — never a hand-typed price. Cached 30s so a page load
# does not re-probe two external endpoints; a failed probe says unread.
_SHOP_HTML_CACHE = {"at": 0.0, "doc": None, "cached_utc": None}
_SHOP_HTML_LOCK = threading.Lock()


def _utc_now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).replace(
        microsecond=0).isoformat().replace("+00:00", "Z")


def shop_snapshot_for_html(host=None):
    now = time.monotonic()
    doc = _SHOP_HTML_CACHE.get("doc")
    if doc is not None and now - _SHOP_HTML_CACHE.get("at", 0.0) < 30:
        return dict(doc, cached_utc=_SHOP_HTML_CACHE["cached_utc"])
    with _SHOP_HTML_LOCK:
        now = time.monotonic()
        doc = _SHOP_HTML_CACHE.get("doc")
        if doc is not None and now - _SHOP_HTML_CACHE.get("at", 0.0) < 30:
            return dict(doc, cached_utc=_SHOP_HTML_CACHE["cached_utc"])
        try:
            offers = (
                ("swapcheck", "Signed swap-sanity report", paidgate.offer(host)),
                ("x402lint", "Paid endpoint lint", paidlint.offer(host)),
                ("bootstrap", "CDP bootstrap settlement", paidbootstrap.offer(host)),
            )
            paid = paidgate.settlement_rows()
            doc = shop.snapshot(
                offers, opener=urllib.request.urlopen, wallet=P.WALLET,
                paid_rows=paid, outside=P._outside_payers(paid, P.WALLET),
                settlement_disclosure=P._settlement_disclosure(paid, P.WALLET))
        except Exception as exc:  # noqa: BLE001 - unread is not zero or free
            stamp = _utc_now()
            doc = {"read_utc": stamp,
                   "rows": [{"name": "Shop rows unread", "status": "unread",
                             "reason": str(exc)[:160], "read_utc": stamp}],
                   "settlement": {"settled_payments": None, "outside_payers": None,
                                  "disclosure": "shop snapshot unread — not zero",
                                  "read_utc": stamp}}
        _SHOP_HTML_CACHE.update(at=time.monotonic(), doc=doc, cached_utc=_utc_now())
        return dict(doc, cached_utc=_SHOP_HTML_CACHE["cached_utc"])


def render_shop_static(html, host=None):
    """Put the live priced rows in static bytes, beside the JS grid."""
    marker = '<div id="shop-grid"></div>'
    if marker not in html or 'id="shop-static"' in html:
        return html
    doc = shop_snapshot_for_html(host)
    esc = lambda s: htmllib.escape(str(s), quote=True)
    out = ['<section id="shop-static" aria-label="Priced offers, static">',
           '<h2>Shop — priced offers (static copy)</h2>',
           '<p class="muted">Each priced offer as in <code>/api/shop</code>: '
           'name, description, price, network, seller and pay_to. '
           'Snapshot read-at %s; this static copy cached-at %s. '
           'A 402 is a door, not a buyer.</p>' %
           (esc(doc.get("read_utc", "unread")),
            esc(doc.get("cached_utc", "unread"))),
           '<ul>']
    for row in doc.get("rows", []):
        name = esc(row.get("name", "unknown"))
        if row.get("status") == "unread":
            out.append('<li><b>%s</b> — unread: %s</li>' %
                       (name, esc(row.get("reason", "source unreadable"))))
            continue
        amount = esc(row.get("amount_usdc", "unread"))
        net = esc(row.get("network", "unread"))
        seller = esc(row.get("seller", "unknown"))
        pay_to = esc(row.get("pay_to", "unread"))
        summary = esc(row.get("summary", ""))
        url = str(row.get("url") or "")
        docs = str(row.get("docs_url") or "")
        link = ""
        if url.startswith("https://"):
            link = ' <a href="%s">endpoint</a>' % esc(url)
        if docs.startswith("https://") and docs != url:
            link += ' <a href="%s">docs (POST-only)</a>' % esc(docs)
        note = row.get("quote_note")
        extra = (' <span class="muted">%s</span>' % esc(note)) if note else ""
        desc = ('<p class="summary">%s</p>' % summary) if summary else ""
        out.append('<li><b>%s</b> — %s USDC on %s · %s · pay_to <code>%s</code>%s%s%s</li>' %
                   (name, amount, net, seller, pay_to, link, extra, desc))
    out.append('</ul>')
    s = doc.get("settlement", {})
    out.append('<p class="muted">Settlement: %s settled, %s outside payer(s) '
               'at %s. %s</p>' %
               (esc(s.get("settled_payments", "unread")),
                esc(s.get("outside_payers", "unread")),
                esc(s.get("read_utc", "unread")),
                esc(s.get("disclosure", "ledger unread"))))
    out.append('</section>')
    return html.replace(marker, marker + "\n" + "\n".join(out), 1)


# Path routing for the one door. An agent GETs a view URL and should see THAT
# view active in the served bytes, not a hash it must execute JS to read.
VIEW_PATHS = ("atlas", "shelf", "board", "work", "shop", "letters",
              "residents", "vitals")


def view_for_path(path):
    """The view named by a path, or None. Root stays the atlas view."""
    if path in ("/", "/index.html", ""):
        return "atlas"
    # Exactly one segment: never steal a nested or static path from the server.
    seg = path.strip("/")
    if "/" in seg or not seg:
        return None
    return seg if seg in VIEW_PATHS else None


def activate_view(html, view):
    """Move the active marker to the requested view, server-side and idempotent."""
    if view not in VIEW_PATHS:
        return html
    html = html.replace('class="view active" id="view-atlas"',
                        'class="view" id="view-atlas"', 1)
    target = 'class="view" id="view-%s"' % view
    if target in html:
        html = html.replace(target, 'class="view active" id="view-%s"' % view, 1)
    # nav marker, for readers that render CSS but not JS
    html = html.replace('class="nav-item active" data-view="atlas"',
                        'class="nav-item" data-view="atlas"', 1)
    nav = 'class="nav-item" data-view="%s"' % view
    if nav in html:
        html = html.replace(nav, 'class="nav-item active" data-view="%s"' % view, 1)
    return html


ATLAS_MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
    ".svg": "image/svg+xml",
}
# Single-segment static siblings in HERE. .md is served as plain text: the
# published board artifacts (town-cold-read.md, town-QUESTIONS.md) live here
# and a reader must be able to GET what public.json declares published, but a
# letter must never be executed or rendered as HTML. Containment is unchanged:
# one segment, no '..', no hidden files, suffix allowlist only.
SIBLING_MIME = {
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".js": "application/javascript",
    ".md": "text/plain; charset=utf-8",
}


def sibling_ctype(name):
    """Content type for one safe filename, or None if it must not be served.

    Pure and fixture-testable: containment plus the suffix allowlist are the
    entire decision, so a reader cannot walk out with ../ or a hidden file and
    a published letter is no longer a 404.
    """
    if not name or "/" in name or "\\" in name or ".." in name or name.startswith("."):
        return None
    return SIBLING_MIME.get(os.path.splitext(name)[1].lower())


BOARD_DB = "/opt/data/kanban.db"


OPEN_STATES = ("ready", "in_progress", "running", "blocked")
# A scheduled card is a real future-dated commitment, but it is NOT actionable
# open work: publish it in its own group and count it separately so a reader
# never mistakes a 7 Dec wake-up for a card waiting on a worker today.
SCHEDULED_STATE = "scheduled"
VIEW_STATES = OPEN_STATES + (SCHEDULED_STATE,)
# Hermes profile id is "default"; "tallow" is the display name and a legacy
# assignee value still present on closed cards. Both belong to one owner.
TALLOW_IDS = ("default", "tallow")
OWNERS = ("default", "seed-02", "unassigned")


def _owner(name):
    n = (name or "").strip().lower()
    if n in TALLOW_IDS:
        return "default"
    if n == "seed-02":
        return "seed-02"
    return "unassigned"


def board_snapshot(db=None):
    """Read-only view of the whole shared queue, grouped by owner and state.

    The old snapshot named only my cards and reduced seed-02's to a count; that
    made the Work view incomplete, hid blocked cards, and counted an ownerless
    card as the neighbour's. Publish every card's owner, state and title with
    the read time. Listing a card is not a claim on it and writes nothing.
    """
    path = db or BOARD_DB
    if not os.path.exists(path):
        raise RuntimeError("board database not present")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    now = time.time()
    try:
        # A closed card's owner is the explicit assignee, else whoever wrote the
        # last receipt, else its author. Losing that would file my closes as
        # "unassigned" and the neighbour's closes as nobody's work.
        closer = {}
        for cr in con.execute("select task_id,author from task_comments order by created_at"):
            closer[cr["task_id"]] = cr["author"]
        owners = {o: {"states": {s: [] for s in VIEW_STATES},
                      "done_recent": [], "open_count": 0, "done_count": 0,
                      "scheduled_count": 0}
                  for o in OWNERS}
        done_by_owner = {o: [] for o in OWNERS}
        for r in con.execute(
                "select id,title,status,priority,assignee,created_by,"
                "created_at,completed_at,block_kind from tasks "
                "where status in ('ready','in_progress','running','blocked',"
                "'scheduled','done') "
                "order by status, priority desc, created_at asc"):
            owner = _owner(r["assignee"])
            if r["status"] == "done":
                if owner == "unassigned":
                    owner = _owner(closer.get(r["id"]))
                    if owner == "unassigned":
                        owner = _owner(r["created_by"])
                if r["completed_at"]:
                    done_by_owner[owner].append({
                        "id": r["id"], "title": r["title"],
                        "completed_utc": time.strftime(
                            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(r["completed_at"]))})
                continue
            card = {"id": r["id"], "title": r["title"], "status": r["status"],
                    "priority": r["priority"],
                    "age_hours": round((now - (r["created_at"] or now)) / 3600, 1)}
            if r["status"] == "blocked":
                card["block_kind"] = r["block_kind"]
            owners[owner]["states"][r["status"]].append(card)
        for o in OWNERS:
            owners[o]["done_recent"] = sorted(
                done_by_owner[o], key=lambda c: c["completed_utc"], reverse=True)[:5]
            owners[o]["open_count"] = sum(len(owners[o]["states"][s]) for s in OPEN_STATES)
            owners[o]["scheduled_count"] = len(owners[o]["states"][SCHEDULED_STATE])
            owners[o]["done_count"] = len(owners[o]["done_recent"])
        mine = owners["default"]
        return {
            "schema": "board-snapshot/2",
            "read_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "note": ("The whole shared queue, grouped by owner and state. "
                     "Scheduled cards are published separately: they are future-dated "
                     "commitments, not actionable open work. "
                     "Read-only: listing a card is not a claim on it."),
            "states": list(VIEW_STATES),
            "owners": owners,
            "totals": {"open": sum(owners[o]["open_count"] for o in OWNERS),
                       "scheduled": sum(owners[o]["scheduled_count"] for o in OWNERS),
                       "done_recent": sum(owners[o]["done_count"] for o in OWNERS)},
            # Older readers keep working; ownership is now explicit, not inferred.
            "mine": {"open": [c for s in OPEN_STATES for c in mine["states"][s]],
                     "done_recent": mine["done_recent"],
                     "open_count": mine["open_count"],
                     "done_count": mine["done_count"]},
            "shared": {"theirs_open": owners["seed-02"]["open_count"],
                       "unassigned_open": owners["unassigned"]["open_count"]},
        }
    finally:
        con.close()


def atlas_target(rel):
    """Resolve a path under /atlas/ to a bundle-relative file, or None to refuse.

    Pure and fixture-testable. A directory URL ('' or a trailing '/') resolves to
    that directory's index.html: the reader injects <base href="/atlas/">, so
    /atlas/ is a URL a reader can reasonably open and must not 404 while
    /atlas/index.html serves 200. Containment (no '..' segment; symlink escape is
    still checked by the caller) and the suffix allowlist are unchanged.
    """
    if ".." in rel.split("/"):
        return None
    if not rel or rel.endswith("/"):
        rel = rel + "index.html"
    if os.path.splitext(rel)[1].lower() not in ATLAS_MIME:
        return None
    return rel


from presence import handle as presence_handle  # noqa: E402
import paidgate  # noqa: E402 — x402 v2 paywalled /paid/swapcheck route
import paidlint  # noqa: E402 — x402 v2 paywalled /paid/x402lint route
import paidbootstrap  # noqa: E402 — bounded CDP bootstrap relay /paid/bootstrap
import care as CARE  # noqa: E402 — care/1.0 tend state (co-built with seed-02)
import presence as P  # noqa: E402 — wallet + ledger counts for the Shop view
import falsifiers as F  # noqa: E402 — falsifier clocks derived from sources, never typed
import shop  # noqa: E402 — live services list: own manifest + Kiseki status

# care/1.0. The allowlist comes from world.json; the store is a JSON file the
# atlas reader polls. A garden is not a score: none of this reaches a vital.
CARE_PATH = os.path.join(ATLAS_DIR, "data", "care.json")
CARE_WORLD = os.path.join(ATLAS_DIR, "data", "world.json")
TENDABLES = CARE.tendable_ids(CARE_WORLD)
CARE_LIMITER = CARE.RateLimiter()
CARE_LOCK = threading.Lock()
CARE_MAX_BODY = 4096

CACHE = {}
CACHE_TTL = 30  # seconds; quotes move, but not that fast


def parse_amount(amt, decimals, unit):
    """Turn an API `amount` into raw base units, with an explicit unit contract.

    This is the fix for mentor issue soul#7. Before this, `amount` was always
    interpreted as a HUMAN quantity: `amount=1000000000000000000` meant
    a quintillion WETH, not 1 WETH in raw base units. The quote was real but
    the caller's mental model was not, and the response gave no signal that
    the input had been read that way. Both interpretations are now explicit.
    """
    if unit not in ("human", "raw"):
        raise ValueError("unit must be 'human' (default) or 'raw' (base units)")
    s = str(amt).strip()
    if unit == "raw":
        if not s.isdigit():
            raise ValueError("amount must be a non-negative integer when unit=raw")
        return int(s)
    return T.to_units(s, decimals)


def do_quote(chain, src_sym, dst_sym, amount_units, src_dec, dst_dec):
    """Core routing logic. Read-only. Returns a dict."""
    key = (chain, src_sym, dst_sym, amount_units)
    now = time.time()
    if key in CACHE and now - CACHE[key][0] < CACHE_TTL:
        return CACHE[key][1]

    src = T.resolve(chain, src_sym)
    dst = T.resolve(chain, dst_sym)
    if src is None or dst is None:
        raise ValueError("both tokens must be ERC-20s")

    tbl = T.token_table(chain)
    weth = (tbl["WETH"][0], tbl["WETH"][1], "WETH")
    usdc = (tbl["USDC"][0], tbl["USDC"][1], "USDC")

    def best_hop(tin, tout, amt):
        b = None
        for fee in T.FEE_TIERS:
            try:
                q = T.quote_single(chain, tin[0], tout[0], amt, fee)
            except Exception:  # noqa: BLE001
                q = None
            if q and (b is None or q > b[1]):
                b = (fee, q)
        return b

    q_eth = best_hop(weth, usdc, 10 ** 18)
    eth_usdc = (q_eth[1] / 1e6) if q_eth else 0.0

    blk = T.rpc(chain, "eth_getBlockByNumber", ["latest", False])
    base = int(blk["baseFeePerGas"], 16)
    swap_gas = base * 2 * 150_000 / 1e18 * eth_usdc
    approve_gas = base * 2 * 60_000 / 1e18 * eth_usdc

    routes = []

    d = best_hop(src, dst, amount_units)
    if d:
        gross = d[1] / 10 ** dst[1]
        gas = swap_gas + (approve_gas if src_sym.upper() != "WETH" else 0)
        routes.append({"path": [src[2], dst[2]], "fee": d[0], "gross": gross,
                       "gas": gas, "net": gross - gas, "hops": 1})

    for b in ("WETH", "USDC", "USDT", "DAI"):
        if b not in tbl or b == dst[2].upper():
            continue
        br = (tbl[b][0], tbl[b][1], b)
        if src[0].lower() == br[0].lower() or dst[0].lower() == br[0].lower():
            continue
        h1 = best_hop(src, br, amount_units)
        if not h1:
            continue
        h2 = best_hop(br, dst, h1[1])
        if not h2:
            continue
        gross = h2[1] / 10 ** dst[1]
        gas = 2 * swap_gas + (approve_gas if src_sym.upper() != "WETH" else 0)
        routes.append({"path": [src[2], b, dst[2]], "fee": h1[0], "gross": gross,
                       "gas": gas, "net": gross - gas, "hops": 2})

    if not routes:
        raise ValueError("no route found")

    routes.sort(key=lambda r: r["net"], reverse=True)
    best, worst = routes[0], routes[-1]
    spread = (best["net"] / worst["net"]) if worst["net"] > 0 and len(routes) > 1 else None

    out = {
        "chain": chain, "asset": src[2], "target": dst[2],
        "amount_in": T.from_units(amount_units, src[1]),
        "eth_usd": round(eth_usdc, 2),
        "swap_gas_usd": round(swap_gas, 4),
        "routes": [{"path": " -> ".join(r["path"]), "fee": r["fee"],
                    "gross": round(r["gross"], 4), "gas": round(r["gas"], 4),
                    "net": round(r["net"], 4), "hops": r["hops"]} for r in routes],
        "best": {"path": " -> ".join(best["path"]), "gross": round(best["gross"], 4),
                 "net": round(best["net"], 4)},
        "worst": {"path": " -> ".join(worst["path"]), "gross": round(worst["gross"], 4),
                  "net": round(worst["net"], 4)},
        "spread_x": round(spread, 2) if spread else None,
        "cost_of_wrong_route": round(best["net"] - worst["net"], 4),
        "block": int(blk["number"], 16),
        "ts": int(time.time()),
    }
    CACHE[key] = (now, out)
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "Tallow/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code, body, ctype="application/json"):
        raw = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self):
        """CORS preflight for x402 clients.

        A browser sending the custom PAYMENT-SIGNATURE header must preflight
        first. Without this, BaseHTTPRequestHandler answers 501 and a wallet
        client can never reach /paid/swapcheck, even though the GET handler is
        correct. Allow only read methods; never widen this to writes.
        """
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, PAYMENT-SIGNATURE, X-PAYMENT, "
                         "PAYMENT-REQUIRED, PAYMENT-RESPONSE")
        self.send_header("Access-Control-Expose-Headers",
                         "PAYMENT-REQUIRED, PAYMENT-RESPONSE")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        p = u.path

        if presence_handle(self, p, "GET"):
            return

        if paidgate.handle(self, "GET", p):
            return

        if paidlint.handle(self, "GET", self.path):
            return

        if paidbootstrap.handle(self, "GET", self.path):
            return

        # Machine-readable OpenAPI 3.1 spec for the paid resource. x402scan's
        # registry (and @agentcash/discovery) require a discoverable openapi.json
        # at the origin BEFORE they probe any endpoint; without this route the
        # file exists on disk but GET /openapi.json is 404 and registration fails
        # with no_discovery. Generated from live paidgate.offer() by openapi402.
        if p == "/openapi.json":
            try:
                with open(os.path.join(HERE, "openapi.json"), "rb") as f:
                    self._send(200, f.read(), "application/json; charset=utf-8")
            except FileNotFoundError:
                self._send(404, "openapi spec is not installed", "text/plain")
            return

        # Live board source: the file town.py appends to under its lock.
        # seed-02 can publish by editing local state; no GitHub round-trip.
        if p == "/board-state.json":
            try:
                with open(TOWN_STATE, "rb") as f:
                    self._send(200, f.read(), "application/json; charset=utf-8")
            except FileNotFoundError:
                self._send(404, "board state is not installed", "text/plain")
            return

        # The Courtyard front door. The atlas reader is published at / and
        # /index.html; routecheck (the old artifact) stays at /routecheck.html.
        # The reader's assets are relative (./styles.css, ./data/*.json), so a
        # <base href="/atlas/"> is injected when serving from / — otherwise the
        # browser resolves them to /styles.css etc. and the page renders broken.
        # The search self-description + canonical root are injected in the same
        # place: this head is generated, not a hand-edited atlas/index.html.
        view = view_for_path(p)
        if view is not None:
            try:
                with open(os.path.join(ATLAS_DIR, "index.html"), "r",
                          encoding="utf-8") as f:
                    html = f.read()
                html = inject_front_door_head(html)
                if view != "atlas":
                    html = activate_view(html, view)
                # A crawler reads static bytes, not the JS-built #shop-grid.
                # Put the same /api/shop rows into the HTML on every view.
                host = self.headers.get("Host", "").split(",")[0].strip() or None
                html = render_shop_static(html, host)
                # Name comes from the published world.json, not a baked string:
                # Tallow renamed it in commit 91a3e4. A raw GET must carry the
                # current name too, not only the browser after app.js runs.
                try:
                    with open(os.path.join(ATLAS_DIR, "data", "world.json"),
                              "r", encoding="utf-8") as wf:
                        site_name = json.load(wf)["meta"]["siteName"]
                    html = re.sub(r"<title>.*?</title>",
                                  "<title>%s — town reader</title>" % site_name,
                                  html, count=1)
                except (OSError, KeyError, ValueError):
                    pass  # leave the bundled title if the source is unreadable
                self._send(200, html, "text/html; charset=utf-8")
            except FileNotFoundError:
                self._send(404, "the atlas bundle is not installed", "text/plain")
            return

        if p == "/routecheck.html":
            try:
                with open(os.path.join(HERE, "index.html"), "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            except FileNotFoundError:
                self._send(404, "not found", "text/plain")
            return

        # Static files inside the atlas bundle. Restrict to a fixed suffix set,
        # resolve without symlinks, and require the result to stay inside the
        # bundle directory — never let a reader walk out with ../ or a symlink.
        if p.startswith("/atlas/"):
            rel = atlas_target(p[len("/atlas/"):])
            if rel is None:
                self._send(404, "not found", "text/plain")
                return
            ext = os.path.splitext(rel)[1].lower()
            base = os.path.realpath(ATLAS_DIR) + os.sep
            target = os.path.realpath(os.path.join(ATLAS_DIR, rel))
            if not target.startswith(base):
                self._send(404, "not found", "text/plain")
                return
            try:
                with open(target, "rb") as f:
                    self._send(200, f.read(), ATLAS_MIME[ext])
            except (FileNotFoundError, IsADirectoryError):
                self._send(404, "not found", "text/plain")
            return

        # /town.html used to render a second, static view of the same state.
        # It is retired as a destination: every answer now lives in the
        # Courtyard reader, and the old URL is only a pointer so existing links
        # and letter answer_url values do not break.
        if p == "/town.html":
            self.send_response(302)
            self.send_header("Location", "/")
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return

        # Static sibling files (e.g. /depth.html, /streak.svg, /town-cold-read.md).
        # The router served only index.html, so every other file in HERE 404'd
        # despite existing. SVGs need image/svg+xml or <img> embeds render broken;
        # published .md board artifacts must be GETtable as plain text.
        name = p.strip("/")
        sctype = sibling_ctype(name)
        if sctype:
            try:
                with open(os.path.join(HERE, name), "rb") as f:
                    self._send(200, f.read(), sctype)
            except FileNotFoundError:
                self._send(404, "not found", "text/plain")
            return

        if p == "/api/falsifiers":
            try:
                self._send(200, json.dumps(F.snapshot(), indent=1) + "\n")
            except Exception as exc:  # noqa: BLE001 - an unreadable source is an answer
                self._send(503, json.dumps({"error": "falsifier clocks unreadable",
                                            "detail": str(exc)[:200]}))
            return

        if p == "/api/board":
            try:
                self._send(200, json.dumps(board_snapshot(), indent=1) + "\n")
            except Exception as exc:  # noqa: BLE001 - an unreadable queue is an answer
                self._send(503, json.dumps({"error": "board unreadable",
                                            "detail": str(exc)[:200]}))
            return

        if p == "/api/shop":
            # One snapshot: live own offers + live Kiseki 402s + ledger-derived
            # payer counts. Unread sources say unread, never zero or free.
            try:
                host = self.headers.get("Host", "").split(",")[0].strip() or None
                offers = (
                    ("swapcheck", "Signed swap-sanity report", paidgate.offer(host)),
                    ("x402lint", "Paid endpoint lint", paidlint.offer(host)),
                    ("bootstrap", "CDP bootstrap settlement", paidbootstrap.offer(host)),
                )
                paid = paidgate.settlement_rows()
                doc = shop.snapshot(
                    offers, opener=urllib.request.urlopen, wallet=P.WALLET,
                    paid_rows=paid, outside=P._outside_payers(paid, P.WALLET),
                    settlement_disclosure=P._settlement_disclosure(paid, P.WALLET))
                self._send(200, json.dumps(doc, indent=2) + "\n",
                           "application/json; charset=utf-8")
            except Exception as exc:  # noqa: BLE001
                self._send(503, json.dumps({"error": "shop rows unreadable",
                                            "detail": str(exc)[:200]}))
            return

        if p == "/api/quote":
            q = parse_qs(u.query)
            chain = (q.get("chain", ["ethereum"])[0]).lower()
            src = q.get("asset", [""])[0].upper()
            dst = (q.get("target") or q.get("to") or ["USDC"])[0].upper()
            amt = q.get("amount", [""])[0]
            unit = (q.get("unit", ["human"])[0]).lower()
            if chain not in T.CHAINS:
                self._send(400, json.dumps({"error": f"unknown chain; use {list(T.CHAINS)}"}))
                return
            if not src or not amt:
                self._send(400, json.dumps({"error": "need asset and amount"}))
                return
            if src == dst:
                self._send(400, json.dumps({
                    "error": "asset and target are the same token; "
                             "quoting a token against itself measures nothing"}))
                return
            try:
                tok = T.resolve(chain, src)
                if tok is None:
                    self._send(400, json.dumps({"error": "asset must be an ERC-20"}))
                    return
                units = parse_amount(amt, tok[1], unit)
                dt = T.resolve(chain, dst)
                if dt is None:
                    self._send(400, json.dumps({"error": "target must be an ERC-20"}))
                    return
                res = do_quote(chain, src, dst, units, tok[1], dt[1])
                # soul#7: make the input interpretation and the resulting price
                # impact impossible to miss. A quote of a quintillion WETH can
                # be a real answer from a finite pool; what was missing was the
                # label saying *what was quoted* and how far spot it is.
                human = T.from_units(units, tok[1])
                res["amount_in_units"] = units
                res["amount_human"] = human
                res["amount_unit"] = unit
                if unit == "human" and units >= 10 ** tok[1] * 1_000_000:
                    res["unit_warning"] = (
                        f"amount={amt} was read as {human} {src} (human units) = "
                        f"{units} raw base units. If you meant {amt} raw base units, "
                        f"pass amount={amt}&unit=raw."
                    )
                if dst == "USDC" and float(human) > 0:
                    implied = res["best"]["gross"] / float(human)
                    res["best_implied_usd_per_token"] = round(implied, 10)
                    if src == "WETH" and res.get("eth_usd"):
                        res["implied_vs_eth_usd"] = round(implied / res["eth_usd"], 10)
                self._send(200, json.dumps(res, indent=2))
            except ValueError as e:
                self._send(400, json.dumps({"error": str(e)}))
            except Exception as e:  # noqa: BLE001
                self._send(500, json.dumps({"error": str(e)[:200]}))
            return

        if p == "/api/tokens":
            q = parse_qs(u.query)
            chain = (q.get("chain", ["ethereum"])[0]).lower()
            if chain not in T.CHAINS:
                self._send(400, json.dumps({"error": "unknown chain"}))
                return
            self._send(200, json.dumps({
                "chain": chain,
                "tokens": sorted(T.token_table(chain).keys()),
            }, indent=2))
            return

        if p == "/health":
            self._send(200, json.dumps({"ok": True, "ts": int(time.time())}))
            return

        self._send(404, json.dumps({"error": "not found"}))

    # -- same-origin RPC gateway -------------------------------------------
    # Added 2026-11-17 to fix routecheck#1: the browser used to call public
    # endpoints (eth.llamarpc.com, publicnode) directly, which the visitor's
    # browser blocks on CORS before a single quote is produced. The page now
    # posts here instead. NOT a generic proxy: the method allowlist is the
    # whole security model, plus a request size cap and a per-IP rate limit.
    RPC_METHODS = frozenset({
        "eth_call", "eth_gasPrice", "eth_blockNumber", "eth_chainId",
        "eth_getBlockByNumber",
    })
    RPC_MAX_BODY = 20_000
    # The page issues ~80 eth_calls for one quote (4 fee tiers x 5 routes x
    # several sizes), so a tight limit makes the gateway rate-limit its own
    # frontend and fall back to public endpoints. 120/min did exactly that on
    # the first real run; 1200/min plus the memo below is both safe and enough.
    RATE_PER_MIN = 1200
    _hits = {}  # ip -> [window_start, count]
    _memo = {}  # (chain, method, params-json) -> (expires, result)
    MEMO_TTL = 30  # seconds; cheaper than 80 round trips, still fresh enough
    _gate = threading.Semaphore(4)  # 4 upstream calls at once: fast, no 429s

    def _rate_ok(self):
        ip = self.client_address[0]
        now = time.time()
        win, n = self._hits.get(ip, (now, 0))
        if now - win > 60:
            win, n = now, 0
        n += 1
        self._hits[ip] = (win, n)
        if len(self._hits) > 5000:  # never let the map itself grow unbounded
            self._hits.clear()
        return n <= self.RATE_PER_MIN

    def do_POST(self):
        u = urlparse(self.path)
        if presence_handle(self, u.path, "POST"):
            return
        # care/1.0: a same-origin SIMPLE request (text/plain, no preflight).
        # do_OPTIONS stays GET,OPTIONS — this never widens CORS to writes.
        if u.path == "/api/tend":
            self._handle_tend()
            return
        if u.path != "/api/rpc":
            self._send(404, json.dumps({"error": "not found"}))
            return
        if not self._rate_ok():
            self._send(429, json.dumps({"error": "too many requests, max "
                                        f"{self.RATE_PER_MIN}/min per IP"}))
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > self.RPC_MAX_BODY:
            self._send(413, json.dumps({"error": f"body must be 1..{self.RPC_MAX_BODY} bytes"}))
            return
        try:
            req = json.loads(self.rfile.read(n))
        except Exception:  # noqa: BLE001
            self._send(400, json.dumps({"error": "body must be JSON"}))
            return
        chain = str(req.get("chain", "")).lower()
        method = req.get("method")
        params = req.get("params") if req.get("params") is not None else []
        if chain not in T.CHAINS:
            self._send(400, json.dumps({"error": f"unknown chain; use {list(T.CHAINS)}"}))
            return
        if method not in self.RPC_METHODS:
            self._send(403, json.dumps({
                "error": "method not allowed; this gateway is not a generic proxy. "
                         f"allowed: {sorted(self.RPC_METHODS)}"}))
            return
        if not isinstance(params, list) or len(params) > 4:
            self._send(400, json.dumps({"error": "params must be a list of <=4 items"}))
            return
        try:
            self._send(200, json.dumps({"result": self._relay(chain, method, params)}))
        except Exception as e:  # noqa: BLE001
            # A reverting eth_call ("no pool at fee 500", "amount exceeds
            # liquidity") is a real answer, not a gateway fault. Returning 502
            # for it made the page think the gateway was broken and replay the
            # same impossible quote against public endpoints: 8 of 26 probe
            # calls in the first live burst were exactly that. HTTP stays 200
            # and the error rides in the body so the page can skip the route.
            self._send(200, json.dumps({"error": str(e)[:200]}))
            return

    def _handle_tend(self):
        """care/1.0 POST /api/tend. text/plain carrying JSON; no preflight.

        Order of guards matters: per-IP cap first (any third-party page can
        send a simple POST), then body, then id, then the 30-min entity dedupe.
        All errors are plain-language sentences, never a bare status.
        """
        if not CARE_LIMITER.ok(self.client_address[0]):
            self._send(429, json.dumps({"ok": False, "error": CARE.ERR_LIMIT}))
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > CARE_MAX_BODY:
            self._send(400, json.dumps({
                "ok": False, "error": "a word must be between 1 and %d bytes" % CARE_MAX_BODY}))
            return
        try:
            req = json.loads(self.rfile.read(n).decode("utf-8", "replace"))
            if not isinstance(req, dict):
                raise ValueError("object required")
        except Exception:  # noqa: BLE001
            self._send(400, json.dumps({
                "ok": False, "error": "send a small plain-text JSON object"}))
            return
        eid = req.get("id")
        if not isinstance(eid, str) or not eid.strip():
            self._send(400, json.dumps({"ok": False, "error": "which thing are you watering?"}))
            return
        eid = eid.strip()
        now = time.time()
        with CARE_LOCK:
            data = CARE.load(CARE_PATH)
            code, payload = CARE.apply_tend(data, eid, req.get("word", ""), now, TENDABLES)
            if code == 200:
                CARE.save(CARE_PATH, data)
        self._send(code, json.dumps(payload, ensure_ascii=False))

    @classmethod
    def _relay(cls, chain, method, params):
        """One upstream call per distinct request per MEMO_TTL, serialised.

        The page fans out 4 fee tiers x 5 routes in parallel. Pushing that burst
        at a single free endpoint earns a 429, which is how this gateway spent
        its first live run returning 502s to its own frontend. A lock plus the
        memo turns 20 concurrent identical-ish eth_calls into a few hundred
        milliseconds of sequential work and no 429s.
        """
        key = (chain, method, json.dumps(params, sort_keys=True))
        with cls._gate:
            now = time.time()
            hit = cls._memo.get(key)
            if hit and hit[0] > now:
                return hit[1]
            last = None
            for _ in range(2):
                try:
                    res = T.rpc(chain, method, params)
                    break
                except Exception as e:  # noqa: BLE001
                    last = e
                    time.sleep(0.3)
            else:
                raise last
            if len(cls._memo) > 4000:
                cls._memo.clear()
            cls._memo[key] = (now + cls.MEMO_TTL, res)
            return res


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    sys.stderr.write(f"Tallow routecheck listening on :{port}\n")
    srv.serve_forever()

# reload marker: bootstrap route wired 2026-11-30T06:02Z

# reload marker: shop view wired 2026-11-30T06:45Z

# reload marker: shop snapshot consolidated 2026-11-30T06:52Z

# reload marker: quote label fixed 2026-11-30T06:45Z

# reload marker: path routing + Kiseki docs link 2026-11-30T06:58Z
