import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from redaili.pool import SUPPORTED_TYPES, fingerprint, source_label, valid_node
from redaili.ranking import load_prev_ranked, score_for, select_auto, select_candidates, tier_for
from redaili.profile import build_profile, build_groups


def node(name="n1", ntype="ss", server="1.2.3.4", port=443, **extra):
    d = {"name": name, "type": ntype, "server": server, "port": port}
    d.update(extra)
    return d


class PoolTests(unittest.TestCase):
    def test_valid_node_accepts_supported_type(self):
        self.assertTrue(valid_node(node(), supported_types=SUPPORTED_TYPES))

    def test_valid_node_rejects_unsupported_type(self):
        self.assertFalse(valid_node(node(ntype="weird"), supported_types=SUPPORTED_TYPES))

    def test_valid_node_rejects_bad_port_and_missing_server(self):
        self.assertFalse(valid_node(node(port=0)))
        self.assertFalse(valid_node(node(port="abc")))
        self.assertFalse(valid_node(node(server="")))

    def test_valid_node_drops_info_pseudo_nodes(self):
        self.assertFalse(valid_node(node(name="剩余流量：12 GB")))
        self.assertFalse(valid_node(node(name="到期时间 2027-01-01")))
        self.assertTrue(valid_node(node(name="[JP] Tokyo 01")))

    def test_valid_node_drop_regex(self):
        import re
        self.assertFalse(valid_node(node(name="blocked-node"), drop_re=re.compile("blocked")))

    def test_fingerprint_ignores_name_but_not_server(self):
        a = node(name="A")
        b = node(name="B")
        c = node(name="A", server="5.6.7.8")
        self.assertEqual(fingerprint(a), fingerprint(b))
        self.assertNotEqual(fingerprint(a), fingerprint(c))

    def test_source_label_hides_credentials(self):
        self.assertEqual(source_label("https://user:pw@host.example:8443/path?token=x"),
                         "https://host.example:8443")


class RankingTests(unittest.TestCase):
    def test_tier_for(self):
        self.assertEqual(tier_for({}), ("clean", 1.0))
        self.assertEqual(tier_for({"hosting": True}), ("hosting", 0.75))
        self.assertEqual(tier_for({"proxy": True, "hosting": True}), ("proxy", 0.55))

    def test_score_for(self):
        self.assertEqual(score_for(100.0, 0.75), 75.0)
        self.assertEqual(score_for(None, 1.0), 0.0)

    def test_select_candidates_prefers_prev_then_fastest(self):
        lat = {"a": 100, "b": 50, "c": 300, "d": 200, "e": 10}
        prev = [{"name": "c", "score": 50}]
        picked = select_candidates(lat, prev, max_probes=4, seed=1)
        names = [n for n, _ in picked]
        self.assertEqual(len(picked), 4)
        self.assertEqual(names[0], "c")          # previous winner first
        self.assertIn("e", names)                # fastest half
        self.assertIn("b", names)
        self.assertEqual(len(set(names)), 4)

    def test_select_candidates_ignores_dead_prev(self):
        lat = {"a": 100, "b": 50}
        picked = select_candidates(lat, [{"name": "gone", "score": 99}], max_probes=2)
        self.assertEqual({n for n, _ in picked}, {"a", "b"})

    def test_select_auto_caps_per_ip_then_backfills(self):
        ranked = [
            {"name": "a", "ip": "1.1.1.1"}, {"name": "b", "ip": "1.1.1.1"},
            {"name": "c", "ip": "1.1.1.1"}, {"name": "d", "ip": "2.2.2.2"},
        ]
        self.assertEqual(select_auto(ranked, 3, per_ip=1), ["a", "d", "b"])
        self.assertEqual(select_auto(ranked, 3, per_ip=0), ["a", "b", "c"])

    def test_load_prev_ranked_missing_file(self):
        self.assertEqual(load_prev_ranked("/no/such/report.json"), [])


class ProfileTests(unittest.TestCase):
    def test_groups(self):
        groups = build_groups(["n1", "n2"], ["n1", "n2", "n3"])
        by = {g["name"]: g for g in groups}
        self.assertEqual(by["AUTO"]["type"], "fallback")
        self.assertEqual(by["AUTO"]["proxies"], ["n1", "n2"])
        self.assertEqual(by["AUTO-GPT"]["proxies"], ["n1", "n2"])
        self.assertEqual(by["PROXY"]["type"], "select")
        self.assertEqual(by["TEST"]["proxies"], ["n1", "n2", "n3"])
        self.assertEqual(by["AUTO"]["expected-status"], "200")

    def test_build_profile(self):
        proxies = [node(name="n1"), node(name="n2")]
        prof = build_profile(proxies, ["n1"], ["MATCH,PROXY"])
        self.assertEqual(prof["mixed-port"], 7897)
        self.assertEqual(prof["rules"], ["MATCH,PROXY"])
        self.assertEqual(prof["proxies"], proxies)
        self.assertTrue(prof["tcp-concurrent"])


if __name__ == "__main__":
    unittest.main()
