# POSIX I/O to drivers, measured on a program we did not write

Most QNX code talks to its drivers through `open`, `read`, `write` and `devctl`: a CAN bus, a serial port, a sensor, a disk. This example shows DeadlineLab timing each of those calls on a program that knows nothing of it: QNX's own `dd`, from the QNX 8.0 target image, unmodified.

## How it is recorded

On QNX 8.0 the C library sends each of those calls to the driver as an I/O message (`_IO_READ`, `_IO_WRITE`, `_IO_DEVCTL` in `sys/iomsg.h`) through `MsgSend`, on the file descriptor. With `LD_PRELOAD=libdlab_preload.so`, that `MsgSend` is DeadlineLab's, so every call is recorded. The preload library also records each `open()` and `openat()` with its path, so every message is named by the device it went to.

`run-io.sh`, on the target, records `dd` twice:
- reading 2,000 blocks of 4 KiB from the disk, `/dev/hd0`, through QNX's disk driver;
- writing 100 blocks of 64 bytes to the serial port, `/dev/ser1`, through the serial driver.

## What it found

[io-deadlines.toml](io-deadlines.toml) times each call with `pair = "call"`, from the request to its own return. On the same QEMU target as the rest of the evidence ([evidence/target.txt](../../evidence/target.txt)). QEMU timing is not hardware timing.

| What | Result | Evidence |
| --- | --- | --- |
| Recording | 8,670 events, none dropped; `--suggest` names each flow: `read /dev/hd0`, `write /dev/null`, `read /dev/zero`, `write /dev/ser1` | [io.dlr](../../evidence/io/io.dlr) |
| Disk reads, 1 ms budget | 3 of 2,000 over; typical 12.8 µs, slowest 1% 489.8 µs, worst 4,497.0 µs. Most reads take microseconds; a few take milliseconds, the rare tail a normal test never sees | [results-disk-read.jsonl](../../evidence/io/results-disk-read.jsonl) |
| Serial writes, 1 ms budget | 99 of 100 over; typical 1,764.3 µs, worst 3,015.9 µs: each 64-byte write waits for the serial driver | [results-serial-write.jsonl](../../evidence/io/results-serial-write.jsonl) |
| Checked against the program's own clock | `dd` reports 0.093 s for the disk copy and 0.194 s for the serial one; the recorded span of its reads and writes is 92.2 ms and 193.7 ms | [dd-disk.txt](../../evidence/io/dd-disk.txt), [dd-serial.txt](../../evidence/io/dd-serial.txt) |

`make check` recomputes both results files from the recording and checks `dd`'s own times against it.

## Run it yourself

Build with `make target`, copy `dlab-recorder`, `libdlab_preload.so` and `run-io.sh` to `/tmp/dlab-bin/` on a QNX 8.0 target, and as root:

```sh
sh /tmp/dlab-bin/run-io.sh                     # DISK=/dev/hd0 SERIAL=/dev/ser1 by default
```

Copy `/tmp/dlab/io/` back, then:

```sh
dlab deadlines --suggest io.dlr                                  # each operation, with its device
dlab deadlines examples/posix-io/io-deadlines.toml io.dlr -o runs
```

For your own program, write the deadline the same way: `event = "send"`, `io = "read"` (or `write`, `devctl`...), `path = "/dev/your-device"`, and `pair = "call"`.
