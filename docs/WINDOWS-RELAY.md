# Windows RTX Relay

Keep Core on the Mac. Run the Windows commands from the repository root in
PowerShell with Python 3.11 or newer, SQLite 3.37 or newer and OpenSSL.
The launcher can find Git for Windows OpenSSL without changing the system PATH.
It starts no service and never loads a model or changes a firewall rule.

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
agent hash. It can run before the Mac's protocol 2 sources are available.

## Build and pair

Use a checkout containing the Mac's Relay protocol 2 implementation
(`0ba0238` or a compatible successor). Build and check the actual package.

```powershell
python scripts/build-relay.py
python scripts/windows-relay.py check --port 11435 --model hermes3:8b
```

Record the printed SHA-256 with the source revision. The check runs the
package's help command. It does not establish trust or prove connectivity.
For a separately transferred trusted package, pass `--agent PATH` before
each action and compare its hash with the Mac's before executing it.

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
python -B -m unittest tests.test_windows_launcher tests.test_windows_relay_state tests.test_provider tests.test_relay_packaging -v
# The packaging test rebuilds the archive. Record its hash after that step.
$env:Path = "C:\Program Files\Git\usr\bin;$env:Path"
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
Rebuilds can differ due to archive timestamps.

All 12 focused tests passed. Windows enforced exclusive locking, rejected
hardlinks and rejected an extra Everyone read grant on a disposable probe.
The packaged agent rejected a bad pin, joined through stdin, persisted its
credential across processes and reported unloaded and loaded inventory over
mutual TLS. The final run used `hermes3:8b` Q4_0, digest
`4f6b83f30b62bc3d0cf9be09266db222805ee815c8fd7d8b38f863f655be78b7`,
32,768 context tokens. All 140 ordered chunks matched the validated answer
for the bundled storage question. Revocation disconnected the agent and local
disconnect removed its credential. The model was unloaded after testing.

Answer quality was not graded. Physical Mac connectivity, owner verification,
full Core persistence, reviewer delegation, laptop behavior and private-data
containment remain open in the [remote checklist](REMOTE-SMOKE-CHECKLIST.md).
