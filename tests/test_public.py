"""النسخة العامة: بدون برامج فرعية ولا اتصال بالنت، وكل ملف يطلبه البناء موجود."""
import ast
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class PublicEdition(unittest.TestCase):
    def test_no_network_code_in_the_app(self):
        """الاتصال المسموح الوحيد: البرنامج مع نفسه على 127.0.0.1."""
        tools = {"build_msix.py", "setup_tools.py"}
        for p in ROOT.glob("*.py"):
            if p.name in tools:
                continue
            text = p.read_text(encoding="utf-8")
            hosts = set(re.findall(r"https?://([^/:\s\"'{}]+)", text)) - {"127.0.0.1", "localhost"}
            hosts = {h for h in hosts if not h.startswith(("schemas.", "www.w3.org", "purl."))}
            if re.search(r"urlopen|import requests|http\.client|socket\.create_connection", text):
                self.assertFalse(hosts, f"{p.name}: {hosts}")

    def test_local_imports_exist(self):
        gone = {"archive", "price_check", "letter_fields", "md_export", "anonymize", "translate", "baseline"}
        for p in ROOT.glob("*.py"):
            for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                names = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module] if isinstance(n, ast.ImportFrom) else []
                self.assertFalse(gone & set(names), p.name)

    def test_spec_files_exist(self):
        spec = (ROOT / "MHMD.spec").read_text(encoding="utf-8")
        for src in re.findall(r'\("([^"]+)", "[^"]*"\)', spec):
            self.assertTrue((ROOT / src).exists(), src)

    def test_interface_calls_known_routes(self):
        js = "".join(p.read_text(encoding="utf-8") for d in ("ui2", "ui3") for p in (ROOT / d).glob("*.js"))
        self.assertNotIn("/api/desk/", js)
        self.assertNotIn("/api/md/", js)
        self.assertNotIn("/api/ws/translate", js)


if __name__ == "__main__":
    unittest.main()
