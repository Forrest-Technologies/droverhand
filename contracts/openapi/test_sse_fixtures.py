import json
import unittest

try:
    from .snapshot import SNAPSHOT
    from .sse_protocol import (
        CURSOR_PROBLEM_TITLE,
        FIXTURES_PATH,
        parse_sse_stream,
        replay_run_connections,
        replay_signal_connections,
        resolve_server_cursor,
    )
except ImportError:
    from snapshot import SNAPSHOT
    from sse_protocol import (
        CURSOR_PROBLEM_TITLE,
        FIXTURES_PATH,
        parse_sse_stream,
        replay_run_connections,
        replay_signal_connections,
        resolve_server_cursor,
    )


class SseFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.contract = json.loads(SNAPSHOT.read_bytes())
        cls.fixtures = json.loads(FIXTURES_PATH.read_bytes())

    def test_routes_in_fixtures_exist_in_v1_contract(self):
        protocol = self.fixtures["protocol"]
        self.assertIn(protocol["runEventsRoute"], self.contract["paths"])
        self.assertIn(protocol["spaceSignalsRoute"], self.contract["paths"])
        self.assertEqual(CURSOR_PROBLEM_TITLE, protocol["cursorError"]["title"])

    def test_cursor_precedence_and_validation_rules(self):
        for case in self.fixtures["cursorResumeAndDelegation"]["cursorPrecedenceCases"]:
            actual = resolve_server_cursor(case["queryAfter"], case["lastEventId"])
            self.assertEqual(case["effectiveAfter"], actual, case)

    def test_delegated_run_cursor_resume_and_child_completion_non_termination(self):
        scenario = self.fixtures["cursorResumeAndDelegation"]
        root_id = scenario["rootRunId"]
        expected = scenario["expectedEvents"]

        full_frames = parse_sse_stream(scenario["streams"]["full"])
        self.assertEqual(len(expected), len(full_frames))
        for frame, expected_event in zip(full_frames, expected):
            self.assertEqual("event", frame["kind"])
            self.assertEqual(str(expected_event["seq"]), frame["id"])
            self.assertEqual(expected_event["type"], frame["event"])
            self.assertEqual(expected_event, json.loads(frame["data"]))

        # Grandchild and child run.completed frames appear before the root stream ends:
        for child_seq in scenario["nonTerminalChildCompletionSeqs"]:
            child_event = expected[child_seq - 1]
            self.assertEqual("run.completed", child_event["type"])
            self.assertNotEqual(root_id, child_event["runId"])

        replayed = replay_run_connections(
            [scenario["streams"]["disconnectAfterSeq26"], scenario["streams"]["resumeAfterSeq26"]],
            root_run_id=root_id,
        )
        self.assertEqual(["0", "26"], replayed["sentLastEventIds"])
        self.assertEqual(39, replayed["lastSeq"])
        self.assertEqual(expected, replayed["events"])

        # Reconnecting once caught up at lastEventSeq gets an empty stream and closes once run status is terminal:
        caught_up = replay_run_connections(
            [scenario["streams"]["caughtUpAtSeq39"]],
            root_run_id=root_id,
            initial_after=39,
            run_summary={"status": "completed", "lastEventSeq": 39},
        )
        self.assertEqual(["39"], caught_up["sentLastEventIds"])
        self.assertEqual([], caught_up["events"])

    def test_duplicate_events_and_overlapping_reconnect_replay_are_idempotent(self):
        scenario = self.fixtures["duplicateAndRestartReplay"]
        root_id = scenario["rootRunId"]
        expected = scenario["expectedEvents"]

        # Verify raw connection 1 actually contains an in-band duplicate seq and a heartbeat comment:
        leg1_frames = parse_sse_stream(scenario["overlappingReconnect"]["connections"][0])
        self.assertTrue(any(f["kind"] == "comment" and f["comment"] == "keep-alive" for f in leg1_frames))
        leg1_ids = [int(f["id"]) for f in leg1_frames if f["kind"] == "event"]
        self.assertGreater(len(leg1_ids), len(set(leg1_ids)), "fixture must contain a real duplicate wire frame")

        overlap = replay_run_connections(scenario["overlappingReconnect"]["connections"], root_run_id=root_id)
        self.assertEqual(scenario["overlappingReconnect"]["expectedOutgoingLastEventIds"], overlap["sentLastEventIds"])
        self.assertEqual(
            scenario["overlappingReconnect"]["expectedDeliveredSeqs"],
            [e["seq"] for e in overlap["events"]],
        )
        self.assertEqual(expected, overlap["events"])

        full_dup = replay_run_connections(
            scenario["fullDuplicateReplayWithoutServerCursor"]["connections"],
            root_run_id=root_id,
        )
        self.assertEqual(
            scenario["fullDuplicateReplayWithoutServerCursor"]["expectedOutgoingLastEventIds"],
            full_dup["sentLastEventIds"],
        )
        self.assertEqual(expected, full_dup["events"])

    def test_space_signals_emit_no_id_and_synthesize_reconnected_on_drop(self):
        scenario = self.fixtures["spaceSignalsNoReplay"]
        for raw in scenario["connections"]:
            for frame in parse_sse_stream(raw):
                if frame["kind"] == "event":
                    self.assertIsNone(frame["id"], "WatchSignals frames carry no SSE id because signals do not replay")
        delivered = replay_signal_connections(scenario["connections"])
        self.assertEqual(scenario["expectedDeliveredKinds"], [item["kind"] for item in delivered])

    def test_authorization_and_error_matrix_completeness(self):
        cases = {entry["name"]: entry for entry in self.fixtures["authorizationAndErrors"]}
        required = {
            "owner_browser_cookie_private_run",
            "owner_native_bearer_private_run",
            "anonymous_rejected_401",
            "invalid_bearer_rejected_401_even_with_valid_cookie",
            "revoked_bearer_after_sign_out_rejected_401",
            "cross_space_user_on_owner_space_hidden_404",
            "cross_space_user_on_own_space_with_foreign_run_hidden_404",
            "same_space_member_on_private_thread_hidden_404",
            "same_space_member_on_shared_thread_allowed_200",
            "direct_delegated_child_run_rejected_404",
            "negative_query_cursor_rejected_400",
            "invalid_last_event_id_overrides_valid_query_and_fails_400",
            "space_signals_cross_space_hidden_404",
        }
        self.assertEqual(required, set(cases))


if __name__ == "__main__":
    unittest.main()
