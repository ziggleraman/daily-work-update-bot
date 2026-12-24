"""SVG charts, CSV exports and the PDF report."""
import csv
import io
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.memory_store import MemoryStore                       # noqa: E402
from reports import exports, svg_charts as S                    # noqa: E402
from reports.analytics import build_report                      # noqa: E402
from reports.pdf import build_pdf                               # noqa: E402
from tests.scenario import START, TODAY, build                  # noqa: E402


def parse(svg: str):
    return ET.fromstring(svg)                                   # raises if the SVG is not well-formed XML


class SvgTests(unittest.TestCase):
    def check_safe(self, svg):
        parse(svg)
        self.assertNotIn("<script", svg.lower()); self.assertNotIn("style=", svg); self.assertNotIn("onload", svg.lower())

    def test_all_chart_types_are_well_formed(self):
        pts = [(date(2026, 12, d), d * 7 % 100) for d in range(1, 15)]
        for svg in (S.line_chart(pts, "t", 100, "%"), S.bar_chart(pts, "t"), S.hbar_chart([("a", 3), ("b", 5)], "t"),
                    S.donut([("x", 2, "good"), ("y", 3, "bad")], "t"), S.sparkline([1, 3, 2, 5], "t")):
            self.check_safe(svg)

    def test_empty_and_degenerate_inputs(self):
        for svg in (S.line_chart([], "t"), S.line_chart([("a", None), ("b", None)], "t"), S.bar_chart([], "t"),
                    S.hbar_chart([], "t"), S.donut([], "t"), S.donut([("x", 0, "good")], "t"), S.sparkline([], "t"),
                    S.sparkline([5], "t"), S.line_chart([("only", 5)], "t"), S.bar_chart([("z", 0), ("y", 0)], "t"),
                    S.hbar_chart([("zero", 0)], "t")):
            self.check_safe(svg)
        self.assertIn("No data", S.line_chart([], "t")); self.assertIn("No data", S.donut([], "t"))

    def test_gaps_in_a_line_are_not_connected(self):
        svg = S.line_chart([("a", 10), ("b", 20), ("c", None), ("d", 30), ("e", 40)], "t", 100)
        self.assertEqual(svg.count("<polyline"), 2)                # two separate segments around the gap
        self.assertEqual(svg.count("<circle"), 4)

    def test_labels_are_escaped(self):
        evil = '<script>alert(1)</script> & "quotes"'
        for svg in (S.hbar_chart([(evil, 3)], evil), S.donut([(evil, 2, "good")], evil), S.bar_chart([(evil, 2)], evil),
                    S.line_chart([(evil, 2), ("b", 3)], evil)):
            self.check_safe(svg)
            self.assertNotIn("<script>alert", svg)
            self.assertIn("&lt;script&gt;", svg)

    def test_integer_counts_get_whole_number_ticks(self):
        svg = S.bar_chart([(date(2026, 12, 1), 1), (date(2026, 12, 2), 0)], "t")
        ticks = re.findall(r'text-anchor="end">([^<]+)<', svg)
        self.assertEqual(ticks, ["0", "1"])                         # not 0, 0.2, 0.5 ...
        big = S.bar_chart([("a", 7), ("b", 3)], "t")
        self.assertTrue(all("." not in t for t in re.findall(r'text-anchor="end">([^<]+)<', big)))

    def test_values_are_clamped_and_donut_proportions(self):
        svg = S.line_chart([("a", 500), ("b", 50)], "t", 100)
        for y in re.findall(r'cy="([\d.]+)"', svg):
            self.assertGreaterEqual(float(y), 14)                  # never drawn above the plot area
        parts = S.donut([("a", 1, "good"), ("b", 3, "bad")], "t")
        shares = [float(x) for x in re.findall(r'data-share="([\d.]+)"', parts)]
        self.assertEqual(shares, [0.25, 0.75])
        one = S.donut([("only", 7, "good")], "t")                         # a single 100% segment must still be drawn as a ring
        parse(one); self.assertEqual(one.count('data-share="1.0000"'), 1)
        self.assertEqual(len(re.findall(r"\bA\d+,\d+ 0 [01] 1", one)), 3)  # 2 track halves + 1 arc for the full segment

    def test_long_labels_are_shortened(self):
        self.assertIn("…", S.hbar_chart([("x" * 80, 3)], "t"))


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.store = build(MemoryStore())

    def rows(self, data: bytes):
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))           # BOM so Excel reads UTF-8
        return list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))

    def test_formula_injection_is_neutralised(self):
        for evil in ("=HYPERLINK(\"http://x\",\"c\")", "+1+1", "-2+3", "@SUM(A1)", "\t=1"):
            self.assertTrue(exports.safe_cell(evil).startswith("'"), evil)
        self.assertEqual(exports.safe_cell("normal text"), "normal text")
        self.assertEqual((exports.safe_cell(5), exports.safe_cell(None), exports.safe_cell(date(2026, 1, 2))), (5, "", "2026-01-02"))
        self.store.save_update("UANN0001", date(2026, 12, 11), "=cmd|' /C calc'!A0", "+SUM(1)", [], "@evil", "low")
        rows = self.rows(exports.updates_csv(self.store, date(2026, 12, 11), date(2026, 12, 11)))
        self.assertEqual(rows[1][2:4] + [rows[1][5]], ["'=cmd|' /C calc'!A0", "'+SUM(1)", "'@evil"])

    def test_updates_csv_content_and_special_characters(self):
        self.store.save_update("UBOB0001", date(2026, 12, 11), 'said "hello", then\nnewline', "Ünïcödé 日本語", [], "", "")
        rows = self.rows(exports.updates_csv(self.store, START, date(2026, 12, 11)))
        self.assertEqual(rows[0][:4], ["date", "employee", "yesterday", "today"])
        self.assertEqual(len(rows) - 1, 7)                                                # Ann 4 + Bob 2 + the new Bob update
        last = rows[-1]
        self.assertEqual((last[1], last[2], last[3]), ("Bob", 'said "hello", then\nnewline', "Ünïcödé 日本語"))
        self.assertEqual([r[0] for r in rows[1:]], sorted(r[0] for r in rows[1:]))        # chronological

    def test_other_exports(self):
        a = self.rows(exports.assignments_csv(self.store)); self.assertEqual(len(a), 5)
        self.assertEqual(a[0][:4], ["id", "employee", "project", "title"])
        b = self.rows(exports.blockers_csv(self.store)); self.assertEqual({r[4] for r in b[1:]}, {"yes", "no"})
        act = self.rows(exports.activity_csv(build_report(self.store, START, TODAY, TODAY)))
        ann = next(r for r in act if r[0] == "Ann")
        self.assertEqual((ann[2], ann[3], ann[4], ann[5], ann[6]), ("4", "4", "100.0", "5", "1"))


