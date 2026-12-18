import json
import unittest

from snapshot import SNAPSHOT, canonical


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(SNAPSHOT.read_bytes())
        self.expected = SNAPSHOT.read_text(encoding="utf-8")

    def test_deployment_and_object_order_are_local(self):
        self.data["servers"] = [{"url": "https://example.invalid"}]
        self.assertEqual(self.expected, canonical(dict(reversed(self.data.items()))))

    def test_operation_removal_changes_contract(self):
        del self.data["paths"]["/api/spaces/{spaceId}/runs/{runId}/events"]
        self.assertNotEqual(self.expected, canonical(self.data))

    def test_reject_other_major(self):
        self.data["info"]["version"] = "2.0.0"
        with self.assertRaises(ValueError):
            canonical(self.data)

    def test_local_references_resolve(self):
        def visit(node):
            if isinstance(node, dict):
                if "$ref" in node:
                    ref = node["$ref"]
                    self.assertTrue(ref.startswith("#/"), ref)
                    target = self.data
                    for part in ref[2:].split("/"):
                        target = target[part.replace("~1", "/").replace("~0", "~")]
                for value in node.values():
                    visit(value)
            elif isinstance(node, list):
                for value in node:
                    visit(value)
        visit(self.data)
