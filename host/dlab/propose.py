"""`dlab propose`: the AI diagnostician. It reads the evidence of one recorded
late stop and proposes which catalogue fix to put through the evidence gate.

What it does:
  1. Builds an evidence summary from files measured on the target: the late
     stop's message timeline from the recording (and a typical on-time stop's,
     for contrast), the interference bursts that overlapped it, the replay
     fidelity, the system description (priorities, channels) and the fix
     catalogue.
  2. Applies a fixed textbook rule (priority inversion) to the same evidence.
  3. Unless --no-ai: sends the summary to Claude and asks for a diagnosis and
     a ranking of catalogue entries, as JSON constrained to catalogue IDs.

What it does not do: decide anything. A proposal is a hypothesis; only the
evidence gate (`dlab gate`) gives a verdict. The diagnosis text is the
model's reading of the evidence, labelled as such wherever it is shown.

Providers: Claude (--provider anthropic, the default; ANTHROPIC_API_KEY) or
OpenAI (--provider openai; OPENAI_API_KEY). Both get the same evidence, the
same instructions and the same catalogue-only answer schema, and both answers
pass the same checks. Needs `pip install 'dlab[ai]'`.

Network: this is the only DeadlineLab command that makes a network request,
and only when run without --no-ai or --dry-run. --dry-run prints exactly what
would be sent and sends nothing.
"""

from __future__ import annotations

import hashlib
import json
import statistics
import tomllib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .catalogue import CATALOGUE, CatalogueError, as_prompt_rows, get_fix
from .recording import Event, load_recording
from .replay import Plan, fidelity, load_plan
from .results import RunResult, load_results

DEFAULT_MODELS = {"anthropic": "claude-opus-5-5", "openai": "gpt-6-luna"}
DEFAULT_MODEL = DEFAULT_MODELS["anthropic"]
DEFAULT_EFFORT = "high"
PROVIDER_NAMES = {"anthropic": "Anthropic", "openai": "OpenAI"}
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TOKENS = 16000
WINDOW_AFTER_US = 300.0        # events shown after the stop command arrives
WINDOW_BEFORE_US = 500.0       # and before the stop signal


class ProposeError(RuntimeError):
    """The evidence could not be read, or the diagnostician's answer is unusable."""


# --------------------------------------------------------------------- evidence

def load_system(path: str | Path) -> dict:
    try:
        with Path(path).open("rb") as handle:
            system = tomllib.load(handle)
    except FileNotFoundError:
        raise ProposeError(f"{path}: system description not found") from None
    except tomllib.TOMLDecodeError as exc:
        raise ProposeError(f"{path}: not valid TOML ({exc})") from None
    if not system.get("component"):
        raise ProposeError(f"{path}: no [[component]] entries")
    return system


def _msg_type(ev: Event) -> int | None:
    return int.from_bytes(ev.payload[0:2], "little") if len(ev.payload) >= 2 else None


def _msg_trial(ev: Event) -> int | None:
    return int.from_bytes(ev.payload[4:8], "little") if len(ev.payload) >= 8 else None


def _type_name(code: int | None, names: dict[int, str]) -> str:
    if code is None:
        return ""
    return names.get(code, f"message 0x{code:04x}")


def _describe(ev: Event, names: dict[int, str]) -> str:
    what = _type_name(_msg_type(ev), names)
    if ev.kind == "send":
        return f"MsgSend: {what}" if what else "MsgSend"
    if ev.kind == "send_done":
        return "MsgSend returned" if ev.status >= 0 else f"MsgSend failed (errno {-ev.status})"
    if ev.kind == "receive":
        if ev.status == 0:
            return "MsgReceive: a pulse"
        return f"MsgReceive: {what}" if what else "MsgReceive"
    if ev.kind == "reply":
        return "MsgReply"
    if ev.kind == "pulse":
        return "MsgSendPulse"
    return f"mark {ev.id}"


