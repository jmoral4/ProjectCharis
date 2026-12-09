# Desktop and concurrent chats

To type your own non-sensitive prompts on a managed Windows CPU Relay,
use [Development chat](INTERACTIVE-MVP.md#try-it-in-the-app).

For the native Windows WPF client, see [Windows Desktop](../desktop/windows/README.md).
The SwiftUI and Unix socket instructions below apply to macOS.

The clients do not expose identical administration surfaces. On macOS, configure
local inference in the private provider file and manage Relay invitations,
approval and revocation with the CLI. Windows provides native setup dialogs,
but no shared owner endpoint that a separate CLI process can attach to.

Milestone 2 adds a native SwiftUI macOS client, durable per-chat queues, provisional
streaming events and one loopback Chat Completions adapter. The Core remains the
only SQLite owner. Desktop uses the same owner-checked Unix socket as the CLI and
never owns inference jobs. No third-party Python or Swift packages are required.

## macOS menu bar

Hover over a Charis icon to see the component's name and purpose. Click or
right-click it and choose **Quit** to stop just that instance.

| Icon | Component | What Quit does |
| --- | --- | --- |
| Chat bubbles | Charis Desktop | Closes the app. Core keeps running jobs. |
| Processor | Charis Core | Stops the local service and its Mesh listener, pausing unfinished work for recovery. |
| Antenna | Charis Relay | Stops the local Relay and its reconnect loop. Pairing is preserved. |

Core and Relay show their process ID in the menu so you can distinguish
multiple instances. “Running” means the local process is running. Check
`devices` on Core for Relay connectivity and approval. Quitting Relay does
not quit a separately started model server.

Each macOS `serve` command for the console user starts one Apple
`/usr/bin/osascript` child to host its AppKit menu. This keeps the menu
responsive during work and independent of Desktop. The helper exits when
its private pipe closes. No login item or persistent helper is installed.
Other users' headless sessions get no menu. If a menu fails to start or
closes unexpectedly, check the service terminal for a warning and use
Control-C there to stop the service.

## Build and open Desktop

Use macOS 14 or newer and Swift 6 or newer. The development build was checked with
Command Line Tools Swift 6.4.2 on 7 December 2026. Use Python 3.11 or newer for Core;
see [contributor setup](../CONTRIBUTING.md#local-core-development).

```sh
sh scripts/build-desktop.sh
.venv/bin/python -m charis serve
```

In another terminal:

```sh
open desktop/dist/Charis.app
```

For a disposable state directory, pass the same `--state-dir` to Core and the app:

```sh
open desktop/dist/Charis.app --args --state-dir /absolute/path/to/private/state
```

On macOS, use a local state folder under your control: mode `0700` for the
folder and `0600` for its files and Core socket. Select the named folder itself,
not a path containing `.` or `..` components. Core, Desktop, the CLI and
Relay also require **no extended ACL** on the state they open. This includes
SQLite recovery files, locks and configuration such as `providers.json`,
`mesh.json` and `relay.json`. Even an owner-only, deny-only or inherit-only ACL
is refused; Charis does not interpret sharing rules or strip them. If a check
fails, inspect your own folder with `ls -lde` and its contents with `ls -le`.
Changing mode bits alone does not remove an ACL. Choose an unshared location
without inherited ACLs; do not recursively reset permissions on your home
folder. These storage checks do not authorize private model inference.

The connection button at the bottom of the sidebar changes the state folder. That
explicit preference is saved locally; transcripts and drafts are not copied into
a Desktop cache. A normal reconnect continues each in-memory event cursor. A fresh
app launch reconstructs transcripts from committed events, then continues from its
last displayed sequence. A Core store identity change clears reviewer fields,
cached selection and cancellation prompts. In-memory drafts are restored only
for the same store identity. Desktop binds each request to the kernel audit
token of the Core process that answered its latest ping. If a different Core
appears at the same socket path, Desktop refuses the request before sending
it. Refresh the connection and inspect the selected workspace before retrying.

The build script packages the release binary in `desktop/dist/Charis.app`,
ad-hoc signs it and verifies the bundle with `codesign --verify --strict`
before printing its path. This checks local bundle integrity, not publisher
identity or notarization. It does not install login items or publish the app. It uses SwiftPM's
`native` engine because the installed Command Line Tools' default `swiftbuild`
engine did not reliably discover test macros or sign partially rebuilt products.
The native checks are standalone executables, so full Xcode and XCTest are not
required. Swift currently warns that this build engine is deprecated; retest the
default engine when upgrading the toolchain.

## Chat behavior

- **New chat** starts a free-form conversation using Scripted A or Scripted B.
  These are explicitly simulated providers, each with capacity one. Desktop
  intentionally requests the paced scripted reply to demonstrate streaming and
  queueing. It never requests a scripted scenario from a model adapter.
- Select the main model and device independently for each chat. This milestone
  offers **This Mac** and paired Relay devices with reported models. See
  [Relay setup](RELAY-DEVELOPMENT.md). Placement changes are
  refused while the chat has active or queued work. Each dispatched request records
  its actual provider, model and device separately from later settings.
- **Send** during an active turn queues the next question. Each chat runs turns in
  order. Chats on different providers can stream together; chats sharing a busy
  provider show **Queued**. There are at most 16 pending commands per chat and four
  active attempts globally. Waiting for capacity spends no inference call. A
  timed-out local attempt keeps its provider slot until its worker exits, even
  though the chat already shows the timeout.
- **Retry** resumes a paused turn. **Start new turn** appears when its call budget or
  deadline is exhausted. Confirming **Cancel** terminates only the selected chat and cancels its
  pending questions. A cancelled chat cannot be resumed.
- Stream chunks carry attempt IDs and increasing sequence numbers. Desktop renders
  them as provisional plain text, replaces them with the committed answer and drops
  provisional text when work is paused or cancelled. Each client projects new
  events once and keeps only the current attempt's provisional text (at most
  64 KiB of original UTF-8), not a second history of chunk events. Model text never becomes HTML,
  Markdown links, a shell command or a configuration change. If a chunk would
  use storage reserved for recovery, Core pauses that attempt without saving
  the chunk. Use paginated `events` rather than `show` for large transcripts.
- Closing or quitting Desktop detaches it. Core continues both chats. Restarting
  Core pauses in-flight attempts and marks unspent queued commands **interrupted**;
  neither is silently reissued. **Retry queued work** explicitly readmits an
  interrupted command. The original input stays in the durable queue record.
- **Withdraw follow-up** removes one still-pending question without cancelling the
  chat. If a provider goes offline with follow-ups queued, withdraw those questions,
  choose an available placement, and retry the paused turn. No questions move to
  another provider automatically.
- **Configure reviewer** selects the reviewer separately from the main model and
  records the approved excerpt, criteria and both role instructions. The bundled
  **Delegated cache review** demo supplies fixed synthetic material. Its child card
  shows progress/result and supports inspection, revision-bound approval, retry,
  reassignment and continuing without review. See [reviewer setup](REVIEWER-DELEGATION.md).
- The demo menu and its follow-ups come from the connected Core's fixture catalog.
  Inspect all four fields of a bundled review grant before saving. In review
  material, transcript text and placement labels, Unicode control and format
  characters are shown as `⟦U+202E⟧`, for example; a literal `⟦` is doubled.
  Multiline material keeps line feeds. This affects display only: the original
  fields, destination and proposal revision are what Core authorizes.

Schema 3 migrates both earlier store versions transactionally. Existing task,
event, audit, turn, request and checkpoint IDs are preserved. Model/provider fields
are no longer fixed to the scripted provider; queues, session modes, store identity
and bounded stream counters are added. Migration failures roll back without
replacing the store.

Schema 4 removes local-only placement constraints and adds durable devices and
invitations. Existing sessions, queues, checkpoints and audit records are preserved.
The device selector filters models to the selected machine. Saved Relay placements
remain visible as offline after restart until fresh authenticated inventory arrives.

Schema 5 adds reviewer settings, scoped parent/child records and blocked/completed
states. Children are inspected beneath their parent rather than listed as unrelated
chats. Their displayed call count comes from the shared parent turn. A parent waiting
for review can queue follow-ups, but they run only after its current synthesis.

Schema 6 requires each review child's parent turn to belong to its recorded
parent task. A mismatched or half-present pair stops migration without changing
the version-5 records. Core also refuses versioned stores missing required
columns or their original `store_id`; it never invents a replacement identity.

## Configuring a local endpoint

The adapter discovers the catalog with `GET /v1/models`, checks resident models
with Ollama's `GET /api/ps`, and sends streamed `POST /v1/chat/completions`
to an **already running, owner-selected** endpoint. It does not download weights,
start a server, call a model-load API, use a proxy or follow redirects. Configure
one model in `providers.json` inside the private state directory, with mode 0600:

```json
{
  "endpoint": "http://127.0.0.1:8000/v1",
  "model": "owner-selected-small-model"
}
```

Plain HTTP is for credential-free synthetic use only. An optional `api_key`
requires `https://` with a trusted certificate valid for the exact loopback IP.
Core rejects an HTTP configuration with a bearer key **before any inventory or
inference request**. To migrate, configure trusted HTTPS or remove the key if the
endpoint needs no credentials. Keep credentials in the private file, never in the
repository. Only explicit loopback IPs, an explicit port and `/v1` are accepted;
DNS names, URL credentials, query strings and remote addresses are rejected.
Restart Core after editing the file. Endpoint addresses and credentials are not
included in Desktop inventory or provider prompts.

Core refreshes inventory every five seconds and treats it as stale after thirty.
The catalog remains available for setup, but a listing is not proof of residency.
Admission requires the configured model in the catalog **and** its exact name in
the running-model list. A valid list missing that name reports `loaded: false`
(`model_not_loaded`); missing, unsupported or malformed residency data reports
`loaded: null` (`residency_unknown`). Neither permits inference. A failed catalog
check or stale inventory also closes admission without asserting the weights are
absent. An endpoint offering only `/v1/models` is discovery-only.

The adapter repeats the read-only residency check immediately before each
completion, including queued work. This is not an atomic engine reservation:
another client or expiry can change loaded weights after the check. Use a
dedicated idle engine with an operator-controlled model lifecycle; Charis does
not verify shared-engine eviction safety. On the shared development Mac, check
memory and existing inference work first and do not interrupt Sentinel's Qwen4
tests. Neither HTTPS nor residency grants permission to use private data.

The adapter requests streaming with tools disabled and caps ordinary output at 2,048
requested tokens; structured review calls use 4,096. Actual text and answer envelopes
remain byte-bounded. Core checks the size of the complete local HTTP request,
including escaped messages, before charging a call. Every JSON stream chunk,
including the finish chunk, must name the exact configured model. The adapter
rejects tool calls, truncated streams, output-cap finishes and unsupported
streaming responses. A non-streaming response closes admission; periodic
catalog checks do not clear that failure. After fixing the endpoint, use
`inventory --refresh` to allow a fresh attempt if the model is resident. This
does not retry the failed call or prove the server supports streaming.

Ollama's separate `reasoning` deltas are type-checked and cumulatively capped at
64 KiB, then discarded. They never become transcript chunks, saved answers or
checkpoint evidence. Tool calls and other unknown delta fields remain rejected.

Cancellation closes only that request's connection. Core rejects late results and
does not stop the shared inference server. Whether the engine stops computing is
**unverified**; the UI reports connection-only cancellation. The
[live Qwen3/Ollama exercise](LOCAL-MODEL-VALIDATION.md) verifies that cancellation
does not prevent subsequent work and that Core rejects the cancelled answer.
OS containment remains unverified.

### Synthetic-only local inference

Unverified endpoints cannot receive regular chat objectives, pasted questions or
private history. Use the sidebar's demo menu to create a bundled synthetic chat,
select the local model, and press **Run**. Demo chats offer only bundled follow-ups.
Their mode is immutable through owner commands; an existing free-form chat cannot
be converted to a demo or pinned to local inference. No private-use override is
provided by this milestone. Confinement and disclosure-grant support must land
before private workloads are enabled.

The same controls are available in the CLI:

```sh
.venv/bin/python -m charis inventory --refresh
.venv/bin/python -m charis new-demo storage
.venv/bin/python -m charis configure 1 --provider local-openai --model owner-selected-small-model
.venv/bin/python -m charis run 1 --detach
.venv/bin/python -m charis demo-ask 1 0 --detach
.venv/bin/python -m charis events 1 --after 0
```

Replace `1` with the ID returned by `new-demo`. Use the same `--state-dir` on every
command when testing outside the default store. `retry-queue QUEUE_ID` explicitly
retries an interrupted queue item. Execution commands return `queue_id`,
`admission` (`pending`, `dispatched` or `failed`), `request_id` and `reason`;
immediate failures are surfaced even when detached.
CLI and Desktop use IPC protocol 2; restart older Core services before connecting.
For accepted work, the CLI waits on that item and its eventual attempt unless `--detach` is supplied.

## Verification

```sh
.venv/bin/python -W error::ResourceWarning -m unittest discover -s tests -v
swift build --build-system native --package-path desktop --jobs 2
.venv/bin/python scripts/test-desktop.py
```

Python tests cover queue ordering, independent provider streams, cancellation,
budget charges, crash recovery, schema migration and marker isolation. Adapter tests
use a disposable loopback HTTP fixture, including redirect/tool rejection, streaming,
inventory loss and cancellation. They do not contact any existing inference server.

The native checks cover transcript cursors, duplicate and cross-chat events,
provisional-answer replacement, inert text and draft isolation. The native/Core
exercise starts two chats, reconstructs an active transcript in a fresh native
model, cancels one chat and observes the other finish. A second exercise
replaces the Core and state folder at the same pathname between ping and
submission, then verifies that the replacement has no tasks. A separate `CharisPreview`
executable renders the real SwiftUI view using labelled synthetic fixture content
for layout inspection. In a logged-in macOS session:

```sh
swift run --build-system native --package-path desktop CharisPreview --review
```

It briefly opens its own window, then prints the fresh PNG path. The review
destination should display `Review **fixture**` literally and the criteria
should show `⟦U+2066⟧missing-key⟦U+2069⟧`. No Core, model or Relay is needed
for this preview. An explicit output filename must be new; it is not overwritten.
Choose an ACL-free output folder owned by you or root. A group- or world-writable
folder must also have the sticky bit. The PNG is published with mode `0600`.

CI runs Python tests on macOS and Linux, and builds/tests the native client on macOS.
Local verification does not establish live model quality, inference-server isolation
or compatibility with every OpenAI-compatible engine. The adapter follows the
[Chat Completions streaming contract](https://developers.openai.com/api/reference/resources/chat)
and [model inventory contract](https://developers.openai.com/api/reference/resources/models/methods/list);
additional engines need their own contract tests.

### Opt-in live validation

Check active inference processes, local-only listener binding and memory first.
Select an already installed, already loaded model on an idle Ollama engine. The
runner requires explicit endpoint/model arguments and an idle-engine confirmation;
it verifies the loaded model and digest via `/api/ps`. It does not load weights,
start/stop the inference server or use the owner's existing Charis store.

```sh
.venv/bin/python scripts/validate-local-model.py \
  --endpoint http://127.0.0.1:11434/v1 \
  --model qwen3:4b --confirm-idle \
  --output /tmp/charis-live-evidence.json
```

Choose a new output path for each run. The JSON records engine/model identity,
source hashes, checks and synthetic final answers, including failure results.
The runner creates and removes its own private temporary store and Core process.
It intentionally kills that Core during a live stream, then verifies explicit
recovery. It also exercises queued follow-up, cancellation alongside a scripted
chat, input denials and ordered event reconstruction. Ordinary tests check this
workflow against a disposable HTTP fixture and never contact real inference.
Answer quality and containment are separate from the automatic functional result.
