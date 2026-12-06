"""'what's bitcoin at' (fake services shaped like CoinGecko's and Yahoo's real responses - labelled mock)."""
import io
import json

from base import PMCase
from pacman_ai.intel.prices import money, price


def opener_for(payload, seen=None):
    class R(io.BytesIO):
        def __enter__(s): return s
        def __exit__(s, *a): return False

    def op(req, timeout=0):
        if seen is not None:
            seen.append(req.full_url)
        if isinstance(payload, Exception):
            raise payload
        return R(json.dumps(payload).encode())
    return op


class Prices(PMCase):
    def test_crypto(self):
        seen = []
        out = price("bitcoin", opener=opener_for({"bitcoin": {"usd": 76975, "usd_24h_change": -1.409}}, seen))
        self.assertEqual(out, "Bitcoin is at $76,975, down 1.4% in the last 24 hours.")
        self.assertIn("ids=bitcoin", seen[0])
        out = price("eth in cad", opener=opener_for({"ethereum": {"cad": 4321.5, "cad_24h_change": 2.04}}))
        self.assertEqual(out, "Ethereum is at C$4,321.50, up 2.0% in the last 24 hours.")

    def test_stock(self):
        seen = []
        meta = {"chart": {"result": [{"meta": {"symbol": "TSLA", "currency": "USD", "regularMarketPrice": 251.3, "chartPreviousClose": 245.0}}]}}
        out = price("tesla", opener=opener_for(meta, seen))
        self.assertEqual(out, "TSLA is at $251.30, up 2.6% today.")
        self.assertIn("/chart/TSLA", seen[0])

    def test_honest_failures(self):
        with self.assertRaisesRegex(RuntimeError, "didn't answer"):
            price("bitcoin", opener=opener_for(OSError("offline")))
        with self.assertRaisesRegex(ValueError, "ticker"):
            price("my neighbour's lemonade stand", opener=opener_for({}))

    def test_money(self):
        self.assertEqual(money(0.0712, "usd"), "$0.0712")
        self.assertEqual(money(1234.5, "eur"), "€1,234.50")

    def test_phrases(self):
        from pacman_ai.core import offline
        self.assertEqual(offline.intent("whats bitcoin at")["args"], {"what": "bitcoin"})
        self.assertEqual(offline.intent("how is tesla stock doing")["args"], {"what": "tesla"})
        self.assertEqual(offline.intent("price of ethereum in cad")["args"], {"what": "ethereum", "currency": "cad"})
