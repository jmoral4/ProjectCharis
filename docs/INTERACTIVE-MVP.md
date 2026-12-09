# Interactive model testing MVP

Use Charis Desktop to talk to the real model on your Windows machine.
Try a new prompt, interrupt a long answer and check what the next chat can
see. Start with invented data you would be comfortable showing to the host
operator. Keep credentials, private history, source files and personal data
out of these chats. The app cannot tell whether text you type is sensitive.

## Decision, 8 December 2026

This is the active development milestone. The [private release checklist](PRIVATE-RELAY-CHECKLIST.md)
tracks production hardening. A developer can exercise real inference before
that checklist is complete. Independent release reviews and the registry
still govern private use. Keep the deployed registry empty.

## Try it in the app

1. Run Mac Core with the [Relay listener](RELAY-DEVELOPMENT.md#install-and-pair)
   on your LAN interface. Use a separate test state directory. Start the
   [managed Windows CPU Relay](WINDOWS-CONTAINMENT.md) using the packaged
   runtime. Pair and approve that computer once. Keep the Windows certificate
   fingerprint and the 64 hex digits after `windows-contained:` handy.
2. [Build and open Mac Desktop](DESKTOP-DEVELOPMENT.md#build-and-open-desktop)
   against the same Core state directory. Choose **Development chat** in the
   sidebar and select the Windows computer. The menu appears when a managed
   `mistral-nemo:contained-cpu` Relay is ready for answers.
3. Paste the two values from the Windows machine, type an invented prompt
   and choose **Trust and start chat**. A useful first prompt is “Invent a
   planet named Lanora and give it two moons.” Ask which moon has ice.
   Each follow-up sends the opening prompt, your new text and the latest
   answer checkpoint. Core keeps the transcript locally.
4. Open another development chat. Desktop remembers the two values in
   memory for the device until you reconnect Desktop or change workspaces.
   Check them before starting. An ordinary chat or draft cannot be converted.
   The model cannot invoke tools or delegate work.

**No release entry, report upload or per-message approval is needed for this
workflow.** Each chat is authorized for the current authenticated connection.
Core still checks the destination and exact outgoing bytes, obtains a fresh
runtime receipt and consumes a separate attempt record. The packaged Relay
continues to verify the runtime and launch a contained worker.

## Break it on purpose

- Start a long count, cancel during streaming, then check that no late answer
  becomes the checkpoint. Cancelling an active inference can close the
  connection and end other development authorizations on that Relay.
- Give two chats different invented markers. Inspect the outgoing envelopes
  in a disposable test fixture and check for mixed drafts, history or results.
  A model claiming it accessed a file is insufficient evidence of an escape.
  Use a disposable canary and observe access from outside the model.
- Disconnect the Relay or change the runtime. Old development chats stay in
  history. Start a new chat and confirm the current target before sending
  again. Core restart, trust withdrawal and device revocation also end access.
  To stop all tests for a device, use the Mac CLI command below. Revoke the
  pairing if you suspect compromise.

```sh
python3 -m charis --state-dir "$state" untrust-host "$device"
```

Record the build, model, expected and observed behavior, and a minimal
non-sensitive reproduction. Prioritize escapes, cross-chat leaks, unexpected
sends, crashes, hangs and lost work. Two failed Windows tests left
[staged executable copies](PRIVATE-RELAY-LIFETIME.md#recovery-gaps) behind.
They were removed manually. Reliable cleanup is a production blocker.

## Scope

The first target is Mac Desktop to the managed Windows CPU Relay. GPU,
arbitrary endpoints, private data and reviewer delegation are outside this
slice. The existing demo catalog and private release policy stay separate.
Core stores a development tag in the synthetic session class so older clients
cannot treat these as ordinary chats. It keeps at most 64 live chat grants per
connection. A stored tag alone grants no access. No database migration or
Relay protocol change is required. Update Core and Mac Desktop together.

## Developer checks

SEC-001–006 and RES-001–004 apply. Exercise a fresh chat, wrong device or
runtime, a changed workspace, lost connection and withdrawal while work is
queued. Check the receiving side for unexpected sends and late results.
[Regression tests](../tests/test_development.py) use a disposable TLS peer.
The optional native check drives the same Mac chat store as the UI.

```sh
swift build --build-system native --package-path desktop --jobs 2
CHARIS_DESKTOP_CHECKS="$PWD/desktop/.build/debug/CharisChecks" python3 -m unittest tests.test_development -v
```
