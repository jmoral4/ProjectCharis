# Contributing to Project Charis

## Before changing behavior

Follow the [security engineering rules](docs/SECURITY-ENGINEERING.md).
Identify the [invariants](docs/SECURITY-INVARIANTS.md) your change affects
before implementation. Use the [PR template](.github/pull_request_template.md)
to record tests, gaps and handoffs. Release and private-access decisions require
two independent reviews of the combined candidate.

## Local Core development

Run from the repository root. The current milestone uses only the Python standard
library: no runtime packages, model weights or inference server are required for
scripted development. Adapter tests use an isolated loopback HTTP fixture. Use
Python 3.11 or newer with SQLite 3.37 or newer (STRICT tables).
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

Core runs in this terminal until explicitly stopped. On macOS you can also
quit it from its [menu bar item](docs/DESKTOP-DEVELOPMENT.md#macos-menu-bar). After its JSON readiness
message, open a second terminal in the repository root and use the printed path:

```sh
state=/absolute/path/printed/above
printf '%s\n' 'Compare the three proposals' | .venv/bin/python -m charis --state-dir "$state" new
.venv/bin/python -m charis --state-dir "$state" show 1
.venv/bin/python -m charis --state-dir "$state" ping
```

Clients connect to an already running Core; they never open SQLite or start a
replacement service implicitly. No launch-at-login or system service is installed.
For the native macOS app, model selectors and local adapter setup, see
[Desktop development](docs/DESKTOP-DEVELOPMENT.md).

`new` reads at most 64 KiB of UTF-8 from stdin, preserves the exact text (including
trailing newlines), and prints the committed assignment ID. Each new assignment
gets its own session. Core rejects an objective before saving if its first
encoded provider request would exceed 64 KiB, including JSON escaping and
protocol fields. `show ID` prints JSON with the saved objective, session,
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
reads the next question from stdin and queues a new turn, including while the
current turn is running. Queued turns execute in order once the chat is waiting.
`resume` requires `paused` and uses a new request ID within the same turn's budget.
After exhausting its calls or deadline, `resume ID --new-turn` authorizes a fresh
turn from the saved checkpoint. It cannot renew a turn that still has budget.
`cancel` is terminal, applies only to the selected assignment, and is idempotent.
To recover a paused chat on another provider, use `withdraw-queue QUEUE_ID`
for each pending follow-up first. This withdraws only an undispatched question;
it does not cancel the chat, spend a call, or move the question to the new provider.
`run`, `ask` and `resume` normally wait for their queued command and attempt to finish;
the result includes `observed_request` so it remains identifiable if another
client has already started a follow-up. `--detach` returns after queue admission,
with `queue_id`, `admission`
(`pending`, `dispatched` or `failed`), `request_id` and `reason`. Immediate admission
failures exit nonzero even with `--detach`; pending work can still fail later.
Ctrl-C or client loss detaches without sending cancel.

Two built-in providers, **Scripted A** and **Scripted B**, return deterministic
answers explicitly labelled as simulated. Execution follows the chat's configured
provider. Explicit `--script` options are
rejected for local inference before queue admission. For scripted providers,
`answer` is the default; `--script fail` raises a synthetic provider error and `--script invalid` returns a
reply containing an unauthorized executable field. Both failure fixtures pause
the task without accepting an answer. `--script slow` streams four provisional
chunks over two seconds and cooperates with cancellation. These commands return
JSON status and exit 0 when handled, including a resulting `paused` state;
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

Core runs up to four attempts globally, with one active request per configured
provider. Busy providers queue work without charging a call. A chat can have up to
16 pending commands, plus one reserved recovery command for a paused chat;
its turns run serially. Provider calls run on worker threads; SQLite and all
owner command/state changes remain on the service event loop. A deadline timer
pauses overdue attempts without waiting for a reply. Cancellation persists the
terminal state before signalling the scripted worker, and late replies are
rejected. A configured loopback adapter is available only for bundled synthetic
demo chats until containment and disclosure permissions are implemented.

The provider receives only the objective, current turn input and last committed
answer excerpt for that assignment, plus protocol/request IDs. The full transcript
stays in the store. Checkpoint excerpts are at most 8 KiB and explicitly marked
when truncated. The first request sends the objective once, with an empty
`input` when there is no additional question. The complete request and reply
envelopes are at most 64 KiB. Follow-ups, checkpoints and optional reviewer
material must still fit together; oversized requests roll back without charging a call. Replies must
satisfy the versioned answer contract; unknown operations/fields, duplicate keys,
invalid UTF-8, invalid versions and references outside supplied evidence
are rejected. One-level reviewer delegation is now supported through a host-owned
grant, child assignment and shared parent budget; see
[reviewer setup and recovery](docs/REVIEWER-DELEGATION.md). Tool operations remain
unimplemented. Structured review calls use phase-specific JSON instructions and
buffer operation text until validation rather than exposing raw JSON as a transcript.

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
TCP listener by default. An explicitly enabled Relay TLS listener supports only
pairing and worker messages; it never exposes owner commands. See
[Relay setup and remote checks](docs/RELAY-DEVELOPMENT.md). After taking the lock,
startup removes a stale socket only when it
is a safe owner-owned socket that refuses connections; linked paths, ordinary
files, unsafe modes and live listeners are never replaced. Clean shutdown removes
only the socket instance created by that Core. Use a short state path: the encoded
socket path must be less than 104 bytes for macOS compatibility.

Local IPC protocol 2 rejects version-1 clients and services before dispatch.
Restart Core and update CLI/Desktop together when upgrading from protocol 1.
The provider answer protocol remains version 1.

The versioned local protocol uses length-prefixed UTF-8 JSON: owner command frames
are limited to 512 KiB (allowing escaped 64 KiB inputs), responses to 8 MiB and
nesting to 16 levels. Unknown fields, duplicate keys and invalid types are rejected.
Slow/incomplete messages have a three-second I/O deadline and do not own provider
jobs. `show` stops reading at 2,000 history rows, 4 MiB of encoded snapshot data,
or 100,000 SQLite VM steps; use `events` pages for histories exceeding this budget.
These local IPC limits are separate from the provider's 64 KiB envelope.

Schema 3 adds queues, placements, stream counters and session modes. Schema 4 adds
devices/invitations and removes local-only placement constraints. Schema 5 adds
reviewer settings, parent/child links, delegation records and blocked/completed states.
Schema 6 enforces matching parent task/turn pairs. Earlier stores
migrate transactionally, preserving IDs, objectives, checkpoints, events and audits. Each assignment starts at
`ready`, revision 1. Creation is one SQLite transaction. On opening Core, abandoned
`running` tasks become `paused` once, their pending requests are invalidated, and
their revisions advance. Unspent queued commands become interrupted and require
an explicit `retry-queue QUEUE_ID`. No work is dispatched on restart. Reads after recovery
add no records. Corrupt, unversioned nonempty or unknown-version stores are rejected
without replacement. The main SQLite database is capped at 256 MiB; admission
reserves 1 MiB for recovery plus space for bounded results. Journal files also need
disk space, and SQLite errors roll back rather than replacing the database.

Other clients can inspect or cancel while a request is running. `shutdown`, SIGTERM
or Ctrl-C in the **serve terminal** stops Core and pauses unfinished work. Killing
Core abruptly leaves recovery to the next `serve`; it never silently reissues a
request. In contrast, Ctrl-C in an ordinary command terminal only detaches that
client. The foreground service is not supervised: restart it explicitly after
termination. Desktop attaches independently; closing it leaves work running.

If a command exits after committing but before printing its result, inspect the
store before retrying: owner commands do not yet have retry-deduplication tokens.
The database contains plaintext. No model or existing inference server is used by
the ordinary tests; real endpoint configuration is explicitly owner-supplied.

CI discovers the offline Python 3.14 suite on Linux, macOS and Windows. The
Core CLI/owner-socket tests run on Linux and macOS; Windows runs the shared Core,
Mesh and provider tests plus its private child-pipe, storage and launcher tests.
The macOS lane enables native guardian tests using a compiled synthetic probe.
CI builds the Windows WPF client, runs its headless contract checks, and builds,
exercises and packages the macOS client. The Windows job is not a GUI smoke
test; the guardian lane is not the
live model, credential, LAN or private-containment acceptance exercise.
The suite installs no Python packages. Allow disposable local IPC and loopback
listeners; it needs neither an existing model nor a LAN listener.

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
Local hooks and CI use `.gitleaks.toml`: it extends the stock rules with Charis
invitation tokens and nonempty `api_key` entries in `providers.json`. A clean
scan is not a guarantee that a file is safe to share.

Keep credentials in a secret manager or an ignored local file. Use placeholders
in shared examples. Review `git diff --cached` and inspect images, attachments,
logs and metadata for personal information and credentials before committing.
Ignore rules do not protect files already tracked by Git.

If a check fails, remove the value from every affected unpublished commit and
rerun the scan. If a credential reached a remote or was otherwise shared, revoke
or rotate it immediately and contact the maintainer privately. Never paste the
value into an issue, pull request or scan report.
