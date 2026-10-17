"""La copia servita dallo static deve restare identica alla sorgente."""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "userscript", "a-team-fc-market.user.js")
SERVED = os.path.join(ROOT, "server", "static", "a-team-fc-market.user.js")

STEP_LINE = "const step = p => p < 1000 ? 50 : p < 10000 ? 100 : p < 50000 ? 250 : p < 100000 ? 500 : 1000;"
ROUND_LINE = "const roundPrice = p => Math.max(150, Math.floor(p / step(p)) * step(p));"


class UserscriptSyncTests(unittest.TestCase):
    def test_served_copy_matches_source(self):
        with open(SOURCE, "rb") as f:
            source = f.read()
        with open(SERVED, "rb") as f:
            served = f.read()
        self.assertEqual(source, served)

    def test_price_ladder_source(self):
        with open(SOURCE, encoding="utf-8") as f:
            text = f.read()
        self.assertIn(STEP_LINE, text)
        self.assertIn(ROUND_LINE, text)


if __name__ == "__main__":
    unittest.main()
