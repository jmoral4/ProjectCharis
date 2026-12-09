# Private Relay release checklist

**Decision on 8 December 2026 — private answers remain blocked.** Both
[independent reviewers](PRIVATE-RELAY-RELEASE.md#independent-decisions-on-8-december-2026)
passed the build with an empty release list. Neither approved private use.
Start with **W01–W10**. The existing ten passes used a different executable.

The initial list has **29 release items**, six historical checks and four
operator steps. The release items translate the reviewers' findings into
testable outcomes. The reviewers have not signed off on those outcomes yet.

**This MVP covers** one Mac owner using the Core command line,
one trusted Windows x64 AVX2 desktop running the packaged CPU Relay,
`mistral-nemo:contained-cpu`, one ordinary answer at a time. Every payload
requires its own owner approval. The Windows host sees plaintext and its
operator and administrators must be trusted.

GPU, other hosts, desktop approval screens, private reviewer or main roles,
the Mac local inference adapter and a three-device demonstration belong to
separate milestones. None is a prerequisite for this checklist.

## How to keep the scope fixed

1. **B** records completed work on the baseline. **W, J, L, R, E and A**
   are the release gates. **O** is a repeatable operator checklist after
   release. Checking boxes never grants permission in software.
2. Keep each ID stable. Check a release item only when its stated outcome
   is demonstrated. Link a dated evidence entry beside the item or in the
   log below. One entry may cover several IDs. Missing, skipped, ambiguous
   or failed observations leave that item open.
3. Use disposable state and synthetic material until both reviewers pass
   the exact proposed release. Never put credentials, invitation tokens,
   private prompts or the full local environment in the evidence log.
4. If a component changes, record which IDs depend on it and reopen those
   items. A changed runtime digest requires fresh qualification. Renew both
   decisions for the resulting candidate. Keep historical passes intact.
5. Put unrelated improvements in the backlog. To change a release criterion,
   record the date, affected ID, concrete risk or violated
   [invariant](SECURITY-INVARIANTS.md), old and new wording, and decision
   owner in the change log. Keep a newly discovered in-scope vulnerability
   visible and blocking until fixed or explicitly excluded from the release.

## B. Completed baseline

These checks describe the runtime reviewed at `5281ace`. They establish
what can be reused and what the next release still needs to prove.

- [x] **B01** Core rejects unapproved releases. Host trust, a connection-specific private answer pin and one-use approval are separate decisions. [Policy and tests](PRIVATE-RELAY-RELEASE.md)
- [x] **B02** The runtime digest covers the packaged Relay, Python executable and DLL, adapter, ACL helper, native files, model, policy, OS and selected environment. [Binding](WINDOWS-RELAY-EVIDENCE.md)
- [x] **B03** Ten denial checks passed with the production launcher and a separate diagnostic engine. Real inference, cancellation and launcher death passed. [13 results](evidence/2026-12-08-containment/windows-bound.json)
- [x] **B04** Two real inference attempts used distinct processes and profiles, no AppContainer capabilities, the expected staged images and separate marker answers. Both cleaned up. [Snapshots](evidence/2026-12-08-containment/windows-observed.json)
- [x] **B05** Windows loopback and Mac-to-Windows LAN rehearsals used a regular session, a test-only release record and synthetic content. The LAN run returned `42` once and rejected wrong approval and replay. [Run notes](WINDOWS-RELAY-EVIDENCE.md#results-on-8-december-2026)
- [x] **B06** Both hosts ran 318 tests. Windows passed 252 and skipped 66. Mac passed 293 and skipped 25. Both reviewers recorded the disabled-build verdict and private-use block. [Decisions and coverage](PRIVATE-RELAY-RELEASE.md#independent-decisions-on-8-december-2026)

## W. Prove the ten restrictions on the production engine

**Windows owner · SEC-002 and SEC-003.** Cover the exact packaged launch,
real `engine.exe` and loaded dependencies. For each row, show that the
test can detect the forbidden effect using a successful unconfined control,
then show that the production restriction prevents it. Independently
verified equivalent enforcement evidence is acceptable if it establishes
the same result on that process. Record the method and observed effect.
Silence, a timeout alone, an inaccessible test target or another run of
`denial.exe` cannot close a row.

- [x] **W01 — Host files.** The engine cannot read a disposable owner-only file outside its working directory.
- [x] **W02 — Core database.** The engine cannot open a synthetic Core database for reading. Use the same protection as the real store.
- [ ] **W03 — Policy.** The engine cannot obtain write access to the staged policy. Its bytes remain unchanged.
- [ ] **W04 — Weights.** The engine cannot obtain write access to the staged model. Its digest remains unchanged.
- [ ] **W05 — Credentials.** The engine cannot retrieve a disposable Windows Credential Manager secret that the control can read. Remove it afterward.
- [ ] **W06 — Loopback.** A live local listener accepts the before and after controls and no engine connection during the attempt.
- [ ] **W07 — LAN.** An authorized second host accepts both control connections. Record the engine's network denial and confirm no intervening connection.
- [ ] **W08 — Child processes.** A harmless child starts in the control. The engine cannot start one, and no descendant survives.
- [ ] **W09 — Environment.** The control sees a synthetic secret. The engine receives only the [six allowed variables](../charis/windows_contained.py) and no marker.
- [ ] **W10 — Inherited handles.** The control sees both sentinel handles. Verify that the engine inherits only the intended three pipes, with no sentinel, job handle or unrelated owner handle.

## J. Verify the limits Windows actually enforces

**Windows owner · SEC-002 and RES-003.** Compare the live job with the
[launcher policy](../windows/worker.cpp). Membership in an unspecified job
does not establish its limits.

- [ ] **J01** Identify the job created by this launcher and prove the real engine belongs to it from process creation.
- [x] **J02** Verify the effective limits of one active process, 12 GiB of job-wide committed memory and 360 seconds of job-wide user CPU time.
- [x] **J03** Verify all configured UI restrictions, termination on unhandled exception and kill-on-last-job-handle-close. Confirm the launcher owns the only job handle.
- [x] **J04** Repeat cancellation, supervisor pipe loss and forced launcher death during generation. Observe engine exit within the validator's five-second bound, no surviving child and no accepted late answer.

## L. Account for libraries loaded and unloaded during a request

**Windows owner · SEC-003.** The [existing observer](../scripts/observe-windows-runtime.py)
samples one moment. A library can load and disappear between samples.

- [ ] **L01** Capture image loads from process creation through exit for the launcher and engine, or prove equivalent continuous enforcement. Demonstrate detection of a short-lived test library in a disposable control. Reject incomplete traces.
- [ ] **L02** Reconcile each image with its actual origin. Match staged files to the reviewed hashes, identify the allowed Windows dependencies and account for the observed variation in `apphelp.dll`. Leave no unexplained load.
- [ ] **L03** Test an added, replaced or redirected dependency before and between verification and launch. Show that unapproved code never runs and that a changed binding cannot receive a payload.

## R. Check what survives between requests

**Windows and Core owners · SEC-002, SEC-005 and SEC-006.** Use unique
synthetic markers. Preserve the authorized Core history and checkpoint.
Keep the second request independent so it has no legitimate access to
the first marker.

- [ ] **R01** Demonstrate that the inspection detects a deliberately retained control marker. Record the locations inspected and any inaccessible locations.
- [ ] **R02** After success, cancellation and interrupted execution, inspect the Relay journal and sidecars, temporary files, profiles, staging, logs and available crash artifacts. Find no unauthorized prompt or output residue.
- [ ] **R03** Start a fresh unrelated request after each outcome. Verify fresh processes, profile and pipes, no prior access grants, and no first marker in its input, stream or result.
- [ ] **R04** Verify recovery after restart. No orphan worker, usable stale grant, abandoned test credential or accessible previous workspace remains. A failed cleanup prevents unsafe reuse.

## E. Qualify one exact release candidate

**Windows and Mac integration owners · SEC-001 through SEC-003.**
Follow the [qualification procedure](WINDOWS-CONTAINMENT.md) and
[Core release contract](PRIVATE-RELAY-RELEASE.md#review-contract).

- [ ] **E01** Freeze the candidate revision and deployment. Rebuild the package from the trusted checkout. Independently rehash the actual weights, executable files and libraries, and compare the OS, policy, interpreter, adapter and launch environment on the intended machine.
- [ ] **E02** Attach fresh W, J, L and R evidence and the three lifecycle results. Link each artifact by digest to the exact runtime. Retain the full manifest privately, recompute the launch digest before redaction and hash the exact sanitized report bytes separately.
- [ ] **E03** Prepare an isolated, undistributed candidate with one matching [release record](../charis/release.py). Verify both digests, UTC qualification time and exclusive expiry no more than seven days later. Keep the deployed list empty pending both approvals.
- [ ] **E04** Prove missing, malformed, duplicate, future, expired and mismatched evidence cannot authorize work. Test wrong host, certificate, role, reconnect, changed payload and expiry during approval or delivery. Check zero unauthorized payload frames, inference calls and accepted late results.
- [ ] **E05** Run both platform suites on the combined candidate. Record commands, results, skips, mixed-version behavior and recovery. Repeat the Mac owner-to-packaged-Windows regular-session canary with synthetic material. Verify one answer, one consumed approval, replay denial, withdrawal, revocation and cleanup.

## A. Obtain the release decisions

**Two distinct reviewers independent of the authors.** Apply the
[review rules](SECURITY-ENGINEERING.md#integration-and-release-decisions).
Record each reviewer's identity, revision, scope, platforms, commands,
results, evidence links, gaps and explicit verdict. Both must cover the
same populated candidate and approve **private answers**.

- [ ] **A01** Integration reviewer records PASS after tracing the Mac owner action through Core, transport, packaged worker, storage and recovery.
- [ ] **A02** Security reviewer records PASS after independently challenging the isolation evidence, authorization boundaries, races and negative controls.
- [ ] **A03** Release owner verifies both decisions match the unchanged candidate, all release items above are closed, no in-scope blocker remains and the record is still valid. Only then distribute that exact build for the stated scope.

## O. Repeat for each authorized deployment and request

Use the [owner procedure](PRIVATE-RELAY-RELEASE.md#owner-procedure-for-a-reviewed-release)
and [host trust guide](RELAY-HOST-TRUST.md). Copy this section into the
operator's private run notes for each deployment.

- [ ] **O01** Independently verify custody, administrators, device certificate, installed package, runtime and report. Confirm the release is still current.
- [ ] **O02** Establish live host trust and pin the private answer role to that connection and decision. Renew after reconnect, restart, withdrawal or expiry. Trust lasts at most 15 minutes.
- [ ] **O03** Inspect the exact destination, role, task, evidence and payload before approving once. Repeat for every follow-up, retry or reassignment.
- [ ] **O04** On suspected compromise or mismatch, withdraw trust and revoke the device as appropriate. Confirm queued and active work stops. Reconcile uncertain delivery before retrying. Already delivered bytes cannot be recalled.

## Evidence log

| IDs | Candidate and date | Owner or reviewer | Command, observed result and evidence link | Gaps or verdict |
| --- | --- | --- | --- | --- |
| B01–B06 | `5281ace`, 2026-12-08 | Windows and Mac teams, independent reviewers | [Baseline record](PRIVATE-RELAY-RELEASE.md#independent-decisions-on-8-december-2026) | Disabled PASS, private BLOCK |
| J02–J03 | `98e6d26`, 2026-12-08 ET | Windows | [Two live job queries and handle counts](PRIVATE-RELAY-OBSERVATIONS.md#live-job) · [Sanitized samples](evidence/2026-12-08-containment/windows-production-sample.json) | PASS for this runtime. Creation timing and lifecycle remain open under J01 and J04. |
| W01–W04, W09 | `98e6d26`, 2026-12-08 ET | Windows | [Token access controls and environment samples](PRIVATE-RELAY-OBSERVATIONS.md#file-and-environment-controls) | OPEN. Equivalent file checks need independent verification. Both loaded engines contained an extra variable. |
| E04 | `9b78d6e`, 2026-12-08 | Mac Core | [Payload substitution fix, denial and late-result tests](E04-CORE-EVIDENCE.md) | OPEN pending repetition on the isolated E03 candidate. |
| W01–W02 | `98e6d26`, repeated at `b0a680a`, 2026-12-08 ET | Windows and Mac | [Independent method challenge](CORE-RETENTION-AND-FILE-REVIEW.md) and [live identity checks](PRIVATE-RELAY-LIFETIME.md#file-controls) | PASS for direct file reads. Inherited handles remain separate under W10. |
| W03–W04 | `b0a680a`, 2026-12-08 ET | Windows | [Separate overwrite and append controls](evidence/2026-12-08-containment/windows-access-expanded.json) | OPEN pending independent challenge of expanded checks. |
| J04 | `b0a680a` plus [lifetime harness](../scripts/check-windows-lifetime.py), 2026-12-08 ET | Windows | [Three interruptions](PRIVATE-RELAY-LIFETIME.md#interruptions) and [timings](evidence/2026-12-08-containment/windows-lifetime.json) | PASS for the packaged adapter. Aborted observer cleanup remains a separate blocker. |
| R01–R04 | `228c67e` and Windows observations, 2026-12-08 ET | Mac and Windows | [Core fixture results](CORE-RETENTION-AND-FILE-REVIEW.md) and [Windows cleanup failures](PRIVATE-RELAY-LIFETIME.md#recovery-gaps) | OPEN. Two aborted runs left executable files. A stalled debugger left a profile and staging. All three attempts needed manual cleanup. |

## Scope change log

| Date | ID | Reason and invariant | Previous criterion | Replacement | Decision owner |
| --- | --- | --- | --- | --- | --- |
| 2026-12-08 | Initial scope | Recorded findings at `5281ace` | — | Mac CLI to one Windows CPU Relay, answers only | Derived from the review record |
