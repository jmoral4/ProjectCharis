# Charis Desktop for Windows

This development build uses WPF and .NET 10. Install the .NET 10 SDK and
Python 3.11+ with SQLite 3.37+ on Windows. Check that `python.exe` on PATH
starts Python. Run these commands from the repository root in PowerShell.

```powershell
dotnet build desktop/windows/Charis.csproj
.\desktop\windows\bin\Debug\net10.0-windows\Charis.exe
```

Keep the output folder together. The build copies the Python Core package
beside the executable. Rebuild after editing Core. No WSL, browser runtime,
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
and restart after stopping any listener. The endpoint stays on this computer.

Choose the model and device in the composer. Local HTTP and Relay inference
accept only bundled examples until containment is verified. A model appearing
in inventory does not guarantee that its weights are resident. To change
placement, select another eligible provider while a conversation is idle.

For a review, choose **Try bundled examples** with a scripted provider or
select an inference provider. Choose **Delegated cache review**, then
**Set up first**. Open **Reviewer**, inspect the grant, choose a reviewer,
save and click **Run**. Matching proposals use the existing grant. Changed
criteria require approval. The review panel also supports inspecting the
child transcript, reassignment, skipping, retrying and queue recovery.

## Relay devices

1. Install OpenSSL on PATH or Git for Windows in Program Files. In **Relay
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
commands stay on the private pipe. Core alone owns SQLite. The default directory
is `%LOCALAPPDATA%\Charis\Desktop`. Set `CHARIS_DESKTOP_STATE` to a new,
private directory outside the checkout for an isolated run. Existing
directories and files must pass Windows owner and ACL checks.

**Connection settings** selects a local state folder. The current user's
registry stores the folder preference unless the environment override is set.
Switching state clears the view and drafts. The Windows host owns its own
sessions and does not attach to the macOS Unix owner socket.

## Verification

After a Debug build, run these from the repository root in a logged-in
Windows session. The smoke test launches only its own app with a disposable
store and exercises native controls, queued work, restart and history.

```powershell
python -m unittest tests.test_windows_desktop tests.test_windows_relay_state tests.test_provider tests.test_provider_cancellation tests.test_windows_launcher
powershell.exe -NoProfile -File desktop/windows/smoke.ps1
```

With an idle, already loaded Ollama model, the following opt-in check runs
real inference through the Windows Core child directly and via a separate
loopback TLS Relay. It compares streamed and saved answers, checks device
identity and revocation, and removes the temporary credentials and state.

```powershell
python scripts/verify-windows-desktop.py --endpoint http://127.0.0.1:11434/v1 --model mistral-nemo:latest --confirm-idle
```

To exercise the native model picker and chat window against that same
running engine, use the separate live UI check. Both checks send only the
bundled storage example. Leave the test window alone while it runs.

```powershell
powershell.exe -NoProfile -File desktop/windows/smoke.ps1 -Endpoint http://127.0.0.1:11434/v1 -Model mistral-nemo:latest -ConfirmIdle
```

### Windows validation on 8 December 2026

The WPF build at `5954a86` passed the scripted chat, active reattachment,
restart and delegated review UI checks. A separate live run selected
`mistral-nemo:latest` through WPF on Ollama 0.24.0 and displayed an accepted
374-character answer. The Core integration run compared 376 direct chunks
and 14 Relay chunks against the corresponding committed answers. The
separate loopback Relay was paired, approved, used and revoked. The verifier
removed the disposable keys. These are transport and persistence checks.
They do not evaluate response quality or demonstrate a second physical host.

The temporary test engine has been stopped. No server is bundled with Desktop.
