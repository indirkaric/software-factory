"""Python/FastAPI services: language detection and templates/python/scripts/new_service.py."""

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("services", ROOT / "kit/factory/bin/services.py")
services = importlib.util.module_from_spec(spec)
spec.loader.exec_module(services)
NEW = ROOT / "templates/python/scripts/new_service.py"
REGISTRY = ROOT / "templates/java/.claude/skills/inter-service-propagation/platform.md"


class LanguageTest(unittest.TestCase):
    def test_build_file_decides(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            self.assertFalse(services.is_service(repo))
            (repo / "pyproject.toml").write_text("")
            self.assertEqual(services.language(repo), "python")
            self.assertTrue(services.is_service(repo))
            (repo / "pom.xml").write_text("")
            self.assertEqual(services.language(repo), "java")


class NewPythonServiceTest(unittest.TestCase):
    def new(self, d, *args):
        return subprocess.run([sys.executable, str(NEW), *args], cwd=d, capture_output=True, text=True)

    def test_fills_placeholders_and_registers(self):
        with tempfile.TemporaryDirectory() as d:
            reg = Path(d) / "platform.md"
            reg.write_text(REGISTRY.read_text().replace(
                "|---|---|---|---|---|---|",
                "|---|---|---|---|---|---|\n| identity | identity.factory.local | 50001 | http://x/ | nothing | persistence |"))
            res = self.new(d, "--name", "price-list", "--target", f"{d}/price-list", "--registry", str(reg))
            self.assertEqual(res.returncode, 0, res.stderr)
            target = Path(d) / "price-list"
            left = [p for p in target.rglob("*") if p.is_file() and "{{" in p.read_text().replace("${{ github", "")]
            self.assertEqual(left, [])
            self.assertIn('env_prefix="PRICE_LIST_"', (target / "app/config.py").read_text())
            self.assertIn("port: int = 50002", (target / "app/config.py").read_text())
            self.assertIn("| price-list | price-list.factory.local | 50002 |", reg.read_text())
            self.assertIn("| python |", reg.read_text())
            again = self.new(d, "--name", "price-list", "--target", f"{d}/other", "--registry", str(reg))
            self.assertNotEqual(again.returncode, 0)
            self.assertIn("already taken", again.stderr)

    def test_reserved_name_and_no_register(self):
        with tempfile.TemporaryDirectory() as d:
            res = self.new(d, "--name", "mongo", "--target", f"{d}/m", "--registry", str(REGISTRY))
            self.assertIn("already taken", res.stderr)
            before = REGISTRY.read_text()
            res = self.new(d, "--name", "ok", "--target", f"{d}/ok", "--registry", str(REGISTRY), "--no-register")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(REGISTRY.read_text(), before)


if __name__ == "__main__":
    unittest.main()
