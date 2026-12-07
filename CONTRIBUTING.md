# Contributing to Project Charis

## Local Core development

Run from the repository root. The current milestone uses only the Python standard
library: no runtime packages, model weights, inference server or IP network access
are required. Use Python 3.11 or newer with SQLite 3.37 or newer (STRICT tables).
On the development Mac, `/opt/homebrew/bin/python3` was verified as Python 3.15.2
with SQLite 3.54.1 on 7 December 2026. The system Python is not the selected runtime.
The `.venv/` directory is ignored before creation.

```sh
/opt/homebrew/bin/python3 -m venv --without-pip .venv
.venv/bin/python -m unittest discover -s tests -v
state=$(mktemp -d)
printf 'Use this state directory in the second terminal: %s\n' "$state"
.venv/bin/python -m charis --state-dir "$state" serve
```

Core runs in this terminal until explicitly stopped. After its JSON readiness
message, open a second terminal in the repository root and use the printed path:

```sh
state=/absolute/path/printed/above
printf '%s\n' 'Compare the three proposals' | .venv/bin/python -m charis --state-dir "$state" new
.venv/bin/python -m charis --state-dir "$state" show 1
.venv/bin/python -m charis --state-dir "$state" ping
```

Clients connect to an already running Core; they never open SQLite or start a
replacement service implicitly. No launch-at-login or system service is installed.

`new` reads at most 64 KiB of UTF-8 from stdin, preserves the exact text (including
trailing newlines), and prints the committed assignment ID. Each new assignment
gets its own session. `show ID` prints JSON with the saved objective, session,
state, revision, checkpoint ID, events, audit, turns and request metadata.
`status` lists compact summaries for every assignment; `status ID` selects one.
`events ID --after SEQUENCE --limit 20` reads a bounded page of committed history.
Reconnect using the returned `cursor`; `has_more` indicates another page is ready.
Terminal controls are escaped. Read private objectives and questions from stdin,
rather than command arguments or shell history; the examples use synthetic text.

### Scripted execution

```sh
.venv/bin/python -m charis --state-dir "$state" run 1
printf '%s\n' 'What remains open?' | .venv/bin/python -m charis --state-dir "$state" ask 1
.venv/bin/python -m charis --state-dir "$state" status 1
.venv/bin/python -m charis --state-dir "$state" show 1

# Exercise a failure, then explicitly retry the same turn.
printf '%s\n' 'Synthetic failure exercise' | .venv/bin/python -m charis --state-dir "$state" ask 1 --script fail
.venv/bin/python -m charis --state-dir "$state" resume 1
.venv/bin/python -m charis --state-dir "$state" cancel 1

# Observe detached work using the two-second scripted fixture.
printf '%s\n' 'Detached service exercise' | .venv/bin/python -m charis --state-dir "$state" new
.venv/bin/python -m charis --state-dir "$state" run 2 --script slow --detach
.venv/bin/python -m charis --state-dir "$state" status 2
.venv/bin/python -m charis --state-dir "$state" events 2 --after 0

# Stop the service when finished; unfinished turns become paused.
.venv/bin/python -m charis --state-dir "$state" shutdown
```

`run` requires `ready`; an accepted answer moves the task to `waiting`. `ask`
requires `waiting`, reads the next question from stdin and starts a new turn.
`resume` requires `paused` and uses a new request ID within the same turn's budget.
After exhausting its calls or deadline, `resume ID --new-turn` authorizes a fresh
turn from the saved checkpoint. It cannot renew a turn that still has budget.
`cancel` is terminal, applies only to the selected assignment, and is idempotent.
`run`, `ask` and `resume` normally wait for their dispatched attempt to finish;
the result includes `observed_request` so it remains identifiable if another
client has already started a follow-up. `--detach` returns after dispatch is
committed. Ctrl-C or loss of the viewing client detaches without sending cancel.

The only provider is **scripted**, a deterministic in-process fixture that returns
a fixed answer explicitly labelled as simulated. `--script answer` is the default;
`--script fail` raises a synthetic provider error and `--script invalid` returns a
reply containing an unauthorized executable field. Both failure fixtures pause
the task without accepting an answer. `--script slow` waits two seconds before
answering and cooperates with cancellation, for service lifecycle tests. These
commands return JSON status and exit
0 when the owner command was handled, including a resulting `paused` state;
invalid commands or state/store errors exit nonzero. Inspect `show` for outcomes.
This tests host enforcement and recovery, not model quality or OS containment.

Each turn has 12 calls and an absolute five-minute deadline, with at most 90 seconds
per request. Core commits the request ID, revision and one call charge before
calling the provider, outside the database transaction. A crash after that commit
keeps the charge even if dispatch cannot be confirmed. Core accepts only a valid
answer for the active request and revision before its deadline, and commits the
answer, checkpoint, state and audit together. Late, duplicate and cancelled replies
cannot continue the task. Audit records contain reason codes, not raw prompts,
answers or provider diagnostics.

Core runs up to four scripted attempts concurrently, and refuses additional
admissions without charging a call. A session cannot start a second turn while
its current one is running. Provider calls run on worker threads; SQLite and all
owner command/state changes remain on the service event loop. A deadline timer
pauses overdue attempts without waiting for a reply. Cancellation persists the
terminal state before signalling the scripted worker, and late replies are
rejected. This is a trusted scripted provider, not containment for arbitrary code
or a live inference adapter.

