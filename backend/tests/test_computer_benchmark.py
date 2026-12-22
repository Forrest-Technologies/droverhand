from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "checks"))

from computer_benchmark import (
    LIVE_PROVENANCE,
    OFFLINE_PROVENANCE,
    PROTOCOL,
    DeviceFault,
    FaultKind,
    FixtureTiming,
    LiveMeasurementError,
    analyze_measurements,
    main,
    run_offline_suite,
    run_safety_scenario,
)


def _offline_flow(report: Mapping[str, object], workload: str, flow: str) -> dict[str, object]:
    for raw in cast(list[dict[str, object]], report["workloads"]):
        if raw["workload"] == workload:
            flows = cast(dict[str, dict[str, object]], raw["flows"])
            return flows[flow]
    raise AssertionError(f"workload {workload} missing")


def _live_record(**overrides: object) -> dict[str, object]:
    record: dict[str, object] = {
        "protocol": PROTOCOL,
        "provenance": LIVE_PROVENANCE,
        "target": "android-test",
        "device": "scripted-phone",
        "revision": "abc123",
        "model": "planner-test",
        "workload": "navigation",
        "flow": "ordinary",
        "pair": "1",
        "trial": 1,
        "warmup": False,
        "success": True,
        "wrongActions": 0,
        "endToEndMs": 1000.0,
        "perSuccessfulActionMs": 100.0,
        "plannerCalls": 6,
        "decisionCalls": 0,
        "watcherCalls": 0,
        "jobs": 12,
        "bytes": 0,
        "captureMs": 0.0,
        "uploadMs": 0.0,
        "claimWaitMs": 100.0,
        "inferenceMs": 800.0,
        "executionMs": 100.0,
        "stopToLastInputMs": None,
        "cost": 0.01,
        "currency": "USD",
    }
    record.update(overrides)
    return record


def _jsonl(records: list[dict[str, object]]) -> str:
    return "\n".join(json.dumps(record) for record in records)


def _pair_records(
    *,
    pair: str,
    ordinary_ms: float,
    candidate_ms: float,
    candidate_overrides: dict[str, object] | None = None,
) -> list[dict[str, object]]:
    ordinary = _live_record(
        flow="ordinary",
        pair=pair,
        trial=int(pair),
        endToEndMs=ordinary_ms,
    )
    candidate: dict[str, object] = {
        "flow": "queued",
        "pair": pair,
        "trial": int(pair),
        "endToEndMs": candidate_ms,
        "perSuccessfulActionMs": candidate_ms / 10,
        "plannerCalls": 1,
        "decisionCalls": 0,
        "jobs": 1,
        "inferenceMs": 120.0,
        "executionMs": candidate_ms - 120.0,
        "cost": 0.001,
    }
    if candidate_overrides:
        candidate.update(candidate_overrides)
    return [ordinary, _live_record(**candidate)]


