import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import snapshot
from snapshot import SNAPSHOT, canonical, compare_export, detect_removals, main


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.baseline = json.loads(SNAPSHOT.read_bytes())
        self.data = copy.deepcopy(self.baseline)
        self.expected = SNAPSHOT.read_text(encoding="utf-8")

    def test_deployment_and_object_order_are_local(self):
        self.data["servers"] = [{"url": "https://example.invalid"}]
        self.assertEqual(self.expected, canonical(dict(reversed(self.data.items()))))
        removals, drift, matches = compare_export(self.data)
        self.assertEqual([], removals)
        self.assertEqual([], drift)
        self.assertTrue(matches)

    def test_operation_removal_changes_contract_and_reports_removal(self):
        del self.data["paths"]["/api/spaces/{spaceId}/runs/{runId}/events"]
        self.assertNotEqual(self.expected, canonical(self.data))
        removals = detect_removals(self.baseline, self.data)
        self.assertIn("Removed path /api/spaces/{spaceId}/runs/{runId}/events", removals)

    def test_http_method_and_operation_id_removal_detected(self):
        del self.data["paths"]["/api/spaces/{spaceId}/bots"]["post"]
        self.data["paths"]["/api/spaces/{spaceId}/bots"]["get"]["operationId"] = "ListAllBotsV2"
        removals = detect_removals(self.baseline, self.data)
        self.assertIn("Removed operation POST /api/spaces/{spaceId}/bots", removals)
        self.assertTrue(
            any("Removed or renamed operationId" in item and "GET /api/spaces/{spaceId}/bots" in item for item in removals),
            removals,
        )

    def test_parameter_removal_requirement_tightening_and_type_narrowing_detected(self):
        params = self.data["paths"]["/api/spaces/{spaceId}/runs/{runId}/events"]["get"]["parameters"]
        after_param = next(p for p in params if p["name"] == "after")
        after_param["required"] = True
        after_param["schema"]["type"] = "integer"
        params.append({"in": "query", "name": "strictFilter", "required": True, "schema": {"type": "string"}})

        removals = detect_removals(self.baseline, self.data)
        self.assertIn("Parameter 'after' (query) became required on GET /api/spaces/{spaceId}/runs/{runId}/events", removals)
        self.assertTrue(any("Narrowed parameter 'after'" in item for item in removals), removals)
        self.assertIn(
            "Added required query parameter 'strictFilter' on GET /api/spaces/{spaceId}/runs/{runId}/events",
            removals,
        )

        # Removing runId path parameter is also caught:
        params[:] = [p for p in params if p["name"] != "runId"]
        removals_after_drop = detect_removals(self.baseline, self.data)
        self.assertIn("Removed path parameter 'runId' on GET /api/spaces/{spaceId}/runs/{runId}/events", removals_after_drop)

    def test_request_body_and_response_removal_detected(self):
        del self.data["paths"]["/api/sign-in"]["post"]["requestBody"]
        self.data["paths"]["/api/sign-out"]["post"]["requestBody"] = {
            "required": True,
            "content": {"application/json": {"schema": {"type": "object"}}},
        }
        del self.data["paths"]["/api/session"]["get"]["responses"]["200"]["content"]["application/json"]
        del self.data["paths"]["/api/setup"]["post"]["responses"]["201"]

        removals = detect_removals(self.baseline, self.data)
        self.assertIn("Removed requestBody on POST /api/sign-in", removals)
        self.assertIn("Added required requestBody on POST /api/sign-out", removals)
        self.assertIn("Removed response media type 'application/json' for 200 on GET /api/session", removals)
        self.assertIn("Removed response status 201 on POST /api/setup", removals)

    def test_schema_property_removal_type_change_and_required_shifts_detected(self):
        del self.data["components"]["schemas"]["SpaceResponse"]["properties"]["slug"]
        self.data["components"]["schemas"]["SpaceResponse"]["required"].remove("name")
        self.data["components"]["schemas"]["SpaceResponse"]["properties"]["kind"]["type"] = "integer"
        self.data["components"]["schemas"]["SetupRequest"]["properties"]["inviteToken"] = {"type": "string"}
        self.data["components"]["schemas"]["SetupRequest"]["required"].append("inviteToken")

        removals = detect_removals(self.baseline, self.data)
        self.assertIn("Removed property SpaceResponse.slug", removals)
        self.assertIn("Dropped required guarantee on response property SpaceResponse.name", removals)
        self.assertTrue(any("Changed property type SpaceResponse.kind" in item for item in removals), removals)
        self.assertIn("Added required request property SetupRequest.inviteToken", removals)

    def test_additive_drift_and_array_order_drift_fail_cli_without_false_removal(self):
        with tempfile.TemporaryDirectory() as tmp:
            additive = copy.deepcopy(self.baseline)
            additive["paths"]["/api/health-extra"] = {
                "get": {"operationId": "GetExtra", "responses": {"200": {"description": "OK"}}}
            }
            export_file = Path(tmp) / "additive.json"
            export_file.write_text(json.dumps(additive), encoding="utf-8")

            with self.assertRaises(SystemExit) as ctx:
                main([str(export_file)])
            message = str(ctx.exception)
            self.assertIn("OpenAPI drift", message)
            self.assertIn("Added path /api/health-extra", message)
            self.assertNotIn("Unexpected OpenAPI v1 removal", message)

            reordered = copy.deepcopy(self.baseline)
            reordered["tags"] = list(reversed(reordered["tags"]))
            reordered_file = Path(tmp) / "reordered.json"
            reordered_file.write_text(json.dumps(reordered), encoding="utf-8")
            with self.assertRaises(SystemExit) as order_ctx:
                main([str(reordered_file)])
            self.assertIn("OpenAPI drift", str(order_ctx.exception))

    def test_cli_fails_explicitly_on_unexpected_removal_and_guards_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            target_snapshot = Path(tmp) / "v1.json"
            target_snapshot.write_bytes(SNAPSHOT.read_bytes())

            broken = copy.deepcopy(self.baseline)
            del broken["paths"]["/api/spaces/{spaceId}/stream"]
            export_file = Path(tmp) / "broken.json"
            export_file.write_text(json.dumps(broken), encoding="utf-8")

            with mock.patch.object(snapshot, "SNAPSHOT", target_snapshot):
                with self.assertRaises(SystemExit) as check_ctx:
                    main([str(export_file)])
                self.assertIn("Unexpected OpenAPI v1 removal", str(check_ctx.exception))
                self.assertIn("/api/spaces/{spaceId}/stream", str(check_ctx.exception))

                with self.assertRaises(SystemExit) as write_ctx:
                    main([str(export_file), "--write"])
                self.assertIn("Refusing to overwrite v1.json", str(write_ctx.exception))
                self.assertEqual(SNAPSHOT.read_bytes(), target_snapshot.read_bytes())

                main([str(export_file), "--write", "--allow-breaking"])
                self.assertNotEqual(SNAPSHOT.read_bytes(), target_snapshot.read_bytes())

    def test_reject_other_major_or_missing_core_route(self):
        self.data["info"]["version"] = "2.0.0"
        with self.assertRaises(ValueError):
            canonical(self.data)

        missing_core = copy.deepcopy(self.baseline)
        del missing_core["paths"]["/api/sign-in"]
        with self.assertRaises(ValueError):
            canonical(missing_core)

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


if __name__ == "__main__":
    unittest.main()
