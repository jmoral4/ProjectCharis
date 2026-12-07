# Contributing to Project Charis

## Local Core development

Run from the repository root. The current milestone uses only the Python standard
library: no runtime packages, model weights, inference service or network access
are required. Use Python 3.11 or newer with SQLite 3.37 or newer (STRICT tables).
On the development Mac, `/opt/homebrew/bin/python3` was verified as Python 3.15.2
with SQLite 3.54.1 on 7 December 2026. The system Python is not the selected runtime.
The `.venv/` directory is ignored before creation.

```sh
/opt/homebrew/bin/python3 -m venv --without-pip .venv
.venv/bin/python -m unittest discover -s tests -v
state=$(mktemp -d)
printf '%s\n' 'Compare the three proposals' | .venv/bin/python -m charis --state-dir "$state" new
.venv/bin/python -m charis --state-dir "$state" show 1
```

`new` reads at most 64 KiB of UTF-8 from stdin, preserves the exact text (including
trailing newlines), and prints the committed assignment ID. Each new assignment
gets its own session. `show ID` prints JSON with the saved objective, session,
state, revision, checkpoint ID, events, audit, turns and request metadata.
`status` lists compact summaries for every assignment; `status ID` selects one.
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
```

`run` requires `ready`; an accepted answer moves the task to `waiting`. `ask`
requires `waiting`, reads the next question from stdin and starts a new turn.
`resume` requires `paused` and uses a new request ID within the same turn's budget.
After exhausting its calls or deadline, `resume ID --new-turn` authorizes a fresh
turn from the saved checkpoint. It cannot renew a turn that still has budget.
`cancel` is terminal, applies only to the selected assignment, and is idempotent.

The only provider is **scripted**, a deterministic in-process fixture that returns
a fixed answer explicitly labelled as simulated. `--script answer` is the default;
`--script fail` raises a synthetic provider error and `--script invalid` returns a
reply containing an unauthorized executable field. Both failure fixtures pause
the task without accepting an answer. These commands return JSON status and exit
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
Each command takes a nonblocking exclusive OS lock, including reads; a concurrent
command receives an error and can retry. Lock-file existence alone does not mean
the store is locked. A process exit releases the lock automatically.

Schema 2 adds sessions, turns and requests. Schema-1 stores migrate transactionally,
preserving IDs, exact objectives, events and audits. Each assignment starts at
`ready`, revision 1. Creation is one SQLite transaction. On opening Core, abandoned
`running` tasks become `paused` once, their pending requests are invalidated, and
their revisions advance. No work is dispatched on restart. Reads after recovery
add no records. Corrupt, unversioned nonempty or unknown-version stores are rejected
without replacement. The main SQLite database is capped at 256 MiB; admission
reserves 1 MiB for recovery plus space for bounded results. Journal files also need
disk space, and SQLite errors roll back rather than replacing the database.

The embedded Core still owns the lock for the whole command. Other CLI processes
cannot inspect or cancel while a command is executing. Cancellation of an active
request and late-result rejection are tested through the shared Core handlers.
An embedded CLI interruption stops that process and leaves recoverable state;
Ctrl-C during scripted execution pauses the turn. The next service change will
allow concurrent clients and make client disconnection detach without stopping
work. The current fixtures do no blocking I/O: deadlines are checked before calls
and on return, rather than by a background scheduler. Live providers and their
timeout/cancellation machinery are not part of this change.

If a command exits after committing but before printing its result, inspect the
store before retrying: owner commands do not yet have retry-deduplication tokens.
The database contains plaintext. No model, server or network is used in this step.

CI runs the same offline unittest command on macOS and Linux with Python 3.14.
Setup actions acquire the interpreter; the test suite installs no packages and
makes no network calls.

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
