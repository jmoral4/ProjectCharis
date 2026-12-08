## Scope and risk

What changes for the owner? Which components, platforms and related branches are involved?

<!-- For docs-only changes, give the scope, accuracy/link checks and reason runtime testing is inapplicable. Remove inapplicable sections. -->

## Security and resilience

- Affected invariant IDs and enforcement points
- Assets, untrusted inputs, boundaries and abuse cases
- Limits, isolation, failure, cancellation, recovery and cleanup
- Cross-component assumptions and compatibility with older peers or stores

## Evidence

- Positive control and adversarial cases, including the forbidden effects checked
- Commands, revision, platforms, results and links to sanitized evidence
- Skips, unverified claims, remaining risks and disabled paths

## Integration and release handoff

List dependent changes, the integration owner and what must be rerun together.
For a release or expansion of private access, link both independent reviews of
the same combined revision, their outcomes and any blockers. Ordinary component
PRs can link the follow-up release record. Never mark pending reviews as passed.

See [security engineering](../docs/SECURITY-ENGINEERING.md) and the
[invariant register](../docs/SECURITY-INVARIANTS.md).
