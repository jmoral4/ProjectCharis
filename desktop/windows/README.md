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
3. Close the window. Core finishes admitted work and exits. Reopen to
   inspect saved conversations. If the previous Core still owns the store,
   wait for its queue to finish and relaunch.

## State and scope

The app starts one local Core child over inherited standard input/output.
It opens no listening port. Core alone owns SQLite. The default directory
is `%LOCALAPPDATA%\Charis\Desktop`. Set `CHARIS_DESKTOP_STATE` to a new,
private directory outside the checkout for an isolated run. Existing
directories and files must pass Windows owner and ACL checks.

The optional loopback adapter uses the Core [providers.json format](../../docs/DESKTOP-DEVELOPMENT.md).
Create the file inside the private state folder after first launch and
restart. Only bundled example prompts and follow-ups are available for
model inference. Ordinary typed chats use scripted providers. This build
does not connect to the Mac service or expose pairing and reviewer controls.
The macOS service and its Unix socket remain separate.

## Verification

After a Debug build, run these from the repository root in a logged-in
Windows session. The smoke test launches only its own app with a disposable
store and exercises native controls, queued work, restart and history.

```powershell
python -m unittest tests.test_windows_desktop tests.test_provider tests.test_provider_cancellation
powershell.exe -NoProfile -File desktop/windows/smoke.ps1
```
