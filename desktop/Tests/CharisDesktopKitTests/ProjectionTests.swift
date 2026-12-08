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
    let identity: String
    let delayedCommand: String?
    private var acknowledgement: CheckedContinuation<Void, Never>?
    private var observer: CheckedContinuation<Void, Never>?
    private var placement: [String: JSONValue] = [:]
    private var decision: [String: JSONValue] = [:]
    func configuredPlacement() -> [String: JSONValue] { placement }
    func reviewDecision() -> [String: JSONValue] { decision }
    init(_ identity: String, delayedCommand: String? = nil) {
        self.identity = identity; self.delayedCommand = delayedCommand
    }
    func waitForSubmission() async {
        if acknowledgement != nil { return }
        await withCheckedContinuation { observer = $0 }
    }
    func acknowledge() { acknowledgement?.resume(); acknowledgement = nil }
    func call(_ command: String, _ args: [String: JSONValue]) async throws -> JSONValue {
        if command == delayedCommand {
            await withCheckedContinuation { acknowledgement = $0; observer?.resume(); observer = nil }
        }
        switch command {
        case "configure": placement = args; return .object([:])
        case "review_decision": decision = args; return .object([:])
        case "ping": return .object(["store_id": .string(identity)])
        case "status", "inventory": return .array([])
        case "new": return .int(2)
        default: return .object(["admission": .string("dispatched")])
        }
    }
}

@main
struct ProjectionChecks {
    static func event(_ sequence: Int64, kind: String, text: String, request: String? = nil, task: Int64 = 1) -> ChatEvent {
        let key = kind == "turn_started" ? "input" : "text"
        let content = String(data: try! JSONEncoder().encode([key: text]), encoding: .utf8)!
        return ChatEvent(id: sequence, sessionId: task, taskId: task, sequence: sequence, turnId: 1, requestId: request, origin: "provider", kind: kind, content: content, time: "fixture")
    }
    static func reconnectAndFinal() throws {
        var ledger = EventLedger()
        let initial = EventPage(sessionId: 1, cursor: 2, events: [event(1, kind: "turn_started", text: "Question"), event(2, kind: "stream", text: "Partial", request: "r1")], hasMore: false)
        try ledger.append(initial, taskId: 1, sessionId: 1)
        try ledger.append(initial, taskId: 1, sessionId: 1)
        try expect(ledger.events.count == 2, "Reconnect duplicated events")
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
        try expect(ledger.events.isEmpty && ledger.cursor == 0, "Failed history validation mutated transcript")
    }
    static func inertTextAndCancel() throws {
        var ledger = EventLedger()
        let hostile = "<script>alert(1)</script> [link](file:///private/host)"
        try ledger.append(EventPage(sessionId: 1, cursor: 1, events: [event(1, kind: "stream", text: hostile, request: "r1")], hasMore: false), taskId: 1, sessionId: 1)
        try expect(ledger.transcript(activeRequest: "r1").first?.text == hostile, "Text was interpreted")
        try expect(ledger.transcript(activeRequest: nil).isEmpty, "Cancelled partial appeared as an answer")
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
                if edit { store.draft = "NEW_UNSENT" }
                await transport.acknowledge()
                await send.value
                store.selectedId = command == "ask" ? 1 : nil
                try expect(store.draft == (edit ? "NEW_UNSENT" : ""), "Acknowledgement erased edits or retained an unchanged draft")
            }
        }
    }
    @MainActor static func main() async throws {
        try reconnectAndFinal(); try invalidHistory(); try inertTextAndCancel(); try draftsStayScoped()
        try await draftsStayScopedAcrossStores(); try await acknowledgementsPreserveEdits()
        try await remotePlacement()
        try await approvalBindsDisplayedRevision()
        print("8 native checks passed")
    }
    @MainActor static func approvalBindsDisplayedRevision() async throws {
        let transport = DraftTransport("review")
        let store = ChatStore(stateDirectory: "/fixture", client: transport)
        store.selectedId = 1
        let shown: JSONValue = .object(["id": .string("review-id"), "revision": .int(1)])
        store.details[1] = .object(["review": .object(["delegation": .object(["id": .string("review-id"), "revision": .int(2)])])])
        await store.reviewDecision("approve", proposal: shown)
        let decision = await transport.reviewDecision()
        try expect(decision["revision"]?.integer == 1 && decision["delegation_id"]?.string == "review-id",
                   "Approval silently authorized a proposal newer than the displayed context")
    }
    @MainActor static func remotePlacement() async throws {
        let transport = DraftTransport("placement")
        let store = ChatStore(stateDirectory: "/fixture", client: transport)
        let decoder = JSONDecoder(); decoder.keyDecodingStrategy = .convertFromSnakeCase
        store.chats = try decoder.decode([ChatSummary].self, from: Data("""
        [{"id":1,"session_id":1,"title":"Demo","state":"ready","lifecycle_state":"ready","provider":"scripted","model":"scripted-v1","device":"local","mode":"synthetic","queued_count":0,"history_cursor":1}]
        """.utf8))
        store.selectedId = 1
        store.providers = try decoder.decode([ProviderInfo].self, from: Data("""
        [{"provider":"scripted","label":"Scripted","model":"scripted-v1","device":"local","device_label":"This Mac","ready":true,"streaming":true,"tools":false,"synthetic_only":false,"cancellation":"cooperative"},
         {"provider":"relay:device","label":"Relay","model":"loaded-model","device":"device","device_label":"RTX laptop","ready":true,"loaded":true,"streaming":true,"tools":false,"synthetic_only":true,"cancellation":"connection_only"}]
        """.utf8))
        try expect(store.deviceOptions.count == 2, "Remote device missing from selector")
        try expect(store.placementOptions.count == 1, "Model list includes a different device")
        await store.configureDevice("device")
        let placement = await transport.configuredPlacement()
        try expect(placement["device"]?.string == "device" && placement["model"]?.string == "loaded-model"
                   && placement["provider"]?.string == "relay:device", "Device selection lost actual model placement")
    }
}
