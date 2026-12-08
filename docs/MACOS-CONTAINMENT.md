# macOS CPU containment

**Experimental, synthetic only.** The [Mac candidate run](evidence/2026-12-08-containment/macos-security-review.json)
passed 16 controls at `236b2b9` on macOS 27.2 arm64. The [8 December native report](evidence/2026-12-08-containment/macos-native.json)
is for the previous code and policy. Neither version is registered as a Core
inference provider or authorized for private data. See [overall readiness](CONTAINMENT-STATUS.md).

## Boundary and lifecycle

`charis/macos_containment.py` starts a trusted guardian with an explicit
environment, host-supplied working directory, closed unrelated descriptors and
private pipes. The guardian constructs its own fixed child environment. It
passes a mode-0600 policy file to `sandbox-exec -f`, not the policy text on
either command line. Ordinary executable arguments and paths are not secrets.
The deny-by-default policy names one executable per launch, its input files and
specific OS framework/loader directories, randomness and stdin. The loader
requires data access to the root directory itself on macOS 27.2. This permits
listing root entries, without granting recursive reads. It allows
metadata for path traversal and five named hardware sysctls, not host-wide
metadata or sysctl access. There are no file-write, network, fork or
credential-service IPC grants. The inference policy does not grant execution
of the validator's separate probe.

A separate lifetime pipe lets the guardian kill and reap the model on
cancellation or owner death. The model never inherits that pipe. Guardian and
worker share a dedicated process group, outside the owner's session. On abort
the guardian attempts to kill and reap its child before sweeping its group; if
the guardian stalls during close, the owner can kill the whole group. Input is
bounded to 64 KiB plus four framing bytes, output to 64 KiB. Owner and guardian
use a common launch deadline of at most 95 seconds; a shorter communication
timeout cancels the worker. Core dumps and file growth are disabled; descriptors
are capped at 64 and CPU time at 360 seconds. Darwin on macOS 27.2 rejected finite
`RLIMIT_AS` settings with `EINVAL`. The guardian checks libproc accounting before
launch and samples the worker's resident size and physical footprint on each
supervision loop (20 ms selector timeout). It terminates a live worker when
either exceeds 16 GiB or accounting fails. **This is a sampled watchdog.** It
cannot prevent transient spikes, guarantee a hard ceiling or isolate GPU memory.

The portable native engine in `windows/engine.cpp` consumes one little-endian
length-prefixed prompt and emits generated UTF-8 bytes. It accepts no
model-selected path, tool or executable. It reads host-provided `model.gguf` from
its working directory, uses four CPU threads, an 8,192-token context and a
512-token output limit. Exit 0 requires nonempty output and an actual EOS token;
exit 7 is a token/output limit. The guardian discards stderr. Evidence includes
only the synthetic final answer, not reasoning text.

The native engine explicitly registers the CPU backend and disables GPU and
operation offload. The validator selects only the llama, ggml, ggml-base and
ggml-cpu libraries by their linker names and checks their resolved, possibly
versioned targets. CLI validation additionally permits the completion and common
libraries. Other dylibs, including Metal and RPC backends, are not picked up by
directory enumeration. A build requiring another library may fail to start.

## Reproduce the CPU-only validation build

The installed multi-backend b13000 runtime also depended on BLAS, Metal and
RPC. Keep the narrow policy and build the four CPU libraries from llama.cpp
tag b13000 at `8b8de44c287ae2390adbb7a6d7e251f514602c43`. For a verified
source checkout in `SOURCE` and a fresh build directory in `BUILD`, run

```sh
cmake -S "$SOURCE" -B "$BUILD" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=ON \
  -DGGML_METAL=OFF -DGGML_RPC=OFF -DGGML_BLAS=OFF -DGGML_OPENMP=OFF \
  -DGGML_NATIVE=OFF -DGGML_CUDA=OFF -DGGML_CCACHE=OFF -DLLAMA_BUILD_COMMON=OFF \
  -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_TOOLS=OFF -DLLAMA_BUILD_TESTS=OFF \
  -DLLAMA_BUILD_SERVER=OFF
cmake --build "$BUILD" --target llama -j 6
RUNTIME="$BUILD/bin"
```

The validator retains the exact linker and install-name aliases in each CPU
library chain. The sandbox grants metadata on the aliases and read access to
the resolved files. An alias leaving the runtime directory or using another
library name fails preflight. Changing a file after measurement remains a risk.

## Offline synthetic checks

The historical host was macOS 27.2 arm64. Its llama.cpp runtime reported
build 13000, commit `8b8de44c2`. Supply matching upstream headers from that exact
revision in one directory: `llama.h`, `ggml.h`, `ggml-cpu.h`, `ggml-backend.h`,
`ggml-opt.h`, `gguf.h` and `ggml-alloc.h`. Use Xcode Command Line Tools and
Python 3.11+ from a clean checkout of the revision under test. The commands
below use no network listener, Keychain item, private prompt or running model
service. Substitute the absolute paths to owner-supplied test assets first:

```sh
PYTHON=python3
RUNTIME="$BUILD/bin"  # CPU-only build from the previous section
HEADERS=/absolute/path/to/matching-headers
MODEL=/absolute/path/to/existing-qwen3-4b-thinking.gguf
umask 077
OUT="$(mktemp -d "${TMPDIR:-/tmp}/charis-cpu.XXXXXXXX")"
printf 'Evidence directory: %s\n' "$OUT"
git rev-parse HEAD >"$OUT/revision.txt"
sw_vers >"$OUT/os.txt"
"$PYTHON" --version >>"$OUT/os.txt"

"$PYTHON" scripts/build-macos-worker.py \
  --runtime "$RUNTIME" --headers "$HEADERS" --output "$OUT/engine"

CHARIS_NATIVE_CONTAINMENT_TESTS=1 "$PYTHON" -W error::ResourceWarning -m unittest -v \
  tests.test_containment.MacLaunchContractTests \
  tests.test_containment.NativeWorkerTests.test_private_pipe_roundtrip_and_input_boundary \
  tests.test_containment.NativeWorkerTests.test_output_overflow_fails_without_unbounded_capture \
  tests.test_containment.NativeWorkerTests.test_timeout_reaps_worker \
  tests.test_containment.NativeWorkerTests.test_guardian_setup_failure_reaps_already_spawned_worker \
  >"$OUT/tests.log" 2>&1
cat "$OUT/tests.log"

"$PYTHON" scripts/validate-macos-containment.py --inference-only \
  --runtime "$RUNTIME" --engine "$OUT/engine" --model "$MODEL" \
  --output "$OUT/inference.json"
```

Keep `revision.txt`, `os.txt`, `engine.build.json`, `tests.log` and the fresh
`inference.json`. The selected native tests must say `ok`, **not** `skipped`.
The inference command must exit 0 with `scope=inference_only`,
`probes.inference.status=pass`, `synthetic_answer="42"` and
`private_eligible=false`. The report's executable digest should match the build
metadata, which also records the digests of `engine.cpp` and its local
`instruction.h` framing header. A nonzero exit, missing report or skipped test is not a pass; retain
the error output. Reports contain local paths: inspect before sharing.

These results would establish ordinary CPU loading/inference and the specific
pipe, timeout and cleanup cases **on that build**. They would not establish
network, file, credential or terminal denials, resident-memory isolation or
owner-death cleanup of a generating engine. No negative host-access controls run
in this mode.

## Full control suite

The full validator requires explicit listener arguments rather than
`--inference-only`. Its controlled external listener must remain
available to positive controls before and after the confined probe. Run the
validator with an attached terminal for the separate stdio-terminal check.
Without that positive control the terminal result is `unverified` and the
validator cannot report an all-pass run. The runner
creates/removes a synthetic Keychain credential, file canaries and a loopback
listener, and kills only its own workers. Abruptly killing the validator can
leave its uniquely named synthetic Keychain item behind.

From the same shell, set `CONTROL_IP` and `CONTROL_PORT` to the controlled
listener and run the following with the terminal attached.

```sh
"$PYTHON" scripts/validate-macos-containment.py --runtime "$RUNTIME" \
  --engine "$OUT/engine" --model "$MODEL" --external-host "$CONTROL_IP" \
  --external-port "$CONTROL_PORT" --output "$OUT/full.json"
```

The validator takes a local reference measurement for each launch configuration.
Before starting the guardian, `Worker` recomputes it and refuses a mismatch.
The comparison covers executable, allowed files, the model (including the
native engine's `model.gguf` link target), policy, OS version, environment, argv,
working directory, deadline setting, guardian, Python and sandbox launcher.
Version 2 reports distinguish the probe, sleeper, inference and lifecycle
measurements. Temporary paths are normalized only in the displayed policies.

**This is a preflight drift check, not runtime integrity enforcement.** A
reference made on the same host is not authenticated. Files are reopened by
path after hashing, not locked or pinned through exec, dyld loading or model
use. System frameworks and the interpreter's full dependency closure are not
hashed. Reports are not permissions and always set `private_eligible=false`.

## Results and limits

The 236b2b9 run used an attached terminal, a disposable Keychain item, a
loopback listener and a separate non-loopback listener on the same Mac. Both
unconfined controls reached the latter and saw the terminal. The confined
probe reached neither listener and saw no terminal. The CPU engine returned
`42` and was reaped after cancellation and disposable owner death. The
[sanitized evidence](evidence/2026-12-08-containment/macos-security-review.json)
retains the measurements and observations. These checks do not establish
cross-host reachability, a hard memory ceiling or private-workload readiness.

The historical run exercised file, Keychain, network, environment, descriptor,
descendant, weight, lifecycle and inference checks. Its combined descriptor
result **does not establish terminal isolation**: both unconfined controls
reported `terminal=0`. The observed descriptor controls were positive. Version 2
scores these independently and requires positive controls both before and after
a denial. The [earlier external-host check](evidence/2026-12-08-containment/macos-native-lan-before-fd-fix.json)
used another machine; the last historical run used a non-loopback address on
the same Mac. Neither report exercises the current policy.

An earlier CLI experiment suppressed all generated output with `--log-disable`;
its [failed report](evidence/2026-12-08-containment/macos-cli-initial-failure.json)
is preserved. The native engine removes ambiguous CLI token-limit exits.
The documented rebuild reproduced the tested native executable SHA-256.

`sandbox-exec` is deprecated. Repeat native tests after OS, runtime or policy
changes. Synthetic controls cannot establish a supported
production isolation boundary, immutable runtime or owner disclosure grant.
