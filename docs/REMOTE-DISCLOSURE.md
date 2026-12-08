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

## Windows adapter contract

Mac branch codex/private-runtime-binding owns relay.py, Mesh and shared protocol.
Windows owns windows_contained.py, native launcher and adapter tests.
Contained.runtime_digest() -> 64 lowercase hex (endpoint suffix), Contained.verify_binding(expected, cancel) -> None (full rehash, raise ProviderError on mismatch, no launch), Contained.complete_bound(payload, *, model, cancel, on_chunk, expected) -> bytes (reverify expected under locks through launch).