The provider receives only the objective, current turn input and last committed
answer excerpt for that assignment, plus protocol/request IDs. The full transcript
stays in the store. Checkpoint excerpts are at most 8 KiB and explicitly marked
when truncated. Complete request and reply envelopes are at most 64 KiB, so an
objective that fits storage may still be too large to run with its input and
checkpoint. Oversized requests roll back without charging a call. Replies must
satisfy the versioned answer contract; unknown operations/fields, duplicate keys,
invalid UTF-8, invalid versions and references outside the supplied checkpoint
are rejected. Delegation and tool operations are not implemented yet.

Default state lives under `~/Library/Application Support/Charis/`. Use a directory
outside the checkout, owned by your OS account with mode 0700. Charis creates
missing directories privately, creates files under umask 077, and refuses unsafe
state-directory/file permissions, symlinks at the state directory or its files,
and hard-linked state files. Parent paths may include OS aliases such as `/var`.
Core holds a nonblocking exclusive OS lock for its lifetime; a second Core is
refused. Any number of sequential CLI invocations can attach, and up to 64 client
connections may be handled concurrently. Lock-file existence alone does not mean
the store is locked. A process exit releases the lock automatically.

Owner commands use `core.sock` inside the private state directory, with mode 0600.
Both Core and client check the peer's kernel-reported UID (`getpeereid` on macOS,
`SO_PEERCRED` on Linux). Unsupported peer authentication fails closed. There is no
TCP listener. After taking the lock, startup removes a stale socket only when it
is a safe owner-owned socket that refuses connections; linked paths, ordinary
files, unsafe modes and live listeners are never replaced. Clean shutdown removes
only the socket instance created by that Core. Use a short state path: the encoded
socket path must be less than 104 bytes for macOS compatibility.

The versioned local protocol uses length-prefixed UTF-8 JSON: owner command frames
are limited to 512 KiB (allowing escaped 64 KiB inputs), responses to 8 MiB and
nesting to 16 levels. Unknown fields, duplicate keys and invalid types are rejected.
Slow/incomplete messages have a three-second I/O deadline and do not own provider
jobs. Large `show` snapshots can exceed the response limit; use `events` pages
instead. These local IPC limits are separate from the provider's 64 KiB envelope.

Schema 2 adds sessions, turns and requests. Schema-1 stores migrate transactionally,
preserving IDs, exact objectives, events and audits. Each assignment starts at
`ready`, revision 1. Creation is one SQLite transaction. On opening Core, abandoned
`running` tasks become `paused` once, their pending requests are invalidated, and
their revisions advance. No work is dispatched on restart. Reads after recovery
add no records. Corrupt, unversioned nonempty or unknown-version stores are rejected
without replacement. The main SQLite database is capped at 256 MiB; admission
reserves 1 MiB for recovery plus space for bounded results. Journal files also need
disk space, and SQLite errors roll back rather than replacing the database.

Other clients can inspect or cancel while a request is running. `shutdown`, SIGTERM
or Ctrl-C in the **serve terminal** stops Core and pauses unfinished work. Killing
Core abruptly leaves recovery to the next `serve`; it never silently reissues a
request. In contrast, Ctrl-C in an ordinary command terminal only detaches that
client. The foreground service is not supervised: restart it explicitly after
termination. Desktop and live inference remain later milestones.

If a command exits after committing but before printing its result, inspect the
store before retrying: owner commands do not yet have retry-deduplication tokens.
The database contains plaintext. No model or inference server is used in this step.

CI runs the same offline unittest command on macOS and Linux with Python 3.14.
Setup actions acquire the interpreter; the test suite installs no packages and
makes no IP network calls. Service tests launch temporary Core processes using
private Unix sockets and clean them up. Environments that block Unix socket bind
must allow local IPC for this test suite; no LAN listener is required.

## Commit messages

Use `<prefix>: <message>` on the first line, for example `USER: some message`
or `Gemini-4-Neon: verified the commit hooks`. The hook accepts any nonempty
label and message separated by a colon and a space. Keep your label consistent
for attribution statistics. See [AGENTS.md](AGENTS.md) for more examples.

## Installing the hooks

Run the installation again in existing clones to add the commit message check.

Install [Gitleaks](https://github.com/gitleaks/gitleaks) and
[pre-commit](https://pre-commit.com/) on your PATH. On macOS, run
`brew install gitleaks pre-commit`. Run these commands from each new clone.

```sh
pre-commit install
pre-commit run --hook-stage pre-push --all-files
```

## Keeping credentials out of Project Charis

The pre-commit hook scans staged changes. The push hook scans all local refs,
including commits where a credential was added and later removed. A finding on
another branch can also block a push. Both checks run locally and redact matches.
GitHub Actions scans the history of each push and pull request after upload.
GitHub push protection can block recognized tokens before publication.

Keep credentials in a secret manager or an ignored local file. Use placeholders
in shared examples. Review `git diff --cached` and inspect images, attachments,
logs and metadata for personal information and credentials before committing.
Ignore rules do not protect files already tracked by Git.

If a check fails, remove the value from every affected unpublished commit and
rerun the scan. If a credential reached a remote or was otherwise shared, revoke
or rotate it immediately and contact the maintainer privately. Never paste the
value into an issue, pull request or scan report.
