# Verification and release checks

DeadlineLab's host tests and evidence checks run on Linux. They do not require a QNX SDK; building target programs does.

```sh
make test           # C tests with QNX stubs and the host test suite
make check          # code, dashboard, repository and committed evidence checks
make check-release  # also treats pending manual or evidence checks as failures
```

Use the final summary: a passing `make check` may still list pending checks. `make check-release` is stricter; resolve or explicitly report failures and pending checks before release. See [results](RESULTS.md) and the [evidence index](../evidence/README.md) for the measurements and their source files.

## What the automated checks cover

- Host and C tests, sanitizer runs, shell syntax and QNX build-rule coverage. Linux stub tests do not establish native QNX behaviour.
- The packaged dashboard copy, self-contained resources, local server and request-host checks. Run `make web` after editing `dashboard/index.html`.
- Repository licence, README prerequisites, and checks for secrets or personal data in the working tree. Keep credentials and captured sensitive payloads out of commits.
- The committed evidence and source labels, recording integrity, replay fidelity, e-stop reduction and fix gates, and regression-lock results. Individual gates can be pending when evidence is absent.

## Manual review

- Open the dashboard in a browser at desktop and phone widths, in light and dark themes. Check navigation, keyboard focus, charts, warnings and live updates.
- Confirm the repository and licence are public, the project description identifies the QNX connection, and the selected submission category is correct. Check that the public demo video is under three minutes and that its link is set in the dashboard.
- Review the actual CI run rather than assuming a configured workflow passed. The QNX timing workflow uses a self-hosted target runner.

## QNX and evidence scope

The published measurements were made on QNX 8.0 in QEMU; they are not physical-hardware timing results. Native builds require QNX SDP 8.0 and `qcc`; see the [setup guide](YOUR-SYSTEM.md) and [target details](../evidence/target.txt). The accepted end-to-end fix workflow is demonstrated for the e-stop scenario. The ADAS private stand-in gate remains Unconfirmed, and selected matching observations do not establish general application equivalence.

Preserve the distinction between measured results, file-reported claims and verified gate verdicts. Treat a live before-and-after comparison and an AI proposal as hypotheses until an appropriate gate checks them. Do not treat missing data, incomplete recordings or Linux stub output as native proof. See [results](RESULTS.md) and [private stand-in replay](continuity/STAND_IN_REPLAY.md).
