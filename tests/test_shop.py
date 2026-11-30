#!/usr/bin/env python3
"""Fixtures for live Kiseki shop rows. No network, no wallet, no write."""
import base64
import importlib.util
import json
import urllib.error

spec = importlib.util.spec_from_file_location("shop", "/opt/data/serve/shop.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
P = F = 0


def check(label, ok, detail=""):
    global P, F
    print(("PASS " if ok else "FAIL ") + label + ("" if ok else " " + str(detail)[:180]))
    if ok:
        P += 1
    else:
        F += 1


STATUS = {"ready": True, "payment": {"network": "eip155:8453",
          "facilitator": "https://facilitator.payai.network",
          "prices": {"itinerary": "$0.50", "trip": "$2.00"}, "pay_to_set": True}}


def offer(amount, path):
    return {"resource": {"url": "https://kiseki.konnektr.io" + path},
            "accepts": [{"amount": str(amount), "network": "eip155:8453",
                         "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
                         "payTo": "0x663952620CEeF96C9Ebe9B5002Cc5910A7CD8FFd"}]}


class Resp:
    status = 200
    def __init__(self, d): self.d = d
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self): return json.dumps(self.d).encode()


def opener(req, timeout):
    u = req.full_url
    if u == m.STATUS:
        return Resp(STATUS)
    amt = 500000 if "itinerary" in u else 2000000
    hdr = {"PAYMENT-REQUIRED": base64.b64encode(json.dumps(
        offer(amt, "/api/tools/" + ("itinerary" if "itinerary" in u else "trip"))
    ).encode()).decode()}
    raise urllib.error.HTTPError(u, 402, "Payment Required", hdr, None)


def main():
    rows = m.live_rows("2026-11-30T06:50:00Z", opener)
    check("two live Kiseki rows", len(rows) == 2, rows)
    check("amounts from the live 402 header",
          [r.get("amount_atomic") for r in rows] == ["500000", "2000000"], rows)
    check("human prices derived, not typed",
          [r.get("amount_usdc") for r in rows] == ["0.5", "2"], rows)
    check("payTo is the wallet Tallow manages",
          all(r.get("pay_to", "").lower().startswith("0x6639") for r in rows))
    check("labels come from live status",
          [r.get("price_label") for r in rows] == ["$0.50", "$2.00"])
    check("seller and rail disclosed",
          all(r["seller"] == "Kiseki (host-hermes)" and r["rail"] == "PayAI"
              for r in rows))
    check("read-date on every row",
          all(r["read_utc"] == "2026-11-30T06:50:00Z" for r in rows))

    def dead(req, timeout):
        raise RuntimeError("connection refused")
    dead_rows = m.live_rows("2026-11-30T06:50:01Z", dead)
    check("unread is said, not free/zero",
          len(dead_rows) == 1 and dead_rows[0]["status"] == "unread" and
          "connection refused" in dead_rows[0]["reason"], dead_rows)
    check("unread row has no price",
          all(k not in dead_rows[0] for k in ("amount_atomic", "amount_usdc")))

    # A 402 without a header is not a price.
    def noheader(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 402, "Payment Required", {}, None)
    check("402 without header refused",
          m.live_rows("x", noheader)[0]["status"] == "unread")


    boot = offer(1000, "/paid/bootstrap")
    boot["resource"]["description"] = "Minimum quote only: the displayed 1000 atomic is the margin alone."
    offers = [("swapcheck", "Swap", offer(50000, "/paid/swapcheck")),
              ("bootstrap", "Bootstrap", boot)]
    d = m.snapshot(offers, "2026-11-30T06:55:00Z", opener,
                   wallet="0x663952620CEeF96C9Ebe9B5002Cc5910A7CD8FFd",
                   paid_rows=[{}], outside=0, settlement_disclosure="one self-send")
    check("snapshot has own + live kiseki rows", len(d["rows"]) == 4, d["rows"])
    check("own row validated against wallet",
          d["rows"][0]["amount_usdc"] == "0.05" and
          d["rows"][0]["rail"] == "CDP Facilitator")
    check("bootstrap minimum quote labeled, not a full price",
          (d["rows"][1].get("quote_note") or "").startswith("Minimum quote only"))
    check("kiseki row live in same snapshot",
          d["rows"][2]["id"] == "kiseki-itinerary" and d["rows"][2]["rail"] == "PayAI")
    check("tip jar disclosed as non-x402", "NOT x402" in d["tip_jar"]["disclosure"])
    check("payer counts from ledger args, not typed",
          d["settlement"]["outside_payers"] == 0 and
          "self-send" in d["settlement"]["disclosure"])
    bad = m.snapshot([("bad", "Bad", {"resource": {"url": "http://x"},
        "accepts": [{"amount": "1", "network": "eip155:8453",
                     "asset": "x", "payTo": "x"}]})], "x", opener,
        wallet="0x663952620CEeF96C9Ebe9B5002Cc5910A7CD8FFd")
    check("unsupported own row retired", all(r["id"] != "bad" for r in bad["rows"]))

    print("%d passed, %d failed" % (P, F))
    return 1 if F else 0


if __name__ == "__main__":
    raise SystemExit(main())
