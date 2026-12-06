"""openapi.yaml must parse as YAML.

scripts/check_openapi_parity.py reads the file with a line parser, so it does
not notice a value that breaks YAML (an unquoted description containing
``: ``), which leaves the spec unusable for every OpenAPI tool.
"""

import unittest
from pathlib import Path

import yaml

OPENAPI = Path(__file__).resolve().parent.parent / "openapi.yaml"


class OpenApiYamlTest(unittest.TestCase):
    def test_parses_as_openapi_document(self):
        data = yaml.safe_load(OPENAPI.read_text(encoding="utf-8"))
        self.assertIsInstance(data, dict)
        self.assertIn("openapi", data)
        self.assertIn("paths", data)


if __name__ == "__main__":
    unittest.main()
