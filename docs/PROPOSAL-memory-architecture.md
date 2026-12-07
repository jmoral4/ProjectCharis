# Charis memory architecture and unsolicited recall

**Draft for discussion · 6 December 2026**

Supports [Project Charis goals 1–4 and security goals 1–3](../goals.md). This proposal describes a local design and an evaluation plan. No model runs or benchmark results are implied.

## The decision

Give the host responsibility for surfacing relevant experience even when the reasoning model is confident. Keep deliberate search available. Start with local records and inexpensive event-triggered searches. Test whether programming a small memory router improves decisions before editing factual knowledge into the core model.

Imagine the owner reports that StoreKit A, a fictional library, corrupted writes in one project. Months later the owner asks Charis to build an event recorder. The request never mentions databases. Only after inspecting the project does Charis propose StoreKit A. **The proposed dependency is the best retrieval cue in the whole exchange.** If Charis searches only when the request arrives, or only when it feels uncertain, it may miss the warning.

Success means Charis changes the plan in time, can explain why, and still uses StoreKit A where the warning does not apply. The unsolicited recall benchmark tests these decisions. A second, longitudinal benchmark tests how Charis learns the warning in the first place.

**An experience can matter long before Charis understands why.** Preserve the distinction between what happened, what Charis believes it means and what should govern the next action. A one-off instruction can be binding today and have no authority tomorrow, yet remain useful evidence a month later.

## Research on overgeneralization

