# Live recorder smoke test on QNX 8.0 QEMU

This is one native functional smoke test of the recorder's opt-in `--live`
mode, run on the QNX 8.0 QEMU/KVM target identified by `target.txt`. It is
not a measurement of live monitoring overhead or a physical-hardware test.

`source.tar.gz` contains the source used for the native build, the small
`native-producer.c`, and the `native-test.sh` harness. `sources.sha256`
lists hashes of every archived source. The producer starts the `live-native`
component and emits 200 `mark` events. The harness starts the recorder with
an explicit component list, `--live`, and a fresh session, waits for it to
be ready, and starts the producer. It copies the sidecar twice while the
producer is still alive, checks that the recording has flushed at least one
event during capture, then stops the recorder and saves the final sidecar.
The exact harness and producer are in the archive. The build used the QNX
SDP 8.0 environment and these commands from the extracted archive root:

```sh
libs="target/libdlab_ipc/dlab_ring.c target/libdlab_ipc/dlab_ipc.c target/libdlab_ipc/dlab_plan.c"
qcc -Vgcc_ntox86_64 -O2 -Wall -Wextra -Werror -std=gnu11 -Itarget/include \
  -o dlab-recorder target/dlab-recorder/dlab-recorder.c $libs
qcc -Vgcc_ntox86_64 -O2 -Wall -Wextra -Werror -std=gnu11 -Itarget/include \
  -o live-producer native-producer.c $libs
```

The sidecars share the final recording's session and label. The first and
second recording snapshots report 48 and 143 observed events respectively;
the stopped sidecar reports 200. The raw recording's final summary and
`recorder.log` report 200 events, zero drops and zero unread events. The
snapshots are provisional observations, not independent proof of complete
capture. The `live.dlr.txt` file is generated from the full raw recording by
`scripts/readable-recordings.py`.

This check does not test SFTP, dashboard behavior, adverse storage or network
conditions, representative workloads, or any timing perturbation from live
mode. It does not establish hardware performance or production suitability.
