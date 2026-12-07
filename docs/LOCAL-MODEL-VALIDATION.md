# Local model validation

**7 December 2026 — Milestone 2 live validation, synthetic data only**

Charis completed a real local inference exercise through its persistent Core and
loopback adapter. This closes the live compatibility gap for the tested engine and
model; the distributed MVP still requires Relay, reviewer delegation and the
three-device release exercise.

## Configuration and reproducibility

- macOS 27.2, arm64; Python 3.15.2; Ollama 0.40.18.
- Existing Ollama service bound to `127.0.0.1:11434`; installed `qwen3:4b`,
  4.0B parameters, GGUF Q4_K_M.
- Model digest: `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`.
- Base revision: `456b455aa8290335c5edb3342b4d6d519bd36359d55895bedd11e7a373a25538`,
  plus the adapter fix and validation runner whose exact SHA-256 hashes are in
  [the machine-readable evidence](evidence/2026-12-07-ollama-qwen3.json).
- Run: 16:35:44–16:36:27 America/New_York. Five live requests: three accepted
  answers, one cancelled attempt and one interrupted by killing the disposable Core.

Preflight found no active benchmark, no loaded Ollama model and ample memory.
The already-installed Qwen3 model was explicitly loaded for this exercise; no
weights were downloaded. Sentinel's separately running Strata endpoint was left
untouched. The runner itself requires an already-loaded model and records its
digest before and after. Ollama reported 43,498,560,552 bytes of model/runtime VRAM
allocation: the 2.5 GB weight file is not a measure of the loaded context footprint.

The process/listener inspection is a point-in-time operator check. Engine identity
comes from the installed local service and its reported version/digest, not remote
attestation. The existing service is user-managed through Ollama.app; the owner
controls updates. Rerun validation after engine/model/adapter changes. No launch
policy or confinement evidence was established.

The complete offline suite passed **91 tests** with ResourceWarnings treated as
errors. SwiftPM built the native Desktop successfully; **six native checks** and
the native/Core reconnect, concurrent-stream and scoped-cancellation exercise
passed. SwiftPM still reports the previously documented native-build-engine
deprecation warning.

Reproduce using [the opt-in runner instructions](DESKTOP-DEVELOPMENT.md#opt-in-live-validation).
The output includes only synthetic final answers, source identity and check results.
It excludes model reasoning, private prompts and credentials. Ordinary CI remains
offline, with disposable HTTP fixtures.

## Findings and functional checks

The unmodified adapter rejected the first live request with `Tools are disabled`.
Inspection of field names showed Ollama emits a separate `reasoning` delta alongside
`content`. The adapter now validates and discards that field with a cumulative
64 KiB cap. It continues to reject tool calls, unknown fields, wrong model variants,
incomplete streams and output-cap finishes. Offline regression tests exercise the
reasoning boundary, overflow, invalid types, post-finish reasoning, tool calls mixed
with reasoning and absence of reasoning from saved state.

| Check | Observed result |
| --- | --- |
| Synthetic input gate | Pass: free-form placement, arbitrary demo input and explicit scripted execution on the local provider were rejected. |
| Streaming and queued follow-up | Pass: two storage answers committed once each; 243 and 99 chunks, consecutive stream sequence numbers, final text equal to streamed text. Queued work spent no call before dispatch. |
| Scoped cancellation | Pass: cancelled a live review after observing its stream; an independent scripted chat continued to completion, and no cancelled answer committed. |
| Killed-Core recovery | Pass: killed only the temporary Core during another live review, restarted it, retained the call charge and paused the attempt. Queued follow-up became interrupted, with no automatic dispatch. |
| Explicit live resume | Pass: a new attempt completed with 59 chunks and retained the original turn's prior call charge. |
| Persistence and event reconstruction | Pass: earlier committed storage chat and terminal cancellation survived restart; paged event history reconstructed accepted answers. |

These are Core/adapter checks. Native Desktop reconnect and concurrent transcript
behavior are covered by the separate native/Core fixture exercise; the live runner
does not open or visually test Desktop. The independent chat in the cancellation
check is scripted, not a second model or device. Cross-chat input-marker isolation
is verified by offline fixtures that capture requests; this run did not instrument
the real server's incoming request logs.

## Answer quality observations

The exact three accepted answers are retained in the JSON evidence. These are a
small qualitative sample, not a model ranking or statistically powered benchmark.

- The initial answer distinguished SQLite transactional consistency from Markdown
  portability and suggested a database-plus-export design. It overstated universal
  Markdown formatting compatibility and used network interruptions as a broad
  example without identifying an actual networked storage design.
- The follow-up correctly selected SQLite for atomic recovery and explained that
  Markdown alone provides no transaction/recovery mechanism.
- The resumed weather-cache checklist included expiry, refresh consistency and
  fallback behavior. Its proposed “>75%” hit-rate target had no support in the
  fixture and should not be treated as a requirement.

The model produced usable synthetic answers but also unsupported detail. Automatic
functional acceptance means the answer contract was satisfied, not that every claim
was verified. The runner deliberately leaves answer quality for separate review.

## Remaining gates

OS containment, blocked host-file/network access, inherited descriptor/environment
checks and child-process confinement are **unverified**. Engine-side compute
cancellation is **unverified**; closing the request and rejecting its result do not
prove GPU work stopped immediately. Private model workloads remain disabled.

Next: [milestone 3, Relay and manual placement](MVP-IMPLEMENTATION-PLAN.md). Pairing,
revocation, remote inventory, RTX-host installation and three-device validation are
not implemented or claimed by this result. Milestone 4 adds reviewer delegation.