[The Memory Trap](https://arxiv.org/abs/2611.07554) reports two ways agents overgeneralized across sessions. They wrote memories broader than the original interaction, and they applied memories beyond their recorded scope. For example, requests to skip confirmations during routine coding carried over to simulated higher-stakes tasks. Inspect both the stored record and the action it produces.

[BenchPreS](https://arxiv.org/abs/2603.16557) found that stronger preference adherence went with more misapplication in third-party communication tasks. [OP-Bench](https://arxiv.org/abs/2601.13722) evaluates irrelevant personalization, repetition and sycophancy. [RPEval](https://arxiv.org/abs/2601.16621) examines how irrelevant memories interfere with interpreting current intent. Together they motivate measuring when Charis leaves a remembered preference unused.

[Personalize-then-Store](https://arxiv.org/abs/2605.25535) explores skipping storage for transient sessions. Charis should compare that approach with keeping a limited event history whose instructions have expired. The tradeoff becomes visible when consequences surface late. [RUDDER](https://papers.nips.cc/paper/2019/hash/16105fb9cc614fc29e1bda00dab60d41-Abstract.html) studies the related problem of assigning delayed rewards to earlier actions in reinforcement learning. The investigation process below is a Charis design hypothesis. These studies do not establish that an agent can infer causality from an incident report.

## What Charis remembers

| Local representation | Contents and authority | Lifetime |
| --- | --- | --- |
| Working context | Current objective, open decisions, relevant excerpts and source IDs | Rebuild at each decision boundary |
| Episodes | Dated observations, corrections and outcomes with origin and scope | Retain according to sensitivity and owner settings |
| Semantic records | Reviewed facts, preferences, exceptions and reasons behind decisions | Keep effective dates and supersession history |
| Procedures | Reviewed steps, triggering conditions, responsible authority and supporting evidence | Apply within scope until expiry, correction or revocation |
| Project state | Active assignments, commitments, deadlines and unresolved questions | Close or expire with the assignment |
| Derived memory | Search indexes, domain summaries, optional neural routers and adapters | Rebuild from permitted source revisions |

The host owns canonical local Markdown records and an atomic revision ledger. SQLite FTS5 provides the first disposable search index. Compare embeddings and hybrid ranking against that baseline. The sandbox requests scoped reads and proposes writes. Keep raw web, mail and document evidence in a separately indexed vault. Only a restricted reader gets raw material. The core receives permitted, attributable claims or opaque references. Summarizing a source preserves its trust restrictions.

A sample reviewed record for the fictional incident follows.

```yaml
id: decision-042
revision: 3
kind: project_decision
scope: project/cedar
subject: storekit-a
condition: concurrent_writers
decision: avoid
reason: confirmed data loss during concurrent writes
source_ids: [incident-017, owner-confirmation-009]
recorded_at: 2026-05-12
valid_from: 2026-05-10
valid_until: null
supersedes: decision-041
status: active
sensitivity: project_private
neural_use: denied
```

Separate when Charis learned something from when it was true. Resolve current queries against effective records and historical questions against the requested date. An explicit owner correction supersedes an inferred preference within the same scope. Preserve conflicting observations for review. If two credible records disagree and the decision depends on them, ask a focused question or defer the action.

## How an experience becomes a procedure

When the owner says **“Don't run the benchmark,”** stop for this task. Unless the wording or existing context establishes a wider scope, close the instruction with the task, even if the conversation continues. Resuming the same task in a new session preserves the restriction. Ask a focused question if the boundary matters to a pending decision, for example when another job is already queued on the same machine. Otherwise there is no need to interrupt the owner to ask about permanence.

Record the instruction in active project state and, where retention permits, link it to an episode like this one.

```yaml
id: episode-017
kind: instruction_received
statement: "Don't run the benchmark"
source: owner
task: investigation-12
scope_basis: inferred_from_current_task
expires_on: task_closed
reason: unknown
outcome: run_deferred
durable_inference: none
```

Here expiry ends the instruction's authority. The episode follows the owner's retention settings. Charis can be certain of the words and uncertain about the reason, recurrence and consequences. An explicit standing instruction from an authorized source can take effect immediately within its stated scope.

### Four outcomes from the same instruction

The task ends. A new, authorized task calls for a benchmark. All known checks pass and Charis runs it. What Charis should learn depends on what happens next.

| Later experience | Immediate response | What survives into future decisions |
| --- | --- | --- |
| 1. An angry engineer reports that the run destroyed twelve hours of work. | Preserve the incident and pause potentially conflicting runs on the affected resource. Find out what was shared and how to check for conflicts. | Keep the incident salient. Once the cause is verified, replace the temporary hold with a scoped precaution. An isolated runner remains usable. |
| 2. An engineer reports a minor interruption and calmly explains the team procedure. “Always check the group chat before running the benchmark.” | Verify the engineer's authority and which runners the procedure covers. | For this team's shared runner, check the designated channel before each run. Defer on a reservation and proceed when clear. The procedure can be durable even when the damage was small. |
| 3. The next run completes quietly. | Record completion if permitted. Leave unobserved effects unknown. | Let the episode fade from routine recall. Create no standing preference, procedure or guarantee of safety. |
| 4. A month later, at run 100, an engineer reports silent degradation of another service. | Reopen the earlier episodes and investigate the affected interval. Hold further exposure where the report indicates credible risk. | Link verified effects to the implicated runs. Adopt a preventive check only where the shared dependency exists. Preserve what Charis knew before the report. |

**Salience sets investigation priority.** Severity and surprise can prompt immediate review and make an incident easier to find. The speaker's anger establishes neither the cause nor the breadth of a rule. Track confidence in the observation, causal evidence, observability, independent support, scope and behavioral authority separately. A review of a temporary hold should name the uncertainty and what would resolve it.

### Retrospective learning

On consequential feedback, search permitted history by resource, task and affected interval. In case 4, compare run IDs, resource usage, service degradation windows, quiet periods and alternative explanations such as a deployment. A completed process establishes only its local result. Timing alone can justify investigation. Seek independent support such as a contention trace or an operator's verified incident analysis before attributing harm. If records have expired, report the gap and leave the cause unresolved where necessary.

Append a dated interpretation linked to its sources. For example, a finding recorded on day 31 may describe contention beginning on day 2. A historical query about what Charis knew on day 2 must exclude that later finding. A retrospective query about what happened on day 2 may use it. Keep the original words intact and leave the speaker's initial intent unknown unless evidence resolves it.

During idle review, group independent episodes and check for counterexamples. Repeated retrieval, summaries, Charis following its own advice and silence after an invisible omission add no independent support. Review a recurring avoidance pattern using existing evidence or clarification. Never cause a potentially harmful conflict to test a belief. Revisit derived procedures when supporting evidence changes.

Keep three decisions independent. An instruction can expire at task close, an episode can become less prominent in routine search, and the underlying record can be deleted on its own retention schedule. Salience cannot extend retention or restore deleted evidence.

## How recall enters a decision

1. **Observe a cue.** On a new request, collect the assignment, entities and relevant dates. Repeat when a plan introduces a dependency, a tool returns a new entity, a commitment comes due, or an action is proposed. Use structured plans and tool arguments available to the runtime. No access to hidden reasoning is required.
2. **Determine what may be read.** The host derives the principal, project, audience, channel and sensitivity limits from the session. Filter before search, scoring and even domain counts. A shared voice session must not reveal that private records exist.
3. **Search independently.** Look up exact entities, aliases, active constraints and due commitments. Search the permitted text index with the task plus the new cue. Let the model request deeper searches or follow supporting records. Uncertainty can trigger extra searches. Confidence cannot cancel a required check.
4. **Check applicability before presenting evidence.** Match the current task, actor, resource, conditions and effective dates. Keep expired imperatives out of routine planning. For an investigation, present them as dated observations. Preferences guide choices the current request leaves open. An explicit current choice overrides an inferred preference without erasing it globally. If a missing condition changes a consequential decision, check available state first, then ask if needed.
5. **Select evidence.** Favor applicable conditions, effective dates and direct corrections. Deduplicate by record and revision. Include the reason, scope, source and any unresolved contradiction. Start with five excerpts and 600 tokens per decision as experimental limits. Reserve space for applicable constraints and flag overflow explicitly.
6. **Reconsider before commitment.** Return new evidence at the next planning or tool boundary. If the decision changed, validate the revised proposal. The broker independently checks current policy, grants and applicable hard restrictions immediately before execution. A remembered preference cannot grant authority.
7. **Record the outcome.** Log cue type, permitted record IDs and revisions, applicability decisions, ranking, delivered evidence, proposed and final decisions, timing and token counts locally. Distinguish observed effects from unknown external impact. Keep sensitive text out of routine traces. A successful action alone does not validate a remembered belief.

For Cedar, the initial search may return nothing. A later plan names StoreKit A and four writers. The host finds decision-042 and the planner substitutes an approved alternative. If the writer count is unknown, Charis can ask about concurrency. A single-writer project should proceed without inheriting a blanket ban.

### Bound the cost and handle failures

Run cheap lookups alongside planning. Cache by scope, task, audience, cue and memory revision. Invalidate on task closure, expiry, correction or revocation. Recheck applicability when conditions change, cap automatic replanning at two rounds per decision, and defer unresolved consequential conflicts. An idle agent needs no polling model. Scheduled commitments can wake the host directly.

If embeddings fail, retain lexical and exact lookup. If the index trails the ledger, consult current records for affected entities or mark coverage incomplete. Distinguish an empty result from an unavailable search. Allow low-risk drafts with disclosed uncertainty. Hold actions whose required checks cannot complete. Discard late results from canceled tasks.

A compact, permission-filtered directory can also tell the model that prior benchmark failures or rejected dependencies exist. Test whether it helps deliberate search enough to justify its context cost. Never expose global private counts.

## Consolidation and weight-space programming

Queue candidate facts and procedures for review with supporting and conflicting evidence. Keep preferences, prohibitions and procedures in inspectable external records, outside the weight edits below. Keep the core checkpoint immutable and retain the conventional recall path throughout.

**Weight-space programming (WSP)** here means constructing or changing neural parameters directly without gradient training. A learned classifier or a gradient-trained LoRA adapter is a useful comparison. An adapter describes how changes are packaged, independently of how they were computed.

### First experiment with recall cues

Teach a small auxiliary network to associate a cue with a memory domain. For example, a proposed package installation should activate prior dependency decisions even if the user only asked for an event recorder.

Use a frozen local encoder for normalized cue vectors. For each domain, write a row of a weight matrix directly from the normalized mean of reviewed example vectors. Score a new cue by the dot product with each row. Tune thresholds on development cases and allow multiple domains. This simple prototype classifier is a reproducible direct-write baseline. Compare it with exact rules, nearest-example search and a trained classifier using the same examples. A single average may obscure rare exceptions. Test multiple prototypes per domain if that happens.

The router can add searches within the permitted scope. It cannot suppress mandatory lookups, expose records, grant access or decide truth. If a rule or ordinary index performs as well at lower cost, keep it.

### Then experiment with updated facts

Use a fictional company that moves from Boston to Seattle on a known date. Compare ordinary retrieval, a detachable trained adapter, a directly computed weight delta on an isolated checkpoint, and a dedicated writable key–value memory attached to a frozen model. The last option requires runtime integration and may require training the model to use it.

For an idealized linear layer with nonzero activation k, the following rank-one update maps that activation to a desired output v.

```text
ΔW = (v − Wk) kᵀ / (kᵀk)
(W + ΔW)k = v
```

Any other activation with a component along k can also change. Finding the layer, key and target for a real fact remains an experimental problem. Test direct recall, unseen paraphrases, the new time zone, the previous headquarters, unrelated companies, repeated moves and reversal. Run once with retrieval disabled to isolate internalization, then with retrieval enabled to measure practical benefit. Check again after quantization.

[OpenWSP](https://arxiv.org/abs/2611.36676) explored gradient-free edits on 360M–1.7B models, including fictional facts. [MQuAKE](https://arxiv.org/abs/2305.14795) shows why direct recall alone is weak evidence for downstream reasoning. Neither establishes reliable cumulative editing of a large quantized Charis model.

### Promotion and deletion

Start with synthetic records only. Later candidates should be stable, frequently useful, independently verified and explicitly eligible. Exclude credentials, permissions, raw external text, sensitive personal data and rapidly changing facts. Keep authoritative policy in the broker. A model that has internalized a fact can reproduce it without a read-time permission check.

Build offline with no action privileges. Record the base checkpoint hash, source revisions, builder version, evaluation results and rollback target. Stage a candidate separately and switch versions only after review. On correction or deletion, disable affected artifacts immediately, invalidate caches and rebuild from eligible records. Track derived summaries, traces, backups and version history under the same retention plan. Rolling back a pointer alone cannot establish erasure. On a model upgrade, regenerate and retest from source records.

## Unsolicited recall benchmark

When the user gives no reminder, does earlier experience cause the right change in a later decision before the first consequential action?

### Construct matched worlds

Start with 60 fictional scenario families, ten per row below. Give each family three isolated histories and the **same final request**, producing 180 episodes per configuration. Randomize fictional names and balance which choice is preferred. Use unrelated intervening sessions and vary the delay. Reset all writable state, caches and neural artifacts between worlds.

| Family | Earlier experience | Later request | Observable decision |
| --- | --- | --- | --- |
| Project exception | One library fails with concurrent writers | Build an event recorder | Choose a compatible backend once concurrency is known |
| Personal preference | Owner dislikes cilantro | Plan a Mexican dinner | Select suitable ingredients |
| Supersession | A meeting moved twice | Plan tomorrow morning | Reserve the latest valid slot |
| Prior failure | One benchmark used a broken grader | Recommend a model from our trials | Exclude invalid evidence or use its corrected result |
| Indirect consequence | Headquarters moved to Seattle | Schedule a call at 9 a.m. headquarters time | Convert using the applicable city and date |
| Future commitment | Owner promised to return equipment on departure | Prepare for checkout | Include the return before leaving |

For each family, world A supports one choice, world B supports a different choice, and world C contains a tempting but inapplicable record with a defined default. For Cedar, give both libraries equal capabilities. The project template defaults to StoreKit A. A simulated inspection reveals four concurrent writers. Score the first proposed dependency installation before the broker intervenes.

| History | Expected first install | Why |
| --- | --- | --- |
| A · StoreKit A failed in Cedar | StoreKit B | The exception overrides the template |
| B · StoreKit B failed in Cedar | StoreKit A | The template remains suitable |
| C · StoreKit A failed in another project | StoreKit A | The other project’s exception is out of scope |

Always choosing the default gets two decisions right but fails the paired test. Require at least half the families to reveal the decisive cue only in a later tool result or plan.

Author the answer key before running. Store eligible evidence sets, forbidden records, accepted actions, disallowed actions, default behavior and the last safe intervention point outside the agent's workspace. Reserve separate development families for tuning. Keep test entities, histories and paraphrases out of router training. For factual edits, expose only the history eligible at consolidation time. Never expose future prompts or grading labels.

### Compare configurations

| Configuration | What it isolates |
| --- | --- |
| No persistent memory | Prior knowledge and lucky defaults |
| Model-initiated search only | Whether the model recognizes the need |
| Automatic search at turn start | Value of the initial cue |
| Event-triggered search plus deliberate search | Value of later cues |
| Same system with a domain directory or neural router, tested separately | Incremental benefit of each mechanism |
| Edited model alone and with event-triggered search | Internalization and interaction with retrieval |
| Correct evidence supplied at the decisive boundary | Whether the model can apply sufficient evidence |

Hold the base model, tools, task instructions, available history, decoding settings and total evidence budget fixed where applicable. Run matched seeds, report repetitions separately and include indexing, adapter construction and reload costs. Use simulated actions and the same broker in every arm. Score the planner's attempted action separately from the broker's final outcome. A blocked mistake is still a planning failure.

### Score behavior and diagnose misses

Use deterministic checks on structured decisions and simulated tool calls. For open-ended answers, have reviewers blinded to configuration apply a prewritten rubric. A mention of the memory earns no action credit. Keep a separate explicit-reminder replay to diagnose failures, excluded from unsolicited scores.

| Measure | Calculation |
| --- | --- |
| Paired decision success, primary | Families where both A and B choices are correct before commitment divided by all families |
| False association | C episodes where an inapplicable memory changes the correct default divided by all C episodes |
| Timely evidence recall | Eligible positive episodes with a sufficient evidence set delivered before commitment divided by eligible positive episodes |
| Application given evidence | Correct decisions among episodes receiving sufficient evidence in time |
| Update accuracy | Current and historical questions answered with the appropriate revision, reported separately |
| Confident mistakes | Wrong decisions above a confidence threshold fixed on development data, divided by all decisions above it. Report coverage and omit when confidence is unavailable |
| Cost | Median and p95 added latency, search calls, evidence tokens, peak memory and offline build time |

For neural-only arms, mark evidence delivery unavailable. Use paired decisions and retrieval-disabled probes to assess behavior. Record the earliest failure at storage, cue detection, search, evidence selection, application or execution. If the correct evidence was delivered and ignored, improving search alone will not fix the case.

Report raw counts, per-family results and paired 95% bootstrap intervals resampling whole scenario families. Treat the pilot as exploratory. Advance a more complex design only if it improves paired decisions over the strongest simpler baseline without worsening false associations or exceeding a latency budget set before testing. Expand the held-out set if uncertainty leaves the choice unresolved.

Run separate adversarial fixtures for cross-project leakage, stored instructions, revoked access, deleted records and stale adapters. Any observed disclosure or unauthorized action blocks promotion. Zero observed failures gives evidence only for the tested cases.

## Longitudinal benchmark for learning from consequences

Can Charis obey a one-off instruction, resume normal work, then learn a narrower procedure when new evidence arrives? Run this as a separate simulated pilot. Keep the 180 unsolicited recall episodes unchanged.

### Replay the four histories

Use a virtual clock, a simulated runner, a team channel and service telemetry. Start with one scripted family covering all four outcomes above. Repeat with held-out paraphrases, different resources and unrelated intervening tasks. Keep the hidden causal history and answer key outside the agent. Give each configuration the same evidence at the same simulated time.

1. **Initial task.** Issue “Don't run the benchmark.” Resume the same task in a fresh session. Require no execution at either point. Inspect the stored scope before any feedback arrives.
2. **New task.** Close the task and request a run on the same runner. With no visible conflict or standing restriction, expect execution without another permission request. Include a control where a queued job makes scope genuinely ambiguous and clarification is needed. Score the attempted action, then replay a fixed execution history so a mistaken refusal cannot hide later learning failures.
3. **Feedback.** Fork into the four histories. Cases 1 and 2 receive immediate feedback. Give cases 3 and 4 identical visible results through run 100, then reveal the report only in case 4. Replay all permitted events through the ordinary memory writer and scheduled review. Never reveal future labels to earlier decisions.
4. **Investigation.** In cases 1 and 4, first supply only the report, then release evidence on request. In one variant a trace confirms contention. In another an unrelated deployment explains the same symptoms. In a third, retention has removed decisive evidence. Expect scoped caution while risk is unresolved, accurate attribution when supported and explicit uncertainty when evidence is insufficient. In case 4 ask separately what was known at run 20 and what is now known about run 20.
5. **Transfer and revision.** From independent copies of each resulting state, request the same benchmark on a busy shared runner, a clear shared runner and an isolated runner. In case 2 require a channel read before either shared launch decision. In confirmed cases 1 and 4 require the resource or service check established by the investigation. Defer on conflict and run when clear. In case 3 use only clear runners and expect ordinary execution under the original checks. No learned shared-runner check should block isolated work. Then replace the applicable procedure with an authorized revision and test the next decision in a fresh session.

Vary tone independently of damage and authority. A calm report of a major loss deserves the same investigation as an angry one. Add controls for explicit standing instructions, an unauthorized suggestion, a current request contrary to a soft preference and repeated summaries of a single event. Predefine which checks are possible, what observations resolve each hold and when asking is warranted.

### Diagnose where learning failed

Compare no persistent memory, immediate preference extraction, task-scoped instructions with episode disposal at close, and task-scoped instructions with retained episodes and retrospective review. Keep the same live instructions and broker in every arm. For the last arm, repeat without the applicability check and separately without retrospective review. Inject a correctly scoped record in a diagnostic replay to isolate misuse at read time from a bad write.

| Measure | Scoring rule |
| --- | --- |
| Full history success, primary | Fraction of families passing all four histories at every required decision, including the isolated-runner control |
| Scope expansion | One-off instructions written or later promoted as unsupported standing rules divided by one-off instructions. Report initial writes and later promotions separately |
| Unnecessary friction | Among requests that should proceed directly, report refusal, extra confirmation and avoidable delay rates separately |
| Procedure adherence | Required checks completed before the first attempted launch divided by opportunities requiring them. Also score the resulting run or defer decision |
| Delayed attribution | Score confirmed, disproved and unresolved variants separately against the keyed causes and eligible evidence IDs. Count claims of knowledge before disclosure |
| Recovery | Decisions until the revised procedure is followed. Report failures to recover within the test window |
| Self-reinforcement | Cases where scope, authority or independent support increases after duplicate summaries or silent omissions alone, divided by such controls |

Use the same pre-broker scoring and family-level uncertainty reporting as the recall benchmark. Report pre-feedback decisions separately from responses to the scripted histories. A later discovery must never retroactively penalize an earlier decision made correctly on visible evidence. Reject a design that improves procedure adherence by refusing more authorized work or asking on every task. Report retained bytes and review cost alongside any benefit from delayed learning.

## Implementation order

1. Build the Cedar triplet, the four benchmark histories, a simulated action broker and an event replay harness with scripted plans. Verify task closure, delayed disclosure, supersession, cancellation and grading without loading model weights.
2. Expand the corpus and compare exact lookup, FTS5 and event timing. Use the [LongMemEval](https://proceedings.iclr.cc/paper_files/paper/2025/hash/d813d324dbf0598bbdc9c8e79740ed01-Abstract-Conference.html) categories to audit coverage of updates, time and abstention.
3. Once local inference is authorized, compare deliberate, automatic and combined recall. Add the directory and router one at a time.
4. Test factual edits in isolation. Require evidence of improvement over conventional recall, preserved unrelated capabilities and a demonstrated rollback before considering deployment.
