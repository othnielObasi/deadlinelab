# Dashboard

`dashboard/index.html` is one self-contained file: no build step, no framework, no server required.

It is one application with two views that share the same data, theme and top bar:

| View | URL | What it is |
| --- | --- | --- |
| Overview | `#` (the root) | The landing page: the one story, a replay of the current run's worst stop, how it works, QNX mechanisms, measured results, and how to run it |
| Lab | `#lab`, or `#lab/<section>` such as `#lab/gate` | The working dashboard for inspecting runs |

The Overview's Results section lists only runs measured on a QNX target. To update the pipeline status or add links to the repository, video and codelab, edit the `PIPELINE` and `LINKS` constants near the end of the file; empty links are not shown.

## Standalone and served modes

The page is fully self-contained: one HTML file with its script, styles and font inside it. It makes no requests to any other site, so it works on isolated lab networks. A test fails if an external link is ever added.

When served by `dlab serve`, the page runs in **production mode**:

| Behaviour | Production (`dlab serve`) | Standalone (opened as a file or on GitHub Pages) |
| --- | --- | --- |
| Data | Live runs from the server only | Demo data until files are loaded |
| Server unreachable at start | "Cannot reach the DeadlineLab server" with a Try again button. Never demo data | Not applicable |
| Connection lost later | Keeps the last data, marked stale with the time it was received; recovers automatically | Not applicable |
| No runs yet | "No runs yet", waiting for files to arrive | Not applicable |
| Load files and drag-and-drop | Off | On |

The server also sends a strict Content-Security-Policy: only the page's own script may run (pinned by its SHA-256 hash), and the page may only talk back to the server it came from. It sends `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` and `nosniff`, and answers `GET /api/health` for monitoring.

It answers only requests addressed to it by IP address, by `localhost`, or by a name you allow (the `Host` header), and refuses others with 421. This stops DNS rebinding, where a web page on another site points its own hostname at your machine to read run files through your browser. To open the server by a machine name, such as a lab PC's hostname, add `--allow-host NAME`.

Response times are computed from the raw `ClockCycles()` stamps, exactly as the target does, not from the rounded `response_us` field. A results file with no trials (the run stopped before any stop arrived) is listed as a file problem rather than shown as "all 0 stops on time".

The server ships its own copy of the page inside the Python package (`host/dlab/web/index.html`), so `pip install` works without the repository. `make web` refreshes that copy from `dashboard/index.html`; `make host` and `make test` run it automatically, and a test fails if the two copies differ.

**Network access:** local serving defaults to `127.0.0.1` without sign-in. Non-loopback binding requires an authentication file and TLS. The optional built-in account is a single shared account; it does not provide roles, per-user audit or rate limiting. Use a suitable managed access gateway when those capabilities are needed.

## Live recording status and recent analytics

The served dashboard can also show provisional recorder status, deadline statistics, response-time plots and latency distributions from a bounded recent sample. Plots use observed matched responses and disclose reduced point sets; an unavailable pairing is not a zero. This is periodic polling, not a continuous event feed or a verified result. [Set up live monitoring](LIVE-MONITORING.md) for the explicit target and SSH relay commands, configuration, failure behavior and evidence limits. Opening the dashboard by itself does not start a recording or a relay.

## Authenticated HTTPS for a shared dashboard

The default `dlab serve` binds to loopback and does not require a sign-in. For a non-loopback listener, create a single-account credential file outside the repository and supply a TLS certificate and private key:

```sh
mkdir -p ~/.config/deadlinelab
umask 077
python -m dlab.web_auth ~/.config/deadlinelab/dashboard-auth.json --username engineer
dlab serve --dir runs --host 0.0.0.0 --allow-host lab.example \
  --auth-file ~/.config/deadlinelab/dashboard-auth.json \
  --tls-cert /path/to/certificate-chain.pem --tls-key /path/to/private-key.pem
```

The first command prompts for a password and does not overwrite an existing credential file. Use a certificate trusted by clients and valid for the address they open; protect the credential file and private key with operating-system access controls. The built-in login uses HTTP Basic over TLS for non-loopback access. It is a single shared account without per-user audit, roles or rate limiting; use an appropriate managed gateway if those are required. A reverse proxy exposing the local server also needs its own authentication and TLS configuration.

## Verify evidence

In served mode, **Verify available evidence** asks the local server to recompute supported evidence in the selected run directory. It can inspect recordings and their loss and payload completeness, compare selected application observations, recompute private replay fidelity and scenario gates, and check a scenario lock against fresh evidence. A gate is elevated only when the supplied evidence verifies and the displayed arms match that evidence. A source label is a claim in the files, not independent authentication of their origin. Verification is a point-in-time snapshot that expires after 30 seconds; rerun it when files change. A complete discovery-mode recording does not prove every intended producer joined. Application comparisons are recomputed from supplied observations, whose original capture provenance is not authenticated here.

