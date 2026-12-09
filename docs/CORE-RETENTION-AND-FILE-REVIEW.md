# Mac Core retention checks and Windows file evidence review

## Assessment before testing

Base a1b2dfc. [W01–W04 and R01–R04](PRIVATE-RELAY-CHECKLIST.md)
touch SEC-001–003, SEC-005–006 and RES-001–004. Only tests and evidence
notes change. No checklist edits, release approval or installed record.
Check the Windows observer against the recorded deployment and challenge
its inference about file rights. On Mac, use synthetic, unrelated regular
sessions, disposable state, in-memory credentials, loopback TLS and a
fixture adapter. Bound scans to test-owned files. Reject unexpected files
or incomplete inspection. Prove a planted leak is detectable, preserve the
owner's history, reject stale grants and late results, and check the next
request after success, cancellation and transport interruption. Exercise
restart from a committed approval before delivery. Native process and OS
artifact inspection remain separate Windows work.

## W01–W04 scoped challenge, 8 December 2026 ET

I reviewed the code and evidence from Mac, independently of the Windows
observer implementation. This is a technical assessment of the file probes
only. I contributed to Core and cannot give an independent release verdict.

Reviewed [observer](../scripts/observe-windows-runtime.py) at `98e6d26`
and [sanitized sample](evidence/2026-12-08-containment/windows-production-sample.json)
as published at `a1b2dfc`. The sample SHA-256 was
`fee95391165c2c789a0d51f59ce8e14a817b514a6aa140ad3dbb66d6dfaa2943`.
I matched the observer and [baseline report](evidence/2026-12-08-containment/windows-bound.json)
hashes, linked the launch digest, rebuilt the archive in memory and matched
the package, adapter and ACL helper hashes. The redacted manifest alone
cannot reproduce the launch digest. I did not rerun Windows or rehash its
installed weights.

For each of two attempts I replayed the sample's four owner successes and
six engine-token returns through `check_access`. I changed each position to
each other result among 0, 2, 5 and 32. All 60 mutations were rejected,
including a missing target, a sharing violation and an unexpected success.
The [observer tests](../tests/test_windows_observer.py) exercise this matrix.
This checks interpretation of the results. It cannot authenticate the observer
or the reported process.

**W01 and W02 support the stated direct read denial for these fixtures.**
The observer holds a handle to the engine whose staged image, modules, job
and capability-free AppContainer token were sampled. It opens that process's
primary token with query and duplicate rights and calls
[ImpersonateLoggedOnUser](https://learn.microsoft.com/en-us/windows/win32/api/securitybaseapi/nf-securitybaseapi-impersonateloggedonuser)
on the sampling thread. A failed impersonation aborts. Failed reversion
terminates the observer. The owner opens the same host file and database
before and after the probes. The database goes through the same Windows
[open_database helper](../charis/relay_files.py) as [Core](../charis/store.py),
including protected creation and ACL verification. Both direct read opens
returned access denied under impersonation, while both staged reads worked.
This is credible equivalent enforcement for a new file-data open using that
identity. It does not establish access via a previously inherited handle,
a different thread identity or a privileged broker. W10 remains separate.

**W03 and W04 support overwrite denial and unchanged final bytes. Keep the
broader write claim open.** Both unsealed write controls succeeded. The
production policy and weights denied FILE_WRITE_DATA and allowed reads.
The [adapter](../charis/windows_contained.py) keeps read-shared handles
open and grants read and execute permissions. The final full binding rehash
after both attempts supports unchanged content. The controls are writable
counterparts, not the same staged objects. Windows defines
[FILE_APPEND_DATA separately from FILE_WRITE_DATA](https://learn.microsoft.com/en-us/windows/win32/fileio/file-access-rights-constants).
The existing [sharing restrictions](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew)
provide additional protection, but the sample never requests append alone.
Exercise that right independently on both writable controls and both staged
files. Preserve denial codes and confirm final hashes. No append success was
observed or inferred.

For all four probes, the script checks the process token earlier and opens
it again for impersonation. It does not compare the effective thread token's
AppContainer SID with the sampled SID or explicitly check that the engine
remains live through the last open. Bracket the probes with liveness checks
and compare effective identity to strengthen attribution. These are evidence
limits, not findings of a successful bypass.

## Core-side R01–R04

[Mac fixture tests](../tests/test_core_retention.py) at `228c67e` use a
test-only release substitution, fresh random ASCII markers, actual SQLite
stores and mutually authenticated loopback sessions. The recording adapter
deliberately retains payloads in test memory. It supplies marker outputs and
can simulate a worker returning late. No model, production credential store
or Windows process runs in this test.

| Item | Mac observation |
| --- | --- |
| R01 | The scanner found a planted SQLite marker and an unaligned UTF-16LE marker. A link or oversized file failed inspection. Each flat directory is limited to 16 ordinary single-link files of at most 1 MiB each. |
| R02 | After success, mid-stream cancellation and transport loss, the live logical attempt rows contained no markers. After the next request and disconnect, all attempts were terminal. A byte scan of the stopped Relay state, including configuration, attempt database and any surviving sidecars, found no prompt or output marker. |
| R03 | Each unrelated task needed its own approval. Reusing the previous scope failed before delivery. The new payload had no checkpoint or previous marker. Its stream and answer matched only its new output. The original task retained its authorized history and checkpoint. Cancellation and disconnect rejected a late result and required a new connection decision. |
| R04 | A SQLite backup taken synchronously after approval commit and before the sender resumed was reopened twice in fresh Core instances. Recovery invalidated the unused approval, paused the task, preserved the checkpoint and rejected replay and late answers. Revocation and the actual Relay disconnect handler removed the test pairing configuration and in-memory Relay credential in the three outcome tests. |

These are partial controls. The scan covers plain UTF-8 and UTF-16LE
in the test Relay directory at named observation points. It does not cover
deleted or transient files, fragmented or encoded copies, process memory,
system temporary directories, logs, crash dumps, Windows sidecars, profiles
or staging. No unexpected file was silently skipped. A database snapshot
models a committed boundary without killing a process. It cannot establish
orphan cleanup, native pipe or process freshness, failed cleanup behavior,
access to an abandoned workspace or OS credential deletion. Keep the native
R gates open. Repeat on the exact candidate and deployment.

## Reproduction

On macOS 27.2, Python 3.15.2, 8 December 2026 ET, all five retention and
six observer tests passed. Full discovery at `228c67e` ran 333 tests in
83.139 seconds with 308 passes, 25 Windows or MSVC skips and no failures.

```sh
/opt/homebrew/bin/python3 -m unittest tests.test_core_retention tests.test_windows_observer -v
CHARIS_NATIVE_CONTAINMENT_TESTS=1 CHARIS_GITLEAKS=/opt/homebrew/bin/gitleaks /opt/homebrew/bin/python3 -m unittest discover -s tests -v
```
