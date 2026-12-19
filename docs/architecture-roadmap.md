# Architecture implementation roadmap

Phase 0 establishes the starting point at `a8b1639`. Later rows are proposals for internal migrations. The sequence is separate from the historical [product roadmap](development-roadmap.md).

The [Phase 1 workflow engine](workflow-orchestration.md) implements scheduling and recovery for new DAG runs. Steps 3 and 4 below still cover adoption by existing standalone services and reconciliation of clipping child projects. The numbered steps are migration dependencies, independent of release phases.

[Current architecture](current-architecture.md) · [Proposed architecture](proposed-architecture.md) · [Debt register](technical-debt.md) · [Baseline](baseline-test-report.md)

## Dependency order

| Step | Requires | Scope and deliverable | Exit evidence |
| --- | --- | --- | --- |
| 0 · Audit and baseline | Existing checkout | Completed the module map, build and regression checks, package and Shorts smoke tests, performance measurements and risk register. Added an offline architecture check. | 296 tests passed. Browser-generated preview and export decoded. CPU and NVENC results are recorded. No critical product failure was reproduced. |
| 1 · Protect compatibility | 0 | Save representative v1 manifests, timeline transitions, minimal OpenAPI and MCP fixtures, media checks and an isolated install test. Separate fast checks from tests requiring codecs, browsers, weights or hardware. Address D9 and inventory D10. | Fresh builds open old fixtures. CI records skips by dependency. All seven engines and both MCP access modes have coverage. Establish latency distributions for D5 and scratch space measurements for D7. |
| 2 · Separate contracts | 1 | Move shared camera and visual commands, results and edit orchestration out of API modules. Migrate Director, clipping and MCP adapters in small groups. Generate checked browser wire types. Address D1, D6 and D8. | No Director or MCP contract import initializes API services. Existing tool names, request validation, scope denials, server responses and saved plan behavior match the fixtures. |
| 3 · Unify media admission | 2 | Centralize busy reasons, worker lifetime, progress, cancellation and shutdown. Migrate exports first, then analysis, speech, tracking, segmentation and capture. Replace browser and batch error-string matching. Address D2. | Contending jobs cannot both acquire the slot. Stale edits never retry as busy. Cancellation, failed startup and API shutdown release resources exactly once. |
| 4 · Recover jobs and child state | 3 | Add the execution index and file reconciliation. Preserve Director receipts and clipping checkpoints. Reconcile the child manifest and review record after interrupted commits. Address D3 and D4. | Restart finds previous successful outputs. Kill tests before and after publication leave no phantom success, duplicated edits or stale approval. An older runtime still opens the original projects. |
| 5 · Consolidate editor reads | 2 | Give project state, timeline revisions and job polling explicit owners. Test conditional refresh on asset-only changes. Address D5 and the transport part of D6. | Compare read counts, bytes, latency and lock time against step 1. Two clients observe edits and imports, stale writes still return 409, and switching projects cancels old polls. |
| 6 · Separate render planning | 3 | Extract timeline-to-frame, audio sample and layout calculations. Keep the existing FFmpeg path as the comparison. Isolate shared React primitives. Address D6 and D7. | Compare preview and final frames, audio, caption boundaries, scene order, portrait crops, memory, scratch bytes and both encoders. Exercise software fallback and render cancellation. |
| 7 · Optimize measured costs | 4, 5, 6 | Prioritize the largest observed cost among manifest validation, work-directory scans, duplicate decode, intermediate files and browser startup. Change one variable per comparison. | Same-host paired runs improve the selected metric without breaking output checks, restart behavior, memory guards or offline editing. Keep the old path if results are inconclusive. |
| 8 · Validate deployment | 7 | Exercise installation, repair, upgrade, rollback, browser capture and runtime shutdown on supported platforms. Reconcile optional runtime configuration and asset provenance. Address D9–D11. | Publish a platform matrix with explicit unsupported cases, verified project preservation, mocked credential boundaries and recorded distribution decisions before expanding support. |

Steps 5 and 6 may proceed independently once their prerequisites pass. Step 4 has priority because the restart gap is reproducible. Optimizing before the recovery and parity tests would make performance changes harder to attribute.

## How to ship each change

- Route one operation through the new code at a time. Compare deterministic results on disposable projects and run only one writer. Keep the previous adapter selectable during the migration.
- Run the baseline suite and the affected end-to-end fixture. Record commit, host, versions, skips, sample count and actual measurements. Investigate variance before setting performance thresholds.
- Stop rollout on source mutation, lost history, stale approvals, changes in scope, invalid clocks or incomplete audio. Restore the previous adapter or CLI generation and verify integrity and revision against the pre-change snapshot.
- Treat incompatible storage changes, heavier concurrency and expansion of third-party access as separate decisions. None is necessary to start step 1.
