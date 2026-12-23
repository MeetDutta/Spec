from __future__ import annotations
import unittest
import tempfile
from pathlib import Path
from models import DocBlock
from parsers import parse_file
from engines.intelligence import run_intelligence_checks
from engines.suite import run_all_engines, run_all_engines_with_report


class ContextualIntelligenceTests(unittest.TestCase):
    def test_invalid_calendar_date_is_caught_without_fixed_sample_phrase(self):
        findings = run_intelligence_checks([
            DocBlock("B1", "P1", "Calibration completed on 31/11/2027.")
        ])
        self.assertTrue(any(f["category"] == "numeric_validation" and "31/11/2027" in f["original"] for f in findings))

    def test_bounded_percentage_only_flags_contextual_limit(self):
        blocks = [
            DocBlock("B1", "P1", "The controller duty cycle reached 128% during the test."),
            DocBlock("B2", "P2", "Revenue increased by 128% year over year."),
            DocBlock("B3", "P3", "System availability was 98%."),
        ]
        findings = run_intelligence_checks(blocks)
        flagged = [f for f in findings if f["category"] == "numeric_validation"]
        self.assertEqual(len(flagged), 1)
        self.assertIn("128%", flagged[0]["original"])

    def test_engineering_limits_require_an_explicit_profile(self):
        blocks = [DocBlock("B1", "P1", "Chamber pressure was measured at 18 bar.")]
        no_profile = run_intelligence_checks(blocks)
        self.assertFalse(any(f["category"] == "numeric_validation" for f in no_profile))
        profile = {"validation_rules": {"numeric_limits": [
            {"terms": ["chamber pressure"], "units": ["bar"], "min": 0, "max": 12, "severity": "High"}
        ]}}
        with_profile = run_intelligence_checks(blocks, validation_profile=profile)
        self.assertTrue(any(f["category"] == "numeric_validation" for f in with_profile))

    def test_cross_reference_checks_document_wide_captions(self):
        blocks = [
            DocBlock("B1", "P1", "The result is shown in Figure 3 and Table 2."),
            DocBlock("B2", "P2", "Figure 3: System response plot"),
            DocBlock("B3", "P3", "Table 2: Test parameters"),
        ]
        findings = run_intelligence_checks(blocks)
        self.assertFalse(any(f["category"] == "cross_reference" for f in findings))
        missing = run_intelligence_checks([DocBlock("B1", "P1", "Refer to Figure 8 for details.")])
        self.assertTrue(any(f["category"] == "cross_reference" for f in missing))

    def test_named_measurements_compare_across_blocks_and_wording(self):
        blocks = [
            DocBlock("B1", "P1", "The coolant mass was recorded as 12 kg."),
            DocBlock("B2", "P2", "Coolant mass: 15 kg"),
        ]
        findings = run_intelligence_checks(blocks)
        self.assertTrue(any(f["category"] == "consistency" for f in findings))

    def test_mechanical_language_and_unit_checks_are_general(self):
        findings = run_intelligence_checks([
            DocBlock("B1", "P1", "The controller require calibration. The voltage measured 5V.")
        ])
        categories = {f["category"] for f in findings}
        self.assertIn("grammar_vocab", categories)
        self.assertIn("unit_param", categories)

    def test_grammar_rules_generalize_across_different_subjects(self):
        findings = run_intelligence_checks([
            DocBlock("B1", "P1", "The controller require calibration. Their are several observations. The signal is to weak."),
            DocBlock("B2", "P2", "These sensors require calibration.")
        ])
        grammar = [f for f in findings if f["category"] == "grammar_vocab"]
        self.assertTrue(any("controller require" in f["original"].lower() for f in grammar))
        self.assertTrue(any("their are" in f["original"].lower() for f in grammar))
        self.assertFalse(any("sensors require" in f["original"].lower() for f in grammar))

    def test_false_positive_guard_for_context_dependent_values(self):
        findings = run_intelligence_checks([
            DocBlock("B1", "P1", "The pressure reached -2 bar under vacuum conditions."),
            DocBlock("B2", "P2", "The process improved by 145% after optimization."),
            DocBlock("B3", "P3", "The test was performed on 04/13/2026."),
        ])
        self.assertFalse(any(f["category"] == "numeric_validation" for f in findings))

    def test_generic_document_does_not_inherit_ieee_required_sections(self):
        findings = run_all_engines([DocBlock("B1", "P1", "A simple operational memo with no prescribed structure.")])
        self.assertFalse(any(f.err_type == "template" for f in findings))

    def test_engine_report_exposes_execution_and_skips(self):
        report = run_all_engines_with_report([DocBlock("B1", "P1", "A generic paragraph.")], {"formatting", "grammar_vocab"})
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["engines"]["formatting"]["status"], "executed")
        self.assertEqual(report["engines"]["hierarchy"]["status"], "skipped")
        self.assertEqual(report["blocks_received"], 1)

    def test_text_parser_preserves_source_whitespace_for_detection(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "whitespace.txt"
            path.write_text("A normal line.  \nSecond line.\n", encoding="utf-8")
            blocks = parse_file(path)
            self.assertTrue(any("raw_text" in block.meta for block in blocks))
            findings = run_intelligence_checks(blocks)
            self.assertTrue(any(f["category"] == "formatting" for f in findings))

    def test_legacy_api_still_returns_findings_list(self):
        result = run_all_engines([DocBlock("B1", "P1", "Repeated punctuation!!")])
        self.assertIsInstance(result, list)


if __name__ == "__main__":
    unittest.main()
