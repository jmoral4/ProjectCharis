# Windows Relay evidence binding

## Assessment before implementation

Base c8084eb. SEC-001, SEC-002, SEC-003, SEC-006 and RES-003.
The trusted Windows installation handles plaintext outside the worker.
An unbound archive, different Python image, mutable package path or stale
diagnostic could otherwise retain the same pin. Bind the deterministic
archive and running Windows Python executable and DLL to the existing
runtime digest. Require isolated packaged execution for qualification.
Keep source tests in a separate digest domain. Bound extra reads, pin
ancestor directories and files through managed teardown, and recheck
at prepare and launch. Reject drift before dispatch or process creation.
Keep the existing cancellation, failure cleanup and explicit retry rules.

Test deterministic builds, archive substitution, interpreter drift,
unsafe launch flags, native locking, cleanup and the packaged synthetic
TLS path. Repeat Windows denial and lifecycle checks. Core independently
owns the reviewed allowlist and decision lifetime. No local report grants
authority. Trusted installation, OS, Python standard library and operator
remain assumptions. Independent integration and security decisions are
required on the combined revision before expanding access.

## Qualification and reproduction

Build from a trusted checkout with `python scripts/build-relay.py`. The
archive contains an explicit ordered module set and fixed ZIP metadata.
Rebuild after changing any included module. The [Windows wrapper](../scripts/windows-relay.py)
and [validator](../scripts/validate-windows-containment.py) compare the entire
archive against a fresh build in memory before child startup and hold its
file and ancestor handles. Use the wrapper for all pairing and serving.
Direct execution of an unverified archive bypasses this pre-import check.
The trusted checkout, wrapper and initial interpreter must already be
protected. Reject untrusted installations before pairing.

The validator runs the packaged adapter under Windows CPython with
`-I -S`. The managed runtime pin includes the loaded Python executable
and DLL file digests, version, archive digest and launch flags. Source
fixtures get a distinct source-only binding. Existing pairings need fresh
validation, independent comparison and re-pairing. The [native procedure](WINDOWS-CONTAINMENT.md)
also describes the separate test engine. It does not load llama.cpp.

The [published report](evidence/2026-12-08-containment/windows-bound.json)
records 13 passing checks. The Mac operator observed two TCP controls
26 seconds apart. The launch digest was verified against the full local
manifest before redacting the environment hash. Preserve the full report
privately for comparison. The sanitized file SHA-256 is
`e63da74b28e8254efb3ac711a61dbf959347199193ee6fed6934b7b519ab8ddb`.
This report is specific to the tested installation and is not an approval.

For a disposable loopback rehearsal on this exact Windows installation,
use the validated endpoint and model path in PowerShell.

```powershell
python -m tests.windows_release_canary --contained $endpoint --model mistral-nemo:contained-cpu --gguf $gguf
```

The test uses a fixed synthetic objective, simulates the Mac release check
in the in-process Windows Core and exercises the real packaged Relay.
It does not test the Mac owner socket or establish a production release.
See the [Core policy and review procedure](PRIVATE-RELAY-RELEASE.md).
