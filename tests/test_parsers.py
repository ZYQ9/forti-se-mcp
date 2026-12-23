"""Parser tests on lines copied from the real guides."""

import unittest

from forti_se_mcp.build import ag, og
from forti_se_mcp.build import skus as S
from forti_se_mcp.build.ds import model_alias_candidates
from forti_se_mcp.build.library import split_page

# og-next-generation-firewall.md, page 3 (pdfplumber text, wraps included).
NGFW_P3 = """FORTIGATE 30G 50G 70G 90G 120G 200G
Hardware Bundle FG-30G-BDL-809-DD FG-50G-BDL-809-DD FG-80F-BDL-809-DD FG-90G-BDL-809-DD FG-120G-BDL-809-DD FG-200G-BDL-809-DD
FC-10-FG30G-809- FC-10-GT50G-809- FC-10-FG2HG-809-
Renewal FC-10-GT70G-809-02-DD FC-10-0090G-809-02-DD FC-10-F120G-809-02-DD
02-DD 02-DD 02-DD
SD-WAN Service FC-10-FG30G-1337- FC-10-GT50G-1337- FC-10-GT70G-1337- FC-10-0090G-1337- FC-10-F120G-1329- FC-10-FG2HG-1329-
Bundle 02-DD 02-DD 02-DD 02-DD 02-DD 02-DD
POE VARIANT
FG-50G-SFP-POE-BDL-
FG-70G-POE-BDL-809-
809-DD
Hardware Bundle DD
FG-51G-SFP-POE-BDL-
FG-71G-POE-BDL-809-DD""".splitlines()


class LibraryTests(unittest.TestCase):
    def test_split_table_repeats_header(self):
        rows = "\n".join(f"| label {i} | value {i} |" for i in range(200))
        parts = split_page("Intro\n\n| Spec | FS-108F |\n|---|---|\n" + rows)
        self.assertGreater(len(parts), 2)
        self.assertTrue(all("| Spec | FS-108F |" in p for p in parts[1:]))
        self.assertEqual(sum(p.count("| label ") for p in parts), 200)


class SkuTests(unittest.TestCase):
    def setUp(self):
        self.found = {s.sku: s for s in S.extract_skus(NGFW_P3)}

    def test_wrapped_skus_are_rejoined(self):
        for sku in ("FC-10-FG30G-809-02-DD", "FC-10-FG2HG-809-02-DD", "FC-10-FG2HG-1329-02-DD",
                    "FG-50G-SFP-POE-BDL-809-DD", "FG-70G-POE-BDL-809-DD"):
            self.assertIn(sku, self.found)
            self.assertTrue(self.found[sku].repaired)

    def test_unrepairable_fragment_is_flagged_not_completed(self):
        frag = self.found.get("FG-51G-SFP-POE-BDL")
        self.assertIsNotNone(frag)
        self.assertTrue(frag.truncated)
        self.assertNotIn("FG-51G-SFP-POE-BDL-809-DD", self.found)

    def test_row_labels(self):
        self.assertEqual(self.found["FC-10-F120G-809-02-DD"].row_label, "Renewal")
        self.assertEqual(self.found["FC-10-FG30G-809-02-DD"].row_label, "Renewal")
        self.assertEqual(self.found["FC-10-F120G-1329-02-DD"].row_label, "SD-WAN Service")

    def test_classify(self):
        self.assertEqual(S.classify("FG-120G-BDL-809-DD"), "bundle")
        self.assertEqual(S.classify("FC-10-F120G-809-02-DD", "Renewal"), "renewal")
        self.assertEqual(S.classify("FC-10-F120G-247-02-DD"), "subscription")
        self.assertEqual(S.classify("FG-120G"), "hardware")
        self.assertEqual(S.classify("LIC-FAITOKEN-1M"), "license")

    def test_models(self):
        self.assertEqual(S.hardware_model("FWF-50G-A-BDL-809-DD"), "FWF-50G")
        self.assertIsNone(S.hardware_model("FC-10-F120G-809-02-DD"))
        self.assertEqual(S.decode_service_model_code("FC-10-FG2HG-809-02-DD"), ["200G"])
        self.assertEqual(S.decode_service_model_code("FC-10-F2H1G-809-02-DD"), ["201G"])
        self.assertIn("90G", S.decode_service_model_code("FC-10-0090G-809-02-DD"))

    def test_non_skus_ignored(self):
        self.assertFalse(S.is_sku_candidate("AES256-SHA256"))
        self.assertFalse(S.is_sku_candidate("SD-WAN"))
        self.assertFalse(S.is_sku_candidate("FS-1024E/2048F"))


class OgPageTests(unittest.TestCase):
    def test_footer_numbers_and_tables_split_pages(self):
        md = "# og-x\n\nCover\nIntro text\n2\n\n\n**Table 2.1**\n\n| A | B |\n| --- | --- |\n\nNext page\nmore\n3\n"
        pages = og.split_pages(md)
        self.assertEqual([p.page for p in pages], [2, 3])
        self.assertIn("Intro text", pages[0].text)
        self.assertIn("| A | B |", pages[0].text)
        self.assertIn("Next page", pages[1].text)


class AgTests(unittest.TestCase):
    def test_front_matter(self):
        meta, body = ag.parse_front_matter('---\nproduct: "FortiOS"\npages: [10, 12]\n---\n\n# T\n')
        self.assertEqual(meta["product"], "FortiOS")
        self.assertEqual(meta["pages"], [10, 12])
        self.assertTrue(body.startswith("# T"))

    def test_chunk_pages_and_code_headings(self):
        body = ("# Title\n\n<!-- page 5 -->\n\nIntro " + "x" * 300 + "\n\n## Part A\n\n" + "a " * 900 +
                "\n\n<!-- page 6 -->\n\n```\n# diagnose sys status\n```\n\n## Part B\n\nb text " + "y" * 300)
        chunks = ag.chunk_body(body, "t.md", 5)
        paths = [c.heading_path for c in chunks]
        self.assertTrue(all("diagnose" not in p for p in paths))
        part_b = [c for c in chunks if c.heading_path.endswith("Part B")][0]
        self.assertEqual(part_b.page, 6)


class ModelAliasTests(unittest.TestCase):
    def test_candidates(self):
        self.assertEqual(model_alias_candidates("FortiGate 120G"), ["FG-120G"])
        self.assertEqual(model_alias_candidates("FWF-70G"), ["FWF-70G"])
        self.assertEqual(model_alias_candidates("90G"), ["FG-90G", "FWF-90G", "FGR-90G"])


if __name__ == "__main__":
    unittest.main()