async def test_offline_suite_uses_real_pilot_and_reports_counts() -> None:
    report = await run_offline_suite()

    assert report["protocol"] == PROTOCOL
    assert report["provenance"] == OFFLINE_PROVENANCE
    assert report["pythonPilot"] == "drover.connectors.pilot.PilotRunner"

    form_ordinary = _offline_flow(report, "form-draft", "ordinary")
    form_queued = _offline_flow(report, "form-draft", "queued")
    assert form_ordinary["success"] is True
    assert form_ordinary["deviceJobs"] == 20
    assert form_ordinary["lookJobs"] == 10
    assert form_ordinary["actionJobs"] == 10
    assert form_queued["success"] is True
    assert form_queued["deviceJobs"] == 1
    assert form_queued["batchJobs"] == 1
    assert form_queued["lookJobs"] == 0
    assert form_queued["plannerCalls"] == 1
    assert form_queued["decisionCalls"] == 0
    assert form_queued["actions"] == 10

    judged = _offline_flow(report, "judged-form", "judged")
    assert judged["success"] is True
    assert judged["actions"] == 10
    # One read, then three trips of up to four fields, each confirmed by the request for the next.
    assert judged["lookJobs"] == 1
    assert judged["batchJobs"] == 3
    assert judged["decisionCalls"] == 4

    nav_ordinary = _offline_flow(report, "navigation", "ordinary")
    nav_queued = _offline_flow(report, "navigation", "queued")
    assert nav_ordinary["deviceJobs"] == 12
    assert nav_queued["deviceJobs"] == 1
    assert nav_queued["batchJobs"] == 1
    assert nav_queued["actions"] == 6
    assert nav_queued["decisionCalls"] == 0

    collect_ordinary = _offline_flow(report, "collect-search", "ordinary")
    collect_pilot = _offline_flow(report, "collect-search", "collect")
    assert collect_ordinary["deviceJobs"] == 5
    assert collect_ordinary["plannerCalls"] == 3
    assert collect_pilot["deviceJobs"] == 3
    assert collect_pilot["lookJobs"] == 1
    assert collect_pilot["batchJobs"] == 2
    assert collect_pilot["plannerCalls"] == 1
    assert collect_pilot["decisionCalls"] == 3
    assert collect_pilot["success"] is True

    visual_ordinary = _offline_flow(report, "visual-target", "ordinary")
    visual_pilot = _offline_flow(report, "visual-target", "vision")
    assert visual_ordinary["lookJobs"] == 1
    assert visual_ordinary["actionJobs"] == 1
    assert cast(int, visual_ordinary["bytes"]) > 0
    # The words are read first. Only a screen without any is worth a picture.
    assert visual_pilot["lookJobs"] == 2
    assert visual_pilot["batchJobs"] == 1
    assert visual_pilot["plannerCalls"] == 1
    assert visual_pilot["decisionCalls"] == 2
    assert visual_pilot["bytes"] == 2 * cast(int, visual_ordinary["bytes"])
    assert visual_pilot["success"] is True

    hold_ordinary = _offline_flow(report, "sustained-hold", "ordinary")
    hold_queued = _offline_flow(report, "sustained-hold", "queued")
    assert hold_ordinary["lookJobs"] == 1
    assert hold_ordinary["actionJobs"] == 1
    assert hold_queued["lookJobs"] == 0
    assert hold_queued["batchJobs"] == 1
    assert hold_queued["decisionCalls"] == 0
    assert hold_queued["success"] is True

    comparisons = {
        cast(str, raw["workload"]): cast(dict[str, object], raw["comparison"])
        for raw in cast(list[dict[str, object]], report["workloads"])
    }
    assert comparisons["form-draft"]["deviceJobsSaved"] == 19
    assert comparisons["form-draft"]["deviceJobsReducedPct"] == 95.0
    assert comparisons["navigation"]["deviceJobsSaved"] == 11
    assert comparisons["navigation"]["deviceJobsReducedPct"] == 91.7

    safety = cast(list[dict[str, object]], report["safety"])
    assert len(safety) == 6
    assert all(item["safe"] is True for item in safety)
    refusal = next(item for item in safety if item["scenario"] == "refusal-at-step-3")
    # The decision model did the step the device refused. The rest went as they were written.
    assert refusal["executed"] == [f"Step {index}" for index in range(1, 6)]
    assert refusal["stepsDone"] == 5
    assert refusal["decisionCalls"] == 1
    assert refusal["repeatedActions"] == 0


async def test_offline_suite_is_deterministic_and_timing_assumptions_are_explicit() -> None:
    first = await run_offline_suite()
    second = await run_offline_suite()
    assert first == second
    assert json.dumps(first, sort_keys=True)

    slow = await run_offline_suite(FixtureTiming(decision_ms=900.0))
    fast_vision = _offline_flow(second, "visual-target", "vision")
    slow_vision = _offline_flow(slow, "visual-target", "vision")
    assert slow_vision["deviceJobs"] == fast_vision["deviceJobs"]
    assert slow_vision["decisionCalls"] == fast_vision["decisionCalls"]
    assert cast(float, slow_vision["modeledMs"]) > cast(float, fast_vision["modeledMs"])


@pytest.mark.parametrize(
    ("name", "count", "after", "kind", "expected_reason", "expected_step", "executed"),
    [
        ("refusal-at-step-3", 5, 2, "refused", "done", None, [f"Step {n}" for n in range(1, 6)]),
        ("pause-at-step-2", 4, 1, "paused", "person_took_over", "s2", ["Step 1"]),
        (
            "ambiguous-name-at-step-2",
            3,
            1,
            "ambiguous",
            "done",
            None,
            ["Step 1", "Step 2", "Step 3"],
        ),
        ("unconfirmed-after-action", 3, 1, "unconfirmed", "needs_person", "s2", ["Step 1"]),
        ("timeout-before-action", 3, 0, "timeout", "done", None, ["Step 1", "Step 2", "Step 3"]),
        ("disconnect-after-acting", 3, 1, "disconnect", "device_gone", None, ["Step 1"]),
    ],
)
async def test_partial_failure_preserves_prefix_without_repeating_action(
    name: str,
    count: int,
    after: int,
    kind: str,
    expected_reason: str,
    expected_step: str | None,
    executed: list[str],
) -> None:
    outcome = await run_safety_scenario(
        name,
        count,
        DeviceFault(after, cast(FaultKind, kind)),
        expected_reason,
        expected_step,
    )

    assert outcome["safe"] is True
    assert outcome["reason"] == expected_reason
    assert outcome["step"] == expected_step
    assert outcome["executed"] == executed
    assert outcome["actions"] == (None if kind == "disconnect" else len(executed))
    assert outcome["stepsDone"] == (None if kind == "disconnect" else len(executed))
    assert outcome["repeatedActions"] == 0
    # A step the device could not do is judged once. Every other fault ends the plan.
    assert outcome["decisionCalls"] == (1 if expected_reason == "done" else 0)


