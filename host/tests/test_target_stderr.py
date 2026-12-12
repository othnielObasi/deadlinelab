"""Every target program line-buffers stderr.

On QNX 8.0 an unbuffered stderr is written in pieces, so when several programs end at once
(replay-estop.sh stops the controller, log server, actuator and dlab-replay together) their
last messages arrived interleaved character by character and could not be read. Line
buffering makes each message one write. Seen on the QNX target on 2026-12-09.
"""
import re
from pathlib import Path

TARGET = Path(__file__).resolve().parents[2] / "target"
LINE_BUFFERED = re.compile(r"setvbuf\(\s*stderr\s*,\s*NULL\s*,\s*_IOLBF\s*,")


def programs():
    """The programs that run on the target: every source with a main(), tests excepted."""
    found = []
    for path in sorted(TARGET.rglob("*.c")):
        if "tests" in path.parts:
            continue
        if re.search(r"^int main\(", path.read_text(encoding="utf-8"), re.M):
            found.append(path)
    return found


def test_there_are_target_programs():
    names = {p.stem for p in programs()}
    assert {"dlab-recorder", "dlab-replay", "dlab-fault", "estop-controller", "log-server"} <= names


def test_every_target_program_line_buffers_stderr_first():
    for path in programs():
        text = path.read_text(encoding="utf-8")
        body = text[re.search(r"^int main\([^)]*\)\s*\{", text, re.M).end():]
        first = next(line.strip() for line in body.splitlines() if line.strip() and not line.strip().startswith("/"))
        assert LINE_BUFFERED.search(first), f"{path.relative_to(TARGET)}: main() must start with setvbuf(stderr, NULL, _IOLBF, 0)"
