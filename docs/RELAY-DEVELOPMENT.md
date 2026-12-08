# Authenticated Relay and manual placement

Milestone 3 now has a separately packaged Relay, durable pairing and revocation,
mutual TLS, loaded-model inventory and per-chat manual device placement. The local
transport tests and real-model loopback exercise are implemented. See the
[Windows RTX desktop results and launcher](WINDOWS-RELAY.md). Remaining work is
tracked in the [remote smoke/integration checklist](REMOTE-SMOKE-CHECKLIST.md).
The desktop also passed [actual Mac-to-Windows LAN validation](WINDOWS-LAN-VALIDATION.md),
including a fix for delayed Windows HTTP cancellation. The laptop and complete
remote-hardware acceptance gate remain open.

## Install and pair

Core still runs on macOS. Relay targets Windows and macOS, using Python 3.11+ with
SQLite 3.37+, an OpenSSL executable on PATH, and an already-running local Ollama
engine. No Python runtime packages are installed. Build the portable Relay on the
development Mac:

```sh
.venv/bin/python scripts/build-relay.py
```

Copy `relay/dist/charis-relay.pyz` to the remote machine and run it using Python.
The zipapp excludes Core, the owner client and the Core database implementation.
It never installs a service, downloads weights or starts an inference engine.
Record the transferred artifact's SHA-256 and `openssl version` in the remote
checklist. Physical Mac-to-Windows connectivity still needs validation.

After finishing active work and stopping Core normally, initialize its identity
once, using the same state directory as the existing service:

```sh
.venv/bin/python -m charis --state-dir /private/path/to/core mesh-init
.venv/bin/python -m charis --state-dir /private/path/to/core serve \
  --relay-bind MAC_LAN_IP --relay-port 7443
```

Replace `MAC_LAN_IP` with the Mac's explicit interface address. Omit `--relay-bind`
to keep remote listening disabled. For local tests use `127.0.0.1`; port `0`
requests an automatically assigned port, returned in the invitation. Owner commands
remain on the existing private Unix socket and are never served by the TLS port.

Create a five-minute invitation in a second Mac terminal:

```sh
umask 077
.venv/bin/python -m charis --state-dir /private/path/to/core invite > /private/path/invite.json
```

Transfer this file privately. It contains a bearer secret and the Core certificate's
SHA-256 fingerprint. Compare the Core fingerprint with the trusted Mac output;
do not accept a replacement supplied by the network. Keep the token out of chat,
logs, source control and command arguments. Only its hash is saved in Core.

On Windows PowerShell, with an already-loaded model on a dedicated idle Ollama
instance, replace the IP, model and label below:

```powershell
Get-Content -Raw .\invite.json | py -3 .\charis-relay.pyz join `
  --core MAC_LAN_IP --label "RTX desktop" `
  --endpoint http://127.0.0.1:11434/v1 --model EXACT_LOADED_MODEL
py -3 .\charis-relay.pyz status
```

Relay defaults to `%LOCALAPPDATA%\CharisRelay` on Windows and
`~/Library/Application Support/CharisRelay` on macOS. `--state-dir` precedes the
command when using a different location. New Windows state directories receive a
protected ACL for the current user and LocalSystem. Existing state must be owned
by the current user and grant access only to that user, LocalSystem or local
administrators; unsupported ACLs, links and reparse points are refused. POSIX state
uses 0700 directories and 0600 regular files. Windows ACL checks are part of the
pending remote validation.

Joining consumes the invitation atomically and creates a **pending** device with a
distinct client certificate. Compare the fingerprint displayed on the Relay machine
with the pending device on the Mac, then approve the exact value locally:

```sh
.venv/bin/python -m charis --state-dir /private/path/to/core devices
.venv/bin/python -m charis --state-dir /private/path/to/core approve-device DEVICE_ID CERTIFICATE_SHA256
```

The fingerprint in `approve-device` is the **Relay client certificate** fingerprint,
not the Core fingerprint in the invitation. Pending devices receive no work.
Start Relay in its own terminal:

