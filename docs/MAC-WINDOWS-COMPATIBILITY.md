# Mac verification of Windows Desktop/Core changes

Verified on 8 December 2026 with macOS 27.2 (arm64), Python 3.15.2 and
Apple Swift 6.4.2. These results cover the revisions below, not subsequent
uncommitted work or later changes to the development branches.

## Branch and revision baseline

Use `codex/mvp-devel` as the integration base. The original checkout was detached
at `main` commit `00b756d`, which predates the Core and Desktop implementation.
Mac checks ran in a separate worktree on `codex/mac-windows-compat`, preserving
the active MVP checkout and its uncommitted containment work.

| Revision | Python suite | Native checks and Core integration |
| --- | --- | --- |
| MVP baseline `95ab712` | 141 run; 138 passed, 3 Windows-only skips | Passed |
| Windows Desktop `1760144` | 144 run; 138 passed, 6 Windows-only skips | Passed |
| Combined `4f3451b` (`1760144` + MVP `fe8338d`) | 152 run; 146 passed, 6 Windows-only skips | Passed |
| Parity `5954a86` + MVP `fe8338d` (merge `74e2471`, with the regression tests below) | 158 run; 150 passed, 8 Windows-only skips | Passed |
| Final Windows `0769aee` + containment MVP `f2c88c3` (merge `22bd62a`, native containment enabled) | 170 run; 162 passed, 8 Windows-only skips | Passed |

The combined revisions are clean local merges. This validation does not merge
Windows Desktop into the shared `codex/mvp-devel` branch.

## Mac results

- The full Python suite passed with `ResourceWarning` treated as an error.
  Coverage includes migrations, exclusive writer locking, private state modes,
  linked-file rejection, socket ownership, queueing, cancellation and recovery.
- Swift build passed on the baseline, Windows Desktop and parity revisions.
  The intervening MVP merge changes no Swift sources or package configuration.
- All eight native checks passed on all listed revisions. Native/Core integration
  passed `native_client`, `reconnect`, `concurrent_streams` and `scoped_cancel`.
- The Mac app packaged successfully and passed strict signature verification on
  the baseline, Windows Desktop and parity revisions. The first combined revision preserves
  those app sources and build scripts.
- The repository history secret scan passed after the combined merge.

Review of the shared Core diff found the original POSIX permissions and locking
body preserved in `Store._lock_posix()`. macOS still uses UID ownership,
`fcntl.flock`, descriptor checks and no-follow opens. Provider configuration
keeps its checked POSIX open path and the “This Mac” label. Windows modules are
loaded only in the Windows branches of the shared storage/configuration code.
The native client and Unix IPC implementation are unchanged by `1760144`.

Swift emits the existing warning that the `native` build engine is deprecated.
It does not prevent the build or checks from passing.

## Parity regression coverage

Parity commit `5954a86` adds Windows inference configuration, Relay hosting and
reviewer controls. Its shared changes isolate OpenSSL stdin from the owner command
pipe and close accepted TLS clients before awaiting Relay listener shutdown.
MVP commit `fe8338d` does not change `mesh.py`; it does not supersede that shutdown fix.

Four additional checks run on Mac and require no model engine or OS keychain writes:

- `tests/test_certificate_stdin.py` runs real OpenSSL subprocesses and verifies
  that unspecified stdin sees EOF while explicit input remains intact. The first
  test reproduced a failure before the parity merge and passed afterward.
- `tests/test_mesh_shutdown.py` verifies bounded shutdown with an authenticated
  connected Relay and with a TLS client that has not sent a hello or join message.
  These use disposable loopback TLS connections and the in-memory test vault.

All four passed independently and in the full suite. The Windows-only tests added
by the parity revision are skipped on Mac; the native Windows UI and ACL checks
remain the Windows validation responsibility.

## Final containment integration

Windows tip `0769aee` changes only documentation, its UI smoke runner and a
disconnect exception in the shared HTTP test fixture. Production code is
unchanged from `5954a86`.

MVP `f2c88c3` adds host-owned private-workload admission checks, native Mac
containment probes and Relay cancellation recovery. Its independent shutdown
fix conflicted with the Windows fix in `Mesh.close()`. The integration preserves
the Windows implementation: snapshot and clear the listener, close it, abort
peers, cancel accepted client tasks, then await listener closure. All MVP
cancellation grace/reconnect changes remain present. The provider merge retains
both Windows ACL handling and the new host-owned admission checks.

The final full suite ran with `CHARIS_NATIVE_CONTAINMENT_TESTS=1`, so all six
native Mac worker tests executed rather than being skipped. They cover framed
input/output bounds, cancellation, timeout cleanup, inherited descriptors and
guardian setup failure. Relay cancellation/reconnect and both shutdown tests
also passed. The final native/Core integration repeated all eight native checks
and the four integration checks successfully. No model engine was used in this
validation pass.

## Repeat after shared Core changes

From a worktree containing the intended Windows commit and MVP integration base:

```sh
.venv/bin/python -W error::ResourceWarning -m unittest discover -s tests -v
swift build --build-system native --package-path desktop --jobs 2
.venv/bin/python scripts/test-desktop.py
sh scripts/build-desktop.sh
codesign --verify --deep --strict desktop/dist/Charis.app
pre-commit run --hook-stage pre-push --all-files
```

For the final Mac pass, prepend `CHARIS_NATIVE_CONTAINMENT_TESTS=1` to the Python
suite command to include the disposable native sandbox probes.

Use the Python runtime described in [contributor setup](../CONTRIBUTING.md).
The tests create disposable stores and loopback fixtures; they do not require
or contact an existing inference engine. Windows ACL, locking and UI checks
must also run on Windows; see [Windows Desktop verification](../desktop/windows/README.md#verification).

## Remaining integration scope

Changes after Windows `0769aee` and MVP `f2c88c3` are outside these results. New
changes to `providers.py`, `service.py` or `mesh.py` require a fresh combined
revision and regression run. Keep each agent's work on an isolated branch and
exchange committed revisions before integrating overlapping Core changes.
The sandbox probes do not establish live model quality or authorize private
inference. The host-owned admission gate remains enforced.
