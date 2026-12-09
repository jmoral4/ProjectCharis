# Project Charis

Charis is a local-first personal AI assistant designed to run conversations and delegate work across your own computers. For each chat, you choose the main agent, any reviewer, and the model and device each uses.

**Current MVP** — [Test real models in Mac Desktop](docs/INTERACTIVE-MVP.md). Start a separate development chat with a trusted Windows CPU Relay and use your own non-sensitive prompts. Approve the chat once, then test follow-ups, cancellation and isolation.

**Status** — Core and native Desktop clients for macOS and Windows support durable concurrent chats, authenticated Relays, manual placement and reviewer delegation with scoped context, shared budgets, approval and recovery. Real local inference, Windows Desktop workflows and Mac-to-Windows Relay execution have been validated with bundled synthetic prompts. Production private inference remains disabled pending isolation evidence and independent approval; see [containment status and remaining work](docs/CONTAINMENT-STATUS.md).

Start with [macOS Desktop setup](docs/DESKTOP-DEVELOPMENT.md), [Windows Desktop setup](desktop/windows/README.md), [Relay setup](docs/RELAY-DEVELOPMENT.md) or [reviewer setup](docs/REVIEWER-DELEGATION.md). Verification records cover [Mac compatibility](docs/MAC-WINDOWS-COMPATIBILITY.md), [Windows LAN workflows](docs/WINDOWS-LAN-VALIDATION.md) and [remaining device checks](docs/REMOTE-SMOKE-CHECKLIST.md).

[Product architecture](docs/PROPOSAL-charis-product-architecture.md) · [MVP implementation plan](docs/MVP-IMPLEMENTATION-PLAN.md) · [Long-term goals](goals.md)

## Two chats on three machines

This is the intended release scenario, not a validated three-device setup.
The [two-device exercise](docs/WINDOWS-LAN-VALIDATION.md) used bundled prompts;
ordinary chats still use the scripted providers. Use **Development chat** for free-form model testing.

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
