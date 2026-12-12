"""readable-recordings.py [--check] - a readable view beside each recording in evidence/.

A recording (.dlr) is one JSON line per message with its first bytes in hex: complete, but
120,000 lines are more than GitHub will show and nobody can read them raw. This writes
<recording>.dlr.txt beside each one: what its message types mean, its summary, its first 80
events in plain words, and every message flow, all made by dlab from the recording itself.

  python3 scripts/readable-recordings.py           write the views
  python3 scripts/readable-recordings.py --check   exit 1 if a committed view differs (make check)

SPDX-License-Identifier: Apache-2.0
"""
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
EVENTS = 80

E_STOP = ("Message types (target/include/dlab_common.h): 0x1001 stop signal, estop-sensor -> estop-controller; "
          "0x1002 log call, estop-controller -> log-server; 0x1003 stop command, estop-controller -> estop-actuator. "
          "0x0101 and 0x0116 are QNX's own _IO_READ and _IO_CLOSE (sys/iomsg.h).")
ADAS = ("Message types (examples/adas-pipeline/adas.h): 0x0201 frame, camera -> perception; 0x0202 objects, "
        "perception -> planner; 0x0203 brake command, planner -> brake-ecu; 0x0301 map query, planner -> map-server; "
        "0x0302 map-tile update, hmi -> map-server.")
IO = ("QNX I/O messages (sys/iomsg.h): 0x0100 connect, 0x0101 read, 0x0102 write, 0x0116 close; "
      "each named by the device its descriptor was opened on.")
KEYS = {"recording-fixed.dlr": E_STOP, "preload-run.dlr": E_STOP, "adas.dlr": ADAS, "io.dlr": IO}


def dlab(*args: str) -> str:
    env = dict(os.environ, PYTHONPATH=str(ROOT / "host"))
    out = subprocess.run([sys.executable, "-m", "dlab.cli", *args], cwd=ROOT, env=env,
                         capture_output=True, text=True).stdout
    return "\n".join(line for line in out.splitlines() if not line.startswith("Event log:")).rstrip() + "\n"


def view(rec: pathlib.Path) -> str:
    rel = rec.relative_to(ROOT).as_posix()
    head = [f"A readable view of {rel}, made from the recording by scripts/readable-recordings.py:",
            f"  dlab inspect-recording {rel} --events {EVENTS}",
            f"  dlab deadlines --suggest {rel}",
            "The recording itself holds every event, with the first bytes of each message.",
            "", KEYS.get(rec.name, ""), ""]
    return "\n".join(head) + "\n" + dlab("inspect-recording", rel, "--events", str(EVENTS)) + "\n" + \
        dlab("deadlines", "--suggest", rel)


def main() -> int:
    check = "--check" in sys.argv[1:]
    recordings = sorted((ROOT / "evidence").rglob("*.dlr"))
    differ = []
    for rec in recordings:
        target = rec.with_name(rec.name + ".txt")
        text = view(rec)
        if check:
            if not target.is_file() or target.read_text(encoding="utf-8") != text:
                differ.append(target.relative_to(ROOT).as_posix())
        else:
            target.write_text(text, encoding="utf-8", newline="\n")
            print(f"wrote {target.relative_to(ROOT).as_posix()}")
    if check:
        if differ:
            print("readable views that do not match their recordings (run scripts/readable-recordings.py):")
            print("\n".join(f"  {d}" for d in differ))
            return 1
        print(f"{len(recordings)} readable views match their recordings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
