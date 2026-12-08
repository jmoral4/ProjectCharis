# Reviewer delegation validation

**8 December 2026 — synthetic local validation**

Subsequent [Mac–Windows LAN validation](WINDOWS-LAN-VALIDATION.md) now covers the
RTX desktop with a separate Hermes reviewer, including failures, explicit recovery
and a Windows cancellation fix. The laptop and three-device gates remain open.
The results below describe the earlier local exercise.

The completed implementation passed **123 offline tests**, **eight native checks**,
the Desktop/Core integration exercise and a source-matched real-model delegation
run. The synthetic approval screen was rendered and inspected; outgoing material,
destination and decision controls were visible. SwiftPM still reports the previously
documented native-build-engine deprecation warning.

## Real-model exercise

The [final evidence](evidence/2026-12-08-delegation-final.json) records the exact
runtime source hashes over base commit `1761733`, artifact hash, request outcomes,
model identity and final answers. The run occurred at **10:52:18–10:53:57 Eastern**
on 8 December. Configuration:

- macOS 27.2 arm64, Ollama 0.40.18, installed `qwen3:4b` GGUF Q4_K_M.
- Model digest `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`.
- One model served both roles sequentially. Main requests used the local adapter;
  reviewer requests traversed mutual TLS to a separately running packaged Relay.
- Temporary Core state and real Keychain identities were created and removed by
  the runner. No existing Charis store, private prompt or remote machine was used.
- The Sentinel chat's inference window was allowed to finish before Charis model
  testing began. Sentinel's engine was neither restarted nor unloaded.

| Check | Observed result |
| --- | --- |
| Model-initiated delegation | The main model emitted a `delegate` operation selecting the supplied excerpt and exact pregranted criteria. No additional approval was needed in this run. |
| Reviewer execution | One real reviewer request completed on the recorded Relay device; the child became completed. |
| Defect finding | Reviewer identified lines 3 and 4: the patch checks presence but never validates `expires_at`. It proposed a past-expiry entry test expecting `None`. |
| Parent incorporation | The parent repeated the concrete finding/test, cited the accepted review reference and reported `review_status=completed`. |
| Shared budget | Main proposal, child review and main synthesis consumed three calls, leaving nine from the original turn. |
| Explicit live skip | A second in-flight child was cancelled through the parent control; the main response explicitly said review was skipped and reported `review_status=skipped`. |
| Independent work | An unrelated scripted chat completed during the skip scenario. It was not a second live model or remote GPU. |

These answers satisfy the narrow cache-defect exercise. This is not a broad code
review benchmark or evidence of independent-model corroboration. Reference and
status checks enforce provenance; they do not establish that arbitrary reviewer
claims are true. Captured-input **offline** tests verify the parent-only and unrelated
markers are absent from reviewer requests. The live engine's incoming request log
was not instrumented, so input isolation is not inferred merely from its answers.

The model was preloaded with an 8K context, but Ollama's Chat Completions path used
its own runtime configuration: reported allocation rose from **3,877,571,133** to
**43,498,560,552** bytes. The evidence records both values. The small weight file or
preload setting must not be treated as a bound on later runtime/context allocation.

## Failures and changes retained in evidence

Early development runs did not all pass:

1. [Initial harness run](evidence/2026-12-08-delegation-initial-failure.json): the main
   delegated, but the reviewer request interrupted. The parent stayed blocked with
   ten calls left; no review was accepted. That run recorded a generic provider
   failure, so its precise provider cause was not retained.
2. [Larger-output-budget run](evidence/2026-12-08-delegation-synthesis-failure.json):
   the child completed, but the main synthesis was rejected as `invalid_reply`.
   The parent paused with nine calls remaining rather than accepting invalid output.
3. [Phase-specific-instruction run](evidence/2026-12-08-delegation-qwen3.json): both
   completed-review synthesis and skipped-review handling passed.
4. [Final source-matched run](evidence/2026-12-08-delegation-final.json): both scenarios
   passed again after the event-provenance correction. Automatic child turns and
   continuation are recorded as Core activity, never fabricated owner instructions.

Additional isolated diagnostic calls checked operation fields and finish metadata.
One reviewer response used 1,708 stream frames before a successful stop. Structured
calls now have a 4,096-token request cap, while retaining the original byte and
time bounds. Output-limit failures have an explicit `output_limit` outcome through
Relay. Phase-specific JSON examples distinguish initial delegation, reviewer
answer and final synthesis, including the required reference and review status.
Validation was not relaxed, invalid fields were not repaired, and production
inference does not retry automatically. These development runs are not a statistical
success-rate estimate.

## Offline guarantees exercised

Tests cover exact-grant admission, revised-context approval, stale approval revisions,
private/free-form denials, scoped references, recursive delegation and destination
injection rejection, one child per turn, shared calls/deadline and reserved final
capacity. They also exercise queued follow-ups, parent cancellation, child skip,
reassignment with a late old reply, explicit retry, real CLI recovery after killing
Core, transaction rollback between child result and parent continuation, schema-5
migration rollback and actual local TLS reviewer routing.

Native tests ensure approval sends the displayed proposal revision even if a newer
proposal has reached the client state. Core rejects stale revisions. Child answers
and selected excerpts are rendered as inert text.

## Remaining validation

Windows desktop installation, selected credential/ACL checks and two-device LAN
reviewer workflows now have [separate evidence](WINDOWS-LAN-VALIDATION.md). The
laptop, remaining negative checks, sleep/resume, three-device concurrency and
the full distributed release exercise remain in the
[remote smoke/integration checklist](REMOTE-SMOKE-CHECKLIST.md#milestone-4-reviewer-delegation--added-8-december-2026).
GPU computation stopping immediately on cancellation and destination containment
remain unverified. Reconnect requires a new explicitly authorized attempt rather
than accepting an original disconnected result. Private workloads remain disabled.

Reproduce with the [reviewer validation runner](REVIEWER-DELEGATION.md#validation).
