# E04 Core disclosure evidence

## Before implementation

Baseline a3f34bf. [E04](PRIVATE-RELAY-CHECKLIST.md#e-qualify-one-exact-release-candidate)
covers SEC-001, SEC-003, SEC-005, RES-001 and RES-004. Protect the exact
approved envelope, recipient and one-use grant across Core admission,
owner approval, the sender lock, TLS and durable result acceptance. Exercise
malformed policy and client input, a different live device, mismatched role,
connection replacement, altered outgoing bytes, exclusive expiry and valid
late replies. Require clean denial without unauthorized writes, inference,
budget charges at admission or late commits. Preserve checkpoints, wake
cancelled work and clean up disposable state. Keep the installed list empty.
Use bounded local fixtures and synthetic regular sessions. No native Windows
or LAN coverage is implied. Changes to Core require renewed review.

## Mac results on 8 December 2026

Core and test revision `9b78d6e081add1ecfca9f951401a04eb3a2fae5954d0a7c6da2de43438f1c602`.
The [regular-session tests](../tests/test_private_release.py) use isolated
SQLite stores, ephemeral keys, authenticated loopback TLS and a recording
fixture adapter. A process-local fixture substitutes the release record.
The installed [release list](../charis/release.py) remains empty.

On the baseline, changing the outgoing message after receipt while retaining
the original approved payload produced a payload frame at the receiving
Relay. The test injected the substitution inside Core. It does not establish
that an external peer could cause it. Three invalid registry shapes raised
unexpected Python exceptions. Core now rejects invalid registry structure
with a controlled error. The [sender](../charis/mesh.py) checks the outgoing
message against the intended fields under the writer lock before spending
the grant. The [Relay-side regression](../tests/test_disclosure.py) separately
injects a wrong digest at receipt to exercise receiver rejection even with
the stronger sender.

Run from the checkout root on the Mac.

```sh
/opt/homebrew/bin/python3 -m unittest tests.test_private_release -v
CHARIS_NATIVE_CONTAINMENT_TESTS=1 CHARIS_GITLEAKS=/opt/homebrew/bin/gitleaks /opt/homebrew/bin/python3 -m unittest discover -s tests -v
```

On macOS 27.2 with Python 3.15.2 all 13 focused tests passed. Full discovery
ran 324 tests in 80.140 seconds, with 299 passes, 25 Windows or MSVC skips
and no failures. The positive control accepted the expected
regular-session answer from one delivered envelope and one inference call.
The owner socket also completed a synthetic regular-session request.

| Negative control | Observed outcome |
| --- | --- |
| Missing, malformed, duplicate, future, expired, excessive lifetime, wrong launch or report digest, forged inventory or extra owner fields | No private authorization. The seven-day maximum was accepted. One second beyond it and a record at its exclusive expiry were denied. Malformed registry structure left Core responsive. |
| Second live paired device with identical runtime, crossed certificate or host decision, reviewer or main role, synthetic repin, reconnect | No unauthorized frames or inference. Reusing the earlier decision on a new connection failed. |
| Wrong approval type, changed scope, replay | No preparation before the valid approval and no second inference. |
| Payload replaced after receipt | The substitution hook ran. The adapter verified the runtime but received no material. The unused grant was invalidated. |
| Expiry at approval, inside the approval transaction, release removal during verification, expiry during consumption | No grant at the first boundary. Unused approvals were invalidated. The last grant stayed consumed after commit. All four paths sent zero payload frames and made zero inference calls. |
| Valid late answer injected after each of those four failures and after payload substitution | All five calls returned false. No answered event, accepted request or checkpoint change. |

This is Core regression evidence for E04. Repeat against the isolated E03
candidate with fresh release evidence. E05 still requires combined platform
validation and the packaged LAN canary. No Windows production isolation,
private authorization or independent review verdict is inferred here.
