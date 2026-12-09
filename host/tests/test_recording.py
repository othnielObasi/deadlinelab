"""The recorder, run for real: a producer process writes through the
recording wrappers into shared memory, and dlab-recorder (another process)
drains it to a file. Built and run on Linux with test-only QNX stand-ins."""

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


def test_stale_ring_from_an_earlier_run_is_removed_not_recorded(tmp_path, host_tools):
    # Regression: a ring left behind by an earlier run looks valid. The recorder
    # used to attach to it, record its old events, and miss the new run's ring.
    comp = unique("unit-stale")
    produce(host_tools, comp, count=10, threads=1)              # leaves /dlab-<comp> behind
    out = tmp_path / "recording.dlr"
    rec = start_recorder(host_tools, [comp], out)
    produce(host_tools, comp, count=3, threads=1)               # the "new run"
    code, err = stop(rec)
    assert code == 0, err
    assert "removed a stale ring" in err
    report = inspect(load_recording(out))
    assert report.complete, report.problems
    assert report.components[comp].events == 3 * 2 + 1          # only the new run's events
    assert not (tmp_path / "recording.dlr.ready").exists()      # handshake file is cleaned up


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
    stop(rec)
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
    out = tmp_path / "env.dlr"
    rec = start_recorder(host_tools, [name], out)
    env = dict(os.environ, LD_PRELOAD=str(host_tools / "libdlab_preload.so"), DLAB_QUIET="1",
               DLAB_COMPONENT=name)
    env.pop("DLAB_RECORD", None)
    seen = subprocess.run([str(host_tools / "preload_victim"), "env"], env=env,
                          capture_output=True, text=True, check=True).stdout.strip()
    assert seen == "(unset)"
    env["DLAB_RECORD"] = "1"                                      # a value the user set is kept
    seen = subprocess.run([str(host_tools / "preload_victim"), "env"], env=env,
                          capture_output=True, text=True, check=True).stdout.strip()
    assert seen == "1"
    code, err = stop(rec)
    assert code == 0, err


def test_record_everything_finds_programs_without_a_list(tmp_path, host_tools):
    # --all removes rings left by earlier runs, then records every program
    # that starts recording, linked or preloaded.
    produce(host_tools, unique("unit-left"), count=3, threads=1)   # stale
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
    assert "removed a stale ring" in err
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