def _message_names(system: dict) -> dict[int, str]:
    names = {}
    for key, text in (system.get("messages") or {}).items():
        try:
            names[int(str(key), 0)] = str(text)
        except ValueError:
            raise ProposeError(f"system description: message key {key!r} is not a number such as 0x1001") from None
    return names


def stop_timeline(events: list[Event], cycles_per_sec: float, trial: int, names: dict[int, str]) -> dict:
    """Every recorded event around one stop, in microseconds from its stop signal."""
    start = next((e for e in events if e.kind == "send" and e.component == "estop-sensor"
                  and _msg_type(e) == 0x1001 and _msg_trial(e) == trial), None)
    end = next((e for e in events if e.kind == "receive" and e.component == "estop-actuator"
                and _msg_type(e) == 0x1003 and _msg_trial(e) == trial), None)
    if start is None or end is None:
        raise ProposeError(f"trial {trial}: its stop signal or stop command is not in the recording; "
                           "is the recording from the same run as the results?")
    us = lambda t: round((t - start.t) * 1e6 / cycles_per_sec, 1)       # noqa: E731
    lo = start.t - WINDOW_BEFORE_US * cycles_per_sec / 1e6
    hi = end.t + WINDOW_AFTER_US * cycles_per_sec / 1e6
    rows = [{"t_us": us(e.t), "component": e.component, "event": _describe(e, names)}
            for e in sorted(events, key=lambda e: e.t) if lo <= e.t <= hi]
    return {"trial": trial, "response_us": us(end.t), "events": rows}


def _file_id(path: str | Path) -> dict:
    data = Path(path).read_bytes()
    return {"file": Path(path).name, "sha256": hashlib.sha256(data).hexdigest()[:16]}


@dataclass
class Evidence:
    data: dict            # what the diagnostician sees
    files: list[dict]     # which files it came from
    plan: Plan
    system: dict


