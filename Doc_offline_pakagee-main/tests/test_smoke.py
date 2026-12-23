from __future__ import annotations
import csv, json, tempfile, unittest
from pathlib import Path
from docx import Document
from openpyxl import Workbook, load_workbook
import pymupdf

from models import DocumentSession, DetectedError
from parsers import parse_file
from engines.suite import run_all_engines, ENGINE_NAMES
from exporter import save_new_copy
from format_profiler import build_format_profile
from format_comparison import compare_document_to_profile
from ml_checker import analyze_document
from llm_resolver import resolve_issues
from ml_format_pipeline import train_ml_format_model, score_document_with_ml

class ProjectSmokeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.files = {}
        for ext in (".txt", ".md"):
            p=self.tmp/f"sample{ext}"
            p.write_text("1.0 Introduction\nThe the sensor uses 32mm units.\n\nRepeated paragraph text used for duplicate integrity testing, with enough detail to exceed forty five characters.\n\nRepeated paragraph text used for duplicate integrity testing, with enough detail to exceed forty five characters.\n",encoding="utf-8")
            self.files[ext]=p
        p=self.tmp/"sample.csv"; p.write_text("Name,Value\nSensor,32\n",encoding="utf-8"); self.files[".csv"]=p
        p=self.tmp/"sample.json"; p.write_text(json.dumps({"title":"Lab Report","note":"the the value 32mm"},indent=2),encoding="utf-8"); self.files[".json"]=p
        p=self.tmp/"sample.docx"; d=Document(); d.add_heading("Introduction",1); d.add_paragraph("The the sensor uses 32mm units."); d.save(p); self.files[".docx"]=p
        p=self.tmp/"sample.xlsx"; w=Workbook(); w.active.append(["Name","Value"]); w.active.append(["Sensor",32]); w.save(p); self.files[".xlsx"]=p
        p=self.tmp/"sample.pdf"; d=pymupdf.open(); pg=d.new_page(); pg.insert_text((72,72),"Introduction\\nSensor reading 32mm"); d.save(p); d.close(); self.files[".pdf"]=p

    def test_all_formats_parse_and_export_without_mutating_original(self):
        for ext, source in self.files.items():
            with self.subTest(ext=ext):
                original=source.read_bytes()
                blocks=parse_file(source)
                self.assertGreaterEqual(len(blocks),1)
                findings=run_all_engines(blocks)
                session=DocumentSession(source,blocks); session.errors=findings
                for finding in findings:
                    if finding.probable is not None:
                        session.confirm_probable(finding.error_id); break
                output=save_new_copy(session,self.tmp/f"reviewed{ext}")
                self.assertTrue(output.exists())
                self.assertEqual(source.read_bytes(),original)
                if ext==".docx": Document(output)
                elif ext==".xlsx": load_workbook(output)
                elif ext==".json": json.loads(output.read_text(encoding="utf-8"))
                elif ext==".csv":
                    with output.open(encoding="utf-8-sig",newline="") as handle:
                        list(csv.reader(handle))
                elif ext==".pdf":
                    with pymupdf.open(output) as reviewed_pdf:
                        self.assertIn("Introduction", reviewed_pdf[0].get_text())

    def test_pdf_export_adds_review_annotation_without_rewriting_text(self):
        source = self.files[".pdf"]
        blocks = parse_file(source)
        block_index = next(i for i, block in enumerate(blocks) if "Introduction" in block.text)
        session = DocumentSession(source, blocks)
        session.errors = [
            DetectedError(
                "PDF-001", block_index, blocks[block_index].location,
                "manual_test", "Introduction", "Overview", "High",
                "Suggested heading correction", "manual", "Overview",
            )
        ]
        original = source.read_bytes()
        output = save_new_copy(session, self.tmp / "reviewed_pdf.pdf")

        self.assertEqual(source.read_bytes(), original)
        with pymupdf.open(output) as reviewed_pdf:
            self.assertIn("Introduction", reviewed_pdf[0].get_text())
            annotations = list(reviewed_pdf[0].annots() or [])
            self.assertEqual(len(annotations), 1)
            self.assertIn("Suggested: Overview", annotations[0].info["content"])

    def test_docx_table_rows_parse_without_name_error(self):
        source = self.tmp / "table_case.docx"
        doc = Document()
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Parameter"
        table.cell(0, 1).text = "Value"
        table.cell(1, 0).text = "Voltage"
        table.cell(1, 1).text = "3.3 V"
        doc.save(source)

        blocks = parse_file(source)
        table_blocks = [block for block in blocks if block.meta.get("kind") == "table"]
        self.assertEqual(len(table_blocks), 2)
        self.assertEqual(table_blocks[1].text, "Voltage | 3.3 V")
        self.assertEqual(table_blocks[1].meta["raw_text"], "Voltage | 3.3 V")

    def test_docx_replacement_preserves_unaffected_run_formatting(self):
        source = self.tmp / "formatted_runs.docx"
        doc = Document()
        paragraph = doc.add_paragraph()
        first = paragraph.add_run("Before Intro")
        first.bold = True
        second = paragraph.add_run("duction After")
        second.italic = True
        doc.save(source)

        blocks = parse_file(source)
        session = DocumentSession(source, blocks)
        block_index = next(i for i, block in enumerate(blocks) if "Introduction" in block.text)
        session.errors = [
            DetectedError("E901", block_index, blocks[block_index].location,
                          "manual_test", "Introduction", "Overview",
                          "High", "cross-run replacement", "manual", "Overview")
        ]
        output = save_new_copy(session, self.tmp / "formatted_runs_reviewed.docx")
        saved = Document(output).paragraphs[0]
        self.assertEqual(saved.text, "Before Overview After")
        self.assertTrue(saved.runs[0].bold)
        self.assertTrue(saved.runs[1].italic)
        self.assertEqual(saved.runs[0].text, "Before Overview")
        self.assertEqual(saved.runs[1].text, " After")

    def test_ten_engines_including_duplicate_content(self):
        blocks=parse_file(self.files[".txt"])
        findings=run_all_engines(blocks)
        engine_names={x.err_type for x in findings}
        self.assertEqual(len(ENGINE_NAMES),10)
        self.assertIn("duplicate_content",engine_names)
        self.assertIn("formatting",ENGINE_NAMES)

    def test_profile_comparison_and_ml_fallback(self):
        profile_path=build_format_profile("Sample",[self.files[".txt"],self.files[".md"]],self.tmp/"profiles")
        profile=json.loads(profile_path.read_text(encoding="utf-8"))
        result=compare_document_to_profile(self.files[".txt"],profile)
        self.assertIn("confidence",result)
        self.assertIn("line_count",result["checks"])
        ml=analyze_document(self.files[".txt"],profile)
        self.assertIn("status",ml)
        self.assertIn("signals",ml)


    def test_targeted_native_edits_are_written_to_copy(self):
        cases = [
            (".txt", "Introduction", "Overview"),
            (".csv", "32", "64"),
            (".json", "Lab Report", "Field Report"),
            (".docx", "Introduction", "Overview"),
            (".xlsx", "Sensor", "Probe"),
        ]
        for ext, old, new in cases:
            with self.subTest(ext=ext):
                source=self.files[ext]
                blocks=parse_file(source)
                block_index=next(i for i,b in enumerate(blocks) if old in b.text)
                session=DocumentSession(source,blocks)
                session.errors=[DetectedError("E900",block_index,blocks[block_index].location,"manual_test",old,new,"High","test")]
                session.errors[0].decision="manual"
                session.errors[0].final_text=new
                out=save_new_copy(session,self.tmp/f"edited{ext}")
                if ext in {".txt",".md"}:
                    self.assertIn(new,out.read_text(encoding="utf-8"))
                elif ext==".csv":
                    with out.open(encoding="utf-8-sig",newline="") as handle:
                        values=list(csv.reader(handle))
                    self.assertEqual(values[1][1],new)
                elif ext==".json":
                    data=json.loads(out.read_text(encoding="utf-8"))
                    self.assertEqual(data["title"],new)
                elif ext==".docx":
                    self.assertIn(new," ".join(p.text for p in Document(out).paragraphs))
                elif ext==".xlsx":
                    self.assertEqual(load_workbook(out).active["A2"].value,new)

    def test_ml_reference_artifact_is_safe_json(self):
        model_path = train_ml_format_model(
            "Sample Format",
            [self.files[".txt"], self.files[".md"]],
            self.tmp / "models",
        )
        self.assertEqual(model_path.suffix, ".json")
        artifact = json.loads(model_path.read_text(encoding="utf-8"))
        self.assertEqual(artifact["artifact_type"], "docready_reference_profile")
        score = score_document_with_ml(self.files[".txt"], model_path)
        self.assertGreaterEqual(score["max_cosine_similarity"], 0.0)
        self.assertLessEqual(score["max_cosine_similarity"], 1.0)

        unsafe = self.tmp / "untrusted.pkl"
        unsafe.write_bytes(b"not a JSON model")
        with self.assertRaises(ValueError):
            score_document_with_ml(self.files[".txt"], unsafe)

    def test_llm_disabled_by_default(self):
        result=resolve_issues([{"error_id":"E001","decision":"pending"}])
        self.assertFalse(result["available"])
        self.assertIn("disabled",result["status"].lower())

if __name__=="__main__":
    unittest.main()
