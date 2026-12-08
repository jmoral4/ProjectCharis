# Security and resilience invariant register

Use these stable IDs in design notes, tests, findings and release reviews.
Each row states a requirement and points to places to inspect. The evidence
column identifies existing checks or reports and a question that still needs
proof for the candidate. No row grants permission to release or use private data.

## Security

| ID | Required property | Enforcement points and platforms | Evidence and remaining proof |
| --- | --- | --- | --- |
| SEC-001 | Private material and credentials reach only an authenticated, authorized recipient for the approved role and scope. | [Core dispatch](../charis/service.py), [one-use disclosure](../charis/disclosure.py), [Mesh](../charis/mesh.py), [local adapter](../charis/local_provider.py) on all hosts | [Admission tests](../tests/test_containment.py), [disclosure tests](../tests/test_disclosure.py) and [Mesh tests](../tests/test_mesh.py). Verify zero bytes sent on destination change, including discovery, retry and reassignment. |
| SEC-002 | Model workers cannot access owner secrets, unrelated state, unauthorized networks or descendants. | [Mac launcher](../charis/macos_containment.py) and [Windows worker](../windows/worker.cpp) | [Mac probes](evidence/2026-12-08-containment/macos-native.json) and [Windows probes](evidence/2026-12-08-windows-contained-adapter.json). Repeat on the actual packaged runtime, including inherited handles and cross-request residue. |
| SEC-003 | A change to executable, dependencies, policy, OS, weights or launch configuration invalidates prior containment evidence. | [Mac binding](../charis/macos_containment.py), [Windows adapter](../charis/windows_contained.py), [Relay handshake](../charis/relay.py), [provider policy](../charis/providers.py) | [Mac validator](../scripts/validate-macos-containment.py) and [Windows tests](../tests/test_windows_contained_provider.py). Prove replacement or added dependencies cannot take effect between verification and launch. |
| SEC-004 | Untrusted text and model operations cannot invoke privileged actions, impersonate owner instructions or alter approval scope. | [Reply validation](../charis/provider.py), [Mac views](../desktop/Sources/CharisDesktopKit/DesktopView.swift), [Windows review](../desktop/windows/ReviewWindow.xaml.cs) | [Reviewer tests](../tests/test_reviews.py) and [Mac checks](../desktop/Tests/CharisDesktopKitTests/ProjectionTests.swift). Exercise control characters, links, forged fields and stale previews on both clients. |
| SEC-005 | Cancellation, revocation and reassignment invalidate prior attempts before late replies can affect state. | [Core](../charis/core.py), [review flow](../charis/reviews.py), [Mesh](../charis/mesh.py) across local and remote execution | [Job tests](../tests/test_service_jobs.py) and [Mesh tests](../tests/test_mesh.py). Check no accepted late result, reconnect denial after revocation and actual worker cleanup separately. |
| SEC-006 | Drafts, history, files and transient state never cross workspace, user or task boundaries without authorization. | [Mac store](../desktop/Sources/CharisDesktopKit/ChatStore.swift), [Windows connection](../desktop/windows/Connection.cs), [Core storage](../charis/store.py), [Relay files](../charis/relay_files.py) | [Chat tests](../tests/test_chats.py) and [Windows storage tests](../tests/test_windows_relay_state.py). Verify switches during asynchronous work and effective access to journals, sidecars and temporary files on both OSes. |

## Resilience

| ID | Required property | Enforcement points and platforms | Evidence and remaining proof |
| --- | --- | --- | --- |
| RES-001 | Failure of one workload cannot terminate unrelated work or corrupt shared state. | [Service](../charis/service.py) and [Relay](../charis/relay.py) on all hosts | [Concurrent chats](../tests/test_chats.py) and [Mesh shutdown](../tests/test_mesh_shutdown.py). Inject malformed streams, transport errors and quota failures while another chat progresses. |
| RES-002 | Every interrupted operation preserves a valid checkpoint and offers a safe recovery or terminal outcome. | [Core](../charis/core.py), [storage](../charis/store.py) and [reviews](../charis/reviews.py) on all hosts | [Restart](../tests/test_restart.py) and [journal recovery](../tests/test_store_crash.py). Exercise paused work with pending follow-ups and an unavailable provider. Verify recovery without silent reassignment. |
| RES-003 | Resource use stays bounded under hostile input, slow peers and stalled workers. | [Wire parser](../charis/wire.py), [Mesh](../charis/mesh.py), [Mac guardian](../charis/worker_guardian.py) and [Windows worker](../windows/worker.cpp) | [IPC tests](../tests/test_ipc.py) and [snapshot limits](../tests/test_snapshot_limits.py). Check pre-authentication saturation, storage reserve, encoded request limits and native resource ceilings. |
| RES-004 | A committed operation cannot be silently duplicated. Ambiguous external outcomes require explicit recovery. | [Execution](../charis/core.py), [review continuation](../charis/reviews.py) and [Relay attempts](../charis/relay.py) across local and remote execution | [Execution tests](../tests/test_execution.py) and [review tests](../tests/test_reviews.py). Interrupt both sides of commit and acknowledgement. Count outbound attempts, charges and accepted results after restart. |

## Maintenance

When a finding exposes a missing property, allocate a new ID. Preserve old IDs
and mark superseded ones with their replacement. When changing an enforcement
point, update its links, add regression evidence and state remaining platform
gaps. Link the relevant test or sanitized report in the PR with the revision,
environment and outcome. Historical results apply only to the tested scope.
Follow the [release review process](SECURITY-ENGINEERING.md#integration-and-release-decisions)
before carrying any claim forward.
