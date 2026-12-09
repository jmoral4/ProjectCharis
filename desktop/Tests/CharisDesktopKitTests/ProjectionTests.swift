// Standalone native checks so Command Line Tools suffices (no XCTest dependency).
import Foundation
import CharisDesktopKit

private func expect(_ condition: @autoclosure () -> Bool, _ message: String) throws {
    if !condition() { throw CoreError(message) }
}
private func expectRejection(_ operation: () throws -> Void) throws {
    do { try operation() } catch is CoreError { return }
    throw CoreError("Invalid event page was accepted")
}

private actor DraftTransport: CoreTransport {
    private var identity: String
    private var delayedCommand: String?
    private var commands: [String] = []
    private var acknowledgement: CheckedContinuation<Void, Never>?
    private var observer: CheckedContinuation<Void, Never>?
    private var placement: [String: JSONValue] = [:]
    private var decision: [String: JSONValue] = [:]
    func configuredPlacement() -> [String: JSONValue] { placement }
    func reviewDecision() -> [String: JSONValue] { decision }
    func count(_ command: String) -> Int { commands.filter { $0 == command }.count }
    func delayNext(_ command: String) { delayedCommand = command }
    func replaceStore(_ newIdentity: String) { identity = newIdentity }
    init(_ identity: String, delayedCommand: String? = nil) {
        self.identity = identity; self.delayedCommand = delayedCommand
    }
    func waitForSubmission() async {
        if acknowledgement != nil { return }
        await withCheckedContinuation { observer = $0 }
    }
    func acknowledge() { acknowledgement?.resume(); acknowledgement = nil }
    func call(_ command: String, _ args: [String: JSONValue]) async throws -> JSONValue {
        commands.append(command)
        if command == delayedCommand {
            delayedCommand = nil
            await withCheckedContinuation { acknowledgement = $0; observer?.resume(); observer = nil }
        }
        switch command {
        case "configure", "configure_reviewer": placement = args; return .object([:])
        case "review_decision": decision = args; return .object([:])
        case "ping": return .object(["store_id": .string(identity)])
        case "status": return .array([])
        case "inventory": return .array([.object(["provider": .string("scripted"), "label": .string("Simulated"),
            "model": .string("example"), "device": .string("local"), "device_label": .string("Device"),
            "ready": .bool(true), "streaming": .bool(true), "tools": .bool(false), "synthetic_only": .bool(false),
            "cancellation": .string("cooperative"), "roles": .array([.string("answer")])])])
        case "fixtures":
            return .array([.object(["id": .string("new-demo"), "title": .string("A catalog entry"),
                "questions": .array([.string("First"), .string("Second")]),
                "material": .object(["excerpt": .string("Original"), "criteria": .string("Criteria"),
                    "main_instructions": .string("Main"), "reviewer_instructions": .string("Reviewer")])])])
        case "new": return .int(2)
        default: return .object(["admission": .string("dispatched")])
        }
    }
}

