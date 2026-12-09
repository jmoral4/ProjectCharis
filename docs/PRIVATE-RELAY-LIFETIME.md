# Windows creation and interruption evidence

## Assessment before implementation

Base a1b2dfc. SEC-002, SEC-003, SEC-005 and RES-003 cover authority
inherited at process creation, unexpected executable images and replies
after cancellation. A late sample can miss a transient handle or library.
Use synthetic prompts only, a pinned archive and a disposable profile.
Keep inspection outside the deployed package. Bind observations to the
specific parent and child, bound event counts, memory reads and deadlines,
and fail closed on missing controls, ambiguous events or process reuse.
Keep handles, addresses, environment values and output out of reports.

Run interruption tests without a debugger or extra job handle. Interrupt
only the verified attempt during real output, require rejection, check
process exit against one five-second deadline and look for remaining
descendants. Exercise normal inference separately. Use Windows debug
events for a separate creation-time run, check an unconfined marker and
sentinels and exercise short-lived DLL load and unload. Reject partial
traces and wrong identities. Close event files and test pipes, release
the profile and staging on exit. Use Windows x64 only. These tests cannot
authorize a release or replace independent review.

For W01–W04, a token substitution, stale process or append-only grant
could invalidate a denial. Compare the effective thread SID and capabilities
with the live process, bracket probes with liveness checks, and test separate
write and append opens with successful controls and no data mutation.

## File controls

On 8 December 2026 ET the [Mac assessment](CORE-RETENTION-AND-FILE-REVIEW.md)
supported the effective-token method for the two direct read denials.
It identified a missing append-only probe. The [expanded observer](../scripts/observe-windows-runtime.py)
at b0a680a checks the live engine and effective SID and zero capabilities
before and after the opens. Both runs returned access denied for the two
owner reads, both overwrites and both append-only opens. Six owner controls
and two staged read controls succeeded each time. A final rehash matched.
The [expanded report](evidence/2026-12-08-containment/windows-access-expanded.json)
has SHA-256 `f0a38daa722ae356b1f9a130d987b202636c9fefeb112b189a14676df97b65f1`.
The independent assessment predates the expanded write probes.

## Interruptions

Windows x64, Python 3.12.11, same packaged runtime as the
[baseline](evidence/2026-12-08-containment/windows-bound.json).
Run from the checkout with the qualified local weights and fresh report paths.

```powershell
python scripts/observe-windows-runtime.py --model $gguf --report relay/dist/containment/access-expanded.json
python scripts/check-windows-lifetime.py --model $gguf --report relay/dist/containment/lifetime.json
python -m unittest tests.test_windows_lifetime tests.test_windows_observer
```

The [lifetime harness](../scripts/check-windows-lifetime.py) temporarily
wraps the packaged collector to retain the actual launcher object. It runs
the original collector and checks the staged engine path and liveness
at the first generated digit. Each mode uses a fresh request and profile.
The timer includes adapter failure, engine exit and the process tree check.

| Trigger | Launcher exit | Time to observed cleanup |
| --- | --- | --- |
| Adapter cancellation by request ID | 1 | 1.125 s |
| Close supervisor input pipe | 1223 | 0.953 s |
| Kill the live launcher | 1 | 0.875 s |

All three attempts raised the expected provider error. No later stream
callback, accepted answer or surviving child was observed. Staging was
removed. The [report](evidence/2026-12-08-containment/windows-lifetime.json)
has SHA-256 `5aff4b0452f0180b46867fdf83dab655fa73bcde03d0b2a47afcaffa78dfd065`.
Seven focused tests passed, including rejection of a five-second result,
an unexpected exit, a surviving child, a late chunk or an accepted answer.
The test covers adapter return and streaming. Core late delivery remains
covered separately by [E04 controls](E04-CORE-EVIDENCE.md).

## Recovery gaps

Two early versions of the observer raised during the first output callback
when process snapshots showed extra children. The Windows process tree
also showed a console host under each native process. Both aborts reported
access denied deleting the engine and five DLLs. The six leftover files
in each directory matched their pinned hashes and were removed manually.
This is consistent with teardown racing image release. The cause needs
confirmation and a bounded cleanup and restart regression under R04.

A separate experimental debugger stalled while following console hosts.
Stopping the debugger released the suspended processes. The disposable
profile was matched to its staging ACL, the inventory was rehashed, the
grant revoked and the profile and workspace removed. A second trace
rejected a six-entry environment with only three matching values. It
produced no passing report. The prototype is excluded from the release
tools. No test staging directory or test profile folder remained at the
final check. W09, W10, J01 and the library trace gates remain open.
