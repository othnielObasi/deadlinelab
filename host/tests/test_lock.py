"""dlab lock / lock-check: an accepted fix becomes a timing regression test."""

import json

import pytest
from conftest import write_results
from test_gate import make_gate, write_wakeups

from dlab.cli import main
from dlab.gate import evaluate, write_outputs
from dlab.lock import LockError, check_lock, make_lock, write_lock

LATE, ON_TIME = 6100.0, 600.0


def accepted_gate(tmp_path, **kw):
    folder = make_gate(tmp_path, **kw)
    gate_file = write_outputs(evaluate(folder), tmp_path / "out")[0]
    return gate_file, folder


def make_check(tmp_path, lock, locked_late=0, sanity_late=None, source="qnx-target", wake_late_us=150,
               complete=True, replays=None, variant=None):
    folder = tmp_path / f"lock-{lock['variant']}"
    folder.mkdir()
    (folder / "plan.txt").write_text(lock["plan"])
    n, s = replays or lock["replays"], lock["sanity"]["replays"]
    sanity_late = s if sanity_late is None else sanity_late
    write_results(folder / "sanity-fixed.jsonl", [LATE] * sanity_late + [ON_TIME] * (s - sanity_late), source=source)
    write_wakeups(folder / "wakeups-sanity-fixed.jsonl", s, wake_late_us)
    v = lock["variant"]
    write_results(folder / f"locked-{v}.jsonl", [LATE] * locked_late + [ON_TIME] * (n - locked_late), source=source)
    write_wakeups(folder / f"wakeups-locked-{v}.jsonl", n, wake_late_us)
    order = [f"variant {variant or v}", f"replays {n}", f"sanity {s}"] + (["complete"] if complete else [])
    (folder / "order.txt").write_text("\n".join(order) + "\n")
    return folder


def test_only_an_accepted_fix_can_be_locked(tmp_path):
    gate_file, folder = accepted_gate(tmp_path)
    lock = make_lock(gate_file, folder)
    assert (lock["fix"], lock["variant"], lock["trial"]) == ("client-driven-priority", "inherit", 1839)
    assert lock["replays"] == 200 and lock["max_late"] == 0 and lock["sanity"]["variant"] == "fixed"
    (tmp_path / "b").mkdir()
    bad_file, bad_folder = accepted_gate(tmp_path / "b", variant="controller-up", var_late=1.0)
    with pytest.raises(LockError, match="only a fix the gate accepted"):
        make_lock(bad_file, bad_folder)


def test_lock_files_hold_the_plan_for_the_target(tmp_path):
    gate_file, folder = accepted_gate(tmp_path)
    json_path, plan_path = write_lock(make_lock(gate_file, folder), tmp_path / "locks")
    assert json_path.name == "trial1839-client-driven-priority.json"
    assert plan_path.read_text().startswith("# DeadlineLab replay plan") and "trial 1839" in plan_path.read_text()


@pytest.fixture
def lock(tmp_path):
    where = tmp_path / "gate"
    where.mkdir()
    gate_file, folder = accepted_gate(where)
    return make_lock(gate_file, folder)


def test_the_fix_holding_passes(tmp_path, lock):
    result = check_lock(lock, make_check(tmp_path, lock))
    assert result["outcome"] == "pass" and result["locked"] == {"replays": 200, "late": 0, "worst_us": 600.0}


def test_the_late_stop_coming_back_fails(tmp_path, lock):
    result = check_lock(lock, make_check(tmp_path, lock, locked_late=3))
    assert result["outcome"] == "fail" and "Regression" in result["reason"] and "3 of 200" in result["reason"]


@pytest.mark.parametrize("kw, words", [
    ({"sanity_late": 5}, "no longer re-creates it"),
    ({"wake_late_us": 1000}, "not a valid test"),
    ({"source": "synthetic-test"}, "Not measured on a QNX target"),
])
def test_a_check_that_cannot_tell_is_inconclusive_not_a_pass(tmp_path, lock, kw, words):
    result = check_lock(lock, make_check(tmp_path, lock, **kw))
    assert result["outcome"] == "inconclusive" and words in result["reason"]


@pytest.mark.parametrize("kw, words", [
    ({"complete": False}, "did not finish"),
    ({"variant": "ceiling"}, "the lock is for"),
])
def test_unusable_check_folders_are_refused(tmp_path, lock, kw, words):
    with pytest.raises(LockError, match=words):
        check_lock(lock, make_check(tmp_path, lock, **kw))


def test_cli_exit_codes(tmp_path, lock, capsys):
    lock_path = tmp_path / "lock.json"
    lock_path.write_text(json.dumps(lock))
    assert main(["lock-check", str(make_check(tmp_path, lock)), "--lock", str(lock_path)]) == 0
    assert "PASS" in capsys.readouterr().out
    (tmp_path / "f").mkdir()
    assert main(["lock-check", str(make_check(tmp_path / "f", lock, locked_late=1)), "--lock", str(lock_path)]) == 1
    (tmp_path / "i").mkdir()
    assert main(["lock-check", str(make_check(tmp_path / "i", lock, sanity_late=0)), "--lock", str(lock_path)]) == 2
