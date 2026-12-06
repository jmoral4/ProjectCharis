# Contributing to Project Charis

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