def build_evidence(results_path: str | Path, recording_path: str | Path, plan_path: str | Path,
                   system_path: str | Path, replay_path: str | Path | None = None) -> Evidence:
    run: RunResult = load_results(results_path)
    plan = load_plan(plan_path)
    system = load_system(system_path)
    rec = load_recording(recording_path)
    cps = float(rec.meta.get("cycles_per_sec") or 0)
    if cps <= 0:
        raise ProposeError(f"{recording_path}: recording has no cycles_per_sec")
    for what, source in (("results", run.source), ("recording", rec.meta.get("source"))):
        if source != "qnx-target":
            raise ProposeError(f"the {what} file says source {source!r}: the diagnostician only works from "
                               "files measured on a QNX target")
    by_trial = {t.trial: t for t in run.trials}
    late = by_trial.get(plan.trial)
    if late is None:
        raise ProposeError(f"the plan replays trial {plan.trial}, which is not in {Path(results_path).name}")
    if not late.miss:
        raise ProposeError(f"trial {plan.trial} met its deadline: there is no late stop to diagnose")
    names = _message_names(system)

    on_time = sorted((t for t in run.trials if not t.miss), key=lambda t: t.response_us)
    if not on_time:
        raise ProposeError("no on-time stop to compare with")
    typical = on_time[len(on_time) // 2]

    data: dict[str, Any] = {
        "where_measured": "QNX 8.0 target (QEMU with KVM); timings in microseconds from the target's ClockCycles()",
        "system": {k: system[k] for k in ("name", "deadline", "deadline_us", "cpus", "component", "interference")
                   if k in system},
        "run": {
            "stops": len(run.trials),
            "late_stops": sum(1 for t in run.trials if t.miss),
            "median_response_us": round(statistics.median(t.response_us for t in run.trials), 1),
        },
        "late_stop": stop_timeline(rec.events, cps, plan.trial, names),
        "typical_on_time_stop": stop_timeline(rec.events, cps, typical.trial, names),
        "interference_overlapping_the_late_stop": [
            {"from_us": b.start_us, "to_us": b.end_us, "priority": b.priority,
             "note": "microseconds from the stop signal; negative means before it"}
            for b in plan.bursts
        ],
        "catalogue": as_prompt_rows(),
    }
    files = [_file_id(results_path), _file_id(recording_path), _file_id(plan_path), _file_id(system_path)]
    if replay_path is not None:
        replay_run = load_results(replay_path)
        fid = fidelity(replay_run, plan)
        data["replay"] = {
            "what": "the late stop re-created on the target from the recording, with the same bursts",
            "replays": fid.repetitions, "late": fid.reproduced, "verdict": fid.verdict.verdict.value,
        }
        files.append(_file_id(replay_path))
    return Evidence(data=data, files=files, plan=plan, system=system)


# ----------------------------------------------------------------- textbook rule

def textbook_rule(ev: Evidence) -> dict:
    """The fixed rule DeadlineLab applies to the same evidence, with no AI.

    Priority inversion: a client blocks on a server whose channel keeps a fixed
    priority below some interference that overlapped the late stop, while the
    client itself outranks that interference. The textbook remedy is priority
    inheritance, which on QNX is the default (client-driven priority).
    """
    comps = {c["name"]: c for c in ev.system.get("component", [])}
    bursts = ev.plan.bursts
    for client in comps.values():
        for server_name in client.get("calls", []):
            server = comps.get(server_name)
            if not server or not server.get("fixed_priority"):
                continue
            for b in bursts:
                if server["priority"] < b.priority < client["priority"]:
                    return {
                        "fix": "client-driven-priority",
                        "cause": "priority inversion",
                        "rule": (f"{client['name']} (priority {client['priority']}) makes a blocking call to "
                                 f"{server_name}, whose channel keeps fixed priority {server['priority']}; "
                                 f"interference at priority {b.priority} overlapped the late stop and outranks "
                                 f"the server but not the client"),
                    }
    return {"fix": None, "cause": None, "rule": "no textbook pattern matched this evidence"}


# ------------------------------------------------------------------ AI request

SYSTEM_PROMPT = """You are the diagnostician in DeadlineLab, a tool that tests when real-time software on QNX 8.0 responds, not just what it does.

You receive measured evidence of one late response (a stop that missed its deadline), recorded on a QNX target, plus the system's configuration and a catalogue of fixes the test harness can apply.

Your job: explain from the evidence why this stop was late, then rank the catalogue fixes by how likely each is to make this recorded failure meet its deadline when it is replayed.

How your answer is used: your top-ranked fix goes through DeadlineLab's evidence gate, which replays the same recorded failure 1,000 times before and after the fix, interleaved, and accepts the fix only if the numbers prove it. Your answer is a hypothesis for that gate, not a verdict. A wrong ranking costs a gate run; a misleading explanation misleads the engineer reading it.

Rules:
- Base every statement on the evidence given. When you cite a time, priority or count, use the value as it appears in the evidence; do not estimate or invent measurements.
- Compare the late stop's timeline with the typical on-time stop's to locate where the extra time went.
- Use only fix IDs from the catalogue. Rank every catalogue fix you think could help in "proposals", best first; put the others in "not_recommended" with the reason.
- Say plainly what the evidence does not show, in "uncertainty"."""

_FIX_IDS = sorted(CATALOGUE)
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "diagnosis": {"type": "string", "description": "What happened, in plain language, 2 to 5 sentences."},
        "cause": {"type": "string", "description": "The mechanism, in a few words."},
        "evidence_used": {"type": "array", "items": {"type": "string"},
                          "description": "The facts from the evidence the diagnosis rests on."},
        "proposals": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "fix": {"type": "string", "enum": _FIX_IDS},
                    "rationale": {"type": "string"},
                    "expected_effect": {"type": "string"},
                },
                "required": ["fix", "rationale", "expected_effect"],
                "additionalProperties": False,
            },
        },
        "not_recommended": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"fix": {"type": "string", "enum": _FIX_IDS}, "reason": {"type": "string"}},
                "required": ["fix", "reason"],
                "additionalProperties": False,
            },
        },
        "uncertainty": {"type": "string"},
    },
    "required": ["diagnosis", "cause", "evidence_used", "proposals", "not_recommended", "uncertainty"],
    "additionalProperties": False,
}


