# Contributing to Project Charis

## Local Core development

Run from the repository root. The first milestone uses only the Python standard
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
trailing newlines), and prints the committed assignment ID. `show ID` prints JSON
with the saved objective, state, revision, events and audit records. Terminal
controls are escaped. Read private objectives from stdin, rather than command
arguments or shell history; the example above uses synthetic text.

Default state lives under `~/Library/Application Support/Charis/`. Use a directory
outside the checkout, owned by your OS account with mode 0700. Charis creates
missing directories privately, creates files under umask 077, and refuses unsafe
state-directory/file permissions, symlinks at the state directory or its files,
and hard-linked state files. Parent paths may include OS aliases such as `/var`.
Each command takes a nonblocking exclusive OS lock, including reads; a concurrent
command receives an error and can retry. Lock-file existence alone does not mean
the store is locked. A process exit releases the lock automatically.

Schema 1 contains only assignments, creation events and corresponding audit
records. Each assignment starts at `ready`, revision 1. Creation is one SQLite
transaction; reads add no records. Corrupt, unversioned nonempty or unknown-version
stores are rejected without replacement. If a command exits after committing but
before printing its ID, inspect the store before retrying: creation has no retry
deduplication yet. The database contains plaintext; audit entries exclude raw
objectives. Sessions, inference and a persistent Core service are later changes.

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
