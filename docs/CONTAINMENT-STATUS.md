# Containment and private-workload readiness

**8 December 2026 — private workloads remain disabled.** The table summarizes
revision-specific synthetic checks. These reports cannot attest a live runtime.
Trusted Core integration and owner disclosure authorization remain necessary.
A passed report, paired device or `ready=true` inventory cannot grant private access.

| Path | Verified | Private use |
| --- | --- | --- |
| macOS native CPU engine | [16 native controls](evidence/2026-12-08-containment/macos-security-review.json) at `236b2b9`, including terminal isolation, CPU inference and owner-death cleanup. | Experimental preflight hashes, not immutable runtime binding; no Core provider registered |
| Windows managed CPU Relay | [Protocol 5 synthetic run](REMOTE-DISCLOSURE.md#combined-macwindows-results) verified bound answers, scoped reviews, replay denial, cancellation, recovery and revocation on the AVX2 desktop. [Ten launcher checks](WINDOWS-CONTAINMENT.md#windows-denial-results-on-8-december-2026) passed with a separate diagnostic engine. Production dependency review remains open. | Bundled synthetic sessions only |
| Existing loopback HTTP | Existing synthetic adapter and transport tests | Containment unverified |
| GPU engines and RTX laptop | Not exercised here | Unverified |

Details: [Mac reproduction](MACOS-CONTAINMENT.md),
[Windows adapter and reproduction](WINDOWS-CONTAINMENT.md).

## Mac security review candidate

On macOS 27.2 arm64 the published `bcfaf43` failed four native tests before
workers could start. The combined `236b2b9` revision passed 245 of 269 Python
tests with 23 Windows checks and one scanner check skipped. The scanner
control passed separately with Gitleaks configured. Native
Desktop checks, all five Core integration scenarios including workspace
replacement, and local ad hoc signature verification passed. The synthetic
worker used a separately built CPU-only runtime. The non-loopback test
listener was on this Mac. See [reproduction and limits](MACOS-CONTAINMENT.md).

## Historical Mac–Windows exercise

The owner approved a disposable pairing test. Its one-use invitation was
encrypted to the Windows test key and served only to that host. Both sides used
fresh identities, not an existing private workspace.

All six [LAN checks](evidence/2026-12-08-containment/windows-lan.json) passed:

- Regular/private admission and arbitrary demo text were denied.
- The real contained Windows model answered the bundled marker with `42`.
- Cancelling the selected turn let another previously queued chat finish after
  reconnection. Cancel-to-next-answer was 17.437 seconds, including reconnect,
  binding verification, cold loading and generation.
- A real remote reviewer found the missing cache-expiry check and cited its
  supplied excerpt. The parent in this phase was scripted. No raw operation JSON
  appeared in provisional transcript chunks.
- Revocation during generation invalidated the attempt. The runner saw the
  device disconnected immediately afterward. It did not observe a subsequent
  handshake attempt or establish reconnect denial on this LAN run. The separate
  offline Mesh revocation test explicitly retries the revoked fixture identity.

Windows confirmed eight unique terminal attempt IDs across the original and
fixed runs. Temporary Relay/Core identities, OS credentials, profiles, staged
runtime, state and listeners were removed. No engine/supervisor remained.
Existing inference services were not stopped or reconfigured.

Final verification ran 161 Python tests with native macOS checks enabled:
158 passed and three Windows-only ACL/locking tests were skipped on the Mac.
The Windows agent separately passed 24 focused adapter tests and 13 containment
probes. Desktop passed eight native checks plus Core integration (reconnect,
concurrent streams and scoped cancellation). The Mac full containment run
recorded 15 passing probe entries. The descriptor controls changed as expected,
but the owner-terminal value was zero before, during and after confinement:
terminal isolation was **unverified**, not a demonstrated denial. The final
guardian also has setup-failure and high-descriptor regressions. These are
historical results, not native evidence for the current checkout.

## Failures fixed during validation

The first cancellation failed an unrelated admitted queue item during Relay
reconnection, without charging it a call. The
[original records](evidence/2026-12-08-containment/queue-before-fix.json) are saved.
Core now holds undispatched work for up to 20 seconds during its own cancellation
teardown. Fresh inventory, revocation or expiry ends the hold. This never replays
the cancelled attempt, admits new work while unavailable, changes destination or
survives Core restart. Reconnect and expiry have regression coverage.

Connected shutdown also exposed an asyncio ordering bug: waiting for server
closure before aborting active peers could hang indefinitely. Core now closes
peer transports/tasks before awaiting server closure. A live-peer test covers
this. The old disposable Core needed termination to replace its code; the
updated Core shut down normally.

The exercise above used Relay protocol 3, which separated readiness from
resident weights. Current deployments require **Relay protocol 5**, with
explicit adapter work roles; upgrade Core and Relay together. Older Relay
versions fail closed. Owner IPC remains version 2.
The managed CPU worker reports `ready=true`, `loaded=false` when available for a
new process. Core derives private eligibility from host-owned adapter policy,
not writable inventory flags or remote assertions.

## Protocol 5 synthetic qualification

[Remote disclosure](REMOTE-DISCLOSURE.md) describes the one-use owner flow,
the Mac CLI and Windows Relay boundary, and the remaining evidence gaps.
A separate [host trust decision](RELAY-HOST-TRUST.md), role pin and
one-use approval permit only synthetic qualification. Core still
has no approved private runtime or remote attestation.

## Required before enabling private use

1. Bind Core authorization to the exact tested destination, runtime, model,
   policy, OS and launch configuration. Deny missing, stale or failed evidence
   at dispatch. Windows already verifies its local staged binding; Core still
   needs a trusted private-use contract for that binding.
2. Extend the synthetic one-use grants to independently reviewed private paths and clients.
   Reassignment and changed material need fresh approval. Pairing and readiness
   must not silently authorize private history.
3. Register the Mac managed provider and test the complete private dispatch path
   with synthetic canaries, including restart, grant changes, stale evidence,
   revocation and late replies. Keep all unverified paths synthetic only.

GPU containment, the second Windows host and the full three-device release
exercise remain separate open acceptance gates.
