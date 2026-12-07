# Charis Desktop and distributed agents

**Product architecture proposal · December 6, 2026**

Charis is a personal assistant that can keep working after you close its window. From Charis Desktop, you can talk to Charis, start an independent conversation with a model of your choice, or assemble a team of agents across machines you own. Each conversation has its own model choices, permissions and history.

Build Desktop, Core, CLI and Relay together in Project Charis. Ship Relay as a small, independently installable program. **Sentinel AI remains a separate, purpose-built security product** with its own repository, releases and operating policies.

## Two conversations on three machines

Imagine HY4 is midway through a long research answer and using most of the Mac’s unified memory. You open a second chat on the same Mac, select Qwen4 on the development desktop and add Inkling-2-mini on the laptop as a reviewer. Both conversations keep running.

| Conversation | Role | Model | Device |
| --- | --- | --- | --- |
| Research | Main agent | HY4 | Mac |
| Development | Main agent | Qwen4 | RTX desktop |
| Development | Reviewer | Inkling-2-mini | RTX laptop |

These placements illustrate a user choice. Each machine would advertise the models and capacity available in its actual configuration.

Qwen4 asks the reviewer to check a proposed change. Core sends the laptop the change and the review criteria. Desktop shows the review beneath the development conversation, where you can inspect it or cancel it. When the result arrives, Qwen4 incorporates it into its answer. The research conversation keeps its own context and its place on the Mac.

If the laptop sleeps, Desktop marks the review as interrupted. You can wait for the laptop, choose another device or let Qwen4 finish with the review outstanding. The transcript records which work actually completed.

## Components and responsibilities

| Component | Responsibility |
| --- | --- |
| **Charis Core** | Runs on the host. Owns identity, local memory, sessions, assignments, scheduling, permissions and the record of each delegation. |
| **Charis Desktop** | Presents chats, projects, agent choices, device capacity and live progress. Lets you inspect results, intervene and resume work. |
| **Charis CLI** | Gives terminal users and scripts access to the same sessions, device inventory and controls through Core. |
| **Charis Relay** | Runs on a paired machine. Reports available models and resources, enforces local limits and forwards authorized requests to local inference engines. |
| **Charis Mesh** | Names the collection of paired devices visible to Core. Core maintains membership and coordinates work. |

Core stays available between model calls. It can accept a new chat, record a result or wake a scheduled assignment while the host GPU is busy. A preferred local model can handle Charis’s own work whenever capacity allows. Each chat can independently select its main model, including one running entirely on another machine.

```mermaid
flowchart LR
    Desktop[Charis Desktop] --> Core[Charis Core on Mac]
    CLI[Charis CLI] --> Core
    Core --> Local[Mac inference engines]
    Core --> Broker[Approved cloud access]
    subgraph Mesh[Charis Mesh]
        Dev[Relay on RTX desktop] --> Q[Qwen4]
        Laptop[Relay on RTX laptop] --> I[Inkling-2-mini]
    end
    Core --> Dev
    Core --> Laptop
```

The arrows show who assigns work. A Relay can initiate the authenticated connection back to Core and keep its inference server accessible only on that machine.

## Choosing an agent team

For each role, Desktop lets you choose three things independently.

- **Agent** defines the assignment, instructions, tools and permissions. A reviewer might receive a patch and return comments, while the main agent owns the final answer.
- **Model** selects the model and variant used for that role. A provider adapter translates requests for an existing engine such as llama.cpp, Ollama, Strata or Maya, according to the features that engine exposes.
- **Device** pins inference to a machine or lets Core recommend a compatible one. Access to a project directory is a separate permission. A model on the desktop can review a selected file from the Mac while the repository stays on the Mac.

Save a combination as a team preset. Starting a chat from that preset copies its role choices into the new session. Later edits to the preset apply to future chats. Desktop shows the actual model and device used for every run.

Core can also offer approved cloud models for individual roles. Before sending local material to an external provider, Core checks the session’s disclosure permissions and presents any newly requested disclosure for approval. A sleeping Relay alone never authorizes a cloud request.

## Placing work without interrupting another chat

Start with manual placement. Add recommendations once Relays can report loaded models, available memory, active requests and context limits. Core first checks whether a device is authorized and supports the requested model and tools. It then estimates whether the new context and concurrent work fit alongside existing sessions.

Desktop should explain the decision in terms the user can act on. In the example above, it might show “Qwen4 is loaded on the desktop” and “Using the Mac would unload HY4.” When capacity is unknown, show that uncertainty. Protect active sessions by default and offer a queue when every eligible device is busy.

Two roles can share a loaded model when the engine supports concurrent requests. Core keeps their histories and permissions separate. Each Relay checks capacity again when accepting a task, since another application may have claimed memory after the last report.

## Sentinel AI operates independently

Sentinel owns monitoring, scanning, evidence collection, device baselines, findings and alerts. It must continue collecting evidence and delivering its own alerts when Charis is offline or every model is busy. It controls its own credentials, storage, retention and authorization decisions.

An optional future integration could answer “Did anything unusual happen overnight?” through a read-only request for an approved summary. Sentinel would return observations, evidence references and gaps in coverage. Charis could explain the findings and distinguish its interpretation from Sentinel’s observations. Sentinel would decide what it may disclose, and the user would decide whether to retain any of it in Charis memory.

Both products should install, upgrade and operate independently. The first distributed Charis release can be demonstrated with Sentinel absent.

## Proposed delivery order

Keep the durable assignment and restart test from the [local MVP plan](MVP-IMPLEMENTATION-PLAN.md). The proposed change in priority is to demonstrate concurrent chats and delegation early, while the broader [personal assistant goals](../goals.md) develop around the same Core.

| Milestone | What the user can verify |
| --- | --- |
| 1. Core and CLI | Create an assignment, restart Core and recover its history and pending work. |
| 2. Desktop | Run two independent chats, close Desktop and reconnect to the active sessions. |
| 3. Relay | Pair a machine, inspect its model inventory, select a remote model and stream its answer. |
| 4. Distributed agents | Run the three-machine example, interrupt the laptop and recover the review without duplicating the result or disturbing research. |
| 5. Placement recommendations | See why Core recommends a device, override its choice or queue a task while an active model stays loaded. |
| 6. Personal assistance | Add evidence-backed recall, scheduled work, voice and physical devices under the same permission model. |

**The first distributed MVP ends at milestone 4.** A successful demonstration shows both chats making progress at once, a parent model delegating to a second machine, and the result returning to the correct conversation. The user can identify which model ran where and recover from a disconnect. This first release uses existing inference servers, a versioned Relay protocol and explicit placement.
