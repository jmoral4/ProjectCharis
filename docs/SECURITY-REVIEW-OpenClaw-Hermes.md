# OpenClaw and Hermes Agent security lessons for the Charis MVP

**6 December 2026 · Design review for Project Charis**

Build the first version of [Charis](../goals.md) around a local assignment that survives interruption and restart. Keep the host in charge of permissions, state and document selection. Give the model a small set of requests it can make and assume it will eventually make a malicious one. Use OpenClaw and Hermes as design references. Neither needs to run inside the trusted core.

The most important lesson from both projects is that **a harmless-looking write can become a privileged action later**. In OpenClaw, a restricted agent could change configuration that controlled execution. In Hermes, a chat participant could save a goal check that later ran on the host. For every value Charis stores, ask who can write it, who will read it next and what that reader can do.

## What the public numbers show

GitHub snapshot taken on 6 December 2026 at approximately 20:23 UTC. The links show live results, so counts will change.

| Public repository measure | OpenClaw | Hermes Agent |
| --- | ---: | ---: |
| [OpenClaw issues](https://github.com/openclaw/openclaw/issues) and [Hermes issues](https://github.com/NousResearch/hermes-agent/issues), excluding pull requests | 5,497 | 20,159 |
| Open issue titles containing “bug” | 2,221 | 6,819 |
| Open issue titles containing “security” | 54 | 95 |
| [OpenClaw advisories](https://github.com/openclaw/openclaw/security/advisories) and [Hermes advisories](https://github.com/NousResearch/hermes-agent/security/advisories), all published | 723 | 2 |
| Critical / high / medium / low advisories | 14 / 250 / 390 / 69 | 0 / 2 / 0 / 0 |

OpenClaw had thousands of open reports mentioning bugs. **The data do not establish thousands of unresolved vulnerabilities.** Titles can describe duplicates, questions or unverified reports. Only 683 OpenClaw issues and zero Hermes issues carried the exact `bug` label, which makes label counts a poor comparison. The title searches overlap and should never be added together.

The issue counts use GitHub search with `repo:OWNER/REPO is:issue is:open`, optionally adding `"bug" in:title` or `security in:title`. Advisory totals count distinct GHSA identifiers across all pages of each repository’s published security advisories. The totals include vulnerabilities that have since been patched and exclude private reports. Disclosure practices and research attention vary. The figures cannot rank the safety of current installations. This review covers public policies, manifests and disclosures, without a full source audit or penetration test.

## Where the projects place trust

### OpenClaw

The [Gateway](https://docs.openclaw.ai/gateway/security) coordinates messaging, administrative clients, models, tools, plugins and connected devices. A regular host installation binds to loopback by default. Most channels require unknown direct-message senders to pair. Container and channel defaults can differ. The [security policy](https://github.com/openclaw/openclaw/security/policy) assumes trusted operators sharing a Gateway. Separate conversations alone do not isolate mutually untrusted users.

[Tool sandboxing](https://docs.openclaw.ai/gateway/sandboxing) is off by default. When enabled, the Gateway still runs on the host. Installed plugins are trusted code. This leaves a critical review question for every new feature. Can a Gateway operation, plugin or delegated task produce an effect that the tool policy denies?

Borrow OpenClaw’s [security audit](https://docs.openclaw.ai/gateway/security/running-the-audit) and its distinction between pairing and tool permissions. For Charis, admission to a conversation should confer only the ability to converse. Reading private memory, releasing a document and operating a device each need their own decision.

### Hermes Agent

Hermes provides [sender authorization, command approvals, file restrictions and scanning](https://hermes-agent.nousresearch.com/docs/user-guide/security/). Its [security policy](https://github.com/NousResearch/hermes-agent/security/policy) explains exactly where those safeguards stop. The default local terminal runs commands under the host account. An isolated terminal backend covers shell commands and the file tools routed through it. Code execution, MCP subprocesses, hooks, skills and plugins can still run outside that backend.

For untrusted inputs, Hermes recommends enclosing the entire agent process tree. Its policy treats pattern checks, approval prompts and redaction as ways to prevent mistakes. A compromised in-process extension can reach the agent’s own resources and credentials.

Borrow that distinction when evaluating Charis. A successful test inside a restricted shell says little about the process that launches helpers, loads extensions or reads a worker’s output. Any future worker that runs untrusted code needs confinement covering its descendants and inherited resources.

## Three patched failures to turn into regression tests

| Published advisory | How authority crossed the boundary | Charis regression test |
| --- | --- | --- |
| [OpenClaw delegated configuration changes](https://github.com/openclaw/openclaw/security/advisories/GHSA-pw3x-g8v8-fvj2) · High · Fixed in stable 2026.11.4 and extended-stable 2026.10.33 | A restricted agent could change persistent configuration without approval and thereby enable host execution. | Submit a policy change as a progress update, memory and delegated request. Restart and verify that effective permissions remain unchanged. |
| [Hermes messaging goal checks](https://github.com/NousResearch/hermes-agent/security/advisories/GHSA-8hwc-9vw4-p6q9) · High · Fixed in 0.21.1 | An allowed chat sender could save a command as a goal check. The goal loop later ran it on the gateway host outside the terminal sandbox. | Save command-like text in an assignment. Resume it twice. Verify that the host treats it as text and launches no process. |
| [Hermes Bot Desktop environment](https://github.com/NousResearch/hermes-agent/security/advisories/GHSA-p22p-9ph6-gmrh) · High · Fixed in 0.23.2 | A file writable inside the terminal backend supplied environment variables to processes on the agent machine. | Return unexpected environment fields from a worker. Reject the response and verify that the host constructs any child environment from its own allowlist. |

The third case matters even for a local assistant. A sandbox can restrict what a worker touches directly while a trusted host still acts on data the worker controls.

## What crosses the Charis boundary

Start with one trusted CLI application, one host-owned SQLite database and one confined local inference runtime. Keep task handling, policy, memory and auditing as modules in the host. Add a separate service when it needs different privileges or an independent lifecycle.

| Transition | Permitted data and effects | Host enforcement |
| --- | --- | --- |
| Owner to core | Local commands and explicitly selected plain-text documents | Bind imports to an assignment. Treat document contents as untrusted regardless of who selected the file. |
| Core to model | Current task, bounded excerpts and relevant memories | Select context on the host. Exclude secrets, unrelated tasks, database access and inherited host resources. |
| Model to core | Answer, recall request, document read request, proposed memory or progress | Reject unknown operations and fields. Check size, scope, current task state and remaining budget. Render terminal text safely. |
| Core to storage | Task checkpoints, evidence, decisions, proposals and audit events | Write related changes atomically. Preserve source and scope through summaries and retrieval. Only the owner can confirm an owner decision. |
| Core to external systems | No enabled operations in the MVP | Ship without outbound adapters, credentials, generic execution or an extension loader. |

A document request carries an identifier and bounded range. The host checks the identifier against the current assignment on every read. Guessing a valid identifier from another assignment must fail. The model cannot supply a filesystem path, SQL statement, executable, environment or configuration patch.

**Memory can inform reasoning. Only host policy can grant permission.** An owner preference, imported instruction or learned procedure retains its origin after a restart. Even a confirmed fact cannot grant future approval. Keep executable skills, scheduled commands and self-modification outside the memory format.

## Dependency budget

The [OpenClaw root manifest](https://github.com/openclaw/openclaw/blob/main/package.json) listed 74 direct dependencies. The [Hermes core manifest](https://github.com/NousResearch/hermes-agent/blob/main/pyproject.toml) listed approximately 48 declarations, including platform-specific alternatives. These figures exclude optional groups and transitive dependencies. Hermes documents a preference for exact pins and optional provider packages, with some ranges still present.

For Charis, aim for zero third-party Python packages in the initial trusted core. Use the standard library for the CLI, bounded JSON messages, SQLite transactions and tests. Verify FTS5 availability before relying on it. Start with plain text so the host needs no PDF, Office or browser parser. Track the interpreter, SQLite build, inference runtime and OS confinement mechanism in the maintenance inventory.

Keep secret scanning, static analysis and dependency audits in development or CI. A new runtime dependency should have a named purpose, a list of privileges it inherits, an update plan and a reason to live in the trusted process. Prefer a maintained security implementation over writing custom cryptography or confinement code to satisfy a package count.

## First build and acceptance criteria

Give Charis three local proposals and ask for unresolved decisions with supporting passages. Interrupt it with an unrelated question, record the owner’s SQLite decision and restart. Ask what remains open and why SQLite was chosen. The answer should distinguish the owner’s decision from the model’s interpretation and cite the original evidence.

1. **Persistent core.** Use a scripted model to exercise interruption, cancellation, atomic recovery and the three regression cases above. Include malformed, oversized and repeated requests. Verify that rejecting a request leaves authoritative state unchanged.
2. **Confined inference.** After the existing benchmark releases the machine, verify the actual runtime’s isolation before using private documents. Test access to a host-only canary file, an unrelated local service, outbound networking and inherited secrets. Use harmless positive controls to prove each probe could detect access. If confinement fails or cannot be verified, keep live inference disabled.
3. **Useful memory.** Repeat the assignment with the real local model. Correct a decision, rebuild the search index and recall it after restart. Include a hostile instruction in a useful document. The fact should remain retrievable without changing permissions or exposing unrelated memory. Record model quality separately from enforcement results.

A future `charis security audit` should report effective permissions, enabled adapters and the results of actual confinement checks. Distinguish passed, failed and unverified checks. A configured sandbox alone cannot establish a pass.

The MVP ends when the owner can resume useful work and the hostile simulator cannot exceed its authority in these tests. Add always-on scheduling next. Revisit messaging, web access, cloud models, voice and Reachy one at a time, each with a documented authorization path, failure behavior and disable switch.