```powershell
py -3 .\charis-relay.pyz serve
```

Delete the transferred invitation file after successful pairing. A lost pairing
response is not silently retried: inspect/revoke the pending device and issue a
fresh invitation. Revoked identities cannot be reapproved; re-pair with new keys.

## Choose a device and model

Create a bundled demo chat in Desktop, select its device, then its model, and run
it. The CLI equivalent is:

```sh
.venv/bin/python -m charis --state-dir /private/path/to/core inventory
.venv/bin/python -m charis --state-dir /private/path/to/core new-demo storage
.venv/bin/python -m charis --state-dir /private/path/to/core configure TASK_ID \
  --provider relay:DEVICE_ID --device DEVICE_ID --model EXACT_LOADED_MODEL
.venv/bin/python -m charis --state-dir /private/path/to/core run TASK_ID --detach
```

One model is configured per Relay in this increment. Inventory distinguishes a
loaded model from an unavailable one using Ollama's `/api/ps`; context length is
reported only when the engine supplies it. Unloaded models are not advertised as
ready. Heartbeats refresh every five seconds and readiness expires after twenty.
Core retains device identity, last contact, last model and an inventory revision;
restart displays saved placements as offline until a new authenticated report.
Each request persists its actual provider, model and device before dispatch.

Each Relay accepts one active attempt and rejects a second with `busy`. Core queues
same-device work without charging a call until dispatch. Relay rechecks loaded
inventory immediately before calling the fixed local endpoint. This is a readiness
check, not an atomic engine reservation: an unrelated client can change Ollama state
between the check and completion, and Ollama may auto-load. Use a dedicated engine
whose model lifecycle is controlled by the operator. Arbitrary shared-engine
eviction prevention remains unverified. The Relay never invokes model-load APIs.

All Relay placements remain synthetic-only. Regular chats and arbitrary pasted
demo follow-ups are denied by Core. Pairing does not establish inference containment
or authorize private disclosures. Endpoint addresses, tools, shell commands, filesystem
operations and owner commands are outside the Relay message contract.

## Revocation, interruption and removal

```sh
.venv/bin/python -m charis --state-dir /private/path/to/core revoke-device DEVICE_ID
```

Revocation persists the device state, invalidates active attempts and fails unspent
queued commands in one database transaction, then closes the connection. Revoked
certificates can complete a TLS handshake against the CA but cannot authenticate
an application session or receive work. Every message rechecks device approval.
Late answers cannot replace a checkpoint. Other devices and local chats continue.

Connection loss pauses active work without refunding its call charge. Reconnect
refreshes inventory but never reissues work. Use the ordinary `resume`, or select
another approved placement and resume. Interrupted/failed queue entries require
explicit `retry-queue`. Core restart preserves the same recovery rules. Durable
Relay journals contain attempt IDs/outcomes only and refuse duplicate dispatch
with an uncertain outcome, including after Relay restart; results are not replayed.
Each device identity has its own journal, capped at 10,000 attempts and 16 MiB.

Cancellation closes the selected Relay connection and its single HTTP request.
The shared inference server stays running. GPU compute cancellation is unverified;
closing a socket does not prove immediate computation termination. Relay waits for
the HTTP worker to exit before releasing local capacity.

To remove a Relay, revoke it on Core, stop its `serve` process with Ctrl-C, then run
`py -3 .\charis-relay.pyz disconnect`. This deletes its OS credential and public
pairing configuration. `disconnect` alone is local removal, not remote revocation.
The remaining journals contain IDs only and may be removed with the state directory
after stopping Relay. Read-only `status` works while `serve` holds the state lock.

## Credentials and update ownership

Private key material is stored in macOS Keychain or Windows Credential Manager,
with no plaintext-file fallback. Temporary OpenSSL/TLS files contain encrypted PEM;
their random passwords travel through private stdin or memory, never argv or disk.
The OS credential entry holds the encrypted key and password together. Tests inject
an in-memory vault and do not access the real Keychain. The opt-in live runner creates
and removes its own real Keychain items.

