# Windows CPU containment experiment

[Recorded diagnostic](evidence/2026-12-08-windows-containment.json) · 8 December 2026

**Synthetic only.** The production Windows Relay still uses the separately
managed loopback provider. No private dispatch path consumes this report.
Pairing, successful inference, or copying the JSON cannot grant access.
The experiment uses a fixed prompt and has no arbitrary prompt option.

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
