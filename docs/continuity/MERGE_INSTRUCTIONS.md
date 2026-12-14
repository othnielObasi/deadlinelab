# Cumulative R2-offline integration

Read root AGENTS.md and DeadlineLab-AGENT-HANDOVER.md in full. The latter supersedes the R0 documentation-only integration scope, not the safety or evidence gates. Its snapshot hash refers to the original R2-offline archive before this handover was bundled.

1. Verify the extracted package with `sha256sum -c RELEASE_SHA256SUMS`.
2. Inspect local Git status and history; preserve dirty files and newer commits. Verify original baseline commit `02d37feff5763939480684873bb8909193277e0f` and create an isolated integration branch.
3. Three-way compare the original baseline, this snapshot and the current branch. Integrate all cumulative source, tests, build and documentation changes; preserve historical evidence and resolve conflicts semantically. Never blindly overwrite or force-push.
4. Rebuild all native producers, preload libraries and recorder together (shared-memory ABI 4). Preserve historical recording compatibility.
5. Follow the handover execution queue without intermediate approval. Run host and native gates where available; record actual results and external blockers separately. Do not weaken thresholds or claim stub evidence is native.
6. Keep main untouched until required gates and owner merge policy permit integration. Never commit credentials or sensitive payloads.
