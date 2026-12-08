# Project Charis

Use `<prefix>: <message>` for every commit subject. For consistent attribution
statistics, agents should use their model name and version when known. Human
commits can use `USER`. Any nonempty label is accepted. Separate it from the
message with a colon and a space.

- `USER: some message`
- `Astra-6.2: added local secret scanning support`
- `Fable-5.2: updated contributor instructions`
- `Gemini-4-Neon: verified the commit hooks`

Follow [CONTRIBUTING.md](CONTRIBUTING.md) to install the hooks in each clone.
Fix rejected messages and secret findings before retrying.

## Security and resilience

Follow [Security engineering](docs/SECURITY-ENGINEERING.md) for code, configuration,
packaging and workflow changes. Before editing, identify affected
[invariants](docs/SECURITY-INVARIANTS.md), trust boundaries, failure modes and
planned tests. Record the assessment in the PR or work notes. For documentation
only, check accuracy, links and scope and explain why runtime tests do not apply.

- Deny unknown or ambiguous operations. Authenticate the peer, verify the exact
  resources at use and check authorization independently of advertised readiness.
- Bound input, time and resource use. Isolate workspaces and attempts. Preserve
  recovery paths, reject late results and clean up on every exit path.
- Add positive and adversarial regression tests. Assert the forbidden side effect
  never happened. Record skipped platforms and remaining gaps explicitly.
- Keep changes reviewable. Report cross-component assumptions and hand off the
  combined candidate for independent integration and security reviews before
  release or expansion of private access. Never self-certify those reviews.
