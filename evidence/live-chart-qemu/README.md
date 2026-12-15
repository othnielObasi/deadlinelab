# Live chart observations on QNX 8.0 QEMU

This is one functional end-to-end test using a synthetic native workload on
the QNX 8.0 QEMU target described in `target.txt`. A producer emitted 1,000
`live-native` mark events while `dlab-recorder --live` wrote a recording and
status. The host read the target's actual SFTP service through a pinned SSH
gateway channel; `follow_sftp` supplied the local cache and `LiveMonitor`
produced the provisional analytics snapshots in `observations.json`.

This test used a harness-created gateway channel. It did **not** establish
that the `dlab live-follow` CLI itself supports gateway traversal. It also
did not test the browser rendering, physical hardware, a representative
application, live-mode overhead, or a deliberately late response. No
production-readiness or hardware timing conclusion follows from this test.

The files are:

- `original.dlr` is the complete QNX recording; `original.dlr.txt` is its
  generated readable view. Its inspection reports 1,000 events and no
  recorded drops or sequence gaps for this run.
- `live-deadlines.toml` measures consecutive code-77 marks. The first,
  middle and final entries in `observations.json` are the exact selected
  observations at indices 0, 23 and 45 from the 46 captured snapshots. They
  contain 74, 549 and 999 matched responses; the latter two charts contain
  300 bucket-maximum points each. Counts from status and sampled events can
  reflect different instants; neither is a final verdict.
- `live-status.json` and `live-relay.json` are the final cached status files
  from the same run. `producer.c` is a **reconstruction**: the test
  harness's `200`-to-`1000` loop-bound change was applied to
  `native-producer.c` in the [earlier native source archive](../live-recorder-qemu/source.tar.gz).
  The gateway's actual compiler-input file was not archived, so this is not
  an independently verified copy of that file. `source-archive.sha256`
  identifies the referenced source archive. The harness reused the recorder
  binary from the earlier native live-recorder build.
- `derived-histogram.json` is an **offline derived artifact**, computed from
  `original.dlr` and `live-deadlines.toml` after the recording was archived.
  It is not a histogram captured during the historical live session. It counts
  all 999 completed consecutive-mark responses in eight deadline-relative
  buckets; each finite upper bound is inclusive and the last is above 200%.

From the repository root, run:

```sh
python3 evidence/live-chart-qemu/verify.py
```

The verifier reads the complete recording and independently recomputes the
consecutive-mark responses for the retained prefix in each selected snapshot.
It checks source, session and label binding, completeness, counts, latency
percentiles, each plotted point, each chart bucket maximum, and the offline
histogram. In particular, the maximum in each selected chart agrees with its
measured sample. The small selected set does not archive the other 43 snapshots
or the live SFTP session.
