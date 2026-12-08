# Private Relay release assessment

## Before implementation

Base c8084eb. SEC-001–006 and RES-001–004. Restrict this candidate to Mac
owner CLI, one managed Windows CPU answer at a time per trusted device.
Private objectives, follow-ups, checkpoints and replies cross local owner IPC,
Core storage, authenticated TLS, a trusted Windows host and its disposable
worker. A malicious host administrator can read plaintext. No attestation is
claimed. Reports, inventory, peer receipts and client fields cannot confer
release authority.

Core will admit only reviewed, time-bounded runtime and report digests in
its own release policy. Require separate short-lived host trust, answer pin,
explicit private authorization for that decision, and private approval of
the exact envelope. Recheck on queue dispatch, approval, receipt and under
the sender lock after grant consumption. Reject unsupported roles, substitution,
expiry, reconnect drift and replay. A lost approval or interrupted request
requires explicit recovery. Preserve checkpoints, invalidate pending work on
withdrawal and reject late results. No new unbounded state or network input.

Exercise synthetic canaries in regular sessions over disposable TLS, including
missing or stale evidence, false inventory claims, mixed commands, receipt
drift, zero unauthorized frames, restart and reauthorization. Windows owns
native qualification and binding at receipt and launch. Keep release policy
empty pending independent integration and security decisions on the combined
candidate and exact evidence. No real private material in validation.

## Review contract

