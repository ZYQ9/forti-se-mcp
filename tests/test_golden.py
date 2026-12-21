"""Golden queries against built databases. Skipped unless FORTI_SE_DB_DIR is set.

CI runs these after every build, before publishing a release.
"""

import os
import unittest

DB = os.environ.get("FORTI_SE_DB_DIR")


@unittest.skipUnless(DB, "set FORTI_SE_DB_DIR to a folder with built databases")
class Golden(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from forti_se_mcp import knowledge as K

        cls.K = K
        cls.kb = K.Knowledge.open()

    def test_sku_exact(self):
        r = self.K.lookup_sku(self.kb, "FG-120G-BDL-809-DD")
        self.assertEqual(r["match"], "exact")
        e = r["results"][0]
        self.assertIn("bundle", e["kinds"])
        self.assertTrue(any(m["citation"]["url"].endswith(f"#page={m['page']}") for m in e["mentions"]))

    def test_sku_term_placeholder(self):
        r = self.K.lookup_sku(self.kb, "FC-10-F120G-809-02-36")
        self.assertEqual(r["match"], "term_placeholder")

    def test_find_skus_links_service_skus(self):
        r = self.K.find_skus(self.kb, "FortiGate 120G")
        flat = [e["sku"] for group in r["skus_by_kind"].values() for e in group]
        self.assertIn("FG-120G-BDL-809-DD", flat)
        self.assertIn("FC-10-F120G-809-02-DD", flat)

    def test_specs_match_datasheet(self):
        r = self.K.get_specs(self.kb, "120G")
        rec = r["results"][0]
        self.assertEqual(rec["model_id"], "FG-120G")
        self.assertEqual(rec["specs"]["threat_protection_throughput_mbps"]["value"], 2800)
        self.assertIn("#page=", rec["citation"]["url"])

    def test_compare(self):
        r = self.K.compare_models(self.kb, ["FG-120G", "FG-200G"])
        self.assertEqual(r["models"], ["FG-120G", "FG-200G"])
        self.assertTrue(r["specs"][0]["differs"])

    def test_find_models(self):
        r = self.K.find_models(self.kb, {"min_specs": {"threat_protection_throughput_mbps": 2000},
                                         "desktop": True, "limit": 5})
        self.assertTrue(r["results"])
        for m in r["results"]:
            self.assertGreaterEqual(m["specs"]["threat_protection_throughput_mbps"]["value"], 2000)

    def test_admin_search_sdwan_rules(self):
        r = self.K.search_admin_guide(self.kb, "SD-WAN rules", product="FortiOS")
        self.assertTrue(any(x["chapter"] == "SD-WAN" for x in r["results"][:3]))
        self.assertTrue(r["results"][0]["citation"]["url"].startswith("https://"))

    def test_admin_version_pin(self):
        r = self.K.search_admin_guide(self.kb, "ADVPN 2.0", product="FortiOS", version="7.6")
        self.assertTrue(all(x["version"].startswith("7.6") for x in r["results"]))
        self.assertTrue(any(1300 <= x["page"] <= 1360 for x in r["results"]))

    def test_og_search(self):
        r = self.K.search_ordering_guides(self.kb, "FortiSwitch cloud management license")
        self.assertTrue(r["results"])


if __name__ == "__main__":
    unittest.main()