def build_request(ev: Evidence, model: str | None = None, effort: str = DEFAULT_EFFORT,
                  provider: str = "anthropic") -> dict:
    """The exact request `dlab propose` sends (and --dry-run prints)."""
    if provider not in DEFAULT_MODELS:
        raise ProposeError(f"unknown provider '{provider}' (known: {', '.join(DEFAULT_MODELS)})")
    model = model or DEFAULT_MODELS[provider]
    evidence = "Evidence (JSON):\n" + json.dumps(ev.data, indent=1)
    if provider == "openai":
        return {
            "model": model,
            "max_completion_tokens": MAX_TOKENS,
            "reasoning_effort": effort,
            "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": evidence}],
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "deadlinelab_diagnosis", "strict": True, "schema": OUTPUT_SCHEMA}},
        }
    return {
        "model": model,
        "max_tokens": MAX_TOKENS,
        "betas": [FALLBACK_BETA],
        "fallbacks": "default",            # on a refusal, the API retries on a fallback model it chooses
        "system": SYSTEM_PROMPT,
        "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": OUTPUT_SCHEMA}},
        "messages": [{"role": "user", "content": evidence}],
    }


def validate_answer(answer: dict) -> dict:
    """Check the diagnostician's answer before anything uses it."""
    proposals = answer.get("proposals") or []
    if not proposals:
        raise ProposeError("the diagnostician proposed no fix")
    seen = set()
    for item in proposals + list(answer.get("not_recommended") or []):
        try:
            get_fix(item["fix"])
        except (KeyError, CatalogueError) as exc:
            raise ProposeError(f"the diagnostician named a fix outside the catalogue: {exc}") from None
        if item["fix"] in seen:
            raise ProposeError(f"the diagnostician listed '{item['fix']}' twice")
        seen.add(item["fix"])
    return answer


def ask_claude(request: dict, client_factory: Callable[[], Any] | None = None) -> tuple[dict, dict]:
    """Send the request. Returns (answer, provenance). Raises ProposeError on any failure."""
    try:
        import anthropic
    except ImportError:
        raise ProposeError("the AI diagnostician needs the anthropic package: pip install 'dlab[ai]' "
                           "(or run with --no-ai to use the textbook rule only)") from None
    client = client_factory() if client_factory else anthropic.Anthropic()
    try:
        response = client.beta.messages.create(**request)
    except anthropic.AuthenticationError:
        raise ProposeError("Anthropic API key missing or not accepted: set ANTHROPIC_API_KEY") from None
    except anthropic.PermissionDeniedError as exc:
        raise ProposeError(f"Anthropic API refused the request: {exc.message}") from None
    except anthropic.BadRequestError as exc:
        raise ProposeError(f"Anthropic API rejected the request: {exc.message}") from None
    except anthropic.RateLimitError:
        raise ProposeError("Anthropic API rate limit reached; try again in a minute") from None
    except anthropic.APIStatusError as exc:
        raise ProposeError(f"Anthropic API error {exc.status_code}: {exc.message}") from None
    except anthropic.APIConnectionError:
        raise ProposeError("cannot reach the Anthropic API (network). Use --no-ai on an isolated network") from None
    if response.stop_reason == "refusal":
        raise ProposeError("the model declined to answer (refusal); no proposal was made")
    if response.stop_reason == "max_tokens":
        raise ProposeError("the model's answer was cut off (max_tokens); no proposal was made")
    text = next((b.text for b in response.content if getattr(b, "type", None) == "text"), None)
    if text is None:
        raise ProposeError("the model returned no text answer")
    try:
        answer = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProposeError(f"the model's answer is not valid JSON ({exc.msg})") from None
    provenance = {"provider": "anthropic", "model": getattr(response, "model", request["model"]),
                  "request_id": getattr(response, "_request_id", None)}
    return validate_answer(answer), provenance


