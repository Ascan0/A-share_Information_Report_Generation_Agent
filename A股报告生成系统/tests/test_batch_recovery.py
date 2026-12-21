import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import batch_generate as batch
from src.main import ResearchReportGenerator
from src.report_generator import ReportGenerator


class BatchRecoveryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.stock_file = self.root / "stocks.txt"
        self.stock_file.write_text("\ufeff000001\n000001\n000002\n000003\n", encoding="utf-8")
        for code in ("000001", "000002", "000003"):
            (self.root / f"{code}.json").write_text(json.dumps({"symbol": code}), encoding="utf-8")
        self.generator = Mock()
        self.generator.generate_report.side_effect = lambda code, file: Path(file).write_bytes(b"ok")

    def run_batch(self, *options):
        argv = ["batch_generate.py", "--dry-run", "--no-rag", "--stock-file", str(self.stock_file),
                "--offline-fixtures", str(self.root),
                "--output-dir", str(self.root / "out"), "--state-dir", str(self.root), *options]
        with patch.object(sys, "argv", argv), patch.object(batch.signal, "signal"), \
                patch.object(batch, "ResearchReportGenerator", return_value=self.generator):
            return batch.main()

    def read(self, name="last_batch.json"):
        return json.loads((self.root / name).read_text(encoding="utf-8"))

    def test_limit_resume_and_deduplication(self):
        self.assertEqual(self.run_batch("--limit", "2"), 0)
        self.assertEqual(self.read("progress.json")["current_index"], 2)
        self.assertEqual([r["code"] for r in self.read()["results"]], ["000001", "000002"])
        self.assertEqual(self.run_batch("--limit", "2"), 0)
        self.assertEqual(self.read()["results"][0]["code"], "000003")
        self.assertFalse((self.root / "progress.json").exists())
        self.assertEqual(self.run_batch(), 0)
        self.assertEqual(self.read()["skipped"], 3)
        self.assertEqual(self.generator.generate_report.call_count, 3)

    def test_changed_list_does_not_reuse_old_index(self):
        self.run_batch("--limit", "1")
        self.stock_file.write_text("000003\n000002\n", encoding="utf-8")
        self.run_batch("--limit", "1")
        self.assertEqual(self.read()["results"][0]["code"], "000003")

    def test_only_failed_recovers_without_moving_regular_cursor(self):
        self.generator.generate_report.side_effect = RuntimeError("模拟失败")
        self.assertEqual(self.run_batch("--limit", "1"), 1)
        progress = self.read("progress.json")
        self.assertEqual(self.read()["failed"], 1)
        self.generator.generate_report.side_effect = lambda code, file: Path(file).write_bytes(b"ok")
        self.assertEqual(self.run_batch("--only-failed"), 0)
        self.assertEqual(self.read("failed_stocks.json"), {})
        self.assertEqual(self.read("progress.json"), progress)
        self.assertEqual(self.read()["scheduled"], 1)
        self.assertEqual(self.run_batch("--only-failed"), 0)
        self.assertEqual(self.generator.generate_report.call_count, 2)

    def test_mismatched_fixture_is_a_failure_not_an_existing_output(self):
        (self.root / "000001.json").write_text('{"symbol":"000002"}', encoding="utf-8")
        self.assertEqual(self.run_batch("--limit", "1"), 1)
        self.assertEqual(self.read()["results"], [{"code": "000001", "status": "failed"}])
        self.generator.generate_report.assert_not_called()

    def test_only_failed_bypasses_retry_limit_without_touching_other_codes(self):
        records = {"000001": {"count": 3, "errors": []}, "999999": {"count": 1, "errors": []}}
        (self.root / "failed_stocks.json").write_text(json.dumps(records), encoding="utf-8")
        self.run_batch("--limit", "1")
        self.assertEqual(self.read()["results"][0]["status"], "retry_limit")
        self.run_batch("--only-failed")
        self.assertEqual(self.read()["generated"], 1)
        self.assertEqual(list(self.read("failed_stocks.json")), ["999999"])

    def test_corrupt_failure_records_are_not_overwritten(self):
        path = self.root / "failed_stocks.json"
        path.write_text("{", encoding="utf-8")
        self.assertEqual(self.run_batch(), 1)
        self.assertEqual(path.read_text(), "{")
        self.generator.generate_report.assert_not_called()

    def test_preview_defaults_keep_live_outputs_separate(self):
        with patch.object(batch, "__file__", str(self.root / "batch_generate.py")), \
                patch.object(sys, "argv", ["batch", "--dry-run", "--stock-file", str(self.stock_file), "--limit", "1"]), \
                patch.object(batch.signal, "signal"), patch.object(batch, "ResearchReportGenerator", return_value=self.generator):
            self.generator.fetcher.get_stock_name.return_value = "测试"
            self.assertEqual(batch.main(), 0)
        self.assertTrue((self.root / "output/preview/测试.docx").exists())
        self.assertTrue((self.root / "data/preview/last_batch.json").exists())

    def test_partial_sections_reused_only_until_run_completes(self):
        generator = ResearchReportGenerator("dry-run", dry_run=True, rag_enabled=False,
            state_dir=str(self.root), offline_fixture_dir=str(PROJECT / "tests/fixtures"))
        seen = []

        def generate(data, existing_sections, on_section):
            seen.append(dict(existing_sections))
            if len(seen) == 1:
                on_section("company_overview", "已完成")
                raise RuntimeError("模拟中断")
            return {"sections": {"company_overview": "正文"}}

        generator.qianwen_client.generate_full_report = generate
        with self.assertRaises(RuntimeError):
            generator.generate_report("000001", str(self.root / "failed.docx"))
        generator.generate_report("000001", str(self.root / "retry.docx"))
        generator.generate_report("000001", str(self.root / "fresh.docx"))
        self.assertEqual(seen, [{}, {"company_overview": "已完成"}, {}])

    def test_interrupted_word_write_preserves_existing_file(self):
        previous = self.root / "report.docx"
        previous.write_bytes(b"previous")
        writer = ReportGenerator()
        writer.document = Mock()
        writer.document.save.side_effect = OSError("disk full")
        with self.assertRaises(OSError):
            writer.save_report(str(previous))
        self.assertEqual(previous.read_bytes(), b"previous")
        self.assertFalse(list(self.root.glob("*.tmp")))