@main
struct ProjectionChecks {
    static func event(_ sequence: Int64, kind: String, text: String, request: String? = nil, task: Int64 = 1) -> ChatEvent {
        let key = kind == "turn_started" ? "input" : kind == "paused" ? "reason" : "text"
        let content = String(data: try! JSONEncoder().encode([key: text]), encoding: .utf8)!
        return ChatEvent(id: sequence, sessionId: task, taskId: task, sequence: sequence, turnId: 1, requestId: request, origin: "provider", kind: kind, content: content, time: "fixture")
    }
    static func reconnectAndFinal() throws {
        var ledger = EventLedger()
        let initial = EventPage(sessionId: 1, cursor: 2, events: [event(1, kind: "turn_started", text: "Question"), event(2, kind: "stream", text: "Partial", request: "r1")], hasMore: false)
        try ledger.append(initial, taskId: 1, sessionId: 1)
        try ledger.append(initial, taskId: 1, sessionId: 1)
        try expect(ledger.committed.count == 1 && ledger.cursor == 2, "Reconnect duplicated events")
        try expect(ledger.transcript(activeRequest: "r1").last?.text == "Partial", "Partial stream missing")
        try ledger.append(EventPage(sessionId: 1, cursor: 3, events: [event(3, kind: "answered", text: "Final", request: "r1")], hasMore: false), taskId: 1, sessionId: 1)
        try expect(ledger.transcript(activeRequest: nil).map(\.text) == ["Question", "Final"], "Final answer did not replace partial")
        try expect(ledger.transcript(activeRequest: "r1").map(\.text) == ["Question", "Final"], "Stale status reintroduced partial")
    }
    static func invalidHistory() throws {
        var ledger = EventLedger()
        try expectRejection {
            try ledger.append(EventPage(sessionId: 1, cursor: 1, events: [event(1, kind: "answered", text: "OTHER", task: 2)], hasMore: false), taskId: 1, sessionId: 1)
        }
        try expectRejection {
            try ledger.append(EventPage(sessionId: 1, cursor: 2, events: [event(2, kind: "answered", text: "Gap")], hasMore: false), taskId: 1, sessionId: 1)
        }
        try expect(ledger.committed.isEmpty && ledger.cursor == 0, "Failed history validation mutated transcript")
    }
    static func inertTextAndCancel() throws {
        var ledger = EventLedger()
        let hostile = "<script>alert(1)</script> [link](file:///private/host)"
        try ledger.append(EventPage(sessionId: 1, cursor: 1, events: [event(1, kind: "stream", text: hostile, request: "r1")], hasMore: false), taskId: 1, sessionId: 1)
        try expect(ledger.transcript(activeRequest: "r1").first?.text == hostile, "Text was interpreted")
        try expect(ledger.transcript(activeRequest: nil).isEmpty, "Cancelled partial appeared as an answer")
    }
    static func visibleAndBounded() throws {
        let raw = "[model](example)\nA\u{202E}B\u{2069}\t\u{0}⟦U+200F⟧"
        let visible = "[model](example)\nA⟦U+202E⟧B⟦U+2069⟧⟦U+0009⟧⟦U+0000⟧⟦⟦U+200F⟧"
        try expect(displayText(raw, multiline: true) == visible && displayText(raw) == visible.replacingOccurrences(of: "\n", with: "⟦U+000A⟧"),
                   "Controls or literal marker not visible in grant or destination")
        var ledger = EventLedger()
        let chunk = String(repeating: "é", count: 32_768)
        try ledger.append(.init(sessionId: 1, cursor: 1, events: [event(1, kind: "stream", text: chunk, request: "r1")], hasMore: true), taskId: 1, sessionId: 1)
        try expectRejection {
            try ledger.append(.init(sessionId: 1, cursor: 2, events: [event(2, kind: "stream", text: "a", request: "r1")], hasMore: false), taskId: 1, sessionId: 1)
        }
        try expect(ledger.cursor == 1 && ledger.provisional(activeRequest: "r1")?.text == chunk, "Oversized page partially applied")
        try ledger.append(.init(sessionId: 1, cursor: 2, events: [event(2, kind: "paused", text: "offline", request: "r1")], hasMore: false), taskId: 1, sessionId: 1)
        try expect(ledger.committed.last?.text == "offline" && ledger.provisional(activeRequest: "r1") == nil, "Pause reason or stream cleanup missing")
    }
    @MainActor static func draftsStayScoped() throws {
        let store = ChatStore(stateDirectory: "/unused")
        store.selectedId = 1; store.draft = "FIRST_ONLY"
        store.selectedId = 2; try expect(store.draft == "", "Draft leaked to second chat")
        store.draft = "SECOND_ONLY"
        store.selectedId = 1; try expect(store.draft == "FIRST_ONLY", "First draft lost")
        store.newChat(); try expect(store.draft == "", "Draft leaked to new chat")
    }
    @MainActor static func draftsStayScopedAcrossStores() async throws {
        let first = DraftTransport("first"), second = DraftTransport("second")
        let store = ChatStore(stateDirectory: "/first", client: first)
        await store.refresh()
        store.selectedId = 1; store.draft = "FIRST_PRIVATE"
        store.newChat(); store.draft = "FIRST_NEW_PRIVATE"
        store.stateDirectory = "/second"; store.reconnect(client: second)
        try expect(store.draft.isEmpty, "Reconnect exposed the previous new-chat draft")
        await store.refresh()
        try expect(store.draft.isEmpty, "Second store inherited a new-chat draft")
        store.selectedId = 1; try expect(store.draft.isEmpty, "Second store inherited chat 1's draft")
        store.draft = "SECOND_PRIVATE"
        store.stateDirectory = "/first"; store.reconnect(client: first)
        await store.refresh()
        try expect(store.draft == "FIRST_NEW_PRIVATE", "Original new-chat draft was lost")
        store.selectedId = 1; try expect(store.draft == "FIRST_PRIVATE", "Original chat draft was lost")
        store.reconnect(client: first); await store.refresh()
        store.selectedId = 1; try expect(store.draft == "FIRST_PRIVATE", "Same-store reconnect lost draft")
    }
    @MainActor static func acknowledgementsPreserveEdits() async throws {
        for command in ["ask", "new"] {
            for edit in [false, true] {
                let transport = DraftTransport("first", delayedCommand: command)
                let store = ChatStore(stateDirectory: "/first", client: transport)
                await store.refresh()
                store.selectedId = command == "ask" ? 1 : nil
                store.draft = "SUBMITTED"
                let send = Task { await store.send() }
                await transport.waitForSubmission()
                let before = await transport.count("ping")
                await store.refresh()
                let after = await transport.count("ping")
                try expect(before == after, "Poll interleaved with an unacknowledged submission")
                if edit { store.draft = "NEW_UNSENT" }
                await transport.acknowledge()
                await send.value
                store.selectedId = command == "ask" ? 1 : nil
                try expect(store.draft == (edit ? "NEW_UNSENT" : ""), "Acknowledgement erased edits or retained an unchanged draft")
            }
        }
    }
    @MainActor static func pollBeforeAction() async throws {
        let transport = DraftTransport("first")
        let store = ChatStore(stateDirectory: "/fixture", client: transport)
        await store.refresh()
        store.selectedId = 1; store.draft = "Queued behind refresh"
        await transport.delayNext("status")
        let poll = Task { await store.refresh() }
        await transport.waitForSubmission()
        let send = Task { await store.send() }
        while !store.busy { await Task.yield() }
        let before = await transport.count("ask")
        await transport.acknowledge()
        await poll.value; await send.value
        let after = await transport.count("ask")
        try expect(before == 0 && after == 1, "Submission failed to serialize with an in-flight poll")
        store.details[1] = .object(["session": .object(["fixture_id": .string("new-demo")])])
        try expect(store.selectedFixture?.material?.excerpt == "Original" && store.selectedFixture?.questions.last == "Second",
                   "Fixture material or follow-up was not loaded from the connected Core")

        store.draft = "Belongs to the original store"
        await transport.delayNext("ping")
        let reconnect = Task { await store.refresh() }
        await transport.waitForSubmission()
        let staleSend = Task { await store.send() }
        while !store.busy { await Task.yield() }
        await transport.replaceStore("replacement")
        await transport.acknowledge()
        await reconnect.value; await staleSend.value
        let sent = await transport.count("ask")
        try expect(sent == after && store.error != nil, "A waiting command crossed a store replacement")
    }
    @MainActor static func cancellationAndReviewIsolation() async throws {
        let transport = DraftTransport("original")
        let store = ChatStore(stateDirectory: "/fixture", client: transport)
        await store.refresh()
        store.selectedId = 1
        store.requestCancellation()
        guard let original = store.cancellation else { throw CoreError("Missing confirmation") }
        store.selectedId = 2
        await store.confirmCancellation(original)
        let switched = await transport.count("cancel")
        try expect(switched == 0, "Stale confirmation cancelled a different chat")
        store.selectedId = 1
        store.reviewerSheet = true
        store.reviewExcerpt = "ORIGINAL_EXCERPT"
        store.reviewCriteria = "ORIGINAL_CRITERIA"
        store.reviewerInstructions = "ORIGINAL_REVIEWER"
        store.mainInstructions = "ORIGINAL_MAIN"
        store.newProvider = "original-provider"
        await transport.replaceStore("replacement")
        await store.refresh()
        try expect(store.cancellation == nil && !store.reviewerSheet && store.reviewExcerpt.isEmpty
                   && store.reviewCriteria.isEmpty && store.reviewerInstructions.isEmpty
                   && store.mainInstructions.isEmpty && store.newProvider == "scripted",
                   "Workspace replacement retained prior confirmation, reviewer data or placement")
        store.selectedId = 1
        await store.confirmCancellation(original)
        let stale = await transport.count("cancel")
        try expect(stale == 0, "Stale confirmation cancelled work in the replacement store")
        store.requestCancellation()
        guard let current = store.cancellation else { throw CoreError("Missing current confirmation") }
        await store.confirmCancellation(current)
        let accepted = await transport.count("cancel")
        try expect(accepted == 1, "Current confirmation failed to cancel the selected chat")
    }
    @MainActor static func developmentFixture() async throws {
        guard let state = readLine(), let fingerprint = readLine() else { throw CoreError("Missing fixture") }
        let store = ChatStore(stateDirectory: state)
        await store.refresh()
        guard store.developmentTargets.count == 1, let target = store.developmentTargets.first else {
            throw CoreError("Expected one managed development fixture")
        }
        store.draft = "UNRELATED_DRAFT"
        store.openDevelopment(target)
        guard let draft = store.developmentTarget else { throw CoreError("No development draft") }
        try expect(draft.objective.isEmpty, "A previous draft was imported")
        draft.objective = "Synthetic test. Name a moon."
        draft.fingerprint = fingerprint
        draft.runtime = String(repeating: "a", count: 64)
        await store.startDevelopment(draft)
        guard let id = store.selectedId, store.error == nil else { throw CoreError("Development startup failed") }
        func waitForAnswer(_ count: Int) async throws {
            for _ in 0..<100 {
                await store.refresh()
                if store.selected?.state == "waiting" && store.lines.filter({ $0.text == "42" }).count == count { return }
                try await Task.sleep(for: .milliseconds(50))
            }
            throw CoreError("Missing test answer")
        }
        try await waitForAnswer(1)
        try expect(store.isDevelopment && store.developmentActive && store.readyForChat, "Missing development scope")
        store.draft = "Now invent a lake."
        await store.send()
        try await waitForAnswer(2)
        try expect(store.drafts[0] == "UNRELATED_DRAFT" && store.drafts[id] == "", "Draft crossed chats")
        store.openDevelopment(target)
        try expect(store.developmentTarget?.fingerprint == fingerprint && store.developmentTarget?.objective == "",
                   "Expected cached pin and a fresh composer")
        let stale = store.developmentTarget!
        store.reconnect()
        await store.refresh()
        store.openDevelopment(target)
        try expect(store.developmentTarget?.fingerprint == "", "Pin crossed workspace reset")
        await store.startDevelopment(stale)
        try expect(store.error != nil && store.chats.count == 1, "Stale confirmation started another chat")
        print("Development fixture passed")
    }

