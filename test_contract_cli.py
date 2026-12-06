import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class TestContractCLI(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = Path(temp.name)
        source = Path(__file__).resolve().parent
        shutil.copyfile(source / "test_store_contract.py", self.app / "late_reply_contract.py")
        # A local application module stands in for the consumer's own storage code.
        shutil.copyfile(source / "late_reply_check.py", self.app / "app_storage.py")
        package = self.app / "my_app"
        package.mkdir()
        (package / "__init__.py").touch()
        self.adapter = package / "history.py"

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-E", "-S", "-B", "-m", "late_reply_contract", *args],
            cwd=self.app,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_runs_both_checks_with_only_the_application_factory(self) -> None:
        self.adapter.write_text("from app_storage import ReplyStore as open_test_store\n")
        result = self.run_cli("--factory", "my_app.history:open_test_store", "-v")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Testing store factory my_app.history:open_test_store", result.stderr)
        self.assertIn("Ran 2 tests", result.stderr)
        self.assertIn("test_worker_finishing_after_deletion", result.stderr)
        self.assertIn("test_new_conversation_after_deletion", result.stderr)

    def test_store_acknowledging_a_discarded_reply_fails_the_checks(self) -> None:
        self.adapter.write_text(
            "from app_storage import ReplyStore\n"
            "class AlwaysAcknowledges(ReplyStore):\n"
            "    def save_reply(self, session_id, text):\n"
            "        super().save_reply(session_id, text)\n"
            "        return True\n"
        )
        result = self.run_cli("--factory", "my_app.history:AlwaysAcknowledges")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("save_reply must reject a completion after deletion", result.stderr)
        self.assertIn("failures=2", result.stderr)

    def test_invalid_factory_is_a_setup_error(self) -> None:
        self.adapter.write_text("label = 'local store'\n")
        for spec, detail in (
            ("my_app.history", "expected MODULE:NAME"),
            ("missing_app:open", "could not import missing_app"),
            ("my_app.history:unknown", "must name a callable"),
            ("my_app.history:label", "must name a callable"),
        ):
            with self.subTest(spec=spec):
                result = self.run_cli("--factory", spec)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(detail, result.stderr)
                self.assertNotIn("Ran ", result.stderr)

    def test_reference_store_still_accepts_unittest_selectors(self) -> None:
        shutil.copyfile(self.app / "app_storage.py", self.app / "late_reply_check.py")
        result = self.run_cli("-v", "TestStoreContract.test_worker_finishing_after_deletion")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Ran 1 test", result.stderr)
        self.assertIn("bundled SQLite reference store", result.stderr)

    def test_standalone_file_without_a_factory_explains_the_next_step(self) -> None:
        result = self.run_cli()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Pass --factory MODULE:NAME", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