The [independent review record](#independent-decisions-on-8-december-2026)
blocks private activation. The [Windows evidence](WINDOWS-RELAY-EVIDENCE.md)
includes the packaged runtime binding and supplemental production snapshots.

[Core release policy](../charis/release.py) currently has **zero approved
releases**. The [owner tests](../tests/test_private_release.py) substitute a
fixture release in memory. No owner command can install a release. Core trusts
its installed code and the owner's clock. Protect both. No runtime fetch or
user-supplied report is involved.

For each proposed release, reviewers must compare the SHA-256 of the exact
sanitized evidence file with the record's report field and the full Windows
launch digest with its runtime field. Verify the OS build, policy, package,
interpreter, adapter, worker, engine, DLLs, environment and weights against the
actual tested deployment. The published manifest can omit the environment
hash. Recomputing a launch digest from a redacted manifest is invalid. Retain
the original locally for comparison. Check all ten control pairs and the
three lifecycle results. A substitute engine alone cannot establish that the
inference engine and its dependencies are safe. Review that gap explicitly.

The record uses integer UTC Unix seconds from qualification through an
exclusive expiry, capped here at seven days. Missing, duplicate, expired,
future or malformed records deny admission. This cap is a conservative MVP
choice. An approved build must have both independent verdicts for the
**populated** candidate before distribution or use. Any new digest requires
fresh qualification. No machine identifier or secret is committed. The
specific device and certificate are bound by the owner on the live TLS
connection. A trusted operator must independently compare both the package
and machine identity. Someone controlling that host could forge a receipt.

## Owner procedure for a reviewed release

These commands describe the contract for reviewers. With today's empty
policy the second command fails. Use only synthetic canaries in disposable
state when testing. Follow [host verification](RELAY-HOST-TRUST.md) and
[the owner CLI setup](REMOTE-DISCLOSURE.md#operator-procedure). Obtain the
runtime and report digests independently of Relay inventory.

```sh
core trust-host "$device" "$fingerprint" "$runtime"
# Use the returned host_decision and the reviewed report SHA-256.
core pin-private "$device" "$fingerprint" "$runtime" "$host_decision" "$report"
core host-status "$device"
# Create a regular task with a synthetic canary through stdin and use its ID.
core configure "$task" --provider "relay:$device" --device "$device" --model mistral-nemo:contained-cpu
core run "$task" --detach
core disclosure "$request"
# Check synthetic_only=false, answer role, destination, host decision,
# report, expiry and every byte of the escaped envelope before approving.
core approve-private "$request" "$scope"
core untrust-host "$device"
```

Use the active request ID from status after dispatch. Cancel to decline.
Generic inventory remains conservative for desktop clients. Inspect
`host-status` for the current private answer decision. A private pin lasts
no longer than host trust (15 minutes), release expiry or this connection.
Repeat host verification and pinning after reconnect. Renewing trust or
pinning a synthetic answer clears the private pin. A reviewer pin never
permits a private review. Each attempt, including follow-ups and retries,
needs its own private approval. Same-user software with owner socket access
is inside the trust boundary. CLI prompts cannot provide proof of human presence.

Expiry prevents new sends. Withdrawal pauses active work, invalidates queued
work and rejects late replies. Already disclosed bytes cannot be recalled.
A consumed grant can represent an uncertain delivery. Check the journal and
checkpoint before explicit retry. No migration or wire version change is
needed. Older Core versions reject the new commands. Older Windows runtimes
cannot match a reviewed launch digest that includes the package and interpreter.

## Independent decisions on 8 December 2026

Two separate read-only agents, independent of both implementation agents,
reviewed `8c3c624e0e57da7b6913e5b9672c8d4d7bdb4542c45fd06c8582a6b3fc8b6c4c`
against `c8084eb`. They renewed their decisions on
`5281ace9e2ac8eed44e017ed1f5d9b4ca82745c1392b891037a2ff4d92567b86`
after a transport fixture correction and supplemental production observations.
The runtime and release policy did not change. Both decisions apply only to
Mac Core CLI to managed Windows CPU answers. Neither covers GPU, desktop
approval, private reviews, structured main work or another installation.

The implementation teams also ran `python -m unittest discover -s tests -v`
on the renewed candidate. Windows x64 MSVC with Git UCRT64 OpenSSL and
Gitleaks passed 252 and skipped 66, including POSIX, Mac and elevated
ownership coverage. Mac with native containment and Gitleaks enabled
passed 293 and skipped 25 Windows and MSVC tests. No failures remained.

| Independent reviewer | Empty registry | Enable private answers on the tested deployment |
| --- | --- | --- |
| Codex agent `/root/integration_review` | PASS | BLOCK |
| Codex agent `/root/security_review` | PASS | BLOCK |

The integration reviewer traced placement, TLS, disclosure, receipts,
dispatch, cancellation, revocation and recovery. On Windows with Git
UCRT64 OpenSSL, `python -B -m unittest tests.test_private_release tests.test_relay_packaging tests.test_validation_safeguards tests.test_disclosure`
passed 38 with two POSIX skips. The reviewer checked the redacted report
against the local original, launch digest, archive, executable and library
hashes. The sandbox environment differed from the qualified environment.

The security reviewer checked the release gate, inventory and grant
substitution, timing, package identity and evidence limits. On Windows,
`python -B -m unittest tests.test_private_release tests.test_disclosure`
passed 31 with two POSIX skips. The reviewer reproduced the full launch
digest outside the sandbox and checked the package, adapter, ACL helper,
interpreter images, OS, policy, worker, engine and DLL hashes. Neither
reviewer independently rehashed the model or repeated native inference,
pairing or Mac execution. Both considered the recorded synthetic canaries.

For renewal, both ran `python -B -m unittest tests.test_windows_observer tests.test_relay_transport`
on Windows with 16 passes each. Both verified the [observer](../scripts/observe-windows-runtime.py),
[snapshots](evidence/2026-12-08-containment/windows-observed.json) and
[qualification report](evidence/2026-12-08-containment/windows-bound.json)
references. The snapshot SHA-256 was
`a466bcaa7a93727add54621458a1d4b69b30f07c7cadbdb2ca3f21a250539c07`.

Both reviewers found insufficient production evidence under SEC-002 and
SEC-003. Before reconsidering private answers, establish the effective
file, credential, network, child-process, environment and inherited-handle
restrictions of the production engine and its dependencies with positive
controls or independently verified equivalent enforcement. Verify actual
job limits, transient loads and cross-request residue beyond two marker
outputs. Recheck the exact deployment environment and weights. Bind fresh
evidence to a time-limited release candidate and repeat both independent
reviews on the populated policy before distribution or use. Keep the live
host decision, connection-specific private pin and one-use approval for
every payload even after release.
