# Windows CPU containment experiment

[Recorded diagnostic](evidence/2026-12-08-windows-containment.json) · 8 December 2026

**Synthetic only.** The default Windows Relay uses the separately managed
loopback provider. No private dispatch path consumes this report.
Pairing, successful inference, or copying the JSON cannot grant access.
The original CLI experiment below uses a fixed prompt. The separate
[protocol 3 CPU adapter](#protocol-3-cpu-adapter) accepts bounded synthetic
tasks and reviewer requests from a paired Core.

## Reproduce on Windows x64

Use Python 3.11+, an x64 Visual Studio developer command prompt (MSVC and
Windows SDK), an authorized idle machine, and a controlled second LAN host
accepting connections from this machine for the entire run. No external
service or firewall changes are needed. Keep the local build directory
trusted. Review and verify the native runtime before executing anything.

1. Create `relay\dist\containment` in the repository. Extract the
   [b13077 Windows CPU x64 archive](https://github.com/ggml-org/llama.cpp/releases/download/b13077/llama-b13077-bin-win-cpu-x64.zip)
   into its `cpu` subdirectory with the executables directly inside.
   Verify the zip with `Get-FileHash` before extraction. The tested SHA-256 was
   `19dacdc381efc6791e5100e12ffa7708591a4c2ef22fac3149d135e0e036df26`.
2. Select an existing trusted Mistral Nemo GGUF. The test used the local
   Ollama `mistral-nemo:latest` model layer with the exact digest in the
   report. No Ollama server is involved. Allow about 8 GB for a temporary
   copy. Supply an operator-controlled RFC 1918 TCP endpoint below.
3. From the repository root in the developer prompt, run

```bat
cl /nologo /std:c++17 /W4 /O2 /MT /EHsc windows\worker.cpp /Fo:relay\dist\containment\worker.obj /Fe:relay\dist\containment\worker.exe
python scripts\validate-windows-containment.py --model "%GGUF%" --lan-ip "%LAN_IP%" --lan-port "%LAN_PORT%" --report relay\dist\containment\run.json
python -m unittest discover -s tests -p test_windows_containment.py
```

Use a fresh output path. Setup or cleanup errors may abort without a report.
Any nonzero exit, missing or stale evidence, failed control, or change to
the bound configuration disqualifies the run. The operator owns updates and
must verify a new runtime archive and repeat the probes after changes.

## What ran

The validator creates a unique AppContainer profile and stages copies of the
runtime, weights and policy with read/execute access for that SID. It grants
no access to original weights or other user directories. Host-only synthetic
files and a random Credential Manager entry serve as controls. Cleanup removes
the temporary credential, staged files and profile. An interrupted validator
can leave disposable state behind. Check for the specific run's
`Charis.Test.<uuid>` identity and `charis-probe-` directory after an interruption.

The native launcher applies a capability-free AppContainer, explicit
handle list and one-process kill-on-close job at process creation. The job
handle stays with the launcher. The engine gets NUL input, two private
output pipes and an allowlist of Windows directory variables. Cancellation
or loss of the control pipe terminates the owned job. Forced launcher death
closes the job handle. Each lifecycle test waits for a generated digit,
checks the engine is still running and observes its process handle signal.

The adversarial executable and CPU completion use the same launch policy.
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

## Protocol 3 CPU adapter

[Adapter evidence](evidence/2026-12-08-windows-contained-adapter.json) covers
the direct llama.cpp engine, including real generation and interruption.
It supersedes the original CLI experiment for this opt-in path only.
The HTTP provider retains its resident-model requirement. This adapter
advertises `loaded=false` and `ready=true` for an available cold start.
Neither flag grants authority to handle private data.

The [first report from the pairing-pin change](evidence/2026-12-08-containment/windows-before-handle-check.json)
failed the descriptor probe. The validator exited 1 and emitted no endpoint.
The old check combined standard stream types and numeric handle slots sampled
after child initialization. It could not distinguish slot reuse from a leak.
The exact cause of that observation is unknown.

The diagnostic launcher now confirms both inheritable sentinels in the parent,
starts the probe suspended, and checks the database and socket slots in the
child with `DuplicateHandle`. Only two invalid handles permit resume. Any
occupied slot or inspection error aborts validation. The child checks its
standard streams separately. Ordinary inference starts normally. A disposable
fault build that added both synthetic handles to the inheritance list exited
125 before resume. The normal build passed the same local check.

Use the same b13077 CPU archive and Mistral Nemo layer described above.
Build worker.exe as above. From the matching llama.cpp b13077 source,
copy include/llama.h and ggml/include/{ggml,ggml-alloc,ggml-backend,
ggml-cpu,ggml-opt,gguf}.h into relay/dist/containment. Use the x64 developer
prompt and set GGUF, LAN_IP and LAN_PORT as above.

```bat
cl /nologo /std:c++17 /W3 /O2 /MT /EHsc /Irelay\dist\containment windows\engine.cpp /Fo:relay\dist\containment\engine.obj /Fe:relay\dist\containment\engine.exe
python scripts\validate-windows-containment.py --adapter --model "%GGUF%" --lan-ip "%LAN_IP%" --lan-port "%LAN_PORT%" --report relay\dist\containment\adapter.json
python scripts\build-relay.py
```

Review the new report and require a zero validator exit. Use its printed
`windows-contained:<launch_sha256>:<report_sha256>` as the local pairing endpoint.
The second digest covers the exact report bytes, including whitespace. Keep
the file in a trusted local directory. Older single-digest pairings must be
retired and paired again after validation. The original recorded report
documents an earlier adapter and cannot authorize this build.
Use a fresh owner-only state directory, trusted matching Core and a private
invitation via stdin as in [Windows pairing](WINDOWS-RELAY.md). Supply
the verified Core IP, endpoint and paths locally. In PowerShell, for example,

```powershell
Get-Content -Raw -LiteralPath $invitePath | python scripts/windows-relay.py --state-dir $state join --core $coreIp --label WinCPU --endpoint $endpoint --model mistral-nemo:contained-cpu
python scripts/windows-relay.py --state-dir $state serve --runtime relay/dist/containment --gguf $gguf --report relay/dist/containment/adapter.json
```

Independently compare fingerprints, approve at Core, and use bundled synthetic
tasks only. Stop with Ctrl+C. Supervisors may use `--stop-on-eof` and close the
dedicated stdin pipe for graceful teardown. Revoke at Core and disconnect
locally when retiring the pairing. An ungraceful Relay exit can leave a
disposable profile and staged model copy. The native launcher loses its
control pipe on Relay death, and launcher death closes the one-process job.

At startup the adapter creates a fresh AppContainer and stages the model,
native binaries, policy and CPU libraries. The paired digest covers these,
the adapter source, OS build and revision, and a hash of the six selected
environment values. It excludes system DLL bytes, the surrounding Python
interpreter and Core. Inventory checks metadata. Each request rehashes
staged files with write/delete sharing denied through inference. Changing
the bound runtime requires fresh validation and pairing. No model-selected
path, switch, HTTP fallback or automatic download exists.

Engine input is a little-endian 32-bit length and up to 64 KiB of UTF-8 on
a private pipe. The context is 8192 tokens with 512 reserved for generation.
Only explicit end-of-generation produces success. Error 7 signals truncation.
Relay drains and discards diagnostics, checks the 64 KiB output envelope and
streams only ordinary text. Structured reviewer requests must return a single
answer with the original excerpt reference. Parent delegation and synthesis
are left to Core's main provider. A cancelled request cannot commit its
partial text. The local journal stores only attempt IDs and states.

### Evidence lifetime and Core contract

The experimental Relay accepts a UTC completion time less than 24 hours old
and rejects future timestamps. It requires all 13 adapter probes to pass.
It checks the report before staging, during inventory, after hashing the
locked runtime, before writing the prompt and before returning a final answer.
Removal or expiry can suppress a result after provisional chunks have streamed.
Revalidate and re-pair to renew the report. The validator alone uses the
single-digest diagnostic path to create evidence. Relay rejects that path.

These checks protect an operator's local selection. The report is unsigned,
its validator hash is recorded for review, and local clock and operator
integrity are assumed. Protocol 3 carries neither the pins nor a private
authorization. **Core must keep remote private dispatch disabled.** Relay
receives a payload before it can reject a launch and cannot determine from
the payload whether Core was authorized to disclose it.

For future integration, Core must independently trust and persist a binding
to the approved device and certificate, exact model, launch and report digests,
and evidence expiry. Check it against the authenticated connection and a
fresh runtime proof before sending any private bytes. Require a separate
owner grant covering the session, role, destination and exact outgoing
material. Recheck queued work and retries. Reject changed bindings, revoked
grants and stale attempts, including late results. Never derive this decision
from inventory, a Relay-supplied report or a successful synthetic answer.

### Disposable loopback validation

After building the archive, run the Windows smoke script with the locally
validated endpoint. This uses a real TLS Mesh and packaged Relay with an
in-memory test scheduler. It needs no Mac host or externally shared invite.

```powershell
python scripts/smoke-windows-relay.py --contained $endpoint --model mistral-nemo:contained-cpu --gguf $gguf --report relay/dist/containment/adapter.json
```

The [8 December rerun](evidence/2026-12-08-containment/windows-pinned-adapter.json)
passed all 13 probes. The Mac listener observed exactly the two expected
control connections and closed. The packaged Relay rejected missing and
byte-altered reports before connecting. The disposable loopback run
rejected a mismatched certificate pin, paired with the
correct one, reported 8192 tokens with cold-start readiness and returned
the exact synthetic answer 42 with matching streamed text. The peer
cancelled a second request during generation. After reconnect, the worker
returned a structured review with its exact excerpt reference and zero
provisional JSON chunks. Revocation and credential removal passed.
This tests the review contract, without scoring the review's substance.