class PdfTests(unittest.TestCase):
    def pdf_text(self, data):
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        return len(reader.pages), " ".join(p.extract_text() for p in reader.pages)

    def test_pdf_is_valid_and_contains_the_numbers(self):
        store = build(MemoryStore())
        data = build_pdf(build_report(store, START, TODAY, TODAY), "Team Report")
        self.assertEqual(data[:4], b"%PDF")
        pages, text = self.pdf_text(data)
        self.assertGreaterEqual(pages, 1)
        for needle in ("Team Report", "07 Dec 2026 - 10 Dec 2026", "50%", "Key insights", "Task three", "Waiting for access", "Page 1 of"):
            self.assertIn(needle, text)

    def test_empty_report_and_hostile_text_do_not_break_the_pdf(self):
        _, text = self.pdf_text(build_pdf(build_report(MemoryStore(), START, TODAY, TODAY)))
        self.assertIn("No employees yet", text)
        store = build(MemoryStore())
        store.upsert_employee("UEVIL001", "<b>Bad & \"Name\"</b>")
        store.save_update("UEVIL001", TODAY, "yesterday ok", "today ok", [], "<script>x</script> & more", "high")
        self.assertEqual(build_pdf(build_report(store, START, TODAY, TODAY))[:4], b"%PDF")


if __name__ == "__main__":
    unittest.main()
