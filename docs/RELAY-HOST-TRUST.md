# Owner trust for managed Relay hosts

## Assessment before implementation

Base PR4, 7b64fe1. SEC-001, SEC-002, SEC-003, SEC-005, RES-001,
RES-002 and RES-004. A paired Windows host sees plaintext before the worker
sandbox. Neither successful probes nor a runtime receipt establishes trust in
its operator, OS or Relay. Protect owner material and approval state against
substituted certificates, changed runtimes, replay and withdrawal while queued
or waiting for the sender lock. Use synthetic material only.

Core will require a separate owner IPC decision for a live, paired identity
and independently checked runtime. Bound in-memory decisions to the approved
device set and 15 minutes. Recheck at admission, approval and delivery.
On withdrawal clear pins and interrupt affected work. Preserve checkpoints,
reject late results and require explicit recovery. Test both roles over TLS,
wrong identities, expiry, restart semantics, cancellation and withdrawal,
checking actual frames and budget. Windows owns native isolation evidence.
Keep the private gate closed pending combined integration and security reviews.

## What the owner decides

Only trust a host whose operator, administrators, OS and installed Relay you
would allow to see the material. Verify physical custody, account access,
patch level, the installed package and the runtime against independent
records. Check the certificate on that machine over a separate trusted
channel. If the host, its backups or its diagnostics may expose data to
someone else, withhold trust. A compromised administrator could read the
plaintext or lie about the runtime. There is no remote attestation.

For the managed Windows CPU path, follow the [CLI procedure](REMOTE-DISCLOSURE.md#operator-procedure).
Pairing identifies the device. The owner separately trusts the host for a
specific certificate and runtime, pins each permitted role and approves each
exact payload. Inspect the decision with `core host-status "$device"`.
The expiry is Unix time. Status describes an owner decision even when the
device is offline. Core separately checks the live authenticated connection,
fresh inventory and role. Only bundled synthetic work is eligible.

- Decisions live in Core memory for at most 15 minutes using both elapsed
  and wall time. A reconnect with the same certificate and runtime can use
  the remaining time. A different runtime invalidates trust. A new decision
  clears both role pins and has a new identifier in the disclosure scope.
  Renew only while idle, then pin again. Restart loses trust and pins.
- Use `core untrust-host "$device"` to keep the pairing while withdrawing
  trust. Pending managed queue entries fail and active requests pause.
  Core closes an active managed connection and rejects late replies.
  Expiry prevents new disclosures. Neither expiry nor withdrawal can recall
  delivered bytes. Inspect the checkpoint and attempt before explicit retry.
  Revoke the device itself if the certificate or machine is suspect.
- Both disposable smoke runners exercise these decisions with test inputs.
  Their automatic approvals apply only to bundled fixtures. Do not use
  these runners to decide whether a host is suitable for private work.

## Evidence and handoff

The first two Windows diagnostic runs used a separate test engine under the
production launcher. The disposable Mac TCP listener accepted four connections
across those runs. Each pair was 26 seconds apart with no additional connection
between controls.
The listener read and wrote no application data. The accept count alone cannot
identify a caller. Windows reported an explicit access denial for the worker.
This measures the launcher's restrictions on the diagnostic process. The
inference engine and its loaded dependencies still need separate review.

On 8 December 2026 the Mac passed all 26 disclosure tests against the
`c7f9e30` implementation with the follow-up regression tests included.
Withdrawing during runtime verification produced no payload frames or
inference calls. Withdrawing after streaming began preserved the prior
checkpoint and rejected a valid late answer. These TLS tests use a fixture
adapter in disposable state.

Exercise the [Core and TLS regressions](../tests/test_disclosure.py) with
`python3 -m unittest tests.test_disclosure -v`. Reviewers should challenge
the approval-to-write interval, pending queue withdrawal, receipt substitution
and unchanged-identity reconnect. Independent integration and security
verdicts on the combined candidate remain outstanding. No report, local host
decision or inventory entry can open the private session gate.
