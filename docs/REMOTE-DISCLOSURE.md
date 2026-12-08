# Bound remote disclosure candidate

## Work notes before implementation

Base df35e88. SEC-001–006, RES-001–004. Protect owner material, credentials,
checkpoints and authorization records across owner IPC, Core storage, mutual
TLS, Relay and the native launcher. Treat inventory, receipts and model text
as untrusted. Only exercise bundled synthetic data until independent integration
and security reviews pass. No production private runtime is approved.

Core will bind a one-use owner decision to the precise request, role, task,
peer certificate and runtime digest, check separate local evidence, and recheck
after waiting under the sender lock. Relay will verify the expected runtime
before receiving material and again through launch. Use bounded, timed frames
and one attempt per peer. Deny stale evidence, substitutions, replay or loss
of connection. Abort pending attempts on cancellation or revocation, preserve
the checkpoint and require explicit retry after interruption. Test positive
delivery, zero sends on denial, mutation, restart, cancellation and late replies
using disposable peers, then repeat on Windows. Record platform gaps separately.

## Operator procedure

This candidate covers a Mac owner CLI and the [managed Windows CPU Relay](WINDOWS-CONTAINMENT.md).
Native approval views and Windows-hosted owner commands remain outside this
scope. Use a disposable workspace and paired device. Upgrade both ends to
Relay protocol 5. Owner IPC stays at 2. SQLite migrates to schema 7, so back up
stopped state first. Older Core versions reject the upgraded store.

Obtain the device certificate fingerprint independently from the Windows
operator, along with the 64-character suffix of the validated contained endpoint.
Compare them with the intended device and build. Never copy a digest from
advertised inventory as proof. Run the following with the disposable state
directory, approved device ID and independently obtained values.

```sh
core() { python3 -m charis --state-dir "$state" "$@"; }
core pin-runtime "$device" "$fingerprint" "$runtime" answer
core new-demo containment
# Set task to the returned numeric ID.
core configure "$task" --device "$device" --provider "relay:$device" --model mistral-nemo:contained-cpu
core run "$task" --detach
# Read active_request_id from status once the queue dispatches.
core status "$task"
core disclosure "$request"
# Inspect the exact escaped payload, task, role, device, fingerprint and runtime.
core approve-disclosure "$request" "$scope"
core disclosure "$request"
```

Use a separate pin for `reviewer` and inspect the child request ID from
`core review "$parent"`. The scripted parent retains its own material.
Structured main is unsupported. Cancel the task to decline. Each retry,
reassignment or follow-up needs a new review of the outgoing bytes. A pin
lasts 15 minutes in memory and expires on restart. The 90-second call budget
includes approval, verification, cold start and generation. A pending owner
decision occupies one call and provider slot. A missing pin at dispatch
prevents that charge. Restart interrupts work and invalidates unused grants.

The one-use scope hashes the precise UTF-8 envelope and attempt metadata.
SQLite stores decision metadata, never an additional prompt copy. A consumed
grant means delivery was authorized and may have occurred, even if writing
failed. Inspect request status before explicit recovery. A new attempt cannot
reuse the grant. During verification Relay journals the ID, checks the expected
digest and rehashes the runtime without receiving the envelope. Core checks
the matching receipt, live peer, pin, role, task, budget deadline and grant
under the sender lock. Windows holds staged file handles across the session,
rehashes at launch and uses the checked environment. This assumes an honest
Relay and trusted host. The receipt cannot attest a compromised machine.

The [disposable runner](../scripts/validate-contained-remote.py) takes
`--state-dir`, `--device`, `--model`, `--fingerprint`, `--runtime`, a fresh
`--output` and `--confirm-disposable-synthetic`. It exercises bundled inputs
and revokes the test device during generation. On early failure check both
hosts and revoke any remaining pairing. Never run it against a private store.
