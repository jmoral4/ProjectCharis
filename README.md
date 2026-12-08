# Project Charis

Charis is a local-first personal AI assistant designed to run conversations and delegate work across your own computers. For each chat, you choose the main agent, any reviewer, and the model and device each uses.

**Status** — Core and native macOS Desktop support durable concurrent chats, authenticated Relays and manual placement. Milestone 4 adds model-initiated reviewer delegation with scoped context, shared budgets, approval, reassignment and recovery. Real Qwen3 inference through a local TLS Relay validated both completed and skipped reviews. The two Windows RTX hosts still need their [remote smoke/integration checks](docs/REMOTE-SMOKE-CHECKLIST.md); private workloads remain blocked pending containment verification. See [reviewer setup](docs/REVIEWER-DELEGATION.md), [live review results](docs/REVIEWER-VALIDATION.md), [Relay setup](docs/RELAY-DEVELOPMENT.md) and [Desktop setup](docs/DESKTOP-DEVELOPMENT.md).

[Product architecture](docs/PROPOSAL-charis-product-architecture.md) · [MVP implementation plan](docs/MVP-IMPLEMENTATION-PLAN.md) · [Long-term goals](goals.md)

## Two chats on three machines

Imagine HY4 is using most of your Mac’s memory for a research chat. You open a development chat in the same window, choose Qwen4 on your RTX desktop and assign Inkling-2-mini on your laptop to review a patch.

The reviewer receives the selected patch and review criteria. Its findings return to the development chat while research continues. If the laptop sleeps, you can wait, reassign the review or finish without it. Closing the window leaves both chats running.

## How the components fit together

| Component | Role |
| --- | --- |
| **Charis Core** | Runs on the host and manages sessions, permissions, model requests and recovery. |
| **Charis Desktop** | Lets you choose models and devices, follow progress and intervene in a running task. |
| **Charis CLI** | Gives terminal users and scripts access to the same sessions and controls. |
| **Charis Relay** | Runs on each paired computer, reports available models and forwards approved requests to its local inference server. |

**Charis Mesh** is the collection of devices paired with Core. The first release uses manual placement. Hardware-aware recommendations, long-term memory, scheduled work, voice and robotics follow in later milestones.

Sentinel AI is a separate security application with its own release cycle. Charis runs independently of Sentinel.

## Design and development

- Start with the [first Core and CLI change](docs/MVP-IMPLEMENTATION-PLAN.md#first-change-in-milestone-1) and the [contributor setup](CONTRIBUTING.md).
- See the [security review](docs/SECURITY-REVIEW-OpenClaw-Hermes.md) for the regression tests behind the MVP.
- Explore the longer-term proposals for [memory](docs/PROPOSAL-memory-architecture.md) and [root of trust](docs/PROPOSAL-root-of-trust.md).

The original research blueprint is available in Git history at `7a12772:README.md`. Its [bibliography](docs/REFERENCES.md), [diagram source](docs/architecture.mmd), [architecture diagram](docs/architecture.png), [inference chart](docs/local-inference.png) and [cost chart](docs/api-costs.png) are historical references.

[Apache License 2.0](LICENSE)
