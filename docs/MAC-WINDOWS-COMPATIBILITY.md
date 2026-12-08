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

The combined revision is a clean local merge. This validation does not merge
Windows Desktop into the shared `codex/mvp-devel` branch.

## Mac results

- The full Python suite passed with `ResourceWarning` treated as an error.
  Coverage includes migrations, exclusive writer locking, private state modes,
  linked-file rejection, socket ownership, queueing, cancellation and recovery.
- Swift build passed on both the baseline and Windows Desktop revision.
  The intervening MVP merge changes no Swift sources or package configuration.
- All eight native checks passed on all three revisions. Native/Core integration
  passed `native_client`, `reconnect`, `concurrent_streams` and `scoped_cancel`.
- The Mac app packaged successfully and passed strict signature verification on
  the baseline and Windows Desktop revision. The combined revision preserves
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

Use the Python runtime described in [contributor setup](../CONTRIBUTING.md).
The tests create disposable stores and loopback fixtures; they do not require
or contact an existing inference engine. Windows ACL, locking and UI checks
must also run on Windows; see [Windows Desktop verification](../desktop/windows/README.md#verification).

## Remaining integration scope

The Windows agent's later Relay/reviewer parity work and the active MVP agent's
uncommitted containment changes are outside these results. In particular, new
changes to `providers.py`, `service.py` or `mesh.py` require a fresh combined
revision and regression run. Keep each agent's work on an isolated branch and
exchange committed revisions before integrating overlapping Core changes.
These offline checks establish no new live-inference or containment guarantee.
