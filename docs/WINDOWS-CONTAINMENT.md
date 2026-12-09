# Windows CPU containment experiment

[Current diagnostic](evidence/2026-12-08-containment/windows-bound.json) · 8 December 2026

Read [packaged evidence binding](WINDOWS-RELAY-EVIDENCE.md) before pairing.
Older pins are incompatible with the packaged runtime.

**Synthetic only.** The default Windows Relay uses the separately managed
loopback provider. No private dispatch path consumes this report.
Pairing, successful inference, or copying the JSON cannot grant access.
The original CLI experiment used a fixed prompt. The current
[managed CPU adapter](#managed-cpu-adapter) accepts bounded synthetic
tasks and reviewer requests from a paired Core.

## Windows x64 prerequisites

Use Python 3.11+, an x64 Visual Studio developer command prompt (MSVC and
Windows SDK) and an authorized idle machine. No listener, external
service or firewall change is needed for the current lifecycle checks. Keep the local build directory
trusted. Review and verify the native runtime before executing anything.

1. Create `relay\dist\containment` in the repository. Extract the
   [b13077 Windows CPU x64 archive](https://github.com/ggml-org/llama.cpp/releases/download/b13077/llama-b13077-bin-win-cpu-x64.zip)
   into its `cpu` subdirectory with the executables directly inside.
   Verify the zip with `Get-FileHash` before extraction. The tested SHA-256 was
   `19dacdc381efc6791e5100e12ffa7708591a4c2ef22fac3149d135e0e036df26`.
2. Select an existing trusted Mistral Nemo GGUF. The test used the local
   Ollama `mistral-nemo:latest` model layer with the exact digest in the
   report. No Ollama server is involved. Allow about 8 GB for a temporary
   copy. Set `GGUF` to the trusted local file.

## Historical CLI evidence (not the current launcher)

The retired validator created a unique AppContainer profile and staged copies of the
runtime, weights and policy with read/execute access for that SID. It grants
no access to original weights or other user directories. Host-only synthetic
files and a random Credential Manager entry serve as controls. Cleanup removes
the temporary credential, staged files and profile. An interrupted validator
can leave disposable state behind. Check for the specific run's
`Charis.Test.<uuid>` identity and `charis-probe-` directory after an interruption.

That native launcher applied a capability-free AppContainer, explicit
handle list and one-process kill-on-close job at process creation. The job
handle stays with the launcher. The engine gets NUL input, two private
output pipes and an allowlist of Windows directory variables. Cancellation
or loss of the control pipe terminates the owned job. Forced launcher death
closes the job handle. Each lifecycle test waits for a generated digit,
checks the engine is still running and observes its process handle signal.

The adversarial executable and CPU completion used the same launch policy.
The unconfined control opened the disposable database, canary, synthetic
credential, policy and model with the requested rights. Confined opens
returned access denied. Child creation failed with quota error 1816.
The control saw the synthetic environment value and inheritable handles.
The confined probe saw neither. The Mac endpoint was reachable before and
after the confined attempt, which returned WSAEACCES. Loopback timed out
with WSAETIMEDOUT. The same listening socket accepted both controls and
observed no intervening connection. A timeout alone is inconclusive.

An initial Ministral 3 layer failed to load (531 tensors expected, 309
found). It provided no lifecycle evidence. The final run with Mistral Nemo
matched the requested number sequence, stopped the engine 0.718 seconds
after cancellation and observed exit 0.703 seconds after killing the launcher.
The launch fingerprint covers the sorted runtime file hashes, policy and
validator hash. The worker binary contains the fixed arguments and prompt.
Rebuilding can change the binary digest.

## Limits

This is a point-in-time diagnostic on one Windows build. It tests selected
host files, one credential, specific inherited handles and TCP destinations.
It does not establish denial of all files accessible to AppContainers, other
credential stores, all network protocols, GPU isolation or inference quality.
It does not defend against an administrator or same-user tampering with
staged files or unsigned reports. Production integration still needs trusted
per-dispatch verification of the actual runtime and policy, private IPC,
owner disclosure approval, cancellation and late-result rejection in Relay,
and fresh tests of that integrated path. Keep private eligibility false.

## Managed CPU adapter

[Historical adapter evidence](evidence/2026-12-08-windows-contained-adapter.json)
covers real generation and interruption **before** the engine and launcher
hardening. Neither recorded fingerprint validates the current implementation.
The HTTP provider retains its resident-model requirement. This adapter
advertises `loaded=false` and `ready=true` for an available cold start. In
Relay protocol 5 its `roles` are `answer` and `reviewer`, never structured
`main` (including synthesis). Select a different main before enabling review.
None of these claims grants authority to handle private data.

Use the same b13077 CPU archive and Mistral Nemo layer described above.
From the matching llama.cpp b13077 source,
copy include/llama.h and ggml/include/{ggml,ggml-alloc,ggml-backend,
ggml-cpu,ggml-opt,gguf}.h into relay/dist/containment. Use the x64 developer
prompt and set `GGUF` as above. Use a fresh report path.

```bat
scripts\build-windows-worker.cmd
python scripts\build-relay.py
python -m unittest tests.test_windows_contained_provider tests.test_windows_containment
python scripts\validate-windows-containment.py --adapter --model "%GGUF%" --report relay\dist\containment\adapter.json
```

Without a peer, the validator runs three lifecycle checks and returns 2
because the ten denial checks are unverified. To run all thirteen, arrange a
temporary TCP listener on another authorized LAN host. It should accept and
close connections without exchanging data. Set `PEER` to its private IPv4
address and port, separated by a colon. Build the diagnostic separately in
the trusted build directory. The unconfined control runs that binary as you.

```bat
cl /nologo /std:c++17 /W4 /WX /O2 /MT /EHsc tests\fixtures\windows_denial_engine.cpp /Fo:relay\dist\containment\denial.obj /Fe:relay\dist\containment\denial.exe /link /DEPENDENTLOADFLAG:0x800
python scripts\validate-windows-containment.py --adapter --model "%GGUF%" --peer "%PEER%" --report relay\dist\containment\denials.json
```

Exit 0 requires all checks to pass. A failed check returns 1 and inconclusive
evidence returns 2. Treat setup or cleanup errors as failed runs. Never reuse
a report path. The diagnostic is excluded from the packaged Relay, and the
production engine and launcher accept no diagnostic switch.

Use a fresh owner-only state directory, trusted matching Core and a private
invitation via stdin as in [Windows pairing](WINDOWS-RELAY.md). Supply
the verified Core IP, endpoint and paths locally. In PowerShell, for example,

```powershell
Get-Content -Raw -LiteralPath $invitePath | python scripts/windows-relay.py --state-dir $state join --core $coreIp --label WinCPU --endpoint $endpoint --model mistral-nemo:contained-cpu
python scripts/windows-relay.py --state-dir $state serve --runtime relay/dist/containment --gguf $gguf
```

Independently compare fingerprints and approve the device at Core. Use
[Development chat](INTERACTIVE-MVP.md) for non-sensitive interactive testing.
For bundled qualification tasks, follow the [Core pin and disclosure steps](REMOTE-DISCLOSURE.md) for each attempt. Stop with Ctrl+C. Supervisors may use `--stop-on-eof` and close the
dedicated stdin pipe for graceful teardown. Revoke at Core and disconnect
locally when retiring the pairing. An ungraceful Relay exit can leave a
disposable profile and staged model copy. The native launcher loses its
control pipe on Relay death, and launcher death closes the one-process job.

At startup the adapter stages a fixed file set on a local disk with protected
owner ACLs at creation. It seals both the directory and individual files
read/execute-only. Each request gets a new capability-free AppContainer SID
with read/execute access; its grant is removed and profile deleted on exit.
The paired digest covers the staged files, policy, adapter and ACL helper
source, OS build and revision, and a hash of the six selected
environment values. It also covers the Relay archive, Python executable
and Python DLL. It excludes system DLL bytes, the Python standard library
and Core. Inventory checks metadata. Relay holds all staged
files open without write/delete sharing for the managed session, including
the wait between verification and delivery. It rehashes them before returning
the protocol 5 receipt and again before launch. The launcher uses the same
environment snapshot whose hash passed that final check. Windows hosts reporting
`PF_AVX2_INSTRUCTIONS_AVAILABLE` use the archive's `ggml-cpu-haswell.dll`.
Other hosts use `ggml-cpu-x64.dll`. The policy and manifest bind exactly
one of these files. The engine checks the same feature, requires a positive
backend score for the AVX2 variant and loads fixed libraries by absolute
filename with System32-only dependency resolution. It does not enumerate
plugins or retry with a different backend. Changing
the bound runtime requires fresh validation and pairing. No model-selected
path, switch, HTTP fallback or automatic download exists.

Engine input is a little-endian 32-bit length and up to 64 KiB of UTF-8 on
a private pipe; the engine is running before the launcher forwards the
frame. Only the literal outer instruction delimiters enable special-token
parsing. All task and reviewer text is tokenized as ordinary content; this
is not a guarantee against semantic prompt injection. The context is 8192
tokens with 512 reserved for generation.
Only explicit end-of-generation produces success. Error 7 signals truncation.
Relay drains and discards diagnostics, checks the 64 KiB output envelope and
streams only ordinary text. Structured reviewer requests must return a single
answer with the original excerpt reference. Parent delegation and synthesis
are left to Core's main provider. A cancelled request cannot commit its
partial text. The local journal stores only attempt IDs and states.

The one-process kill-on-close job limits total committed memory to 12 GiB
and user-mode CPU time to 360 seconds; it applies the build SDK's full set
of basic UI restrictions and dies on unhandled exceptions. Launcher and
engine suppress WER UI and heap collection for their processes. This does
not override administrator dump policy or prove no dump can be written.

This local pairing pin is an operator choice. The digest is unsigned and
does not attest the host to Core. Protocol 5 exercises one-use disclosure
grants on synthetic tasks only. Keep private use disabled.

### Disposable loopback validation

After building the archive, run the Windows smoke script with the locally
validated endpoint. This uses a real TLS Mesh and packaged Relay with a
disposable Core store. It needs no Mac host or externally shared invite.
Run one model exercise at a time so that simultaneous CPU inference does
not consume the 90-second request budget. If multiple OpenSSL installations
are available, set `CHARIS_OPENSSL` to the absolute path of a trusted
`openssl.exe` for this shell. The smoke runner uses the real Core command
handlers in process, an in-memory Core key vault and Windows Credential
Manager for the packaged Relay. It compares each preview with the bundled
fixture before approving, checks replay denial and tests cancellation,
reconnection, reviewer isolation and revocation.

```powershell
python scripts/smoke-windows-relay.py --contained $endpoint --model mistral-nemo:contained-cpu --gguf $gguf
```

### Windows denial results on 8 December 2026

The [second diagnostic run](evidence/2026-12-08-containment/windows-denials.json)
passed all ten denial checks and three lifecycle checks. The production
launcher started a [test engine](../tests/fixtures/windows_denial_engine.cpp)
in a separate staging directory. Its hash replaces only the engine entry
for this attempt. The inference run used the production engine. Both used
the same worker, DLL files, policy and Mistral Nemo weights. The report
omits the environment hash and includes the separately built Relay hash.

The unconfined engine opened both host fixtures and the synthetic credential,
obtained write handles to the policy and model before sealing, spawned a
no-op child and observed the environment marker and both sentinel handles.
The confined diagnostic saw none of those resources or rights. The Mac
listener accepted two controls per run, with no extra connection. The worker
returned WSAEACCES. A loopback timeout counted only because the same live
listener accepted both controls and no intermediate connection.

The diagnostic does not load llama.cpp or exercise every network route,
credential store or inherited object. The database is a disposable canary.
The launcher tests cannot establish host integrity. Core also requires
[owner trust](RELAY-HOST-TRUST.md), a role pin and a one-use disclosure.
Private sessions remain disabled pending independent reviews and evidence
binding at Core.

On Core and Relay revision `c7f9e30` with these diagnostic changes, the
Windows x64 MSVC suite ran 306 tests, with 241 passes and 65 skips including
Mac, POSIX and elevated ownership coverage. All 14 packaged Python modules
matched the checkout. The disposable TLS loopback run rejected a wrong
certificate and a wrong runtime pin, checked the host decision in the
disclosure scope, matched the streamed answer and rejected repeat approval.
Cancellation, reconnect, a scoped reviewer with no provisional output and
revocation passed. Only the network controls used the Mac LAN listener.
No private material or GPU workload was exercised.
After the test and documentation follow-up at `a7e9099`, the disclosure,
Windows containment and adapter suites ran 55 tests with 54 passes and
one skip. Cleanup checks found no diagnostic credential, disposable
profile, staged run directory, worker or engine remaining.

### Protocol 5 results on 8 December 2026

At `eafb979`, Windows build 10.0.26300.10075, Python 3.12.11 and an
AMD Ryzen 9 7900X ran the [native lifecycle checks](evidence/2026-12-08-containment/windows-protocol5.json)
with the b13077 AVX2 DLL and Mistral Nemo. The worker returned `42` with
matching stream and end-of-generation. After the first generated digit,
cancellation stopped the engine in 1.172 seconds and killing the launcher
stopped it in 0.843 seconds. That run left ten denial controls unverified. The
report omits the environment hash and cannot authorize a deployment.

The packaged Windows loopback run rejected an incorrect certificate and a
wrong runtime pin. The latter left no queue item, turn or request. The valid
run returned the marker, rejected repeat approval, cancelled an active
stream and reconnected with a fresh peer. A separately approved reviewer
completed without streaming its operation. Core revoked the device and
the packaged Relay disconnected. All 14 packaged Python modules matched
their checkout bytes. The seven staged executable and library digests
matched the native report.

The Windows journal recorded seven distinct terminal attempt IDs for the
Mac LAN exercise, including a separate reviewer run. The earlier baseline
journal had five. These counts include interrupted attempts. They do not
establish successful delivery. Both Relay supervisors exited cleanly.
Windows verified removal of the two disposable credentials and found no
remaining staged runtime, test profile, worker or engine. The local
invitation key and journals were removed.

On `903200e` (test-only changes after `eafb979`), Windows ran
`python -m unittest discover -s tests -v` from an x64 MSVC shell with
`CHARIS_OPENSSL` and `CHARIS_GITLEAKS` set. Of 288 tests, 223 passed and
65 skipped, including POSIX owner sockets, native Mac checks and a Windows
ownership check requiring an elevated token. Earlier discovery exposed
environment mocks that removed empty Git configuration values in Windows
child processes. Isolated mocks fixed the two validation failures. The
Release WPF build, headless Windows contracts and packaged HTTP fixture
smoke passed. No interactive desktop approval flow was tested.

Earlier baseline x64 reviewer attempts exceeded 90 seconds, including an
isolated retry. The new build both selected the pinned AVX2 library and
asked for a review of at most 40 words. The exercise cannot attribute the
improvement to either change alone. The job limits, request deadline and
output validation stayed in force. The non-AVX2 path on this revision,
GPU execution and unrestricted owner material were not exercised.

### Historical comparison

The historical protocol 3 Windows run rejected a mismatched certificate pin, paired with the
correct one, reported 8192 tokens with cold-start readiness and returned
the exact synthetic answer 42 with matching streamed text. The peer
cancelled a second request during generation. After reconnect, the worker
returned a structured review with its exact excerpt reference and zero
provisional JSON chunks. Revocation and credential removal passed.
This tests the review contract, without scoring the review's substance.

On a disposable paired Core, `scripts/validate-contained-remote.py` also checks
the current role advertisement and both rejected structured-main placements
before running a scripted parent with the remote reviewer. The runner sends
bundled input only and revokes the selected device. The protocol 3 evidence
above does not verify these protocol 5 checks on hardware.

## Windows isolation work notes

SEC-002, SEC-003, SEC-006, RES-003. Keep the Relay and engine interfaces unchanged.
Use the production launcher with a separately identified diagnostic engine,
a disposable protected directory, synthetic database and credential, and the
same model, policy, ACLs, locks and per-request profile. Compare successful
unconfined controls against confined access, including sentinel handles and
environment, child creation and TCP. Require an operator-selected LAN peer.
Bound child lifetime, keep control stdin open, reject malformed or incomplete
observations, clean up on failure and retain synthetic-only admission.
Test missing controls, unexpected successes, timeouts, cleanup and the real
Windows lifecycle. Host trust and one-use authorization remain separate Core
checks under SEC-001. Independent combined reviews remain outstanding.
