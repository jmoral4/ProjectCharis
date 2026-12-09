# Windows production observations

## Assessment before implementation

At a3f34bf, SEC-002, SEC-003 and RES-003 cover the packaged child,
its environment and resource limits. A launcher can drop a filter or
attach a different job while inference still succeeds. Use only synthetic
requests and a disposable marker. Check the control, launcher and verified
engine directly. Never persist environment values, pointers or handles.
Treat remote lengths, addresses and handle inventories as untrusted.
Bound reads and counts, reject partial and ambiguous observations and
close query handles before awaiting inference. Duplicating the job briefly
affects last-close semantics, so do not use this run to qualify launcher
death. Retain observer cancellation, deadlines and profile cleanup.

Exercise malformed and extra environment entries and altered limits,
then compare two real attempts on Windows x64 with the pinned deployment.
Unsupported layouts or missing controls must produce no passing report.
This observer is outside the package and cannot grant private access.

For W01–W04, use an owner-only disposable directory, a synthetic SQLite
database made with Core's Windows helper and two unsealed write controls.
Request access without writing. Duplicate only the verified engine token
for impersonation on the sampling thread. Revert before any cleanup and
abort on failed reversion. Require owner success, specific access denial,
an allowed staged read under impersonation and a final binding rehash.
These are equivalent-enforcement probes pending independent verification.

## Production run on 8 December 2026 ET

Windows x64, Python 3.12.11, observer revision `98e6d26`. Use the
[qualified installation](WINDOWS-RELAY-EVIDENCE.md#qualification-and-reproduction)
with the same model and a fresh output path. The observer checks the
archive against the checkout before starting isolated packaged Python.

```powershell
python scripts/observe-windows-runtime.py --model $gguf --report relay/dist/containment/production-sample.json
```

The [sanitized sample](evidence/2026-12-08-containment/windows-production-sample.json)
completed at 00:10:50 UTC on 9 December. Its SHA-256 is
`fee95391165c2c789a0d51f59ce8e14a817b514a6aa140ad3dbb66d6dfaa2943`.
The embedded report hash identifies the [baseline report](evidence/2026-12-08-containment/windows-bound.json).
The observer and launch hashes identify the measuring code and runtime.
Both synthetic answers matched. Both process pairs exited, both profiles
were removed and the staged directory disappeared. The first pair showed
`apphelp.dll` and the second did not. L01–L02 remain open.

## Live job

The [observer](../scripts/observe-windows-runtime.py) identifies the job
object type using its own reference job. It finds exactly one such handle
in the verified launcher, duplicates it with query rights and checks the
engine against that specific job with IsProcessInJob. On both attempts
QueryInformationJobObject returned one active process as the maximum,
12,884,901,888 bytes of job memory and 3,600,000,000 units of 100 ns of
job user time. Flags `0x260c` enabled all three ceilings, die on unhandled
exception and kill on job close. The UI mask matched all ten bits
(`0x3ff` in Windows SDK 10.0.26100.0).

The launcher still held its handle at the second inventory. NtQueryObject
counted two handles including the observer's temporary duplicate. The
engine held none. The observer closed its copy immediately after querying.
This establishes J02 and J03 at sampling time. J01 still needs creation-time
evidence. Repeat J04 without the extra handle to exercise actual termination.

## File and environment controls

In each attempt the owner opened the disposable host file and synthetic
database for reading and two unsealed counterparts for writing before
and after impersonation. In that order the engine token produced four
Win32 access denials (5) against the host file, database, staged policy
and staged weights. Both staged read controls succeeded (0). The observer
requested data access without writing and rehashed the full binding after
both attempts. W01–W04 remain open for independent verification of the
token method. No probe code ran inside the engine.

The unconfined child had the six selected entries and the random marker.
Both launchers matched the six original entries exactly. The first engine
already had seven names when sampled. The second went from six to seven.
Both loaded engines included `KMP_BLOCKTIME`. Neither the marker name nor
its value appeared. The engine values for `LOCALAPPDATA`, `TEMP` and
`TMP` differed from the launcher's. These observations do not establish
who added the entry or when the paths changed. W09 needs a creation-time
environment capture before library initialization. Keep the six-name rule.

## Regression coverage

At `98e6d26`, run `python -m unittest discover -s tests -v` from x64
Visual Studio developer PowerShell with the trusted Git for Windows
OpenSSL executable selected by `CHARIS_OPENSSL` and the local Gitleaks
executable selected by `CHARIS_GITLEAKS`. An unconfigured attempt had
53 ambiguous OpenSSL setup errors. The final configured run passed 262
of 328 tests in 149.275 seconds with zero failures. The 66 skips covered
POSIX and Mac requirements and one elevated Windows ownership test.
All six observer tests passed. The [Mac Core run](E04-CORE-EVIDENCE.md)
predates these Windows observer changes. Repeat both platforms on E03.
No private release record, live LAN run or independent verdict was added.
