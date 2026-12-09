# Charis Desktop for Windows

This development build uses WPF and .NET 10. Install the .NET 10 SDK and
Python 3.11+ with SQLite 3.37+. Tell Desktop exactly which interpreter to
trust. For example, for a per-user python.org 3.12 install, run the following
in PowerShell from the repository root (adjust the path for your install):

```powershell
$env:CHARIS_DESKTOP_PYTHON = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
& $env:CHARIS_DESKTOP_PYTHON -I -c "import sys, sqlite3; print(sys.version, sqlite3.sqlite_version)"
dotnet build .\desktop\windows\Charis.csproj
.\desktop\windows\bin\Debug\net10.0-windows\Charis.exe
```

Use the **real** installed `python.exe` on a local fixed drive, not a launcher,
Store alias, symlink, junction or command on PATH. Only select an installation
that you trust and that other untrusted accounts cannot modify. Desktop refuses
to start Core if the selection is missing or invalid; it never searches the
launch directory or PATH. To use the same path for future launches, run
`[Environment]::SetEnvironmentVariable('CHARIS_DESKTOP_PYTHON', $env:CHARIS_DESKTOP_PYTHON, 'User')`
and start Desktop in a fresh sign-in session.

**The app folder itself must be trusted.** Keep the entire build (including
`core_bootstrap.py` and `charis\`) in a location untrusted accounts cannot
modify or replace. Desktop uses isolated Python (`-I -S`): neither the launch
directory, `PYTHONPATH`, nor site packages select Core. Its bootstrap loads
only the bundled `charis` package by location without putting the app folder on
Python's standard-library search path. This does not protect an installation
whose app, bootstrap, bundled code, or interpreter can itself be replaced.
Rebuild after editing Core. No WSL, browser runtime,
Relay installation, model download or Python package installation is needed.

## Try two conversations

1. Send a message with Scripted A. Send a second message while the reply
   streams to queue it. Scripted providers return a fixed test answer.
2. Choose **New chat** and select Scripted B for independent execution.
   Select either chat in the sidebar to read its history. Drafts stay in
   memory while switching chats. Cancelling a chat ends it and its queue.
3. Close the window. Reopen while work is active to reattach. Core exits
   when idle unless the Relay listener is on. Reopen to inspect saved chats.

## Real inference and delegation

Select **Local inference** and enter the URL of an already running loopback
Chat Completions endpoint, such as `http://127.0.0.1:11434/v1`. Click
**Find models**, choose a model, then **Connect**. This creates a private
`providers.json` once. To change an existing configuration or add a credential,
follow the [provider file instructions](../../docs/DESKTOP-DEVELOPMENT.md#configuring-a-local-endpoint)
and restart after stopping any listener. A bearer key requires trusted HTTPS
valid for the loopback IP; plain HTTP must be credential-free.

Choose the model and device in the composer. Local HTTP and Relay inference
accept only bundled examples until containment is verified. **Find models**
lists catalog entries, not necessarily running models. Direct inference also
requires the exact name in Ollama's `/api/ps` before dispatch. `model_not_loaded`
means it was absent; `residency_unknown` means Core could not verify it. Neither
state sends a completion. To change placement, select another eligible provider
while a conversation is idle.

For a review, choose **Try bundled examples** with a scripted provider or
select an inference provider. Choose **Delegated cache review**, then
**Set up first**. Choose a main that supports **structured main**. A managed
Windows CPU Relay can answer ordinary chats or review, but cannot synthesize
a review. Open **Reviewer**, inspect the grant, choose a reviewer,
save and click **Run**. Matching proposals use the existing grant. Changed
criteria require approval. The review panel also supports inspecting the
child transcript, reassignment, skipping, retrying and queue recovery.
Review text and destination labels display Unicode control characters as
`⟦U+…⟧`; a literal `⟦` is doubled, and multiline text retains line feeds.
The grant and approval commands still use the original material and identifiers.
If a paused chat's provider stays offline, open **Review and queue** and use
**Withdraw follow-up** for each pending question. You can then change placement
and retry the turn. No withdrawn question is sent to the replacement provider.

## Relay devices

1. [Select a trusted Windows OpenSSL installation](../../docs/WINDOWS-RELAY.md#select-openssl).
   OpenSSL is needed for certificate setup, not for scripted chats. In **Relay
   devices**, start listening on loopback for this PC or explicitly select
   this PC's LAN IP. Keys are held by Windows Credential Manager.
2. Export a new invitation outside repositories on a local fixed drive.
   Transfer privately, use the [Relay join instructions](../../docs/RELAY-DEVELOPMENT.md#install-and-pair)
   within five minutes and delete both copies. Never paste it into chat.
3. Refresh devices. Enter the SHA-256 fingerprint reported independently by
   the joining Relay, approve it, and start the Relay's serve command.
   Select its model and device after it reports ready.
4. **Stop listening** disconnects clients. **Revoke** invalidates the pairing.
   Closing the window leaves an explicitly enabled listener running. Reopen
   the same state and stop listening to shut down. No firewall rules or
   automatic startup entries are installed.

## State and scope

The app starts one local Core child over inherited standard input/output.
Only the optional Mesh TLS service listens on a network port. Owner
commands stay on the private pipe. This child uses newline-delimited JSON,
not the Unix socket's length-prefixed `v` envelope. Desktop checks the child's
protocol, process and store identity with `ping` before sending an owner
command. An invalid, oversized or timed-out reply ends that channel; Desktop
does not reuse it or replay a command with an unknown outcome.
Core alone owns SQLite. The default directory
is `%LOCALAPPDATA%\Charis\Desktop`. Set `CHARIS_DESKTOP_STATE` to a new,
private directory outside the checkout for an isolated run. Existing
directories and files must pass Windows owner and ACL checks.

**Connection settings** selects a local state folder. The current user's
registry stores the folder preference unless the environment override is set.
All three paths (environment, preference and dialog) must name a folder on
a local fixed drive. Network shares, device paths and reparse points are
not accepted.
Switching state clears the view, all drafts (including New chat), and composer undo history.
Returning to a state does not restore its drafts. There is no Windows named-pipe
owner service: **the CLI cannot attach to a running Windows Desktop Core**.
Reopening the same state while work or a listener is active restores the
resident WPF window; it does not attach a second client to the child pipes.
The host and child exit after the hidden window observes no work or listener.

While connected, Desktop and its Core share a green **C** in the Windows
notification area. Check the hidden icons arrow if needed. Hover for status,
double-click to reopen, or right-click for **Open Charis** and **Quit Charis
Desktop and Core**. Quit stops the listener and pauses unfinished work.
Queued follow-ups may need an explicit retry. Close any open dialog first.
The separate [Relay](../../docs/RELAY-DEVELOPMENT.md) has its own Quit action.

## Verification

Run the headless C# state-path, private-channel and transcript contracts from
the repository root. They use in-memory streams and simulated filesystem
metadata, without contacting any external path or endpoint.

```powershell
dotnet run --project .\desktop\Tests\WindowsContracts\WindowsContracts.csproj --configuration Release
```

After a Debug build, run these from the repository root in a logged-in
Windows session. The smoke test launches only its own app with a disposable
store and exercises native controls, queued work, restart and history.

```powershell
& $env:CHARIS_DESKTOP_PYTHON -m unittest tests.test_windows_desktop tests.test_windows_relay_state tests.test_provider tests.test_provider_cancellation tests.test_windows_launcher tests.test_certificate_stdin
powershell.exe -NoProfile -File .\desktop\windows\smoke.ps1 -BoundariesOnly
powershell.exe -NoProfile -File .\desktop\windows\smoke.ps1
```

With an idle, already loaded Ollama model, the following opt-in check runs
real inference through the Windows Core child directly and via a separate
loopback TLS Relay. It compares streamed and saved answers, checks device
identity and revocation, and removes the temporary credentials and state.

```powershell
& $env:CHARIS_DESKTOP_PYTHON .\scripts\verify-windows-desktop.py --endpoint http://127.0.0.1:11434/v1 --model mistral-nemo:latest --confirm-idle
```

To exercise the native model picker and chat window against that same
running engine, use the separate live UI check. Both checks send only the
bundled storage example. Leave the test window alone while it runs.

```powershell
powershell.exe -NoProfile -File desktop/windows/smoke.ps1 -Endpoint http://127.0.0.1:11434/v1 -Model mistral-nemo:latest -ConfirmIdle
```

### Windows validation on 8 December 2026

This is historical evidence for `5954a86`, not verification of the current
checkout. That WPF build passed the scripted chat, active reattachment,
restart and delegated review UI checks. A separate live run selected
`mistral-nemo:latest` through WPF on Ollama 0.24.0 and displayed an accepted
374-character answer. The Core integration run compared 376 direct chunks
and 14 Relay chunks against the corresponding committed answers. The
separate loopback Relay was paired, approved, used and revoked. The verifier
removed the disposable keys. These are transport and persistence checks.
They do not evaluate response quality or demonstrate a second physical host.

The temporary test engine has been stopped. No server is bundled with Desktop.