    @MainActor static func main() async throws {
        if CommandLine.arguments.contains("--development-fixture") {
            try await developmentFixture()
            return
        }
        try reconnectAndFinal(); try invalidHistory(); try inertTextAndCancel(); try visibleAndBounded(); try draftsStayScoped()
        try await draftsStayScopedAcrossStores(); try await acknowledgementsPreserveEdits()
        try await pollBeforeAction()
        try await cancellationAndReviewIsolation()
        try await remotePlacement()
        try await approvalBindsDisplayedRevision()
        try FilesystemChecks.run()
        print("Native desktop checks passed")
    }
    @MainActor static func approvalBindsDisplayedRevision() async throws {
        let transport = DraftTransport("review")
        let store = ChatStore(stateDirectory: "/fixture", client: transport)
        await store.refresh()
        store.selectedId = 1
        let shown: JSONValue = .object(["id": .string("review-id"), "revision": .int(1)])
        store.details[1] = .object(["review": .object(["delegation": .object(["id": .string("review-id"), "revision": .int(2)])])])
        await store.reviewDecision("approve", proposal: shown)
        let decision = await transport.reviewDecision()
        try expect(decision["revision"]?.integer == 1 && decision["delegation_id"]?.string == "review-id",
                   "Approval silently authorized a proposal newer than the displayed context")
        let raw = "source\n\u{202E}⟦U+200F⟧"
        let provider: JSONValue = .object(["provider": .string("test"), "label": .string("Review"),
            "model": .string(raw), "device": .string("device"), "device_label": .string("Device"),
            "ready": .bool(true), "streaming": .bool(true), "tools": .bool(false), "synthetic_only": .bool(false),
            "cancellation": .string("cooperative"), "roles": .array([.string("reviewer")])])
        store.providers = [try provider.decode(ProviderInfo.self)]
        await store.configureReviewer("test", material: ["excerpt": .string(raw)])
        let grant = await transport.configuredPlacement()
        try expect(grant["material"]?["excerpt"].string == raw && grant["model"]?.string == raw,
                   "Display notation replaced original grant bytes or destination")
    }
    @MainActor static func remotePlacement() async throws {
        let transport = DraftTransport("placement")
        let store = ChatStore(stateDirectory: "/fixture", client: transport)
        await store.refresh()
        let decoder = JSONDecoder(); decoder.keyDecodingStrategy = .convertFromSnakeCase
        store.chats = try decoder.decode([ChatSummary].self, from: Data("""
        [{"id":1,"session_id":1,"title":"Demo","state":"ready","lifecycle_state":"ready","provider":"scripted","model":"scripted-v1","device":"local","mode":"synthetic","queued_count":0,"history_cursor":1}]
        """.utf8))
        store.selectedId = 1
        store.providers = try decoder.decode([ProviderInfo].self, from: Data("""
        [{"provider":"scripted","label":"Scripted","model":"scripted-v1","device":"local","device_label":"This Mac","ready":true,"streaming":true,"tools":false,"synthetic_only":false,"cancellation":"cooperative","roles":["answer","main","reviewer"]},
         {"provider":"relay:device","label":"Relay","model":"loaded-model","device":"device","device_label":"CPU","ready":true,"loaded":false,"streaming":true,"tools":false,"synthetic_only":true,"cancellation":"connection_only","roles":["answer","reviewer"]}]
        """.utf8))
        try expect(store.deviceOptions.count == 2, "Remote device missing from selector")
        try expect(store.placementOptions.count == 1, "Model list includes a different device")
        store.details[1] = .object(["review": .object(["settings": .object(["provider": .string("scripted")])])])
        try expect(!store.canPlaceMain(store.providers[1]) && store.reviewerOptions.contains { $0.provider == "relay:device" },
                   "Reviewer-only structured support was offered for a main")
        await store.configureDevice("device")
        let rejected = await transport.configuredPlacement()
        try expect(rejected.isEmpty, "Device picker bypassed the main role filter")
        store.details[1] = nil
        try expect(store.canPlaceMain(store.providers[1]), "Ordinary answer placement was disabled")
        await store.configureDevice("device")
        let placement = await transport.configuredPlacement()
        try expect(placement["device"]?.string == "device" && placement["model"]?.string == "loaded-model"
                   && placement["provider"]?.string == "relay:device", "Device selection lost actual model placement")
    }
}
