"""Read bounded, explicitly provisional live snapshots for the dashboard.

The producer and the host are separate; an operator must arrange transport of
the target status and a recent recording sample. Nothing here opens a network
connection, writes a recording, or promotes a live sample to final evidence.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from collections import deque
from pathlib import Path

from .deadlines import DeadlineError, load_deadlines, measure
from .recording import Event, Recording, label_paths
from .results import ResultFormatError

MAX_STATUS_BYTES = 64 * 1024
MAX_SPEC_BYTES = 64 * 1024
MAX_HEADER_BYTES = 64 * 1024
MAX_SAMPLE_BYTES = 1024 * 1024
MAX_EVENTS = 12_000
MAX_DEADLINES = 8
MAX_COMPONENTS = 64
MAX_CHART_POINTS = 300
HISTOGRAM_FRACTIONS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
STALE_SECONDS = 10.0
SESSION = re.compile(r"[A-Za-z0-9_]{1,16}\Z")
KINDS = {"send", "send_done", "receive", "reply", "pulse", "mark", "open", "name_open", "attach", "detach"}


def _pairs(items):
    out = {}
    for key, value in items:
        if key in out:
            raise ValueError(f"duplicate JSON key: {key}")
        out[key] = value
    return out


def _constant(value):
    raise ValueError(f"non-finite JSON value: {value}")


def _json(raw: bytes):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant)


def _local(root: Path, name: str) -> Path:
    path = root / name
    if path.is_symlink() or path.resolve().parent != root.resolve():
        raise ValueError(f"{name}: invalid local file")
    return path


def _small_json(root: Path, name: str):
    path = _local(root, name)
    if not path.is_file():
        raise FileNotFoundError(name)
    with path.open("rb") as stream:
        data = stream.read(MAX_STATUS_BYTES + 1)
    if len(data) > MAX_STATUS_BYTES:
        raise ValueError(f"{name}: status exceeds the size limit")
    value = _json(data)
    if not isinstance(value, dict):
        raise ValueError(f"{name}: expected a JSON object")
    return value


def _integer(value, name, *, nullable=False):
    if nullable and value is None:
        return None
    if type(value) is not int or not 0 <= value <= (1 << 63) - 1:
        raise ValueError(f"invalid {name}")
    return value


def _status(data):
    if data.get("kind") != "recording-live-status" or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("unsupported recording live-status format")
    if data.get("provisional") is not True or data.get("state") not in ("recording", "stopped"):
        raise ValueError("invalid recording status")
    session, source, label = data.get("session"), data.get("source"), data.get("label")
    if not isinstance(session, str) or not SESSION.fullmatch(session):
        raise ValueError("live status requires a valid session identifier")
    if not isinstance(source, str) or not 1 <= len(source) <= 64:
        raise ValueError("invalid source")
    if not isinstance(label, str) or not 1 <= len(label) <= 256:
        raise ValueError("invalid recording label")
    for field in ("started_at", "updated_at", "sequence", "events"):
        _integer(data.get(field), field)
    for field in ("dropped", "queued"):
        _integer(data.get(field), field, nullable=True)
    if data.get("coverage") not in ("discovery", "expected"):
        raise ValueError("invalid component coverage")
    if type(data.get("discovery_incomplete")) is not bool or type(data.get("output_error")) is not bool:
        raise ValueError("invalid recording-health flags")
    components = data.get("components")
    if not isinstance(components, list) or len(components) > MAX_COMPONENTS:
        raise ValueError("invalid component list")
    seen = set()
    for component in components:
        if not isinstance(component, dict) or not isinstance(component.get("name"), str) or not 1 <= len(component["name"]) <= 63:
            raise ValueError("invalid component name")
        if component["name"] in seen:
            raise ValueError("duplicate component name")
        seen.add(component["name"])
        _integer(component.get("events"), "component events")
        _integer(component.get("dropped"), "component dropped", nullable=True)
        _integer(component.get("queued"), "component queued", nullable=True)
        if type(component.get("opened")) is not bool:
            raise ValueError("invalid component state")
    return data


def _relay(data):
    if data.get("kind") != "recording-live-relay" or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("unsupported live relay format")
    if data.get("state") not in ("connected", "finished", "error"):
        raise ValueError("invalid relay state")
    _integer(data.get("updated_at"), "relay update time")
    if type(data.get("tail_truncated")) is not bool:
        raise ValueError("invalid relay coverage")
    if data.get("session") is not None and (not isinstance(data["session"], str) or not SESSION.fullmatch(data["session"])):
        raise ValueError("invalid relay session")
    if not isinstance(data.get("detail"), str) or len(data["detail"]) > 1000:
        raise ValueError("invalid relay detail")
    return data


def _event(obj, max_capture):
    if not isinstance(obj, dict):
        raise ValueError("sample event is not an object")
    fields = ("seq", "t", "pid", "tid", "id", "st", "len", "full")
    if any(type(obj.get(k)) is not int for k in fields):
        raise ValueError("sample event has invalid integer fields")
    if any(not 0 <= obj[k] <= (1 << 64) - 1 for k in ("seq", "t", "pid", "tid")):
        raise ValueError("sample event has a negative identity")
    if any(not -(1 << 63) <= obj[k] <= (1 << 63) - 1 for k in ("id", "st", "full", "len")):
        raise ValueError("sample event integer exceeds its limit")
    if not isinstance(obj.get("c"), str) or not 1 <= len(obj["c"]) <= 63 or obj.get("k") not in KINDS:
        raise ValueError("sample event has an invalid component or kind")
    encoded = obj.get("p")
    if not isinstance(encoded, str) or len(encoded) > 2048:
        raise ValueError("sample event payload exceeds its limit")
    payload = bytes.fromhex(encoded)
    if len(payload) != obj["len"] or not 0 <= obj["len"] <= max_capture or obj["full"] < obj["len"]:
        raise ValueError("sample event has inconsistent payload lengths")
    priority, policy = obj.get("priority", -1), obj.get("policy", -1)
    if type(priority) is not int or not -1 <= priority <= 255 or type(policy) is not int or not -1 <= policy <= 2147483647:
        raise ValueError("sample event has invalid scheduling fields")
    return Event(component=obj["c"], seq=obj["seq"], t=obj["t"], pid=obj["pid"], tid=obj["tid"],
                 kind=obj["k"], id=obj["id"], status=obj["st"], length=obj["len"],
                 full_length=obj["full"], payload=payload,
                 sender_priority=priority if priority >= 0 else None,
                 sender_policy=policy if policy >= 0 else None)


def _sample(root: Path, status: dict) -> tuple[Recording, bool, bool]:
    path = _local(root, "live-recording.dlr")
    if not path.is_file():
        raise FileNotFoundError("live-recording.dlr")
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        stream.seek(0)
        header = stream.readline(MAX_HEADER_BYTES + 1)
        if not header.endswith(b"\n") or len(header) > MAX_HEADER_BYTES:
            raise ValueError("recording metadata is incomplete or oversized")
        obj = _json(header)
        meta = obj.get("meta") if isinstance(obj, dict) and set(obj) == {"meta"} else None
        if (not isinstance(meta, dict) or meta.get("kind") != "recording"
                or type(meta.get("version", 1)) is not int or meta.get("version", 1) not in (1, 2)):
            raise ValueError("invalid recording metadata")
        cps = meta.get("cycles_per_sec")
        if type(cps) not in (int, float) or not 1 <= cps <= 1e15 or not math.isfinite(cps):
            raise ValueError("invalid recording clock")
        if (meta.get("session") != status["session"] or meta.get("source") != status["source"]
                or meta.get("label") != status["label"]):
            raise ValueError("recording sample does not match the live session")
        body_start = stream.tell()
        start = max(body_start, size - MAX_SAMPLE_BYTES)
        if start > body_start:
            stream.seek(start - 1)
            if stream.read(1) != b"\n":
                if len(stream.readline(MAX_HEADER_BYTES + 1)) > MAX_HEADER_BYTES:
                    raise ValueError("recording sample contains an oversized line")
        else:
            stream.seek(start)
        data = stream.read(max(0, size - stream.tell()))
    if not data.endswith(b"\n"):
        data = data.rsplit(b"\n", 1)[0] + b"\n" if b"\n" in data else b""
    events = deque(maxlen=MAX_EVENTS)
    event_count = 0
    summary_seen = False
    for raw in data.splitlines():
        if not raw:
            continue
        if len(raw) > MAX_HEADER_BYTES:
            raise ValueError("recording sample contains an oversized line")
        value = _json(raw)
        if isinstance(value, dict) and "summary" in value:
            if summary_seen or set(value) != {"summary"} or not isinstance(value["summary"], dict):
                raise ValueError("invalid or duplicate recording summary")
            summary_seen = True
            continue
        if summary_seen:
            raise ValueError("event after recording summary")
        events.append(_event(value, 48 if meta.get("version", 1) == 1 else 1024))
        event_count += 1
    events = list(events)
    label_paths(events)
    return Recording(path=path, meta=meta, events=events), start > body_start, event_count > MAX_EVENTS


def _percentile(values, fraction):
    values = sorted(values)
    position = (len(values) - 1) * fraction
    low = int(position)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (position - low)


def _chart_points(trials, origin, cps):
    """Observed start times relative to the sample origin, with bounded output.

    Keep a measured maximum in each consecutive group when the response list
    is large. The plotted points are representatives, not a miss count.
    """
    points = [{"t_us": (trial["t_signal"] - origin) * 1e6 / cps,
               "response_us": (trial["t_arrive"] - trial["t_signal"]) * 1e6 / cps,
               "late": trial["miss"]} for trial in trials]
    points.sort(key=lambda point: point["t_us"])
    if len(points) <= MAX_CHART_POINTS:
        return points, "all"
    buckets = [None] * MAX_CHART_POINTS
    for i, point in enumerate(points):
        index = i * MAX_CHART_POINTS // len(points)
        previous = buckets[index]
        if previous is None or point["response_us"] > previous["response_us"]:
            buckets[index] = point
    return buckets, "bucket_max"


def _histogram(values, budget):
    """Partition all matched responses into inclusive budget-relative buckets.

    The first interval includes zero; each other interval excludes its lower
    edge and includes its upper edge. The final interval is above 200%.
    Multiplying the validated budget by the fraction avoids ratio overflow.
    """
    counts = [0] * (len(HISTOGRAM_FRACTIONS) + 1)
    thresholds = [budget * fraction for fraction in HISTOGRAM_FRACTIONS]
    for value in values:
        for index, upper in enumerate(thresholds):
            if value <= upper:
                counts[index] += 1
                break
        else:
            counts[-1] += 1
    return {"basis": "deadline_fraction", "total": len(values),
            "buckets": [{"upper_fraction": upper, "count": count}
                        for upper, count in zip((*HISTOGRAM_FRACTIONS, None), counts)]}


def _pairing_safety(deadline, recording, status, relay, relay_problem, bytes_truncated, events_truncated):
    """Check what the sampled recording can safely pair, never asserting completeness.

    Sequence numbers are ring-local and the recorder drains each ring in
    sequence order. A missing prefix can mispair FIFO/ID starts to later ends.
    Thread-scoped call pairs survive a clean prefix cutoff, but not a hole.
    """
    if relay_problem:
        return relay_problem, None
    if status["output_error"]:
        return "Recorder output error prevents safe pairing.", None
    if status["discovery_incomplete"]:
        return "Recorder discovery is incomplete; safe pairing cannot be established.", None
    if status["dropped"] is None:
        return "Event loss is unknown; safe pairing cannot be established.", None
    if status["dropped"] != 0:
        return "Event loss was observed; safe pairing cannot be established.", None
    relevant = {deadline.start.component, deadline.end.component}
    components = {component["name"]: component for component in status["components"]}
    for name in sorted(relevant):
        component = components.get(name)
        if component is None:
            return f"Relevant component {name} is absent from recorder status.", None
        if not component["opened"]:
            return f"Relevant component {name} is not open in recorder status.", None
        if component["dropped"] is None:
            return f"Event loss for component {name} is unknown.", None
        if component["dropped"] != 0:
            return f"Event loss was observed for component {name}.", None
    cutoff = bytes_truncated or events_truncated or bool(relay and relay["tail_truncated"])
    if cutoff and deadline.pair in ("order", "id"):
        return "Sample is truncated; earlier events may change order or ID pairing.", None
    sequences = {name: [] for name in relevant}
    for event in recording.events:
        if event.component in sequences:
            sequences[event.component].append(event.seq)
    missing_prefix = False
    for name, seqs in sequences.items():
        if seqs and seqs[0] != 0:
            missing_prefix = True
            if deadline.pair in ("order", "id"):
                return f"Sample sequence for component {name} starts after zero; earlier events may be missing.", None
        if any(current != previous + 1 for previous, current in zip(seqs, seqs[1:])):
            return f"Sample sequence for component {name} has a gap or duplicate.", None
    if deadline.pair == "call" and (cutoff or missing_prefix):
        return None, ("Sample is truncated or starts after the component's first event. "
                      "Only retained, thread-matched calls are shown; earlier calls are unknown.")
    return None, None


def _analytics(root: Path, status: dict, relay: dict | None, relay_problem: str | None):
    path = _local(root, "live-deadlines.toml")
    if not path.is_file():
        return [], "No live deadline configuration supplied."
    if path.stat().st_size > MAX_SPEC_BYTES:
        raise ValueError("live deadline configuration exceeds the size limit")
    deadlines = load_deadlines(path)
    if len(deadlines) > MAX_DEADLINES:
        raise ValueError("too many live deadlines")
    recording, bytes_truncated, events_truncated = _sample(root, status)
    cps = float(recording.meta["cycles_per_sec"])
    timestamps = [event.t for event in recording.events]
    origin = min(timestamps) if timestamps else 0
    sample_span = (max(timestamps) - origin) * 1e6 / cps if timestamps else None
    output = []
    for deadline in deadlines:
        row = {"name": deadline.name, "budget_us": deadline.budget_us, "responses": None, "misses": None,
               "p50_us": None, "p99_us": None, "unanswered": None, "in_flight": None, "error": None,
               "points": [], "points_total": None, "points_mode": None, "p99_caution": None,
               "pairing_caution": None, "histogram": None,
               "sample_events": len(recording.events), "sample_span_us": sample_span,
               "sample_bytes_truncated": bytes_truncated, "sample_event_limit_truncated": events_truncated}
        try:
            problem, caution = _pairing_safety(deadline, recording, status, relay, relay_problem,
                                               bytes_truncated, events_truncated)
            if problem:
                raise ValueError(problem)
            row["pairing_caution"] = caution
            for matcher in (deadline.start, deadline.end):
                if matcher.path is not None:
                    raise ValueError("device-path history may be outside the live sample")
                if matcher.type is not None or matcher.io is not None:
                    if any(e.component == matcher.component and e.kind == matcher.event
                           and e.full_length >= 2 and len(e.payload) < 2 for e in recording.events):
                        raise ValueError("sample payload is too short to identify events")
            result = measure(recording, deadline)
            if result.unreadable_ids:
                raise ValueError("sample payload is too short to read matching IDs")
            # Subtract integer clock ticks before conversion: a large absolute
            # target uptime must not erase sub-microsecond response precision.
            values = [(trial["t_arrive"] - trial["t_signal"]) * 1e6 / cps for trial in result.trials]
            points, points_mode = _chart_points(result.trials, origin, cps)
            row.update(responses=len(values), misses=result.misses, points=points,
                       points_total=len(values), points_mode=points_mode,
                       histogram=_histogram(values, deadline.budget_us))
            if values:
                row.update(p50_us=_percentile(values, 0.50), p99_us=_percentile(values, 0.99))
                if len(values) < 1000:
                    row["p99_caution"] = (f"Only {len(values)} matched responses in this sample; "
                                           "p99 is sensitive to small samples and is not a worst-case bound.")
        except (DeadlineError, ValueError, TypeError, KeyError, OverflowError) as exc:
            row["error"] = str(exc)
        output.append(row)
    return output, None


def _base():
    return {"state": "idle", "provisional": True, "elapsed_seconds": None, "events": None,
            "responses": None, "misses": None, "dropped": None, "queued": None,
            "updated_at": None, "error": None, "analytics_error": None,
            "coverage": "Deadline analytics cover only the most recent bounded sample; totals may change. Status and sample may reflect different instants.",
            "loss_state": "unknown", "deadlines": [], "final_result_available": False}


class LiveMonitor:
    """Bounded live reader; stale detection uses host monotonic observation time."""
    def __init__(self, root: Path, *, clock=time.monotonic):
        self.root = Path(root)
        self.clock = clock
        self.lock = threading.Lock()
        self.token = None
        self.last_change = None
        self.seen_advance = False

    def read(self):
        with self.lock:
            result = _base()
            try:
                status = _status(_small_json(self.root, "live-status.json"))
            except FileNotFoundError:
                self.token = None
                self.last_change = None
                self.seen_advance = False
                try:
                    relay = _relay(_small_json(self.root, "live-relay.json"))
                    if relay.get("state") == "error":
                        result.update(state="error", error=str(relay.get("detail") or "Live relay failed.")[:300])
                except FileNotFoundError:
                    pass
                except (OSError, ValueError, TypeError, UnicodeError, RecursionError) as exc:
                    result.update(state="error", error=f"Invalid relay status: {exc}")
                return result
            except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError) as exc:
                result.update(state="error", error=f"Invalid live status: {exc}")
                return result
            now = self.clock()
            token = (status["session"], status["sequence"])
            if self.token is None or token[0] != self.token[0]:
                self.token, self.last_change, self.seen_advance = token, now, False
            elif token[1] < self.token[1]:
                result.update(state="error", error="Live status sequence moved backwards for this session.")
                return result
            elif token[1] > self.token[1]:
                self.token, self.last_change, self.seen_advance = token, now, True
            state = "recording" if self.seen_advance and now - self.last_change <= STALE_SECONDS else "stale"
            error = None if state == "recording" else "Waiting for a fresh recorder update."
            relay = None
            relay_problem = None
            try:
                relay = _relay(_small_json(self.root, "live-relay.json"))
            except FileNotFoundError:
                pass  # a directly shared directory does not require a relay
            except (OSError, ValueError, TypeError, UnicodeError, RecursionError) as exc:
                state, error = "error", f"Invalid relay status: {exc}"
                relay_problem = "Invalid relay status; safe pairing cannot be established."
            if relay is not None:
                if relay["state"] == "error":
                    state, error = "error", str(relay.get("detail") or "Live relay failed.")[:300]
                    relay_problem = "Relay reported an error; safe pairing cannot be established."
                elif relay.get("session") != status["session"]:
                    state, error = "stale", "Relay and recorder sessions do not match."
                    relay_problem = "Relay and recorder sessions do not match."
                elif relay["state"] == "finished" and status["state"] != "stopped":
                    state, error = "stale", "Relay stopped; recorder state is not confirmed."
                    relay_problem = "Relay stopped while recorder state is unconfirmed."
            if (status["state"] == "stopped" and state != "error"
                    and (relay is None or relay.get("session") == status["session"])):
                state, error = "finished", "Recording stopped; transfer and inspect the full recording for final results."
            dropped = status.get("dropped")
            if status["output_error"]:
                state, error = "error", "Recorder reported an output error; live values are incomplete."
            unknown_loss = (dropped is None or status["discovery_incomplete"] or status["output_error"]
                            or any(not component["opened"] for component in status["components"]))
            loss_state = "loss-detected" if dropped else ("unknown" if unknown_loss else "observed")
            started, updated = status["started_at"], status["updated_at"]
            result.update(state=state, error=error, events=status["events"], dropped=dropped,
                          queued=status.get("queued"), updated_at=updated,
                          elapsed_seconds=(updated - started) / 1000 if started > 0 and updated >= started else None,
                          loss_state=loss_state, source=status["source"], label=status["label"],
                          session=status["session"], capture_coverage=status["coverage"],
                          components=status["components"], discovery_incomplete=status["discovery_incomplete"],
                          output_error=status["output_error"])
            if relay is not None:
                result.update(relay_state=relay["state"], relay_updated_at=relay["updated_at"],
                              tail_truncated=relay["tail_truncated"])
            try:
                rows, problem = _analytics(self.root, status, relay, relay_problem)
                result["deadlines"], result["analytics_error"] = rows, problem
                if len(rows) == 1:
                    result["responses"], result["misses"] = rows[0]["responses"], rows[0]["misses"]
            except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError, ResultFormatError, OverflowError) as exc:
                result["analytics_error"] = f"Live analytics unavailable: {exc}"
            return result
