"""dlab propose: the AI diagnostician's input, its guard rails, and the no-AI paths.

No test here reaches the network: the AI path uses a fake client.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import write_results
from test_deadlines import ev, estop_msg, write_recording

from dlab import propose as P
from dlab.catalogue import CATALOGUE
from dlab.cli import main
from dlab.replay import Burst, Plan

ROOT = Path(__file__).resolve().parents[2]
SYSTEM = ROOT / "examples" / "estop-system.toml"
LATE_TRIAL = 3


def make_inputs(tmp_path, source="qnx-target", bursts=(Burst(-300, 5700, 30),), late_trial=LATE_TRIAL):
    responses = [600.0, 610.0, 6100.0, 590.0, 605.0]
    events = []
    for n, r in enumerate(responses, start=1):
        t0 = n * 10_000
        events += [
            ev("estop-sensor", 0, t0, "send", estop_msg(0x1001, n), id=3),
            ev("estop-controller", 0, t0 + 5, "receive", estop_msg(0x1001, n), id=1),
            ev("estop-controller", 0, t0 + 10, "send", estop_msg(0x1002, n), id=4),
            ev("log-server", 0, t0 + 15, "receive", estop_msg(0x1002, n), id=1),
            ev("estop-actuator", 0, t0 + r, "receive", estop_msg(0x1003, n), id=1),
        ]
    rec = write_recording(tmp_path / "recording-fixed.dlr", events, source=source)
    res = write_results(tmp_path / "results-fixed.jsonl", responses, source=source)
    plan = Plan(source="estop-fixed", trial=late_trial, deadline_us=5000, repeat=100, spacing_us=50000,
                bursts=list(bursts), original_response_us=responses[late_trial - 1])
    (tmp_path / "plan.txt").write_text(plan.to_text())
    replay = write_results(tmp_path / "results-replay-fixed.jsonl", [6100.0] * 100, source=source)
    return res, rec, tmp_path / "plan.txt", replay


def evidence(tmp_path, **kw):
    res, rec, plan, replay = make_inputs(tmp_path, **kw)
    return P.build_evidence(res, rec, plan, SYSTEM, replay)


def test_evidence_holds_the_late_stop_beside_a_typical_one(tmp_path):
    e = evidence(tmp_path)
    late = e.data["late_stop"]
    assert late["trial"] == LATE_TRIAL and late["response_us"] == 6100.0
    assert late["events"][0] == {"t_us": 0.0, "component": "estop-sensor",
                                 "event": "MsgSend: stop signal (estop-sensor -> estop-controller)"}
    assert any("log call" in r["event"] for r in late["events"])
    assert e.data["typical_on_time_stop"]["response_us"] < 5000
    assert e.data["interference_overlapping_the_late_stop"][0]["priority"] == 30
    assert e.data["replay"] == {"what": e.data["replay"]["what"], "replays": 100, "late": 100, "verdict": "Reproduced"}
    assert {row["id"] for row in e.data["catalogue"]} == set(CATALOGUE)
    assert all(f["sha256"] for f in e.files)


def test_the_textbook_answer_is_not_handed_to_the_model(tmp_path):
    shown = json.dumps(evidence(tmp_path).data)
    for fix in CATALOGUE.values():
        assert fix.textbook not in shown


def test_evidence_must_be_measured_on_qnx(tmp_path):
    res, rec, plan, replay = make_inputs(tmp_path, source="synthetic-test")
    with pytest.raises(P.ProposeError, match="measured on a QNX target"):
        P.build_evidence(res, rec, plan, SYSTEM, replay)


def test_an_on_time_stop_is_not_diagnosed(tmp_path):
    res, rec, plan, _ = make_inputs(tmp_path, late_trial=2)
    with pytest.raises(P.ProposeError, match="met its deadline"):
        P.build_evidence(res, rec, plan, SYSTEM)


def test_textbook_rule_finds_the_inversion_only_when_interference_overlapped(tmp_path):
    assert P.textbook_rule(evidence(tmp_path))["fix"] == "client-driven-priority"
    (tmp_path / "b").mkdir()
    assert P.textbook_rule(evidence(tmp_path / "b", bursts=()))["fix"] is None


def test_request_constrains_the_answer_to_the_catalogue(tmp_path):
    req = P.build_request(evidence(tmp_path))
    assert req["model"] == "claude-opus-5-5" and req["max_tokens"] == 16000
    schema = req["output_config"]["format"]["schema"]
    assert set(schema["properties"]["proposals"]["items"]["properties"]["fix"]["enum"]) == set(CATALOGUE)
    assert req["fallbacks"] == "default" and P.FALLBACK_BETA in req["betas"]


class FakeClient:
    def __init__(self, answer=None, stop_reason="end_turn", text=None):
        body = text if text is not None else json.dumps(answer)
        self.response = SimpleNamespace(stop_reason=stop_reason, model="claude-opus-5-5", _request_id="req_test",
                                        content=[SimpleNamespace(type="text", text=body)])
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))
        self.sent = None

    def create(self, **request):
        self.sent = request
        return self.response


GOOD = {
    "diagnosis": "The controller waited on the log server, which the CPU hog pre-empted.",
    "cause": "priority inversion",
    "evidence_used": ["log call took most of the response"],
    "proposals": [{"fix": "client-driven-priority", "rationale": "r", "expected_effect": "e"},
                  {"fix": "priority-ceiling", "rationale": "r", "expected_effect": "e"}],
    "not_recommended": [{"fix": "raise-controller-priority", "reason": "the controller is blocked, not pre-empted"}],
    "uncertainty": "one stop",
}


def test_a_valid_answer_becomes_a_proposal_naming_the_variant_to_gate(tmp_path):
    pytest.importorskip("anthropic")
    e = evidence(tmp_path)
    client = FakeClient(GOOD)
    answer, prov = P.ask_claude(P.build_request(e), client_factory=lambda: client)
    proposal = P.make_proposal(e, answer, prov)
    assert proposal["chosen"] == "client-driven-priority" and proposal["variant"] == "inherit"
    assert proposal["proposed_by"] == "AI diagnostician (claude-opus-5-5)"
    assert proposal["provenance"]["request_id"] == "req_test"
    assert proposal["textbook"]["fix"] == "client-driven-priority"
    assert client.sent["system"] == P.SYSTEM_PROMPT


@pytest.mark.parametrize("client, message", [
    (FakeClient(stop_reason="refusal", text=""), "declined"),
    (FakeClient(stop_reason="max_tokens", text="{"), "cut off"),
    (FakeClient(text="not json"), "not valid JSON"),
    (FakeClient({**GOOD, "proposals": []}), "proposed no fix"),
    (FakeClient({**GOOD, "proposals": [{"fix": "rewrite-it", "rationale": "", "expected_effect": ""}]}), "outside the catalogue"),
    (FakeClient({**GOOD, "not_recommended": [{"fix": "client-driven-priority", "reason": ""}]}), "twice"),
])
def test_unusable_answers_are_refused(tmp_path, client, message):
    pytest.importorskip("anthropic")
    with pytest.raises(P.ProposeError, match=message):
        P.ask_claude(P.build_request(evidence(tmp_path)), client_factory=lambda: client)


class FakeOpenAI:
    def __init__(self, answer=None, finish_reason="stop", refusal=None, text=None):
        body = text if text is not None else json.dumps(answer)
        message = SimpleNamespace(content=body, refusal=refusal)
        self.response = SimpleNamespace(choices=[SimpleNamespace(finish_reason=finish_reason, message=message)],
                                        model="gpt-6-luna", _request_id="req_oai")
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
        self.sent = None

    def create(self, **request):
        self.sent = request
        return self.response


def test_openai_request_uses_a_strict_catalogue_schema(tmp_path):
    e = evidence(tmp_path)
    req = P.build_request(e, provider="openai")
    assert req["model"] == "gpt-6-luna" and req["max_completion_tokens"] == 16000
    assert req["messages"][0] == {"role": "system", "content": P.SYSTEM_PROMPT}
    fmt = req["response_format"]["json_schema"]
    assert fmt["strict"] is True
    assert set(fmt["schema"]["properties"]["proposals"]["items"]["properties"]["fix"]["enum"]) == set(CATALOGUE)
    assert "temperature" not in req          # reasoning models reject it
    with pytest.raises(P.ProposeError, match="unknown provider"):
        P.build_request(e, provider="other")


def test_openai_answer_becomes_the_same_kind_of_proposal(tmp_path):
    pytest.importorskip("openai")
    e = evidence(tmp_path)
    client = FakeOpenAI(GOOD)
    answer, prov = P.ask("openai", P.build_request(e, provider="openai"), client_factory=lambda: client)
    proposal = P.make_proposal(e, answer, prov)
    assert proposal["proposed_by"] == "AI diagnostician (gpt-6-luna)"
    assert proposal["provenance"] == {"provider": "openai", "model": "gpt-6-luna", "request_id": "req_oai"}
    assert proposal["chosen"] == "client-driven-priority"


@pytest.mark.parametrize("client, message", [
    (FakeOpenAI(refusal="I can't help with that", text=""), "declined"),
    (FakeOpenAI(finish_reason="length", text="{"), "cut off"),
    (FakeOpenAI(text=""), "no text answer"),
    (FakeOpenAI({**GOOD, "proposals": [{"fix": "rewrite-it", "rationale": "", "expected_effect": ""}]}), "outside the catalogue"),
])
def test_unusable_openai_answers_are_refused(tmp_path, client, message):
    pytest.importorskip("openai")
    with pytest.raises(P.ProposeError, match=message):
        P.ask_openai(P.build_request(evidence(tmp_path), provider="openai"), client_factory=lambda: client)


def _args(tmp_path):
    res, rec, plan, replay = make_inputs(tmp_path)
    return ["propose", str(res), "--recording", str(rec), "--plan", str(plan), "--replay", str(replay),
            "--system", str(SYSTEM), "-o", str(tmp_path / "proposal.json")]


def test_dry_run_and_no_ai_never_reach_the_network(tmp_path, monkeypatch, capsys):
    def no_network(*a, **k):
        raise AssertionError("must not be called")
    for name in ("ask", "ask_claude", "ask_openai"):
        monkeypatch.setattr(P, name, no_network)
    assert main(_args(tmp_path) + ["--dry-run", "--provider", "openai"]) == 0
    assert json.loads(capsys.readouterr().out)["model"] == "gpt-6-luna"
    assert main(_args(tmp_path) + ["--dry-run"]) == 0
    sent = json.loads(capsys.readouterr().out)
    assert sent["model"] == "claude-opus-5-5" and "Evidence (JSON)" in sent["messages"][0]["content"]
    assert not (tmp_path / "proposal.json").exists()

    assert main(_args(tmp_path) + ["--no-ai"]) == 0
    proposal = json.loads((tmp_path / "proposal.json").read_text())
    assert proposal["proposed_by"] == "textbook rule (no AI)"
    assert (proposal["chosen"], proposal["variant"]) == ("client-driven-priority", "inherit")
    assert "sh gate-estop.sh plan.txt inherit" in capsys.readouterr().out
