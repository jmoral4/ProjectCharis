# Authenticated Relay and manual placement

Milestone 3 now has a separately packaged Relay, durable pairing and revocation,
mutual TLS, loaded-model inventory and per-chat manual device placement. The local
transport tests and real-model loopback exercise are implemented. See the
[Windows RTX desktop results and launcher](WINDOWS-RELAY.md). Remaining work is
tracked in the [remote smoke/integration checklist](REMOTE-SMOKE-CHECKLIST.md).
The desktop also passed [actual Mac-to-Windows LAN validation](WINDOWS-LAN-VALIDATION.md),
including a fix for delayed Windows HTTP cancellation. The laptop and complete
remote-hardware acceptance gate remain open.

For managed Windows CPU work, also follow the [one-use disclosure procedure](REMOTE-DISCLOSURE.md).
The HTTP demo path does not qualify a runtime for private use.

## Install and pair

Upgrade Core and the packaged Relay together to **Relay protocol 5**. Peers must
match exactly; there is no version downgrade or inferred support for older
inventory. Existing pairing identities/configuration remain usable. Owner IPC
remains version 2; update Desktop for role-aware selectors.

The commands below use the macOS Core host. For a Windows Core host, use
[Windows Desktop's Relay controls](../desktop/windows/README.md#relay-devices).
Relay targets Windows and macOS, using Python 3.11+ with TLS 1.3 support,
SQLite 3.37+, OpenSSL (fixed at `/usr/bin/openssl` on macOS, on Windows,
[select a trusted installation](WINDOWS-RELAY.md#select-openssl)), and an
already-running local Ollama engine. No Python runtime packages are installed. Build the portable Relay on the
development Mac:

```sh
.venv/bin/python scripts/build-relay.py
```

Copy `relay/dist/charis-relay.pyz` to the remote machine and run it using Python.
The zipapp excludes Core, the owner client and the Core database implementation.
On macOS, Relay shows an antenna in the [menu bar](DESKTOP-DEVELOPMENT.md#macos-menu-bar)
while serving. Right-click it and choose **Quit Charis Relay** to stop without unpairing.
The default HTTP path never installs a service, downloads weights or starts an inference engine.
Record the transferred artifact's SHA-256 and certificate tool version
(`/usr/bin/openssl version` on macOS) in the remote
checklist. [Two-device Mac-to-Windows connectivity was validated](WINDOWS-LAN-VALIDATION.md);
the laptop and full three-device exercise remain open.

After finishing active work and stopping Core normally, initialize its identity
once, using the same state directory as the existing service:

```sh
.venv/bin/python -m charis --state-dir /private/path/to/core mesh-init
.venv/bin/python -m charis --state-dir /private/path/to/core serve \
  --relay-bind MAC_LAN_IP --relay-port 7443
```

Replace `MAC_LAN_IP` with the Mac's explicit interface address. Omit `--relay-bind`
to keep remote listening disabled. Wildcard and multicast addresses are refused.
For local tests use `127.0.0.1`; port `0`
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
protected ACL for the current user and LocalSystem. Existing Windows state must
be owned by the current user and have a protected DACL with no inherited entries.
Explicit allows may name only the current user, LocalSystem or local administrators.
Reads and writer locks use the same handles checked for type, links, ownership and ACL.
Charis does not reown or repair rejected state. POSIX state
uses 0700 directories and 0600 regular files. On macOS, the state directory,
configuration, lock and attempt database (including SQLite sidecars) must have
no extended ACL. Even the lock-free `status` checks the directory and config
before reading. See [macOS state folder guidance](DESKTOP-DEVELOPMENT.md#build-and-open-desktop).

Use a local path whose parents other accounts cannot replace. Core and Relay
storage reject linked ancestors (including Windows junctions); the standard macOS
`/var` and `/tmp` aliases may stand for their `/private` counterparts. Missing
parent directories are created privately. SQLite takes a filename, not the
verified file descriptor: reopening the database and rollback journal relies on
the private directory, trusted parents, and the Core or Relay writer lock. These
checks do not defend against the owner, an administrator or a compromised OS.

On all supported platforms the attempt database is created privately and any
existing `-journal`, `-wal` and `-shm` files are checked before SQLite opens it.
On Windows, the checked rollback journal is retained in `TRUNCATE` mode; on POSIX
SQLite creates it with the database's `0600` permissions. Temporary SQL tables
and indexes are kept in memory; transaction recovery still uses disk.

Joining consumes the invitation atomically and creates a **pending** device with a
distinct client certificate. After TLS, certificate-less connections can only pair:
Core reads at most 16 KiB for the join, admits up to eight at once (two per source
address), and limits new pairing connections per five seconds. These limits do not
consume the 32 separate slots for approved certificate fingerprints. TLS handshake
and operating-system network capacity are still shared. Compare the fingerprint
displayed on the Relay machine with the pending device on the Mac, then approve
the exact value locally:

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

On Windows, look for the blue **C** with two dots in the notification area
(including the hidden icons arrow). Hover to identify the running Relay.
This indicates process status, even while reconnecting. Right-click and
choose **Quit Charis Relay** to stop this instance without removing pairing
or stopping Desktop or Ollama. An active attempt can be interrupted. If the
notification area is unavailable, use Ctrl+C in the Relay terminal.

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
Core accepts at most two inventories and two pings per device in a five-second
window, allowing a quick reconnect without allowing repeated database updates.
Core retains device identity, last contact, last model and an inventory revision;
restart displays saved placements as offline until a new authenticated report.
Each fresh report lists the adapter's supported `roles`: `answer` (ordinary
chat), `main` (both a structured delegation proposal and post-review synthesis),
and/or `reviewer` (scoped review). The HTTP adapter supports all three work
formats; the managed Windows CPU adapter supports only `answer` and `reviewer`.
This is not a guarantee of correct model output. Offline, stale and revoked
Relay placements have no current roles. Core checks both placements when
saving reviewer settings, and rechecks the role of each queued request before
creating the attempt or spending a call. No automatic rerouting occurs.
Each dispatched request persists its actual provider, model and device.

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
After the final slot is used, Relay finishes that attempt and stops rather than
reconnecting or forgetting duplicate IDs. Revoke the old device, disconnect
locally, and pair again under a new identity before sending more work.

Cancellation closes the selected Relay connection and its single active request;
there is no separate wire `cancel` message.
The shared inference server stays running. GPU compute cancellation is unverified;
closing a socket does not prove immediate computation termination. Relay waits for
the worker to exit and journals the attempt before sending a terminal result or
error. Frames from the heartbeat and the worker share one serialized writer.

To remove a Relay, revoke it on Core, stop its `serve` process with Ctrl-C, then run
`py -3 .\charis-relay.pyz disconnect`. This deletes its OS credential and public
pairing configuration. `disconnect` alone is local removal, not remote revocation.
The remaining journals contain IDs only and may be removed with the state directory
after stopping Relay. Read-only `status` works while `serve` holds the state lock.

## Credentials and update ownership

Private key material is stored in macOS Keychain or Windows Credential Manager,
with no plaintext-file fallback. Temporary OpenSSL/TLS files contain encrypted PEM;
their random passwords travel through private stdin or memory, never argv or disk.
The temporary directory is private at creation, including an explicit protected
ACL on Windows. The macOS backend serializes Keychain calls across vault instances.
The OS credential entry holds the encrypted key and password together. Tests inject
an in-memory vault and do not access the real Keychain. The opt-in live runner creates
and removes its own real Keychain items.

The listener, paired Relay and pinned bootstrap client require TLS 1.3; Core
does not issue session tickets. New leaf certificates require a signed request
with a named P-256 key and the exact role subject (`CN=charis-core` or
`CN=charis-relay`). Core supplies the certificate extensions, not the requester.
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

Historical milestone 4 used Relay protocol 2 for reviewer envelopes. Its
recorded results below are not a protocol 5 test. See
[reviewer delegation](REVIEWER-DELEGATION.md) for the current setup and scope.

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
streams a bundled synthetic answer, revokes during another live request and checks
that the device is disconnected at follow-up. This does not observe a rejected
reconnect handshake. It removes its state and credentials and does not touch another
Core or stop the inference engine. See the [local validation evidence](evidence/2026-12-07-relay-qwen3.json).
This is loopback validation on one Mac, not a Windows or multi-device pass.
## Cold-start readiness

Protocol 5 retains the distinction introduced in protocol 3 between `ready`
(able to accept a request) and `loaded` (weights currently resident). Existing
HTTP adapters report readiness only for an already loaded model. A managed
per-request worker can report ready with loaded false. Neither field authorizes
private material; neither do the advertised roles.

An opt-in [contained Windows CPU provider](WINDOWS-CONTAINMENT.md) now exercises
this path. The [containment status](CONTAINMENT-STATUS.md) distinguishes tested
isolation from the remaining private-use authorization work.