Core and Relay certificates expire after 90 days; the local CA expires after one
year. Automatic certificate rotation is not implemented. Expired certificates fail
closed; Relay client renewal uses revocation and a new invitation. Core identity
replacement and migration require an explicit operator procedure before expiry;
do not delete the old identity or overwrite its files while work is active.

The owner updates Python, OpenSSL, Ollama and the Relay artifact on each host. Record
versions/digests and rerun the remote checks after changes. The TLS implementation
uses [Python's SSL contexts](https://docs.python.org/3/library/ssl.html), certificate
issuance uses [OpenSSL x509](https://docs.openssl.org/3.0/man1/openssl-x509/), and the
Windows credential backend uses the current user's
[Credential Manager API](https://learn.microsoft.com/en-us/windows/win32/api/wincred/nf-wincred-credwritew).

## Local verification

Milestone 4 adds reviewer work envelopes and uses Relay protocol **2**. Rebuild and
update Core and Relay together; older protocol-1 Relays fail closed. Pairing identity
and configuration files remain usable. See [reviewer delegation](REVIEWER-DELEGATION.md)
for scoped context, parent/child recovery and the separate live review validation.

Verified on 7 December 2026: **103 offline tests**, **seven native checks**, the
Desktop/Core integration exercise, standalone package startup/failure exit codes,
and a macOS Keychain write/read/delete smoke test passed. SwiftPM still emits its
previously documented native-build-engine deprecation warning.

The live run used macOS 27.2 arm64, Ollama 0.40.18 and `qwen3:4b` Q4_K_M. Qwen3 was
explicitly loaded with an 8K context on idle Ollama before the exercise; Sentinel's
separate engine was untouched. The evidence records the model digest and exact
source hashes over base commit `95b35f5`, plus the synthetic final answer. Functional
acceptance is not factual grading: the answer correctly contrasted transactions
and text portability but overstated universal Markdown formatting consistency.
No private-use, Windows, LAN, RTX or engine-compute-cancellation pass is claimed.

```sh
.venv/bin/python -W error::ResourceWarning -m unittest discover -s tests -v
swift build --build-system native --package-path desktop --jobs 2
.venv/bin/python scripts/test-desktop.py
.venv/bin/python scripts/build-relay.py
.venv/bin/python relay/dist/charis-relay.pyz --help
```

Offline tests exercise real local TLS with disposable certificates and HTTP fixtures:
pinning before token transmission, pending approval, expired/reused/concurrent
invitations, missing/wrong client identity, revocation, malformed frames and versions,
inventory replay/staleness, model disappearance, queue capacity, durable deduplication,
explicit recovery, schema migration and rollback. Native checks cover device selection
and recording the selected model/device in owner commands.

For an explicitly idle, already-loaded real model:

```sh
.venv/bin/python scripts/validate-relay.py \
  --endpoint http://127.0.0.1:11434/v1 --model qwen3:4b \
  --confirm-idle --output /tmp/charis-relay-evidence.json
```

This creates separate Core and packaged Relay processes, uses real OS credentials,
streams a bundled synthetic answer, revokes during another live request and observes
reconnect denial. It removes its state and credentials and does not touch another
Core or stop the inference engine. See the [local validation evidence](evidence/2026-12-07-relay-qwen3.json).
This is loopback validation on one Mac, not a Windows or multi-device pass.
## Relay protocol 3 readiness update

Core and Relay must now be upgraded together. Protocol 3 separates `ready`
(able to accept a request) from `loaded` (weights currently resident). Existing
HTTP adapters report readiness only for an already loaded model. A managed
per-request worker can report ready with loaded false. Neither field authorizes
private material. Version 2 and earlier Relays fail closed before dispatch.

An opt-in [contained Windows CPU provider](WINDOWS-CONTAINMENT.md) now exercises
this path. The [containment status](CONTAINMENT-STATUS.md) distinguishes tested
isolation from the remaining private-use authorization work.

