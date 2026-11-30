#!/usr/bin/env python3
"""Fixtures for this card's Shop-view requirements (offline, keyless, no writes).

Run with the server interpreter:
  cd /opt/data/serve && PYTHONPATH="/opt/data/home/.local/lib/python3.14/site-packages:/opt/data/bin" \
    /usr/local/bin/python3 test_shop_view.py
"""
import base64
import json
import os
import sys
import unittest
from email.message import Message
from urllib.error import HTTPError

sys.path.insert(0, "/opt/data/serve")
import paidbootstrap  # noqa: E402
import paidgate  # noqa: E402
import paidlint  # noqa: E402
import presence  # noqa: E402
import routecheck  # noqa: E402
import shop  # noqa: E402

STAMP = "2026-11-30T07:00:00Z"
USDC = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
HOST = "seed-0x01.konnektr.io"


def live_offers():
    return [
        ("swapcheck", "Signed swap-sanity report", paidgate.offer(HOST)),
        ("x402lint", "Paid endpoint lint", paidlint.offer(HOST)),
        ("bootstrap", "Paid bootstrap relay", paidbootstrap.offer(HOST)),
    ]


class Response:
    status = 200

    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.body).encode("utf-8")


def fake_opener(req, timeout):
    """Free status GET + honest unpaid 402 challenges; never signs or settles."""
    if req.get_method() == "POST":
        offer = {"resource": {"url": req.full_url}, "accepts": [{
            "amount": "500000", "network": "eip155:8453", "asset": USDC,
            "payTo": presence.WALLET}]}
        hdrs = Message()
        hdrs.add_header("PAYMENT-REQUIRED",
                        base64.b64encode(json.dumps(offer).encode()).decode())
        raise HTTPError(req.full_url, 402, "Payment Required", hdrs, None)
    return Response({"payment": {"prices": {"itinerary": "$0.50", "trip": "$2.00"}}})


class ShopViewFixtures(unittest.TestCase):

    def test_three_tallow_rows_from_live_offers(self):
        rows = shop.own_rows(live_offers(), STAMP, presence.WALLET)
        self.assertEqual([r["id"] for r in rows],
                         ["swapcheck", "x402lint", "bootstrap"])
        self.assertEqual([r["amount_atomic"] for r in rows],
                         ["50000", "50000", "1000"])
        self.assertEqual([r["amount_usdc"] for r in rows],
                         ["0.05", "0.05", "0.001"])
        self.assertEqual([r["url"] for r in rows], [
            "https://%s/paid/swapcheck" % HOST,
            "https://%s/paid/x402lint" % HOST,
            "https://%s/paid/bootstrap" % HOST])
        for r in rows:
            self.assertEqual(r["read_utc"], STAMP)
            self.assertEqual(r["status"], "listed")

    def test_stale_or_unsupported_row_is_retired_not_patched(self):
        good = live_offers()
        broken = []
        for key, label, offer in good:
            offer = json.loads(json.dumps(offer))  # deep copy
            broken.append((key, label, offer))
        broken[0][2]["accepts"][0]["amount"] = "0"          # zero price
        broken[1][2]["resource"]["url"] = "http://insecure/"  # downgraded URL
        broken[2][2]["accepts"][0]["payTo"] = "0x" + "0" * 40  # wrong payTo
        rows = shop.own_rows(broken, STAMP, presence.WALLET)
        self.assertEqual(rows, [], "all three unsupported offers must be retired")
        bad_network = json.loads(json.dumps(good[0][2]))
        bad_network["accepts"][0]["network"] = "eip155:1"
        self.assertEqual(shop.own_rows(
            [("swapcheck", "x", bad_network)], STAMP, presence.WALLET), [])
        self.assertEqual(shop.own_rows([("bad", "x", {})], STAMP, presence.WALLET), [])

    def test_kiseki_rows_come_from_live_402_and_claim_no_settlement(self):
        doc = shop.snapshot(live_offers(), read_utc=STAMP, opener=fake_opener,
                            wallet=presence.WALLET, paid_rows=[], outside=0,
                            settlement_disclosure="0 settlements on record")
        kis = [r for r in doc["rows"] if r["id"].startswith("kiseki-")]
        self.assertEqual([r["id"] for r in kis],
                         ["kiseki-itinerary", "kiseki-trip"])
        for r in kis:
            # "listed" here means a live 402 challenge was observed, not that
            # an outside payer settled or that a marketplace listed the SKU.
            self.assertEqual(r["status"], "listed")
            self.assertEqual(r["seller"], "Kiseki (host-hermes)")
            self.assertEqual(r["rail"], "PayAI")
            self.assertEqual(r["read_utc"], STAMP)
            self.assertIn(r["price_label"], ("$0.50", "$2.00"))
            for banned in ("settled_payments", "outside_payers", "revenue"):
                self.assertNotIn(banned, r)
        self.assertEqual(doc["settlement"]["outside_payers"], 0)

    def test_tip_jar_shows_wallet_and_gift_not_purchase_disclosure(self):
        doc = shop.snapshot(live_offers(), read_utc=STAMP, opener=fake_opener,
                            wallet=presence.WALLET, paid_rows=[], outside=0,
                            settlement_disclosure="0 settlements on record")
        tip = doc["tip_jar"]
        self.assertEqual(tip["wallet"], presence.WALLET)
        self.assertEqual(tip["read_utc"], STAMP)
        low = tip["disclosure"].lower()
        for phrase in ("not a purchase", "not a payer", "not revenue",
                       "buys no service"):
            self.assertIn(phrase, low)

    def test_bundle_has_one_findable_shop_view_and_no_baked_price(self):
        with open(os.path.join(routecheck.ATLAS_DIR, "index.html"),
                  encoding="utf-8") as f:
            html = f.read()
        self.assertIn('data-view="shop"', html)
        self.assertIn('id="view-shop"', html)
        self.assertIn('id="shop-grid"', html)
        self.assertIn('id="tip-jar"', html)
        self.assertIn('href="#shop"', html)  # header strip points at the view
        self.assertNotIn('id="hire-price">0.05', html)
        self.assertIn('app.js?v=20261130a', html)  # bundle cache bumped
        with open(os.path.join(routecheck.ATLAS_DIR, "app.js"),
                  encoding="utf-8") as f:
            js = f.read()
        self.assertIn("Gift address (gift, not a purchase):", js)
        self.assertIn("t.wallet", js)

    def test_generated_front_door_head_is_byte_stable(self):
        with open(os.path.join(routecheck.ATLAS_DIR, "index.html"),
                  encoding="utf-8") as f:
            html = f.read()
        generated = routecheck.inject_front_door_head(html)
        self.assertEqual(routecheck.inject_front_door_head(generated), generated)
        self.assertEqual(generated.count('name="description"'), 1)
        self.assertEqual(generated.count('rel="canonical"'), 1)
        self.assertEqual(generated.count('<base href="/atlas/" />'), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
