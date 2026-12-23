from __future__ import annotations
import unittest
from models import DocBlock
from engines.suite import ENGINE_NAMES, run_all_engines


class IndividualEngineTests(unittest.TestCase):
    def test_each_of_ten_engines_has_a_trigger_fixture(self):
        long_duplicate = "This is a deliberately long repeated paragraph that should trigger duplicate block integrity."
        fixtures = {
            "formatting": [DocBlock("B1","L1","  Heading  ",{"font_size":10}), DocBlock("B2","L2","Body",{"font_size":16})],
            "hierarchy": [DocBlock("B1","L1","1.0 Introduction"), DocBlock("B2","L2","3.0 Results")],
            "toc_table": [DocBlock("B1","P1","1 Introduction",{"page":5}), DocBlock("B2","P1","Introduction ..... 2")],
            "grammar_vocab": [DocBlock("B1","L1","teh the sensor??")],
            "unit_param": [DocBlock("B1","L1","Temperature is 32mm")],
            "template": [DocBlock("B1","L1","Only a body paragraph without required sections")],
            "ambiguity": [DocBlock("B1","L1","The result is optimal.")],
            "consistency": [DocBlock("B1","L1","Pressure: 5"), DocBlock("B2","L2","Pressure: 7")],
            "standards": [DocBlock("B1","L1","Abstract -- test. Instrument TI123 active.")],
            "duplicate_content": [DocBlock("B1","L1",long_duplicate), DocBlock("B2","L2",long_duplicate)],
        }
        self.assertEqual(set(fixtures), set(ENGINE_NAMES))
        for engine, blocks in fixtures.items():
            with self.subTest(engine=engine):
                profile = {"structure": {"required_headings": ["Executive Summary"]}} if engine == "template" else None
                findings = run_all_engines(blocks, enabled_engines={engine}, template_profile=profile)
                self.assertTrue(findings, f"{engine} did not trigger on its fixture")
                self.assertTrue(all(x.err_type == engine for x in findings))


if __name__ == "__main__":
    unittest.main()
