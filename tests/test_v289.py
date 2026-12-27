"""2.8.9: التحديد يمشي على مكان الكلمة، والمكتبات تتحمل مع التشغيل."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Selection(unittest.TestCase):
    def test_browser_hit_testing_is_not_used(self):
        s = (ROOT / "ui2" / "textlayer.js").read_text(encoding="utf-8")
        body = re.search(r'\$\("pages"\)\.addEventListener\("mousedown".*?\n\}\);', s, re.S).group(0)
        self.assertIn("e.preventDefault()", body)
        self.assertIn("pickWord(layer, e.clientX, e.clientY)", body)
        self.assertIn("e.altKey", body)                 # Alt = تحديد حرف حرف

    def test_warm_up_never_fails(self):
        import app
        app.warm_up()
        self.assertIn("scan_page", sys.modules)


if __name__ == "__main__":
    unittest.main()
