import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from build_pool import source_label


class SourceLabelTests(unittest.TestCase):
    def test_remote_label_omits_credentials_path_and_query(self):
        source = "https://user:password@nodes.example:8443/private/token?key=secret"

        self.assertEqual(source_label(source), "https://nodes.example:8443")

    def test_invalid_port_does_not_break_source_labeling(self):
        self.assertEqual(source_label("https://nodes.example:invalid/path"), "https://nodes.example")

    def test_malformed_url_does_not_break_source_labeling(self):
        self.assertEqual(source_label("https://[malformed/path"), "remote-source")


if __name__ == "__main__":
    unittest.main()
