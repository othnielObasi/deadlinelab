# Historical R2-offline integration

These notes describe an earlier integration snapshot. They are retained for historical context; for the current repository, see the [capability scope](../../README.md#capabilities-and-scope) and [verification guide](../VERIFICATION.md).

[R2-OFFLINE-SHA256SUMS](R2-OFFLINE-SHA256SUMS) records checksums from the original, unmodified handover package. Its paths are relative to that package's root. It is not a manifest for the current checkout and cannot validate files changed since integration.

The historical integration instructions called for preserving existing history and QNX evidence, rebuilding native producers and recorder together for the shared-memory ABI, and keeping host and QNX verification results distinct. The [implementation status](IMPLEMENTATION_STATUS.md), [pending implementations](PENDING_IMPLEMENTATIONS.md) and [external verification register](EXTERNAL_VERIFICATION_REGISTER.md) record historical checkpoints; individual entries may have since changed.