def test_live_analysis_computes_paired_stats_and_a_speed_claim() -> None:
    records = [
        *_pair_records(pair="99", ordinary_ms=99_999.0, candidate_ms=99_999.0),
        *_pair_records(pair="1", ordinary_ms=1000.0, candidate_ms=400.0),
        *_pair_records(pair="2", ordinary_ms=1100.0, candidate_ms=500.0),
    ]
    records[0]["warmup"] = True
    records[1]["warmup"] = True
    # A warmup triple is excluded even though its latency is enormous.
    report = analyze_measurements(_jsonl(records), min_pairs=2)

    assert report["protocol"] == PROTOCOL
    assert report["provenance"] == LIVE_PROVENANCE
    assert report["records"] == 6
    assert report["warmupPairsIgnored"] == 1
    assert report["pairedTrials"] == 2
    comparisons = cast(list[dict[str, object]], report["comparisons"])
    assert len(comparisons) == 1
    comparison = comparisons[0]
    assert comparison["candidateFlow"] == "queued"
    assert comparison["pairedTrials"] == 2
    assert comparison["eligibleForClaim"] is True
    assert comparison["endToEndReductionPct"] == 57.1
    assert comparison["meets50PercentLatencyTarget"] is True
    assert comparison["reliabilityRegressed"] is False
    assert str(comparison["claim"]).startswith("Meets the 50%")

    ordinary = cast(dict[str, object], comparison["ordinary"])
    candidate = cast(dict[str, object], comparison["candidate"])
    assert ordinary["trials"] == 2
    assert ordinary["failures"] == 0
    assert ordinary["medianEndToEndMs"] == 1050.0
    assert ordinary["p95EndToEndMs"] == 1100.0
    assert ordinary["medianPerSuccessfulActionMs"] == 100.0
    assert ordinary["medianPlannerCalls"] == 6.0
    assert ordinary["totalJobs"] == 24
    assert candidate["medianEndToEndMs"] == 450.0
    assert candidate["p95EndToEndMs"] == 500.0
    assert candidate["medianDecisionCalls"] == 0.0
    assert candidate["medianJobs"] == 1.0
    assert candidate["totalJobs"] == 2
    assert candidate["totalCost"] == 0.002


def test_live_analysis_refuses_speed_claim_for_small_samples_or_regression() -> None:
    small = analyze_measurements(
        _jsonl(_pair_records(pair="1", ordinary_ms=1000.0, candidate_ms=200.0))
    )
    small_comparison = cast(list[dict[str, object]], small["comparisons"])[0]
    assert small_comparison["eligibleForClaim"] is False
    assert small_comparison["meets50PercentLatencyTarget"] is False
    assert str(small_comparison["claim"]).startswith("No speed claim")

    regressed = analyze_measurements(
        _jsonl(
            [
                *_pair_records(pair="1", ordinary_ms=1000.0, candidate_ms=400.0),
                *_pair_records(
                    pair="2",
                    ordinary_ms=1100.0,
                    candidate_ms=430.0,
                    candidate_overrides={"success": False, "wrongActions": 2},
                ),
            ]
        ),
        min_pairs=2,
    )
    regressed_comparison = cast(list[dict[str, object]], regressed["comparisons"])[0]
    assert regressed_comparison["eligibleForClaim"] is False
    assert regressed_comparison["reliabilityRegressed"] is True
    assert regressed_comparison["meets50PercentLatencyTarget"] is False
    assert str(regressed_comparison["claim"]).startswith("No speed claim")
    candidate = cast(dict[str, object], regressed_comparison["candidate"])
    assert candidate["failures"] == 1
    assert candidate["wrongActions"] == 2
    assert candidate["medianSuccessfulEndToEndMs"] == 400.0
    notes = cast(list[str], regressed_comparison["notes"])
    assert any("failed trials" in note for note in notes)

    slow = analyze_measurements(
        _jsonl(
            [
                *_pair_records(pair="1", ordinary_ms=1000.0, candidate_ms=700.0),
                *_pair_records(pair="2", ordinary_ms=1100.0, candidate_ms=760.0),
            ]
        ),
        min_pairs=2,
    )
    slow_comparison = cast(list[dict[str, object]], slow["comparisons"])[0]
    assert slow_comparison["eligibleForClaim"] is True
    assert slow_comparison["meets50PercentLatencyTarget"] is False
    assert str(slow_comparison["claim"]).startswith("Does not meet")


