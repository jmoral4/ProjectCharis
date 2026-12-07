# Deferred Windows RTX smoke and integration work

**Owner-confirmed on 7 December 2026:** both RTX machines run Windows and are not
currently available. All items below remain pending. Local TLS tests and the Mac
loopback model run do not close these hardware/platform gates.

Use only bundled synthetic conversations until destination-specific containment
evidence and owner disclosure grants exist. Follow [Relay setup](RELAY-DEVELOPMENT.md).
Record command outcomes, timestamps, actual model variants and failures separately
from answer quality. Do not put invitations, keys or private material in evidence.

| Required record | RTX desktop | RTX laptop |
| --- | --- | --- |
| Windows build, architecture and account type | Pending | Pending |
| GPU model, VRAM, driver and available headroom | Pending | Pending |
| Python, SQLite, OpenSSL and Ollama versions | Pending | Pending |
| Relay artifact SHA-256 and source commit | Pending | Pending |
| Exact model, quantization, digest and context allocation | Pending | Pending |
| Device ID/client fingerprint and pinned Core fingerprint | Pending | Pending |
| Patch/update owner and update procedure | Pending | Pending |

## Per-host smoke tests

- [ ] Copy the independently built `.pyz`; run `--help` without the Charis checkout.
      Verify it imports no Core/Unix-only modules and needs no pip packages.
- [ ] Verify OpenSSL discovery and encrypted named-curve key generation on Windows.
      Record the specific OpenSSL distribution/version; check no password is in argv.
- [ ] Join using a private stdin invitation. Verify Windows Credential Manager stores
      the new key, a fresh process can retrieve it, and no plaintext key/password is
      left in state or temporary files. Test locked/unavailable credential storage:
      expect failure, with no file-based fallback.
- [ ] Verify new directory ACLs and inherited file ACLs. Test wrong owner, an added
      untrusted-user grant, junction/reparse point and hardlink: expect rejection.
      Use disposable directories and avoid changing real user-profile permissions.
- [ ] Compare both fingerprints out of band. Verify no work before local approval,
      and that wrong fingerprint, expired/reused invitation and unknown protocol fail.
- [ ] Confirm only Relay connects to the Mac. Inference stays on Windows loopback;
      prove another LAN client cannot reach that engine. Document Windows Firewall
      behavior and the explicitly enabled Core listener. Owner commands remain local.
- [ ] Load the chosen model deliberately on an idle dedicated engine. Verify inventory
      shows the exact loaded variant and known/unknown context values accurately.
      Test absent model and disappearance before admission without a load or eviction.
- [ ] Select this device in Desktop and CLI. Stream a bundled answer; verify actual
      placement, ordered events, final replacement of partial text and answer quality.
- [ ] Queue a second chat to the same device. Verify one active request and no charge
      for waiting work. Try a duplicate Relay process: its state lock must reject it.
- [ ] Run read-only `status` while `serve` is running. Test Ctrl-C, disconnect, deletion
      of the credential/configuration, and pairing again with a new identity/journal.
- [ ] Restart Relay after a dispatched request. Replay its old attempt ID and expect
      `uncertain`, with no duplicate inference. Confirm journal/quota failure is closed.

## Multi-device integration

- [ ] Run Mac research and RTX-desktop development simultaneously. Observe overlapping
      progress and actual placements; close/reopen Desktop and reconstruct both chats.
- [ ] Keep one device busy and cancel the other. Verify unrelated work finishes and
      measure engine-side cancellation separately from transport/result cancellation.
- [ ] Revoke a device during streaming with queued work. Expect invalidated attempt,
      paused task, unchanged spent budget, failed queue and reconnect denial. Replay
      a late result and verify no accepted answer or changed checkpoint.
- [ ] Disconnect Wi-Fi / sleep the laptop during work. Verify stale inventory, pause,
      safe reconnect, explicit resume and a new request ID. No automatic redispatch.
- [ ] Select a different approved device for a paused demo and resume. Verify the new
      actual placement and rejection of the old device's late response.
- [ ] Kill Core mid-stream; restart with remote listening explicitly enabled. Verify
      stable checkpoints and budgets, offline inventory until fresh reports, interrupted
      queues and owner-authorized recovery only.
- [ ] Repeat credential use across Windows logout/reboot and a Relay artifact update.
      Test expired certificates and plan Core certificate replacement before expiry.
- [ ] Verify synthetic-only denials for regular chats and arbitrary demo input on both
      hosts. Capture synthetic provider requests to test cross-chat marker isolation.

## Later release gates

- [ ] Run every confinement probe in the MVP plan on both real inference processes
      and descendants. Pairing alone never permits private workloads.
- [ ] After milestone 4 implements reviewer delegation, execute the full three-device
      scenario: parent/child visibility, interruption, reassignment, skipped review,
      cancellation, one accepted child result and exactly one parent continuation.
- [ ] Save a dated report linked to the tested source commit and artifact hashes,
      distinguishing pass, fail and unverified results. Only then close the applicable
      remote milestone gates.