def ask_openai(request: dict, client_factory: Callable[[], Any] | None = None) -> tuple[dict, dict]:
    """Send the request to OpenAI (Chat Completions, strict JSON schema). Raises ProposeError on any failure."""
    try:
        import openai
    except ImportError:
        raise ProposeError("the AI diagnostician needs the openai package: pip install 'dlab[ai]' "
                           "(or run with --no-ai to use the textbook rule only)") from None
    client = client_factory() if client_factory else openai.OpenAI()
    try:
        response = client.chat.completions.create(**request)
    except openai.AuthenticationError:
        raise ProposeError("OpenAI API key missing or not accepted: set OPENAI_API_KEY") from None
    except openai.PermissionDeniedError as exc:
        raise ProposeError(f"OpenAI API refused the request: {exc.message}") from None
    except openai.BadRequestError as exc:
        raise ProposeError(f"OpenAI API rejected the request: {exc.message}") from None
    except openai.RateLimitError:
        raise ProposeError("OpenAI API rate limit or quota reached; try again later") from None
    except openai.APIStatusError as exc:
        raise ProposeError(f"OpenAI API error {exc.status_code}: {exc.message}") from None
    except openai.APIConnectionError:
        raise ProposeError("cannot reach the OpenAI API (network). Use --no-ai on an isolated network") from None
    if not response.choices:
        raise ProposeError("the model returned no answer")
    choice = response.choices[0]
    if getattr(choice.message, "refusal", None):
        raise ProposeError("the model declined to answer (refusal); no proposal was made")
    if choice.finish_reason == "length":
        raise ProposeError("the model's answer was cut off (length); no proposal was made")
    if not choice.message.content:
        raise ProposeError("the model returned no text answer")
    try:
        answer = json.loads(choice.message.content)
    except json.JSONDecodeError as exc:
        raise ProposeError(f"the model's answer is not valid JSON ({exc.msg})") from None
    provenance = {"provider": "openai", "model": getattr(response, "model", request["model"]),
                  "request_id": getattr(response, "_request_id", None)}
    return validate_answer(answer), provenance


def ask(provider: str, request: dict, client_factory: Callable[[], Any] | None = None) -> tuple[dict, dict]:
    if provider == "openai":
        return ask_openai(request, client_factory)
    return ask_claude(request, client_factory)


# ------------------------------------------------------------------- proposal

def make_proposal(ev: Evidence, answer: dict | None, provenance: dict | None) -> dict:
    textbook = textbook_rule(ev)
    if answer is None:
        if textbook["fix"] is None:
            raise ProposeError("--no-ai: the textbook rule found no pattern in this evidence, so there is "
                               "nothing to propose without the AI diagnostician")
        fix = get_fix(textbook["fix"])
        answer = {
            "diagnosis": textbook["rule"] + ".",
            "cause": textbook["cause"],
            "evidence_used": [],
            "proposals": [{"fix": fix.id, "rationale": textbook["rule"],
                           "expected_effect": f"{fix.textbook}: the server runs at its client's priority"}],
            "not_recommended": [],
            "uncertainty": "Rule-based: no AI was consulted.",
        }
        proposed_by = "textbook rule (no AI)"
    else:
        proposed_by = f"AI diagnostician ({provenance.get('model')})"
    chosen = get_fix(answer["proposals"][0]["fix"])
    return {
        "kind": "proposal",
        "proposed_by": proposed_by,
        "provenance": provenance or {},
        "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "evidence": ev.files,
        "trial": ev.plan.trial,
        **{k: answer[k] for k in ("diagnosis", "cause", "evidence_used", "proposals", "not_recommended",
                                  "uncertainty")},
        "textbook": textbook,
        "chosen": chosen.id,
        "variant": chosen.variant,
    }
