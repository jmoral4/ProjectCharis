import Foundation

public struct ChatSummary: Decodable, Identifiable, Sendable {
    public let id: Int64
    public let sessionId: Int64
    public let title, state, lifecycleState, provider, model, device, mode: String
    public let queuedCount: Int
    public let activeRequestId: String?
    public let remainingCalls: Int?
    public let deadline: Double?
    public let historyCursor: Int64
    public let parentTaskId: Int64?
    public var canResume: Bool { lifecycleState == "paused" && parentTaskId == nil }
    public var exhausted: Bool { remainingCalls == 0 || (deadline ?? .infinity) <= Date().timeIntervalSince1970 }
}

public struct ProviderInfo: Decodable, Identifiable, Sendable {
    public var id: String { provider }
    public let provider, label, model, device, deviceLabel: String
    public let ready, streaming, tools, syntheticOnly: Bool
    public let loaded: Bool?
    public let contextTokens: Int?
    public let reason: String?
    public let cancellation: String
    public let roles: [String]?
    public func supports(_ role: String) -> Bool { roles?.contains(role) == true }
    public var roleDescription: String {
        guard let roles else { return "Roles unavailable – update Core" }
        guard !roles.isEmpty else { return "Roles unknown" }
        return roles.map { $0 == "main" ? "structured main" : $0 }.joined(separator: ", ")
    }
}

public struct DemoFixture: Decodable, Identifiable, Sendable {
    public struct Material: Decodable, Sendable {
        public let excerpt, criteria, mainInstructions, reviewerInstructions: String
    }
    public let id, title: String
    public let questions: [String]
    public let material: Material?
}

public struct ChatEvent: Codable, Sendable, Equatable, Identifiable {
    public let id, sessionId, taskId, sequence: Int64
    public let turnId: Int64?
    public let requestId: String?
    public let origin, kind, content, time: String
    public init(id: Int64, sessionId: Int64, taskId: Int64, sequence: Int64, turnId: Int64?, requestId: String?, origin: String, kind: String, content: String, time: String) {
        self.id = id; self.sessionId = sessionId; self.taskId = taskId; self.sequence = sequence
        self.turnId = turnId; self.requestId = requestId; self.origin = origin
        self.kind = kind; self.content = content; self.time = time
    }
    fileprivate func body() throws -> JSONValue {
        try JSONDecoder().decode(JSONValue.self, from: Data(content.utf8))
    }
}

public struct EventPage: Decodable, Sendable {
    public let sessionId, cursor: Int64
    public let events: [ChatEvent]
    public let hasMore: Bool
    public init(sessionId: Int64, cursor: Int64, events: [ChatEvent], hasMore: Bool) {
        self.sessionId = sessionId; self.cursor = cursor; self.events = events; self.hasMore = hasMore
    }
}

public struct TranscriptLine: Identifiable, Sendable, Equatable {
    public let id, role, text, attribution: String
    public let provisional: Bool
}

public struct EventLedger: Sendable {
    public private(set) var cursor: Int64 = 0
    public private(set) var committed: [TranscriptLine] = []
    private struct Attempt: Sendable {
        let id, attribution: String
        var partial = ""
        var bytes = 0
    }
    private var attempt: Attempt?
    public init() {}
    public mutating func append(_ page: EventPage, taskId: Int64, sessionId: Int64) throws {
        guard page.sessionId == sessionId else { throw CoreError("Received history for a different chat.") }
        var additions: [TranscriptLine] = []; var next = cursor; var pending = attempt
        for event in page.events {
            guard event.taskId == taskId, event.sessionId == sessionId else { throw CoreError("Received a cross-chat event.") }
            if event.sequence <= next { continue }
            guard event.sequence == next + 1 else { throw CoreError("History has a gap; reconnect to recover it.") }
            next = event.sequence
            func field(_ key: String) throws -> String {
                guard let text = try event.body()[key].string else { throw CoreError("Missing chat event field: \(key).") }
                return text
            }
            switch event.kind {
            case "dispatched":
                guard let id = event.requestId else { throw CoreError("Dispatch has no request ID.") }
                let body = try event.body()
                let placement = "\(body["provider"].string ?? "Provider") · \(body["model"].string ?? "")"
                pending = Attempt(id: id, attribution: displayText(placement))
            case "stream":
                guard let id = event.requestId else { throw CoreError("Stream has no request ID.") }
                if pending == nil { pending = Attempt(id: id, attribution: "") }
                let chunk = try field("text")
                guard pending?.id == id, pending!.bytes + chunk.utf8.count <= 65_536 else {
                    throw CoreError("Invalid provisional chat stream.")
                }
                pending!.bytes += chunk.utf8.count
                pending!.partial += displayText(chunk, multiline: true)
            case "turn_started", "answered", "paused":
                let question = event.kind == "turn_started", paused = event.kind == "paused"
                let text = try field(question ? "input" : paused ? "reason" : "text")
                let attribution = event.kind == "answered" && pending?.id == event.requestId ? pending?.attribution ?? "" : ""
                additions.append(.init(id: "event-\(event.id)", role: question ? "You" : paused ? "Paused" : "Charis",
                                       text: displayText(text, multiline: true), attribution: attribution, provisional: false))
                pending = nil
            case "cancelled", "delegated", "review_reassigned": pending = nil
            default: break
            }
        }
        guard page.cursor == next else { throw CoreError("Invalid history cursor.") }
        committed.append(contentsOf: additions); cursor = next; attempt = pending
    }
    public func provisional(activeRequest: String?) -> TranscriptLine? {
        guard let attempt, attempt.id == activeRequest, !attempt.partial.isEmpty else { return nil }
        return .init(id: "stream-\(attempt.id)", role: "Charis", text: attempt.partial,
                     attribution: attempt.attribution, provisional: true)
    }
    public func transcript(activeRequest: String?) -> [TranscriptLine] {
        guard let partial = provisional(activeRequest: activeRequest) else { return committed }
        return committed + [partial]
    }
}