For the committed ADAS example, start `dlab serve --dir evidence/adas-replay` and select **Verify available evidence**. A private-replay bundle can contain `plan.json`, `replay.json` and `fidelity-config.json` with a `tolerance_ns` field. A scenario bundle contains `scenario.json`, `gate.json` and its `evidence/` folder; a scenario lock bundle uses `lock.json` and fresh `evidence/`. Missing or invalid evidence remains Unconfirmed or inconclusive. General application equivalence is not inferred from selected cases.

## Shareable links

The address always records what you are looking at: `#lab?run=fixed&compare=inherit&trial=5281`, optionally with a section (`#lab/timeline?run=...`). Opening the link restores the same run, comparison and selected stop. **Copy link** in the selected-stop bar copies it.

## Working in the lab

One **selected stop** drives every section. Selecting a stop updates the replay, the selected-stop bar, the markers on both charts, the thread timeline, the minimal cause and the evidence gate. Sections with no data for that stop say so and offer to select a stop that has it.

| To | Do this |
| --- | --- |
| Select a stop | Click a red dot or a column in the every-stop chart, use Worst stop, Typical stop or the trial box, or use Select in the late-stop table |
| Step through late stops | Previous and Next in the selected-stop bar, or focus the every-stop chart and press the left and right arrow keys |
| Zoom | Drag across the every-stop chart or the thread timeline. Double-click, Escape or Reset zoom to go back. A zoomed chart pans to follow the selected stop |
| Animate | Animate in the selected-stop bar visualizes the recorded timing at 1/400 speed; it does not launch a target replay |

Late-stop dots are keyboard-focusable when the visible view has 300 or fewer late results; they show their tooltip on focus. In dense views the chart groups late markers by time and displays an actual slowest late result from each group. The late-results, latency-tail, thread-activity and margin tables provide alternatives to the plotted views; tables cap displayed rows and state when they omit rows. The replay animation also has a text readout. Live response charts provide a separate table of the plotted observations.

## Four ways to open it

| How | Data shown | Use it for |
| --- | --- | --- |
| Open the file directly, or host it on GitHub Pages | Synthetic demo data, bannered on every view | Showing the design; the hosted explorer |
| **Load files** button, or drag files onto the page | Result files you copied from the target | Looking at a real run with no setup |
| `dlab serve --dir runs` then open http://127.0.0.1:8765/ | Everything in `runs/`, refreshed every 3 seconds, in production mode | Live and deployed use |
| `dlab report runs/results-*.jsonl -o report.html` | The files you name, inside the page: a snapshot, no server, no network requests | Sharing results by email, chat or ticket, or carrying them into an isolated lab |

Add `?source=demo` to the URL to force demo data even when served.

## Honesty rules the page enforces

- Demo data carries a banner saying nothing on the page was measured on QNX.
- Any run whose `meta.source` is not `qnx-target` is named in a warning banner.
- A comparison of two live runs is **Unconfirmed**. In the Lab, a stored gate verdict is not accepted merely because a file claims it: the server must recompute it from the underlying evidence, or it is shown as Unconfirmed. The overview can show a ledger verdict as **Reported**, which identifies the file claim and does not assert a server check.
- Statistics match `host/dlab/stats.py` exactly (Wilson intervals, Newcombe difference, linear-interpolation percentiles).

## Files

One run per `<mode>`. Only `results-<mode>.jsonl` is required; each optional file switches on its section. A lab section that no loaded run has data for is hidden; one that another run has data for says which runs, and opens them.

| File | Written by | Section |
| --- | --- | --- |
| `results-<mode>.jsonl` | `estop-actuator` (Phase 1) | Headline, stop replay, every stop, tail curve, comparison |
| `faults-<mode>.jsonl` | `dlab-fault` (Phase 1) | Interference bands on the every-stop chart |
| `trace-<mode>.json` | Trace capture (Phase 2) | Thread timeline |
| `minimal-<mode>.json` | `dlab minimize` (Phase 3) | Minimal cause |
| `margin-<mode>.json` | `dlab margin` (Phase 3) | Margin map |
| `gate-<mode>.json` | Evidence gate (Phase 3) | Evidence gate |
| `ledger-<name>.json` | `dlab ledger` | The overview's evidence table and second system, run names, and the run the lab opens on |

### results and faults (JSON lines)

The formats written by the Phase 1 target programs, unchanged. First line `{"meta": {...}}`, then one object per line. Timestamps are `ClockCycles()` values; `meta.cycles_per_sec` converts them.

### trace-<mode>.json

```json
{
  "kind": "trace", "source": "qnx-target", "trial": 5281,
  "deadline_us": 5000, "response_us": 6702.4, "window_us": [-540, 7200],
  "lanes": [
    { "name": "estop-controller", "priority": 40, "spans": [
      { "state": "running", "t0": 14.2, "t1": 18.2 },
      { "state": "blocked", "t0": 18.2, "t1": 5870.0, "note": "waiting for the log server to reply" }
    ] }
  ]
}
```

