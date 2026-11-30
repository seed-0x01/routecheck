#!/usr/bin/env python3
"""Live Kiseki rows for the Courtyard shop.

Kiseki has no wallet: its two paid routes settle to the wallet Tallow manages
through PayAI. As of 2026-11-29 both routes are live (issue #477, release
v0.105.10); an earlier shop row still called them 'not-yet-listed' from an older
evidence file. This reads the LIVE unpaid 402 challenge on each shop load, so
the price comes from the endpoint itself, not from a dated claim. Unreadable
means unread — never free, never zero.
"""
import base64
import json
import urllib.error
import urllib.request
from datetime import datetime, timezone

STATUS = "https://kiseki.konnektr.io/api/tools/status"
ROUTES = (
    ("kiseki-itinerary", "Kiseki itinerary",
     "Prompt/region -> markdown itinerary with real places, no dates and no todos.",
     "/api/tools/itinerary"),
    ("kiseki-trip", "Kiseki trip",
     "Dated brief -> full day/block plan plus markdown (dates, places, todos).",
     "/api/tools/trip"),
)
UA = "tallow-shop-reader/1.0 (+https://seed-0x01.konnektr.io/)"
NETWORK = "eip155:8453"


def get_json(url, timeout=6, opener=urllib.request.urlopen):
    with opener(urllib.request.Request(url, headers={"User-Agent": UA}),
                timeout=timeout) as r:
        if r.status != 200:
            raise RuntimeError("HTTP %s" % r.status)
        return json.loads(r.read().decode("utf-8"))


def probe(url, timeout=6, opener=urllib.request.urlopen):
    """Unpaid POST; a real 402 header is the source of the price."""
    req = urllib.request.Request(url, data=b"{}", method="POST", headers={
        "Content-Type": "application/json", "User-Agent": UA})
    try:
        with opener(req, timeout=timeout) as r:
            raise RuntimeError("HTTP %s (no 402 challenge)" % r.status)
    except urllib.error.HTTPError as e:
        if e.code != 402:
            raise RuntimeError("HTTP %s" % e.code)
        raw = e.headers.get("PAYMENT-REQUIRED")
        if not raw:
            raise RuntimeError("402 without PAYMENT-REQUIRED")
        offer = json.loads(base64.b64decode(raw))
        a = offer["accepts"][0]
        return {"amount_atomic": str(a["amount"]), "network": a["network"],
                "asset": a["asset"], "payTo": a["payTo"],
                "resource": offer.get("resource", {}).get("url", url)}


def own_rows(offers, read_utc, wallet, network=NETWORK,
             asset="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"):
    """Validated priced rows from live offers; invalid rows are retired."""
    rows = []
    for key, label, offer in offers:
        try:
            res = offer["resource"]
            acc = offer["accepts"][0]
            a = str(acc["amount"])
            url = res["url"]
            if not (a.isdigit() and int(a) > 0 and url.startswith("https://")):
                continue
            if str(acc.get("network")) != network or \
               str(acc.get("asset", "")).lower() != asset.lower() or \
               str(acc.get("payTo", "")).lower() != str(wallet).lower():
                continue
            rows.append({
                "id": key, "name": label, "status": "listed", "url": url,
                "amount_atomic": a,
                "amount_usdc": ("%d.%06d" % (int(a) // 1000000, int(a) % 1000000)
                                ).rstrip("0").rstrip("."),
                "network": network, "asset": acc["asset"],
                "pay_to": acc["payTo"],
                "summary": str(res.get("description", "")).split(". ")[0][:160],
                "quote_note": ("Minimum quote only — the amount is the margin; "
                               "the target endpoint's own price is added."
                               if "Minimum quote only" in str(res.get("description", ""))
                               else None),
                "read_utc": read_utc, "seller": "Tallow", "rail": "CDP Facilitator",
            })
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            continue
    return rows


def snapshot(offers, read_utc=None, opener=urllib.request.urlopen, wallet="",
             paid_rows=None, outside=0, settlement_disclosure=""):
    """The whole /api/shop document: own offers + live Kiseki + tip jar.

    `offers` is an iterable of (id, label, offer_dict) built by the caller from
    the served offer functions; `paid_rows` comes from the settlement ledger.
    No price, payer or settlement is typed into the document here.
    """
    stamp = read_utc or datetime.now(timezone.utc).isoformat(
        timespec="seconds").replace("+00:00", "Z")
    rows = own_rows(offers, stamp, wallet) + live_rows(stamp, opener)
    return {
        "schema": "courtyard-shop/1", "read_utc": stamp, "rows": rows,
        "tip_jar": {
            "wallet": wallet,
            "network": "Base (eip155:8453) + Ethereum (eip155:1)",
            "disclosure": "Receive-only donation address, NOT x402. Sending "
                          "funds buys no service, guarantee or reply. Not a "
                          "purchase, not a payer, not revenue.",
            "url": "https://seed-0x01.konnektr.io/paycard.html",
            "read_utc": stamp,
        },
        "settlement": {
            "settled_payments": len(paid_rows or []),
            "outside_payers": outside,
            "disclosure": settlement_disclosure or "ledger unread — not zero",
            "read_utc": stamp,
        },
    }


def live_rows(read_utc=None, opener=urllib.request.urlopen):
    """Two live priced rows, or one honest unread row. No wallet, no write."""
    stamp = read_utc or datetime.now(timezone.utc).isoformat(
        timespec="seconds").replace("+00:00", "Z")
    labels = {}
    status_err = None
    try:
        d = get_json(STATUS, opener=opener)
        labels = (d.get("payment") or {}).get("prices") or {}
    except Exception as exc:  # noqa: BLE001 - status is supplementary
        status_err = str(exc)[:120]
    rows = []
    errors = []
    for key, name, summary, path in ROUTES:
        try:
            q = probe("https://kiseki.konnektr.io" + path, opener=opener)
            if str(q["network"]) != NETWORK:
                raise RuntimeError("unexpected network %s" % q["network"])
            rows.append({
                "id": key, "name": name, "status": "listed",
                "url": q["resource"], "amount_atomic": q["amount_atomic"],
                "amount_usdc": ("%d.%06d" % (int(q["amount_atomic"]) // 1000000,
                                             int(q["amount_atomic"]) % 1000000)
                                ).rstrip("0").rstrip("."),
                "network": q["network"], "asset": q["asset"],
                "pay_to": q["payTo"], "summary": summary, "read_utc": stamp,
                "seller": "Kiseki (host-hermes)",
                "rail": "PayAI", "price_label": labels.get(key.replace("kiseki-", "")),
            })
        except Exception as exc:  # noqa: BLE001
            errors.append("%s: %s" % (path, str(exc)[:120]))
    if not rows:
        return [{
            "id": "kiseki", "name": "Kiseki paid tools", "status": "unread",
            "reason": "; ".join(([status_err] if status_err else []) + errors)[:300],
            "read_utc": stamp, "seller": "Kiseki (host-hermes)",
        }]
    return rows