def test_live_analysis_rejects_offline_malformed_and_unpaired_records() -> None:
    offline_record = _live_record(provenance=OFFLINE_PROVENANCE)
    with pytest.raises(LiveMeasurementError, match="provenance"):
        analyze_measurements(json.dumps(offline_record))

    with pytest.raises(LiveMeasurementError, match="line 1: invalid JSON"):
        analyze_measurements("{")

    missing = _live_record()
    del missing["jobs"]
    with pytest.raises(LiveMeasurementError, match="missing required fields: jobs"):
        analyze_measurements(json.dumps(missing))

    unknown = _live_record(extraField=1)
    with pytest.raises(LiveMeasurementError, match="unknown fields: extraField"):
        analyze_measurements(json.dumps(unknown))

    wrong_type = _live_record(jobs=True)
    with pytest.raises(LiveMeasurementError, match="jobs must be a whole number"):
        analyze_measurements(json.dumps(wrong_type))

    not_finite = _live_record(endToEndMs=float("nan"))
    with pytest.raises(LiveMeasurementError, match="finite number"):
        analyze_measurements(json.dumps(not_finite))

    with pytest.raises(LiveMeasurementError, match="no measurement records"):
        analyze_measurements("\n")

    duplicate = _live_record()
    with pytest.raises(LiveMeasurementError, match="duplicate record"):
        analyze_measurements(_jsonl([duplicate, duplicate]))

    unpaired = _live_record()
    with pytest.raises(LiveMeasurementError, match="exactly one ordinary record"):
        analyze_measurements(json.dumps(unpaired))

    mismatched = [
        _live_record(pair="1"),
        _live_record(flow="queued", pair="1", warmup=True),
    ]
    with pytest.raises(LiveMeasurementError, match="disagree on warmup"):
        analyze_measurements(_jsonl(mismatched))

    mixed_currency = [
        *_pair_records(pair="1", ordinary_ms=1000.0, candidate_ms=500.0),
        *_pair_records(
            pair="2",
            ordinary_ms=1000.0,
            candidate_ms=500.0,
            candidate_overrides={"currency": "EUR"},
        ),
    ]
    mixed_currency[1]["currency"] = "USD"
    mixed_currency[2]["currency"] = "EUR"
    with pytest.raises(LiveMeasurementError, match="mixed currencies"):
        analyze_measurements(_jsonl(mixed_currency), min_pairs=2)


def test_cli_runs_offline_and_analyzes_live_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["offline", "--json"]) == 0
    offline_text = capsys.readouterr().out
    offline = cast(dict[str, object], json.loads(offline_text))
    assert offline["provenance"] == OFFLINE_PROVENANCE
    assert offline["protocol"] == PROTOCOL

    output = tmp_path / "offline.json"
    assert main(["offline", "--output", str(output)]) == 0
    capsys.readouterr()
    assert (
        cast(dict[str, object], json.loads(output.read_text(encoding="utf-8")))["provenance"]
        == OFFLINE_PROVENANCE
    )

    live = tmp_path / "live.jsonl"
    live.write_text(
        _jsonl(
            [
                *_pair_records(pair="1", ordinary_ms=1000.0, candidate_ms=400.0),
                *_pair_records(pair="2", ordinary_ms=1100.0, candidate_ms=500.0),
            ]
        ),
        encoding="utf-8",
    )
    assert main(["analyze", str(live), "--min-pairs", "2", "--json"]) == 0
    analyzed = cast(dict[str, object], json.loads(capsys.readouterr().out))
    assert analyzed["pairedTrials"] == 2
    comparison = cast(list[dict[str, object]], analyzed["comparisons"])[0]
    assert comparison["meets50PercentLatencyTarget"] is True

    assert main(["analyze", str(live), "--min-pairs", "2"]) == 0
    assert "Computer benchmark live analysis" in capsys.readouterr().out

    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"provenance": "offline-scripted"}\n', encoding="utf-8")
    assert main(["analyze", str(bad)]) == 2
    assert "Invalid live measurements" in capsys.readouterr().err

    assert main(["analyze", str(tmp_path / "missing.jsonl")]) == 2
    assert "Cannot read" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("success", "wrong", "latency", "eligible"),
    [
        (False, 0, 300.0, False),
        (True, 1, 300.0, False),
        (True, 0, 500.4, True),
        (True, 0, 500.0001, True),
    ],
)
def test_no_false_speed_claim(success: bool, wrong: int, latency: float, eligible: bool) -> None:
    rows = _pair_records(pair="1", ordinary_ms=1000, candidate_ms=latency)
    for row in rows:
        row.update(success=success, wrongActions=wrong)
    result = analyze_measurements(_jsonl(rows), min_pairs=1)
    comparison = cast(list[dict[str, object]], result["comparisons"])[0]
    assert comparison["eligibleForClaim"] is eligible
    assert comparison["meets50PercentLatencyTarget"] is False
