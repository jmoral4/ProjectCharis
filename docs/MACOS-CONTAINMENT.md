# macOS CPU containment

**8 December 2026. Synthetic validation only; private workloads remain disabled.**
See the [native evidence](evidence/2026-12-08-containment/macos-native.json) and
[overall readiness](CONTAINMENT-STATUS.md). This launcher is not yet a registered
Core inference provider.

## Boundary and lifecycle

`charis/macos_containment.py` starts a trusted guardian with an explicit
environment, host-supplied working directory, closed unrelated descriptors and
private pipes. The guardian starts the model under `sandbox-exec` with a
deny-by-default policy. It grants reads of specific runtime files and weights,
system libraries, randomness and stdin. File metadata is readable. There are no
file-write, network, process-creation or credential-service IPC grants.
Both `fork` and `posix_spawn` were denied in the native probes.

A separate lifetime pipe lets the guardian kill and reap the model on
cancellation or Core death. The model never inherits that pipe. The guardian
moves a high-numbered lifetime descriptor below its hard descriptor limit and
makes it non-inheritable before launching. Tests cover an owner with 80
inheritable descriptors. Cancellation is idempotent across threads.
Setup failures after model spawn also kill and reap it; a synthetic selector
failure regression verifies that error path with a real confined process.
Input is bounded to 64 KiB plus four framing bytes, output to 64 KiB and wall
time to 95 seconds. Core dumps and file growth are disabled; descriptors are
capped at 64 and CPU time at 360 seconds. Memory/GPU isolation is not established.

The portable native engine in `windows/engine.cpp` consumes one little-endian
length-prefixed prompt and emits generated UTF-8 bytes. It accepts no
model-selected path, tool or executable. It reads host-provided `model.gguf` from
its working directory, uses four CPU threads, an 8,192-token context and a
512-token output limit. Exit 0 requires nonempty output and an actual EOS token;
exit 7 is a token/output limit. The guardian discards stderr. Evidence includes
only the synthetic final answer, not reasoning text.

macOS explicitly registers the CPU backend and disables GPU and operation
offload. `n_gpu_layers=0` alone was insufficient: the first native attempt tried
to initialize Metal and failed under confinement. No Metal permission was added.

## Reproduce

The tested host was macOS 27.2 arm64. The installed llama.cpp runtime reported
build 13000, commit `8b8de44c2`. Supply matching upstream headers from that exact
revision in one directory: `llama.h`, `ggml.h`, `ggml-cpu.h`, `ggml-backend.h`,
`ggml-opt.h`, `gguf.h` and `ggml-alloc.h`. The build script downloads nothing.

```sh
.venv/bin/python scripts/build-macos-worker.py \
  --runtime /absolute/path/to/llama-b13000 \
  --headers /absolute/path/to/matching-headers

.venv/bin/python scripts/validate-macos-containment.py \
  --runtime /absolute/path/to/llama-b13000 \
  --engine relay/dist/containment-macos/engine \
  --model /absolute/path/to/existing-qwen3-4b-thinking.gguf \
  --external-host CONTROLLED_LAN_IPV4 --external-port CONTROLLED_PORT \
  --output relay/dist/containment-macos/report.json

CHARIS_NATIVE_CONTAINMENT_TESTS=1 .venv/bin/python -m unittest tests.test_containment -v
```

The model digest is recorded in the evidence. No model download, shared server
change or GPU work is needed. The controlled external listener must remain
available to positive controls before and after the confined probe. The runner
creates/removes a synthetic Keychain credential, file canaries and a loopback
listener, and kills only its own workers. Abruptly killing the validator can
leave its uniquely named synthetic Keychain item behind.

The report binds executable, allowed runtime files, policy, OS, weights,
environment, arguments, working directory, guardian, interpreter and sandbox
launcher. The temporary probe path is normalized only in the readable policy
copy; hashes use actual tested paths. Reports do not act as permissions and
always set `private_eligible=false`.

## Results and limits

Fifteen probes cover host-only canary/database reads, policy writes, Keychain,
loopback/LAN connections, environment/descriptors, descendants, allowed weights,
cancellation, owner SIGKILL and real inference. Lifecycle tests exercise both a
hostile sleeper and a generating engine. Missing controls make denials
unverified. The [actual Windows-host check](evidence/2026-12-08-containment/macos-native-lan-before-fd-fix.json)
passed before listener cleanup. After the guardian's high-descriptor fix and
idempotent cancellation lock, the final full run used a controlled non-loopback
address on the same Mac. Both reports are preserved; the sandbox permissions
are unchanged, while their launcher bindings deliberately differ.

An earlier CLI experiment suppressed all generated output with `--log-disable`;
its [failed report](evidence/2026-12-08-containment/macos-cli-initial-failure.json)
is preserved. The native engine removes ambiguous CLI token-limit exits.
The documented rebuild reproduced the tested native executable SHA-256.

These checks cover selected operations on one OS build, not every possible OS
escape, GPU confinement, encrypted storage or resistance to a compromised
owner/OS. Runtime, policy, model, OS or launch changes require fresh validation.
