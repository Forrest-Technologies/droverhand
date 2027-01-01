import copy
import json
import unittest

from snapshot import SNAPSHOT
from typegen import (
    audit_gaps,
    find_tsc,
    generate_typescript,
    inspect_dialect,
    project_openapi_31,
    verify_typescript_compile,
)


class TypegenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline = json.loads(SNAPSHOT.read_bytes())

    def test_v1_dialect_inspection_counts_and_constructs(self):
        stats = inspect_dialect(self.baseline)
        self.assertEqual("3.2.0", stats["openapi"])
        self.assertEqual(340, stats["path_count"])
        self.assertEqual(414, stats["operation_count"])
        self.assertEqual(471, stats["schema_count"])
        self.assertGreater(stats["type_arrays"], 500)
        self.assertGreater(stats["numeric_string_unions"], 100)
        self.assertEqual(95, stats["nullable_oneof_refs"])
        self.assertEqual(8, stats["ref_siblings"])
        self.assertEqual(1, stats["empty_schemas"])

    def test_rejects_unverified_openapi_32_exclusive_keywords(self):
        with_querystring = copy.deepcopy(self.baseline)
        with_querystring["paths"]["/api/setup"]["get"]["parameters"] = [
            {"name": "rawQuery", "in": "querystring", "schema": {"type": "string"}}
        ]
        with self.assertRaisesRegex(ValueError, "Unsupported parameter location 'querystring'"):
            inspect_dialect(with_querystring)

        with_additional_ops = copy.deepcopy(self.baseline)
        with_additional_ops["paths"]["/api/setup"]["additionalOperations"] = {
            "QUERY": {"responses": {"200": {"description": "OK"}}}
        }
        with self.assertRaisesRegex(ValueError, "additionalOperations"):
            inspect_dialect(with_additional_ops)

        with_item_schema = copy.deepcopy(self.baseline)
        with_item_schema["paths"]["/api/spaces/{spaceId}/runs/{runId}/events"]["get"]["responses"]["200"]["content"] = {
            "text/event-stream": {"itemSchema": {"type": "object"}}
        }
        with self.assertRaisesRegex(ValueError, "itemSchema"):
            inspect_dialect(with_item_schema)

        with_tag_hierarchy = copy.deepcopy(self.baseline)
        with_tag_hierarchy["tags"][0]["parent"] = "root"
        with self.assertRaisesRegex(ValueError, "Unsupported OpenAPI 3.2 tag keys"):
            inspect_dialect(with_tag_hierarchy)

    def test_rejects_unresolved_ref_and_unsupported_multi_type_union(self):
        broken_ref = copy.deepcopy(self.baseline)
        broken_ref["components"]["schemas"]["SpaceResponse"]["properties"][" broken "] = {
            "$ref": "#/components/schemas/DoesNotExist"
        }
        with self.assertRaisesRegex(ValueError, "Unresolved \\$ref"):
            inspect_dialect(broken_ref)

        bad_union = copy.deepcopy(self.baseline)
        bad_union["components"]["schemas"]["SpaceResponse"]["properties"]["kind"] = {
            "type": ["boolean", "object"]
        }
        with self.assertRaisesRegex(ValueError, "Unsupported multi-type union"):
            inspect_dialect(bad_union)

    def test_project_openapi_31_is_lossless_for_v1_and_blocks_32_only_extensions(self):
        projected = project_openapi_31(self.baseline)
        self.assertEqual("3.1.0", projected["openapi"])
        self.assertEqual(self.baseline["paths"], projected["paths"])
        self.assertEqual(self.baseline["components"], projected["components"])

        with_32 = copy.deepcopy(self.baseline)
        with_32["$self"] = "https://example.invalid/openapi/v1.json"
        with self.assertRaises(ValueError):
            project_openapi_31(with_32)

    def test_audit_gaps_matches_known_v1_schema_gaps(self):
        gaps = audit_gaps(self.baseline)
        self.assertEqual(317, len(gaps["unlisted_path_parameters"]["spaceId"]))
        self.assertEqual(11, len(gaps["unlisted_path_parameters"]["botId"]))
        self.assertEqual(["JsonElement"], gaps["empty_component_schemas"])
        self.assertFalse(gaps["has_security_schemes"])
        self.assertEqual(12, gaps["enum_count"])
        self.assertEqual(["live", "partial", "runs", "unavailable"],
                         self.baseline["components"]["schemas"]["ProviderLimits"]["properties"]["refresh"]["enum"])

        no_schema_ops = {op_id for _, _, op_id in gaps["responses_200_without_schema"]}
        self.assertEqual(24, len(gaps["responses_200_without_schema"]))
        for expected_op in ("WatchRun", "WatchSignals", "CallBot", "StartNativeSession", "RefreshNativeSession"):
            self.assertIn(expected_op, no_schema_ops)

    def test_typescript_generation_and_strict_tsc_compile(self):
        wire_ts = generate_typescript(self.baseline, numeric_mode="wire")
        literal_ts = generate_typescript(self.baseline, numeric_mode="literal")
        self.assertIn("WatchRun: { parameters: { path: { spaceId: string; runId: string }; query?: { after?: number | string } }", wire_ts)
        self.assertIn("JsonElement: JsonValue;", wire_ts)
        self.assertIn("frame: number;", wire_ts)
        self.assertIn("frame: number | string;", literal_ts)

        compiler = find_tsc()
        self.assertIsNotNone(
            compiler,
            "TypeScript compiler is required to verify generated OpenAPI 3.2 declarations; run npm ci in client/.",
        )
        verify_typescript_compile(self.baseline, tsc_path=compiler, numeric_mode="wire")
        verify_typescript_compile(self.baseline, tsc_path=compiler, numeric_mode="literal")


if __name__ == "__main__":
    unittest.main()
