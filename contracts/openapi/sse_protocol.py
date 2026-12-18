"""Reference Server-Sent Events wire framing, cursor resolution, and client replay deduplication for v1 streams."""
import json
from pathlib import Path
import re

SSE_DIR = Path(__file__).with_name("sse")
FIXTURES_PATH = SSE_DIR / "fixtures.json"
TERMINAL_RUN_EVENTS = frozenset({"run.completed", "run.failed", "run.cancelled"})
DIGITS_ONLY_RE = re.compile(r"^[0-9]+\Z")
SIGNED_INT_RE = re.compile(r"^-?[0-9]+\Z")
CURSOR_PROBLEM_TITLE = "The cursor must be a sequence number of zero or more."


def format_run_event_frame(stored):
    seq = stored["seq"]
    event_type = stored["type"]
    payload = json.dumps(stored, ensure_ascii=False, separators=(",", ":"))
    return f"id: {seq}\nevent: {event_type}\ndata: {payload}\n\n"


def format_signal_frame(signal):
    kind = signal["kind"]
    payload = json.dumps(signal, ensure_ascii=False, separators=(",", ":"))
    return f"event: {kind}\ndata: {payload}\n\n"


def format_heartbeat():
    return ": keep-alive\n\n"


def parse_sse_stream(raw_text):
    """Parse raw text/event-stream wire text into comment and event frames. Incomplete trailing frames are dropped."""
    frames = []
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    event_id = None
    event_type = "message"
    data_lines = []
    has_fields = False

    for line in normalized.split("\n"):
        if line == "":
            if has_fields:
                if data_lines:
                    frames.append({
                        "kind": "event",
                        "id": event_id,
                        "event": event_type,
                        "data": "\n".join(data_lines),
                    })
                event_id = None
                event_type = "message"
                data_lines = []
                has_fields = False
            continue

        if line.startswith(":"):
            comment = line[1:]
            if comment.startswith(" "):
                comment = comment[1:]
            frames.append({"kind": "comment", "comment": comment})
            continue

        if ":" in line:
            field, value = line.split(":", 1)
            if value.startswith(" "):
                value = value[1:]
        else:
            field, value = line, ""

        if field == "id":
            if "\x00" not in value:
                event_id = value
                has_fields = True
        elif field == "event":
            event_type = value
            has_fields = True
        elif field == "data":
            data_lines.append(value)
            has_fields = True
        elif field == "retry":
            has_fields = True

    return frames


def resolve_server_cursor(query_after=None, last_event_id=None):
    """Mirror RunStreamEndpoints.ReadCursor: Last-Event-ID header wins over ?after= query when present."""
    if last_event_id is not None:
        if isinstance(last_event_id, str) and DIGITS_ONLY_RE.match(last_event_id):
            return int(last_event_id)
        return None
    if query_after is None:
        return 0
    if isinstance(query_after, int):
        return query_after if query_after >= 0 else None
    if isinstance(query_after, str) and SIGNED_INT_RE.match(query_after):
        parsed = int(query_after)
        return parsed if parsed >= 0 else None
    return None


def replay_run_connections(raw_streams, root_run_id, initial_after=0, run_summary=None):
    """Simulate RunEventReader over one or more SSE connections: track Last-Event-ID, drop seq <= last, stop on root terminal."""
    last = initial_after
    sent_last_event_ids = []
    delivered = []

    for raw in raw_streams:
        sent_last_event_ids.append(str(last))
        ended = False
        for frame in parse_sse_stream(raw):
            if frame["kind"] != "event":
                continue
            stored = json.loads(frame["data"])
            if stored["seq"] <= last:
                continue
            last = stored["seq"]
            delivered.append(stored)
            if stored["runId"] == root_run_id and stored["type"] in TERMINAL_RUN_EVENTS:
                ended = True
        if ended:
            break
        if (
            run_summary is not None
            and run_summary.get("status") in ("completed", "failed", "cancelled")
            and run_summary.get("lastEventSeq", 0) <= last
        ):
            break

    return {
        "sentLastEventIds": sent_last_event_ids,
        "lastSeq": last,
        "events": delivered,
    }


def replay_signal_connections(raw_streams):
    """Simulate SignalReader over dropped SSE connections: never send Last-Event-ID and emit synthetic reconnected."""
    delivered = []
    for index, raw in enumerate(raw_streams):
        for frame in parse_sse_stream(raw):
            if frame["kind"] != "event":
                continue
            delivered.append(json.loads(frame["data"]))
        if index + 1 < len(raw_streams):
            delivered.append({"kind": "reconnected", "threadId": None, "runId": None, "messageId": None})
    return delivered
