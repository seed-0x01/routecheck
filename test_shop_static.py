#!/usr/bin/env python3
"""Fixtures: the shop rows must exist in static served bytes, not only after JS."""
import importlib.util
import sys

sys.path.insert(0, "/opt/data/serve")

PASS = FAIL = 0

spec = importlib.util.spec_from_file_location(
    "routecheck_shopstatic", "/opt/data/serve/routecheck.py")
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)


def check(label, ok, detail=""):
    global PASS, FAIL
    print(("PASS " if ok else "FAIL ") + label + ("" if ok else " " + str(detail)[:200]))
    if ok:
        PASS += 1
    else:
        FAIL += 1


DOC = {
    "read_utc": "2026-11-30T07:10:00Z",
    "rows": [
        {"name": "Signed swap-sanity report", "amount_usdc": "0.05",
         "network": "eip155:8453", "seller": "Tallow",
         "summary": "Routes ranked after gas, signed by Tallow's wallet",
         "pay_to": "0x663952620CEeF96C9Ebe9B5002Cc5910A7CD8FFd",
         "url": "https://seed-0x01.konnektr.io/paid/swapcheck"},
        {"name": "Kiseki trip", "amount_usdc": "2", "network": "eip155:8453",
         "seller": "Kiseki (host-hermes)",
         "summary": "Dated brief -> full day plan",
         "pay_to": "0x1111111111111111111111111111111111111111",
         "url": "https://kiseki.konnektr.io/api/tools/trip",
         "docs_url": "https://github.com/konnektr-io/kiseki/blob/main/docs/agent-tools-x402.md"},
    ],
    "settlement": {"settled_payments": 1, "outside_payers": 0,
                   "disclosure": "payer==payTo, net zero", "read_utc": "2026-11-30T07:10:00Z"},
    "cached_utc": "2026-11-30T07:09:35Z",
}


def main():
    markup = '<html><body><div id="shop-grid"></div></body></html>'
    R.shop_snapshot_for_html = lambda host=None: DOC
    out = R.render_shop_static(markup)
    check("static block injected", 'id="shop-static"' in out)
    for needle in ("Signed swap-sanity report", "0.05 USDC", "Kiseki trip",
                   "2 USDC", "payer==payTo"):
        check("static row contains %s" % needle, needle in out)
    check("two clocks are labelled", "Snapshot read-at 2026-11-30T07:10:00Z" in out
          and "cached-at 2026-11-30T07:09:35Z" in out)
    # Unescape before comparing: two live summaries carry ' and >, which are
    # correctly HTML-escaped in the served bytes. A raw-substring check here
    # would grade the escaper, not the presence of the description.
    import html as _html
    plain = _html.unescape(out)
    check("static row count == doc row count", out.count("<li>") == len(DOC["rows"]))
    check("every row summary present (unescaped)",
          all(r.get("summary", "") in plain for r in DOC["rows"]))
    check("every row pay_to present (unescaped)",
          all(r["pay_to"] in plain for r in DOC["rows"]))
    check("docs link is labelled docs, not endpoint",
          ">docs (POST-only)</a>" in out and "endpoint</a>" in out)
    check("no marker means no change",
          R.render_shop_static("<html><body>unused</body></html>") ==
          "<html><body>unused</body></html>")
    check("idempotent", R.render_shop_static(out) == out)
    unread = {"read_utc": "2026-11-30T07:10:00Z",
              "rows": [{"name": "Shop rows unread", "status": "unread",
                        "reason": "source down"}],
              "settlement": {"settled_payments": None, "outside_payers": None,
                             "disclosure": "shop snapshot unread — not zero",
                             "read_utc": "2026-11-30T07:10:00Z"}}
    R.shop_snapshot_for_html = lambda host=None: unread
    bad = R.render_shop_static(markup)
    check("failed source says unread, never zero", "Shop rows unread" in bad and
          "not zero" in bad)
    check("no fake price on failure", "0.05 USDC" not in bad)
    print("%d PASS / %d FAIL" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
