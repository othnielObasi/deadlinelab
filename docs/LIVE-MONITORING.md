# Live monitoring

Live monitoring lets an engineer watch a running target recording from the served dashboard. The target writes a provisional status sidecar and flushes recorded events periodically. An explicitly started SSH relay reads those files and keeps a bounded recent sample on the host; the dashboard polls the local server for status and analytics. This is periodic monitoring, not a continuous event stream. The recorder and relay are separate processes, so stopping the relay does not stop the target application or recorder.

Live monitoring adds work to the target: live mode periodically flushes the recording and publishes status. It can affect scheduling and storage behavior. The existing recording-overhead results do not measure this live mode; measure its effect for the actual workload before relying on timings. QNX QEMU results do not establish physical hardware timing.

## Set up

Build and install the target and host tools as in the [README](../README.md#install-and-record). On the host, activate the same virtual environment and install the optional SSH dependency:

```sh
python3 -m pip install -e 'host[remote]'
mkdir -p runs
```

The SSH user needs read access to the target recording and its `.live.json` sidecar. The target host key must already be trusted by the host's SSH known-hosts file. `--known-hosts PATH` can select an additional known-hosts file. Unknown or changed host keys are rejected; the relay does not add them automatically. Use a target address, SSH account and key appropriate to your environment.

To calculate live deadline statistics, put your existing application deadline configuration in the run directory under the reserved name `live-deadlines.toml`:

```sh
cp deadlines.toml runs/live-deadlines.toml
```

See [Use it on your system](YOUR-SYSTEM.md#3-say-what-on-time-means) to define deadlines. Status is available without this file. Live analytics support up to eight deadlines and do not support device-path matching, whose earlier path history may be outside the sample. A deadline can be unavailable if required matching payload bytes are missing; check the displayed error and the full recording.

## Start a session

1. Start the dashboard on the host, then open [http://127.0.0.1:8765/](http://127.0.0.1:8765/) and enter the Lab view:

   ```sh
   dlab serve --dir runs
   ```

   This binds locally by default. For a shared dashboard, follow the [HTTPS and authentication instructions](DASHBOARD.md#authenticated-https-for-a-shared-dashboard).

2. On the QNX target, start the program using the installed wrapper. Replace the command and component names with those of your application:

   ```sh
   sh /tmp/dlab-bin/dlab-record.sh --live --components name1,name2 \
     -o /tmp/my-run.dlr -- ./your-program
   ```

   The named components must match those that actually emit recorded events. If the names are not known, omit `--components` to use discovery, but a complete discovery-mode recording does not prove that every intended producer joined. The wrapper also accepts `-t SECONDS` when the command is a launcher. The sidecar is `/tmp/my-run.dlr.live.json`; the original recording remains `/tmp/my-run.dlr`.

3. In a second host terminal with the same environment active, explicitly start the relay. Replace the SSH values and recording path:

   ```sh
   dlab live-follow --host my-target --user qnxuser \
     --identity ~/.ssh/my-key --recording /tmp/my-run.dlr --dir runs
   ```

   The relay waits up to 30 seconds for the initial sidecar by default. It reads over SFTP and writes local cache files; it does not write to or control the target. Its default polling interval is two seconds, and the dashboard refreshes every three seconds. The first status can appear stale until the server observes a subsequent recorder update. Use `dlab live-follow --help` for the port, known-hosts, interval and wait options. The recorder and relay do not connect automatically.

4. Watch the Live recording panel. The status gives the reported event and loss counts, component coverage and any error. For each configured deadline, the table and response-time chart show matched completed responses from the recent sample. The dashed line is the deadline; the time axis starts at the earliest retained event in the current sample, not at the start of the run. Expand the chart's observations table for its plotted values. These displays are provisional.

The latency distribution counts all matched completed responses in the current sample, not just the reduced chart points. Its disjoint buckets use boundaries at 25%, 50%, 75%, 100%, 125%, 150% and 200% of the configured deadline; the last bucket is above 200%. A value exactly on a boundary belongs to the lower bucket; the bucket ending at 100% is on time. Open the distribution table to inspect its counts.

The sample is bounded by bytes and event count, so it does not describe the whole run. When more than 300 responses are available, the plot shows the slowest measured response from each consecutive group; counts and percentiles still use the matched responses in the sample. The plotted points are not a count of misses. Missing, unanswered and in-flight responses cannot be determined reliably from this live window. A small-sample p99 is especially sensitive to individual observations and is not a worst-case bound.

If loss, missing components, sequence gaps or a sample boundary prevent reliable pairing, the affected deadline is marked unavailable instead of reporting a zero or a guessed response. Status and sampled events can reflect different instants. A zero observed dropped count is not proof that all intended events or components were captured.

The relay stops when it sees the recording's final summary. A stopped live panel still does not mean the recording has passed inspection. If the SSH connection is lost, the dashboard marks the relay as failed or the status as stale. There is no automatic reconnection: after checking the cause, restart the relay with the same arguments and `--replace-cache`, or use a new run directory. A lock file prevents concurrent relays in one directory; if a relay crashes and the lock remains, clear it only after confirming no relay is running there.

## Finish and verify

After the target wrapper has exited, copy the **original full recording** to the host and inspect it before analysis:

```sh
scp -i ~/.ssh/my-key qnxuser@my-target:/tmp/my-run.dlr ./my-run.dlr
dlab inspect-recording my-run.dlr
dlab deadlines deadlines.toml my-run.dlr -o runs
```

`dlab deadlines` rejects incomplete input. Review the inspection output, component coverage and any event loss before interpreting the results. Live observations are provisional and cannot accept a fix or replace the applicable replay and evidence gate.

The host relay's `live-status.json`, `live-recording.dlr` and `live-relay.json` are replaceable monitoring cache files in `runs/`; they are not the original recording. In particular, the bounded live sample deliberately omits the final summary and cannot be inspected as a complete recording. Existing cache files are not overwritten without `--replace-cache`. The full recording, sidecar and cache can contain application data; restrict access and handle them according to your environment's data policy.