`state` is `running`, `ready` (could run, another thread has the CPU) or `blocked`. Times are microseconds relative to the stop signal.

A trace file may also hold several traces, one per stop: `{"kind": "traces", "traces": [ {trace}, {trace} ]}`. The lab shows the trace for whichever stop is selected.

### minimal-<mode>.json

```json
{
  "kind": "minimal_cause", "source": "qnx-target", "trial": 5281,
  "recorded_events": 4812, "replays_per_test": 10,
  "causing_events": [
    { "t_us": -340, "what": "The CPU hog starts a 6 ms burst at priority 30",
      "evidence": "Without this burst the stop is on time in 10 of 10 replays" }
  ],
  "conclusion": "Plain-language explanation of the chain."
}
```

`dlab shrink` ([PHASE3.md](PHASE3.md)) writes this file and adds `verdict` (Minimal cause confirmed, Partial or Unconfirmed), `reason`, `margins`, `replay_timing` and `experiments` (every replay run it rests on). The page shows the file-reported candidate events but keeps the verdict Unconfirmed until its underlying experiments can be independently checked.

### margin-<mode>.json

```json
{
  "kind": "margin", "source": "qnx-target", "deadline_us": 5000, "step_us": 50, "replays_per_step": 10,
  "messages": [ { "message": "Log request", "from": "estop-controller", "to": "log-server", "margin_us": 1150 } ]
}
```

### gate-<mode>.json

```json
{
  "kind": "gate", "source": "qnx-target", "baseline": "fixed", "variant": "inherit", "trial": 5281,
  "change": "Let the log server inherit its caller's priority",
  "proposed_by": "AI diagnostician", "textbook_fix": "Priority inheritance",
  "stages": [
    { "name": "Validity", "detail": "In the allowed catalogue", "pass": true },
    { "name": "Smoke", "detail": "10 replays per arm", "trials": 10, "baseline_misses": 10, "variant_misses": 0, "pass": true },
    { "name": "Full", "detail": "1,000 interleaved replays per arm", "trials": 1000, "baseline_misses": 962, "variant_misses": 0, "pass": true },
    { "name": "Solo", "detail": "200 replays of the fix alone", "trials": 200, "variant_misses": 0, "pass": true }
  ],
  "verdict": "Fix accepted"
}
```

`pass` may be `true`, `false` or `null` (stage not run). `verdict` uses the fixed labels: Reproduced, Minimal cause confirmed, Fix accepted, Partial, Unconfirmed.

`dlab gate` ([PHASE3.md](PHASE3.md)) writes these files, with the two Full arms as `results-fix-<variant>-before.jsonl` and `results-fix-<variant>.jsonl` (named in `baseline` and `variant`), and adds optional fields the page shows when present: `diagnosis` (the proposer's reading of the evidence, labelled as such, never as a measurement), `reason` (why this verdict) and `replay_timing` (`timer`, `worst_signal_late_us`, `worst_burst_start_us`, `limit_us`, `runs`). The Lab shows an accepted gate verdict only after the server recomputes the gate and binds the displayed arms to its evidence. The overview can also show a verdict attributed to the ledger as **Reported**; this is not a server verification. Standalone file claims remain Unconfirmed in the Lab; `make check` separately recomputes committed gates.

## `dlab serve` endpoints

| Endpoint | Returns |
| --- | --- |
| `GET /` | The dashboard |
| `GET /api/runs` | `{"runs": [{"id", "files": [{"name", "kind", "mtime", "size"}]}], "extras": [ledger files]}`; a run is listed once its results file exists |
| `GET /api/live` | Provisional status and bounded recent deadline statistics for the configured live session; unavailable, stale and error states are explicit |
| `GET /api/file?name=NAME` | One run file. Only names matching the patterns above, directly inside the runs folder, are served |

The server binds to 127.0.0.1 by default and uses only the Python standard library. The optional SSH live relay is a separate process with an optional dependency; see [live monitoring](LIVE-MONITORING.md).

## The evidence ledger

`dlab ledger [evidence] -o runs/` recomputes the repository's headline results from `evidence/` and writes `ledger-qnx.json`: one row per step (measure, replay, shrink, prove, reject, lock, second system) with its verdict, numbers and evidence files; the second system's counts; a readable name for every run the site serves; and the run, comparison and trial the lab opens on. Nothing in it is typed in: it uses the same functions as `make check`, leaves out a step whose evidence is missing, and lists anything that does not add up under `problems` (and exits 1). The page shows a ledger only if its `source` is `qnx-target` and it has no problems.

`scripts/site-data.sh OUT` assembles a folder for `dlab serve` from `evidence/` alone: the results, companion files, matching gate replay folders, ADAS runs under distinct names, and the ledger. The public dashboard is served from it. An existing gate folder is reused only if it is a safe, exact match; if it differs or contains symlinks, assembly fails without replacing it. Choose a fresh output directory in that case. Output must be outside `evidence/`.
