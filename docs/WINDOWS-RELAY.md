# Windows Relay

Keep Core on the Mac. Run the Windows commands from the repository root in
PowerShell with Python 3.11 or newer, SQLite 3.37 or newer and OpenSSL.
The launcher and packaged Relay use the same Windows certificate-tool selection.
The default HTTP path starts no model server and requires resident weights.
The [opt-in CPU adapter](WINDOWS-CONTAINMENT.md#managed-cpu-adapter)
starts one confined worker per synthetic request. Neither changes firewall rules.

## Select OpenSSL

With one standard installation under machine Program Files (including x86),
Charis can use `Git\usr\bin\openssl.exe`, `OpenSSL-Win64\bin\openssl.exe` or
`OpenSSL-Win32\bin\openssl.exe`. If multiple installations match, or yours is
elsewhere, select one explicitly **before** starting Desktop or the Relay:

```powershell
# Example for Git for Windows. Substitute the absolute path you have verified.
$env:CHARIS_OPENSSL = 'C:\Program Files\Git\usr\bin\openssl.exe'
& $env:CHARIS_OPENSSL version
```

Use the actual executable on a local fixed drive, in an install tree only
trusted accounts can modify. Linked folders, executable aliases, relative
paths and network paths are not supported. An invalid explicit setting fails
closed; neither the current directory nor PATH is searched. For launches
outside this shell, save the verified value as a user environment variable and
restart from a fresh sign-in session.

## Check the local machine

Use a dedicated loopback-only Ollama instance with an already loaded model.
Replace the sample port and exact model tag with yours. Verify the listening
address and owning process before use. A successful loopback request alone
cannot establish that the server is inaccessible from the LAN.

```powershell
Get-NetTCPConnection -State Listen -LocalPort 11435
python scripts/windows-relay.py check --provider-only --port 11435 --model hermes3:8b
```

The check reads the loaded inventory at `/api/ps`. It rejects redirects,
oversize responses and mismatched tags. Provider-only mode reports a null
agent hash. This check applies only to the HTTP path.

## Build and pair

Upgrade both Core and Relay to Relay protocol 5. Earlier versions, including 4,
are rejected before dispatch. Existing pairing files do not need to be recreated
solely for the protocol update.
Build and check the actual package.

```powershell
python scripts/build-relay.py
python scripts/windows-relay.py check --port 11435 --model hermes3:8b
```

Record the printed SHA-256 with the source revision. The check reads package
bytes without importing or executing them. A digest alone does not establish
trust or prove connectivity.
For a separately transferred trusted package, pass `--agent PATH` before
each action and compare its hash with the Mac's before executing it.
The current Windows wrapper also requires the entire archive to match
the deterministic build from its trusted checkout before join, status,
serve or disconnect. Use matching source bytes, including line endings.
Keep a matching trusted checkout and package available for disconnect
when upgrading. See [packaged evidence binding](WINDOWS-RELAY-EVIDENCE.md).

Have the Mac owner enable the Relay listener on the intended private interface
and issue a fresh invitation. Transfer it privately outside the repository.
Compare the Core fingerprint independently. Keep the invitation out of chat,
shell arguments and logs. Set `$invitePath` to the private file path and
`$coreIp` to the Mac's verified address.

```powershell
Get-Content -Raw -LiteralPath $invitePath | python scripts/windows-relay.py join --core $coreIp --label "RTX desktop" --endpoint http://127.0.0.1:11435/v1 --model hermes3:8b
python scripts/windows-relay.py status
```

Compare the device fingerprint at both ends before approving it on the Mac.
Then run `python scripts/windows-relay.py serve` in the foreground. Verify
approval, inventory and a synthetic assignment from Core. Keep private data
disabled until the containment checks pass. Stop with Ctrl+C. To retire the
pairing, revoke it on Core and run `python scripts/windows-relay.py disconnect`
locally. If using a custom state directory, supply the same `--state-dir PATH`
before each action.

## Reproduce the Windows checks

```powershell
python -B -m unittest tests.test_windows_launcher tests.test_windows_relay_state tests.test_provider tests.test_provider_cancellation tests.test_relay_packaging -v
# The packaging test rebuilds the archive. Record its hash after that step.
# First run with the model absent from the loaded inventory.
python scripts/smoke-windows-relay.py --port 11435 --model hermes3:8b
# Load the model separately on the dedicated engine, then run the bundled fixture.
python scripts/smoke-windows-relay.py --port 11435 --model hermes3:8b --loaded
```

The smoke script runs a disposable Mesh listener on 127.0.0.1 with an in-memory
database, simulated scheduling and ephemeral server keys. It copies the built
agent outside the checkout, uses Windows Credential Manager for the client key
and removes the pairing on exit. Expect one deliberate pin failure and a
possible disconnect message on revocation. An unavailable engine can also
report unloaded, so verify the server separately before the absent-model run.

## RTX desktop evidence, 8 December 2026

Windows x64 build 26300, RTX 4090 (24,564 MiB, driver 621.14, 21,751 MiB
free after unload), Python 3.12.11, SQLite 3.49.1, Git for Windows OpenSSL
3.5.9 and Ollama 0.24.0 on 127.0.0.1 port 11435. Relay modules from
`0ba0238`, final tested archive SHA-256
`700397bfab9d4f07bab0802844118853ddf058b09e9afdc33c915ad7f2e2acaf`.
The historical builder included variable archive timestamps.

All 12 focused tests passed. Windows enforced exclusive locking, rejected
hardlinks and rejected an extra Everyone read grant on a disposable probe.
The packaged agent rejected a bad pin, joined through stdin, persisted its
credential across processes and reported unloaded and loaded inventory over
mutual TLS. The final run used `hermes3:8b` Q4_0, digest
`4f6b83f30b62bc3d0cf9be09266db222805ee815c8fd7d8b38f863f655be78b7`,
32,768 context tokens. All 140 ordered chunks matched the validated answer
for the bundled storage question. Revocation disconnected the agent and local
disconnect removed its credential. The model was unloaded after testing.

Answer quality was not graded in this loopback run. See the
[remote checklist](REMOTE-SMOKE-CHECKLIST.md) for remaining acceptance work.

## Windows cancellation during the Mac LAN test, 8 December 2026

On the same RTX desktop, a dedicated Ollama instance used the above model
with 8,192 context tokens and 6,018,820,096 bytes of reported VRAM. The Mac
ran Core and Qwen3 4B. The original package streamed 271 ordered chunks for
one assignment while another ran on the Mac. Its first review found the missing
expiry check, but cited incorrect lines and misclassified normal cache-miss
behavior. After an output-limit failure, explicit parent recovery cited the
accepted review without repeating the Windows call.

Skipping a subsequent review exposed a delay. Windows socket shutdown left a
silent HTTP read waiting for the 90-second timeout. Relay deliberately waits for
the worker before reconnecting. Two isolated tests reproduced the delay before
response headers and during a close-delimited stream. Windows plain HTTP reads
now check cancellation at most 200 ms apart and retain the original inactivity
deadline. This change does not affect the TLS link to Core or HTTPS providers.

| Windows packaged agent | Pre-dispatch inventory GET (ET) | First inventory GET after reconnect (ET) | Interval |
| --- | --- | --- | --- |
| Original package above | 13:34:42 | 13:36:17 | 95 s |
| Updated package | 13:38:58 | 13:39:03 | 5 s |

Times come from the dedicated Ollama HTTP log at one-second resolution.
They include Relay's five-second reconnect delay and do not measure when GPU
execution stopped. The updated package used the same device identity and
journal. Its SHA-256 was
`003eb09298a90526534219b4c1f719505afd90894cd6c640e4aad37e54fbab28`.
All 15 focused tests passed, including a quiet stream that resumes normally.
