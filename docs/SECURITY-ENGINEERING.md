# Security and resilience engineering

These rules apply to Core, Relay, both Desktops, native workers, storage,
installation, build automation and validation tools. They describe required
behavior. The [invariant register](SECURITY-INVARIANTS.md) tracks where to
check it and what evidence is still needed.

## Before implementation

For a behavior change, write a short assessment in the issue, work notes or
[PR](../.github/pull_request_template.md) before coding. Record the assets,
untrusted inputs, trust boundaries, affected IDs, plausible abuse cases,
limits, failure and recovery states, cancellation, cleanup, platform assumptions
and tests. Name who enforces each check and when. Update the assessment if the
design changes. For prose-only edits, verify factual claims, links and scope.

Example for a reviewer retry under SEC-001, SEC-005 and RES-004. A connection
can drop after the remote worker starts. Keep the old attempt invalid, require
an explicit retry, recheck the destination and material before sending, and
reject the original reply even if it arrives first. Count outbound requests,
accepted results and budget charges across reconnect and restart.

## Rules for implementation

1. **Deny by default.** Reject unknown operations, extra authority, mismatched
   versions, unsupported roles and ambiguous destinations before effects.
   Never silently substitute a provider or move queued work.
2. **Verify at use.** Bind checks to the actual open object or authenticated
   connection. Prevent substitution between check and use. Revalidate after
   waiting, reconnect, retry, restart, reassignment or material change.
3. **Verify the dependency chain.** Pin trusted executable paths, libraries,
   plugins, interpreters and build inputs. Control the search path, environment,
   working directory, inherited handles and writable ancestors. Include ACLs,
   links, journals, sidecars and crash artifacts in storage reviews.
4. **Validate every boundary.** Treat local peers, configuration, inventory,
   model replies and UI text as untrusted. Use shared strict parsers and fixed
   schemas. Render external content as inert text and expose deceptive controls
   in approval views. Keep content separate from commands and prompt framing.
5. **Bound work before allocation.** Limit bytes, nesting, counts, queues,
   pre-authentication slots, time, storage and worker resources. Reserve capacity
   for cancellation and recovery. Serialize writes to each framed stream.
6. **Isolate workloads.** Scope drafts, credentials, temporary state, profiles,
   permissions and handles to their owner, workspace and intended lifetime.
   Check background polls, logs and diagnostics for unintended disclosure.
7. **Design recovery.** Give every nonterminal state an exit after failure.
   Define commit points, retry ownership and cleanup for partial setup,
   disconnect, cancellation, process death and restart. Keep the last valid
   checkpoint. Surface uncertain external outcomes before retrying.
8. **Contain failures.** Malformed replies, timeouts and quota errors must
   affect only the owning work where safe. If shared integrity is uncertain,
   stop affected operations safely and report how to recover.
9. **Separate authority from capability.** Establish identity, supported role,
   capacity, current containment evidence and owner authorization separately.
   Bind approval to the displayed scope. Authenticate the recipient before
   sending credentials or private bytes, including during discovery.
10. **Make claims testable.** Reuse reviewed controls. Document any new bypass
    or alternate path and test it against the same invariants. Keep test-only
    capabilities out of production artifacts. Use synthetic data and redact
    identifiers, credentials, prompts and reasoning in shared evidence.

## Adversarial test requirements

For each affected invariant, exercise an allowed case and an attempted
violation. For a fix, preserve a regression that fails on the vulnerable
behavior when safe to reproduce. Use disposable state and controlled peers.
Cover each applicable row below and explain significant omissions.

| Exercise | Evidence to collect |
| --- | --- |
| Positive and negative controls | Prove the target was reachable or operation possible, then demonstrate the intended denial. A timeout alone is inconclusive. |
| Mutation and replay | Change a verified resource, role or destination and reuse an old approval or reply. Observe zero unauthorized sends or commits. |
| Concurrency and isolation | Interleave two chats, devices or stores, switch workspace mid-request and race cancellation with completion. Check both histories and unrelated progress. |
| Interruption and recovery | Inject failure immediately before and after durable transitions, disconnect and restart. Check the checkpoint, charge count and explicit recovery path. |
| Exhaustion | Exercise limits just below, at and above the boundary, including encoded size and slow peers. Verify bounded cleanup and continued service where safe. |
| Cleanup and platform behavior | Inspect residual workers, files, credentials, listeners and permissions after success, failure and owner death. Test the packaged path on each affected OS. |

Assert observable effects at the receiving boundary as well as the returned
error. For example, inspect the fake transport's send count and the database
after reopening. Verify the test can detect a deliberately broken control in
an isolated fixture. Record simulations, native runs and live integrations
separately. A skipped, missing or inconclusive check remains unverified.

## Integration and release decisions

Keep each change small enough to trace from input to effect. Each worktree
hands off its revision, affected IDs, changed contracts, assumptions about
other branches, tests and known gaps. The integration owner assembles the
candidate, resolves conflicting assumptions and reruns relevant tests on the
combined revision. Include migrations, mixed versions and failure paths.

Before release or expanding private access, require two distinct reviewers
independent of the implementation they assess. A person or a separate agent
can review. Authors supply evidence and cannot sign off their own work.

- **Integration reviewer** traces the complete operation through clients, Core,
  transport, worker and storage. Check platform differences, compatibility,
  recovery and whether the packaged candidate matches the evidence.
- **Security reviewer** independently tries to violate the affected invariants.
  Inspect indirect paths, races and negative controls. Challenge whether each
  test would fail if the protection disappeared.

Record the exact candidate revision, reviewer identities and roles, scope,
platforms, commands, results, evidence links, unresolved risks and each verdict
in the release PR or linked record. Both must pass for the proposed scope.
An unresolved violation blocks the affected release scope. Keep unverified
private paths disabled. Fix or exclude the affected feature, rerun the
relevant checks and renew both decisions on the resulting candidate.
Component merges alone do not confer release approval.
