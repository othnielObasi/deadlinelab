"""The recorder, run for real: a producer process writes through the
recording wrappers into shared memory, and dlab-recorder (another process)
drains it to a file. Built and run on Linux with test-only QNX stand-ins."""

import json
import os
import signal
import subprocess
import time

from pathlib import Path

import pytest

from dlab.cli import main
from dlab.recording import inspect, load_recording
from dlab.results import ResultFormatError
from test_replay import host_tools  # noqa: F401  (session fixture: builds the C tools)


@pytest.fixture(autouse=True)
def recording_session(monkeypatch):
    # Each test owns a namespace, so independent test processes cannot consume
    # one another's rings. Keep the name within the documented 16-byte limit.
    monkeypatch.setenv("DLAB_SESSION", f"t{os.getpid()}{time.monotonic_ns() % 100000}")


def unique(name):
    return f"{name}-{os.getpid()}-{time.monotonic_ns() % 100000}"


def start_recorder(tools, components, out, label="unit", poll_us=500):
    ready = out.parent / f"{out.name}.ready"
    proc = subprocess.Popen([str(tools / "dlab-recorder"), "--components", ",".join(components),
                             "--out", str(out), "--label", label, "--poll-us", str(poll_us),
                             "--ready", str(ready)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 5
    while not ready.exists():                      # the same handshake run-estop.sh uses
        assert proc.poll() is None and time.monotonic() < deadline, "recorder did not become ready"
        time.sleep(0.01)
    return proc


def stop(proc):
    proc.send_signal(signal.SIGTERM)
    out, err = proc.communicate(timeout=10)
    return proc.returncode, err


def produce(tools, component, count, threads, slots=None):
    env = dict(os.environ, DLAB_RECORD="1")
    if slots:
        env["DLAB_RING_SLOTS"] = str(slots)
    subprocess.run([str(tools / "ring_producer"), component, str(count), str(threads)], env=env, check=True)


def test_recorder_captures_every_message_from_another_process(tmp_path, host_tools):
    comp = unique("unit-rec")
    out = tmp_path / "recording.dlr"
    rec = start_recorder(host_tools, [comp], out)
    # This producer bursts 80,001 events in a few milliseconds, far faster than any real
    # workload, so give it a ring that holds the whole burst. Overflow has its own test.
    produce(host_tools, comp, count=20000, threads=2, slots=131072)
    code, err = stop(rec)
    assert code == 0, err

    recording = load_recording(out)
    report = inspect(recording)
    assert report.complete, report.problems
    c = report.components[comp]
    assert c.events == 2 * 20000 * 2 + 1          # send + send_done per message, plus the end marker
    assert c.kinds["send"] == 40000 and c.kinds["mark"] == 1
    # Every message arrived exactly once, in order per thread.
    seen = {0: [], 1: []}
    for ev in recording.events:
        if ev.kind == "send":
            thread = int.from_bytes(ev.payload[0:4], "little", signed=True)
            seen[thread].append(int.from_bytes(ev.payload[4:8], "little", signed=True))
    assert seen[0] == list(range(20000)) and seen[1] == list(range(20000))
    assert recording.summary[comp] == {"events": c.events, "dropped": 0, "unread": 0, "opened": True}


def test_default_ring_keeps_up_at_ten_times_the_workload_rate(tmp_path, host_tools):
    # The e-stop workload produces roughly 1,000 events a second. Here one producer sends
    # a message every 200 us (about 10,000 events a second) for one second, on the default ring.
    comp = unique("unit-pace")
    out = tmp_path / "recording.dlr"
    rec = start_recorder(host_tools, [comp], out)
    env = dict(os.environ, DLAB_RECORD="1")
    env.pop("DLAB_RING_SLOTS", None)
    subprocess.run([str(host_tools / "ring_producer"), comp, "5000", "1", "200"], env=env, check=True, timeout=30)
    code, err = stop(rec)
    assert code == 0, err
    report = inspect(load_recording(out))
    assert report.complete, report.problems
    assert report.components[comp].events == 5000 * 2 + 1
    assert report.components[comp].span_ms > 900          # it really was spread over about a second


def test_full_ring_is_reported_as_dropped_not_hidden(tmp_path, host_tools):
    comp = unique("unit-drop")
    out = tmp_path / "recording.dlr"
    rec = start_recorder(host_tools, [comp], out, poll_us=200000)   # drains only every 0.2 s
    produce(host_tools, comp, count=5000, threads=1, slots=16)    # a 10,001-event burst into 16 slots
    code, _ = stop(rec)
    assert code == 3                                            # exit 3 flags a lossy recording
    report = inspect(load_recording(out))
    assert not report.complete
    c = report.components[comp]
    assert c.dropped > 0
    assert c.events + c.dropped == 5000 * 2 + 1                 # every event is either kept or counted
    assert any("dropped" in p for p in report.problems)


def test_existing_ring_is_not_unlinked_at_recorder_start(tmp_path, host_tools):
    # An existing ring might belong to a still-running writer; refuse it.
    comp = unique("unit-stale")
    produce(host_tools, comp, count=10, threads=1)              # leaves /dlab-<comp> behind
    out = tmp_path / "recording.dlr"
    ready = tmp_path / "ready"
    done = subprocess.run([str(host_tools / "dlab-recorder"), "--components", comp,
                           "--out", str(out), "--ready", str(ready)],
                          capture_output=True, text=True, timeout=5)
    assert done.returncode != 0
    assert "already exists" in done.stderr
    assert not ready.exists()
    # The recorder must not have removed the existing producer ring.
    ring = Path("/dev/shm") / f"dlabs-{os.environ['DLAB_SESSION']}-{comp}"
    assert ring.exists()
    ring.unlink()


def test_label_with_quotes_still_gives_valid_json(tmp_path, host_tools):
    # Regression: the label was written into JSON unescaped.
    comp = unique("unit-label")
    out = tmp_path / "recording.dlr"
    label = 'bench "A"\\ run'
    rec = start_recorder(host_tools, [comp], out, label=label)
    produce(host_tools, comp, count=1, threads=1)
    stop(rec)
    recording = load_recording(out)
    assert recording.meta["label"] == label


def test_component_that_never_started_is_flagged(tmp_path, host_tools):
    out = tmp_path / "recording.dlr"
    rec = start_recorder(host_tools, [unique("never-started")], out)
    code, _ = stop(rec)
    assert code == 3
    report = inspect(load_recording(out))
    assert not report.complete and any("never recorded" in p for p in report.problems)


def test_cli_inspect_recording(tmp_path, host_tools, capsys):
    comp = unique("unit-cli")
    out = tmp_path / "recording.dlr"
    rec = start_recorder(host_tools, [comp], out)
    produce(host_tools, comp, count=50, threads=1)
    stop(rec)
    assert main(["inspect-recording", str(out)]) == 0
    assert "Complete: no drops, no gaps." in capsys.readouterr().out


def test_rejects_files_that_are_not_recordings(tmp_path):
    p = tmp_path / "x.dlr"
    p.write_text('{"meta": {"deadline_us": 5000}}\n')
    with pytest.raises(ResultFormatError, match="not a DeadlineLab recording"):
        load_recording(p)


def test_recorder_reports_a_file_it_could_not_write(tmp_path, host_tools):
    # Regression: on a full disk the recorder still exited 0, so a truncated
    # recording looked complete. /dev/full fails every write.
    if not Path("/dev/full").exists():
        pytest.skip("needs /dev/full")
    proc = subprocess.Popen([str(host_tools / "dlab-recorder"), "--components", unique("unit-full"),
                             "--out", "/dev/full", "--poll-us", "1000"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(0.2)
    code, err = stop(proc)
    assert code == 4
    assert "incomplete" in err


def test_recorder_refuses_more_components_than_it_can_hold(tmp_path, host_tools):
    # Regression: components past the limit (now 64) were silently not recorded.
    names = ",".join(f"c{i}" for i in range(65))
    done = subprocess.run([str(host_tools / "dlab-recorder"), "--components", names,
                           "--out", str(tmp_path / "r.dlr")], capture_output=True, text=True, timeout=10)
    assert done.returncode != 0
    assert "at most 64" in done.stderr


def test_recording_cut_off_mid_line_is_reported_not_unreadable(tmp_path):
    # Regression: a recorder killed mid-write left half a line, and the whole
    # recording became unreadable instead of being reported as incomplete.
    path = tmp_path / "cut.dlr"
    path.write_text(
        '{"meta": {"kind": "recording", "cycles_per_sec": 1000000000, "components": ["a"]}}\n'
        '{"c":"a","seq":0,"t":1,"pid":1,"tid":1,"k":"mark","id":1,"st":1,"len":0,"full":0,"p":""}\n'
        '{"c":"a","seq":1,"t":2,"pid":1,"ti')
    rec = load_recording(path)
    assert rec.truncated and len(rec.events) == 1
    report = inspect(rec)
    assert not report.complete
    assert any("cut off" in p for p in report.problems)


def test_preload_records_an_unmodified_program(tmp_path, host_tools):
    # The victim program includes only <sys/neutrino.h>; it was never built
    # with DeadlineLab. LD_PRELOAD alone must record every call, keep return
    # values and errno unchanged, and tag a forked child with its own pid.
    out = tmp_path / "pv.dlr"
    rec = start_recorder(host_tools, ["preload_victim"], out)
    env = dict(os.environ, LD_PRELOAD=str(host_tools / "libdlab_preload.so"), DLAB_QUIET="1")
    env.pop("DLAB_RECORD", None)
    done = subprocess.run([str(host_tools / "preload_victim"), "5", "fork"], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    code, err = stop(rec)
    assert code == 0, err
    recording = load_recording(out)
    sends = [e for e in recording.events if e.kind == "send"]
    assert len(sends) == 10
    assert len({e.pid for e in sends}) == 2                      # parent and child, each with its own pid
    counters = sorted(int.from_bytes(e.payload[4:8], "little") for e in sends)
    assert counters == [0, 0, 1, 1, 2, 2, 3, 3, 4, 4]
    assert sum(1 for e in recording.events if e.kind == "pulse") == 2
    assert inspect(recording).complete


def test_preload_records_multipart_sends_as_one_message(tmp_path, host_tools):
    # Real QNX code often sends with MsgSendv. Preloaded, each multi-part send must be
    # recorded as the message it forms, parts in order, so a deadline can match it.
    out = tmp_path / "iov.dlr"
    name = unique("unit-iov")
    rec = start_recorder(host_tools, [name], out)
    env = dict(os.environ, LD_PRELOAD=str(host_tools / "libdlab_preload.so"), DLAB_QUIET="1", DLAB_COMPONENT=name)
    env.pop("DLAB_RECORD", None)
    done = subprocess.run([str(host_tools / "preload_victim"), "iov", "4"], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    code, err = stop(rec)
    assert code == 0, err
    sends = [e for e in load_recording(out).events if e.kind == "send"]
    assert len(sends) == 4 and all(e.full_length == 8 for e in sends)
    assert [int.from_bytes(e.payload[4:8], "little") for e in sends] == [0, 1, 2, 3]


def test_preload_records_open_with_its_path_and_changes_nothing(tmp_path, host_tools):
    # QNX's C library sends read, write and devctl as messages on the descriptor; the preload
    # library records open() and openat() with their path so those can be named by device.
    # A failed open is not recorded, and the program sees exactly what it would without us.
    out = tmp_path / "open.dlr"
    name = unique("unit-open")
    device = tmp_path / "device-like-file"
    device.write_text("x")
    created = tmp_path / "created"
    rec = start_recorder(host_tools, [name], out)
    env = dict(os.environ, LD_PRELOAD=str(host_tools / "libdlab_preload.so"), DLAB_QUIET="1", DLAB_COMPONENT=name)
    env.pop("DLAB_RECORD", None)
    done = subprocess.run([str(host_tools / "preload_victim"), "open", str(device), str(created)],
                          env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    code, err = stop(rec)
    assert code == 0, err
    opens = [x for x in load_recording(out).events if x.kind == "open"]
    assert [x.path.removeprefix("...") for x in opens] == [
        str(device)[-48:], str(device)[-48:], str(created)[-48:]]          # open, openat, O_CREAT
    assert [x.full_length for x in opens] == [len(str(device)), len(str(device)), len(str(created))]
    assert (created.stat().st_mode & 0o777) == 0o640 & ~current_umask()      # the mode reached the real open


def current_umask() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return mask


def test_preload_names_from_dlab_component_and_can_be_switched_off(tmp_path, host_tools):
    out = tmp_path / "named.dlr"
    rec = start_recorder(host_tools, ["arm-ctrl"], out)
    env = dict(os.environ, LD_PRELOAD=str(host_tools / "libdlab_preload.so"), DLAB_QUIET="1",
               DLAB_COMPONENT="arm-ctrl")
    env.pop("DLAB_RECORD", None)
    subprocess.run([str(host_tools / "preload_victim"), "2"], env=env, check=True)
    env["DLAB_RECORD"] = "0"                                      # explicitly off: nothing recorded
    subprocess.run([str(host_tools / "preload_victim"), "2"], env=env, check=True)
    stop(rec)
    assert sum(1 for e in load_recording(out).events if e.kind == "send") == 2


def test_preload_leaves_the_programs_environment_alone(tmp_path, host_tools):
    # Regression (found preparing gate 6b on QNX): the preload library set
    # DLAB_RECORD=1 for the whole process before main() ran, so a program with
    # DeadlineLab's wrappers built in (the e-stop programs call dlab_rec_init)
    # switched its own recording on as well, and every message was recorded twice.
    name = unique("unit-env")
    second_name = unique("unit-env2")
    out = tmp_path / "env.dlr"
    rec = start_recorder(host_tools, [name, second_name], out)
    env = dict(os.environ, LD_PRELOAD=str(host_tools / "libdlab_preload.so"), DLAB_QUIET="1",
               DLAB_COMPONENT=name)
    env.pop("DLAB_RECORD", None)
    seen = subprocess.run([str(host_tools / "preload_victim"), "env"], env=env,
                          capture_output=True, text=True, check=True).stdout.strip()
    assert seen == "(unset)"
    env["DLAB_RECORD"] = "1"                                      # a value the user set is kept
    env["DLAB_COMPONENT"] = second_name
    seen = subprocess.run([str(host_tools / "preload_victim"), "env"], env=env,
                          capture_output=True, text=True, check=True).stdout.strip()
    assert seen == "1"
    code, err = stop(rec)
    assert code == 3, err  # Both opened components were idle and contain no evidence.


def test_record_everything_finds_programs_without_a_list(tmp_path, host_tools):
    # --all discovers programs in this test's namespace, linked or preloaded.
    out = tmp_path / "all.dlr"
    ready = tmp_path / "all.ready"
    proc = subprocess.Popen([str(host_tools / "dlab-recorder"), "--all", "--out", str(out), "--poll-us", "500",
                             "--ready", str(ready)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 5
    while not ready.exists():
        assert proc.poll() is None and time.monotonic() < deadline
        time.sleep(0.01)
    linked = unique("unit-linked")
    produce(host_tools, linked, count=4, threads=1)
    env = dict(os.environ, LD_PRELOAD=str(host_tools / "libdlab_preload.so"), DLAB_QUIET="1",
               DLAB_COMPONENT=unique("unit-pre"))
    subprocess.run([str(host_tools / "preload_victim"), "3"], env=env, check=True)
    code, err = stop(proc)
    assert code == 0, err
    recording = load_recording(out)
    report = inspect(recording)
    assert report.complete, report.problems
    assert report.components[linked].events == 4 * 2 + 1
    assert report.components[env["DLAB_COMPONENT"]].events == 3 * 2 + 1
    assert not any(name.startswith("unit-left") for name in report.components)


def test_second_copy_of_a_program_gets_its_own_ring(tmp_path, host_tools):
    # Regression (found in review): a second copy of the same program used to
    # unlink the first copy's ring and take its name, losing its events.
    out = tmp_path / "twins.dlr"
    ready = tmp_path / "twins.ready"
    proc = subprocess.Popen([str(host_tools / "dlab-recorder"), "--all", "--out", str(out), "--poll-us", "500",
                             "--ready", str(ready)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 5
    while not ready.exists():
        assert proc.poll() is None and time.monotonic() < deadline
        time.sleep(0.01)
    env = dict(os.environ, LD_PRELOAD=str(host_tools / "libdlab_preload.so"), DLAB_QUIET="1",
               DLAB_COMPONENT=unique("unit-twin"))
    for n in (3, 4):
        subprocess.run([str(host_tools / "preload_victim"), str(n)], env=env, check=True)
    code, err = stop(proc)
    assert code == 0, err
    report = inspect(load_recording(out))
    assert report.complete, report.problems
    twins = {name: c.events for name, c in report.components.items() if name.startswith(env["DLAB_COMPONENT"])}
    assert len(twins) == 2
    assert sorted(twins.values()) == [3 * 2 + 1, 4 * 2 + 1]


def test_second_copy_of_a_linked_program_keeps_both_recordings(tmp_path, host_tools):
    # Regression (found in review, confirmed on the old code: the first copy's
    # 7 events vanished and the recording still said complete).
    name = unique("lt")
    out = tmp_path / "linked-twins.dlr"
    ready = tmp_path / "lt.ready"
    proc = subprocess.Popen([str(host_tools / "dlab-recorder"), "--all", "--out", str(out), "--poll-us", "500",
                             "--ready", str(ready)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 5
    while not ready.exists():
        assert proc.poll() is None and time.monotonic() < deadline
        time.sleep(0.01)
    produce(host_tools, name, count=3, threads=1)
    produce(host_tools, name, count=4, threads=1)
    stop(proc)
    report = inspect(load_recording(out))
    counts = sorted(c.events for n, c in report.components.items() if n.startswith(name))
    assert counts == [3 * 2 + 1, 4 * 2 + 1]


def test_simultaneous_recorder_sessions_are_isolated(tmp_path, host_tools):
    base = f"s{os.getpid()}{time.monotonic_ns() % 10000}"
    component = unique("iso")
    procs = []
    try:
        for suffix in ("a", "b"):
            env = dict(os.environ, DLAB_SESSION=base + suffix)
            out = tmp_path / f"{suffix}.dlr"
            ready = tmp_path / f"{suffix}.ready"
            proc = subprocess.Popen([str(host_tools / "dlab-recorder"), "--all", "--out", str(out),
                                     "--poll-us", "500", "--ready", str(ready)],
                                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            procs.append(proc)
            deadline = time.monotonic() + 5
            while not ready.exists():
                assert proc.poll() is None and time.monotonic() < deadline
                time.sleep(0.01)
        for suffix, count in (("a", 3), ("b", 7)):
            env = dict(os.environ, DLAB_SESSION=base + suffix, DLAB_RECORD="1")
            subprocess.run([str(host_tools / "ring_producer"), component, str(count), "1"], env=env, check=True)
        time.sleep(0.2)
        for proc in procs:
            code, err = stop(proc)
            assert code == 0, err
        procs.clear()
        for suffix, count in (("a", 3), ("b", 7)):
            report = inspect(load_recording(tmp_path / f"{suffix}.dlr"))
            assert report.complete, report.problems
            assert report.components[component].events == count * 2 + 1
    finally:
        for proc in procs:
            if proc.poll() is None:
                stop(proc)


def test_second_recorder_cannot_take_over_an_active_session(tmp_path, host_tools):
    env = dict(os.environ)
    component = unique("owner")
    first = subprocess.Popen([str(host_tools / "dlab-recorder"), "--all", "--out", str(tmp_path / "first.dlr"),
                              "--ready", str(tmp_path / "first.ready")], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 5
        while not (tmp_path / "first.ready").exists():
            assert first.poll() is None and time.monotonic() < deadline
            time.sleep(0.01)
        second = subprocess.Popen([str(host_tools / "dlab-recorder"), "--all", "--out", str(tmp_path / "second.dlr"),
                                   "--ready", str(tmp_path / "second.ready")], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            _, err = second.communicate(timeout=1)
            assert second.returncode != 0
            assert "session already in use" in err
            assert not (tmp_path / "second.ready").exists()
        finally:
            if second.poll() is None:
                stop(second)
        produce(host_tools, component, count=3, threads=1)
    finally:
        code, err = stop(first)
        assert code == 0, err
    report = inspect(load_recording(tmp_path / "first.dlr"))
    assert report.complete and report.components[component].events == 7


def test_sessions_cannot_write_the_same_output(tmp_path, host_tools):
    output = tmp_path / "shared.dlr"
    base = f"o{os.getpid()}{time.monotonic_ns() % 10000}"
    first_env = dict(os.environ, DLAB_SESSION=base + "a")
    second_env = dict(os.environ, DLAB_SESSION=base + "b")
    first = subprocess.Popen([str(host_tools / "dlab-recorder"), "--all", "--out", str(output),
                              "--ready", str(tmp_path / "first.ready")], env=first_env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 5
        while not (tmp_path / "first.ready").exists():
            assert first.poll() is None and time.monotonic() < deadline
            time.sleep(0.01)
        second = subprocess.Popen([str(host_tools / "dlab-recorder"), "--all", "--out", str(output),
                                   "--ready", str(tmp_path / "second.ready")], env=second_env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            _, err = second.communicate(timeout=1)
            assert second.returncode != 0
            assert "output" in err and "already in use" in err
            assert not (tmp_path / "second.ready").exists()
        finally:
            if second.poll() is None:
                stop(second)
    finally:
        code, err = stop(first)
        assert code == 3, err  # No producers ran in this output-lock test.
    assert output.read_text().count('"meta"') == 1


def test_rejects_invalid_session_before_recording(tmp_path, host_tools):
    for bad in ("", "../other", "x" * 17):
        env = dict(os.environ, DLAB_SESSION=bad)
        done = subprocess.run([str(host_tools / "dlab-recorder"), "--all", "--out", str(tmp_path / "bad.dlr")],
                              env=env, capture_output=True, text=True, timeout=5)
        assert done.returncode != 0 and "invalid DLAB_SESSION" in done.stderr


def test_empty_discovery_recording_is_incomplete(tmp_path):
    path = tmp_path / "empty.dlr"
    path.write_text(json.dumps({"meta": {"kind": "recording", "discover": True, "components": []}}) + "\n" +
                    json.dumps({"summary": {}}) + "\n")
    report = inspect(load_recording(path))
    assert not report.complete
    assert any("no events" in problem.lower() for problem in report.problems)


def test_empty_discovery_recorder_exits_incomplete(tmp_path, host_tools):
    out = tmp_path / "empty-live.dlr"
    ready = tmp_path / "empty-live.ready"
    proc = subprocess.Popen([str(host_tools / "dlab-recorder"), "--all", "--out", str(out), "--ready", str(ready)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 5
    while not ready.exists():
        assert proc.poll() is None and time.monotonic() < deadline
        time.sleep(0.01)
    code, _ = stop(proc)
    assert code == 3
    assert not inspect(load_recording(out)).complete


@pytest.mark.parametrize("include_missing", [False, True])
def test_record_wrapper_accepts_expected_components(tmp_path, host_tools, include_missing):
    component = unique("wrapper")
    expected = component + ("," + unique("missing") if include_missing else "")
    out = tmp_path / "wrapper.dlr"
    script = Path(__file__).resolve().parents[2] / "scripts" / "dlab-record.sh"
    env = dict(os.environ, DLAB=str(host_tools), DLAB_COMPONENT=component, DLAB_QUIET="1")
    done = subprocess.run(["sh", str(script), "--components", expected, "-o", str(out), "--",
                           str(host_tools / "preload_victim"), "2"],
                          env=env, capture_output=True, text=True, timeout=15)
    assert done.returncode == (3 if include_missing else 0), done.stderr
    report = inspect(load_recording(out))
    assert report.complete is (not include_missing)
    if include_missing:
        assert any("never recorded" in problem for problem in report.problems)


def test_opened_expected_component_without_events_is_incomplete(tmp_path):
    path = tmp_path / "idle-component.dlr"
    meta = {"kind": "recording", "components": ["active", "idle"]}
    event = {"c": "active", "seq": 0, "t": 1, "pid": 1, "tid": 1,
             "k": "mark", "id": 1, "st": 1, "len": 0, "full": 0, "p": ""}
    summary = {"active": {"events": 1, "dropped": 0, "unread": 0, "opened": True},
               "idle": {"events": 0, "dropped": 0, "unread": 0, "opened": True}}
    path.write_text("\n".join(json.dumps(line) for line in ({"meta": meta}, event, {"summary": summary})) + "\n")
    report = inspect(load_recording(path))
    assert not report.complete
    assert any("idle" in problem and "no events" in problem.lower() for problem in report.problems)


def test_discovery_overflow_marks_recording_incomplete(tmp_path, host_tools):
    ready = tmp_path / "overflow.ready"
    out = tmp_path / "overflow.dlr"
    recorder = subprocess.Popen([str(host_tools / "dlab-recorder"), "--all", "--out", str(out),
                                 "--poll-us", "500", "--ready", str(ready)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 5
        while not ready.exists():
            assert recorder.poll() is None and time.monotonic() < deadline
            time.sleep(0.01)
        for i in range(65):
            produce(host_tools, f"overflow{i}", count=1, threads=1, slots=8)
        time.sleep(0.2)
        code, err = stop(recorder)
        assert code == 3, err
        report = inspect(load_recording(out))
        assert not report.complete
        assert any("__dlab_recorder_discovery_incomplete__" in problem for problem in report.problems)
        assert report.components["__dlab_recorder_discovery_incomplete__"].dropped == 0
    finally:
        if recorder.poll() is None:
            stop(recorder)
        # Only remove leftovers in this test's fresh namespace.
        prefix = f"dlabs-{os.environ['DLAB_SESSION']}-"
        for path in Path("/dev/shm").iterdir():
            if path.name.startswith(prefix):
                path.unlink(missing_ok=True)


@pytest.mark.parametrize("component", ["duplicate", "c" * 31])
def test_explicit_components_rejects_unlisted_duplicate_producers(tmp_path, host_tools, component):
    out = tmp_path / "duplicate.dlr"
    recorder = start_recorder(host_tools, [component], out)
    try:
        produce(host_tools, component, count=3, threads=1)
        produce(host_tools, component, count=4, threads=1)
        code, err = stop(recorder)
        assert code == 3, err
        assert "unlisted duplicate producer" in err
        report = inspect(load_recording(out))
        assert not report.complete
        assert report.components["__dlab_recorder_discovery_incomplete__"].dropped == 0
    finally:
        if recorder.poll() is None:
            stop(recorder)
        prefix = f"dlabs-{os.environ['DLAB_SESSION']}-"
        for path in Path("/dev/shm").iterdir():
            if path.name.startswith(prefix):
                path.unlink(missing_ok=True)
