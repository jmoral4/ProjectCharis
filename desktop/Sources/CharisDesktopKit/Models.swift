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
    public var body: JSONValue { (try? JSONDecoder().decode(JSONValue.self, from: Data(content.utf8))) ?? .null }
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
    public private(set) var events: [ChatEvent] = []
    public init() {}
    public mutating func append(_ page: EventPage, taskId: Int64, sessionId: Int64) throws {
        guard page.sessionId == sessionId else { throw CoreError("Received history for a different chat.") }
        var additions: [ChatEvent] = []; var next = cursor
        for event in page.events {
            guard event.taskId == taskId, event.sessionId == sessionId else { throw CoreError("Received a cross-chat event.") }
            if event.sequence <= next { continue }
            guard event.sequence == next + 1 else { throw CoreError("History has a gap; reconnect to recover it.") }
            additions.append(event); next = event.sequence
        }
        guard page.cursor == next else { throw CoreError("Invalid history cursor.") }
        events.append(contentsOf: additions); cursor = next
    }
    public func transcript(activeRequest: String?) -> [TranscriptLine] {
        var result: [TranscriptLine] = []
        var placement: [String: String] = [:]
        var partial = ""
        var completed: Set<String> = []
        for event in events {
            let body = event.body
            if event.kind == "dispatched", let request = event.requestId {
                placement[request] = "\(body["provider"].string ?? "Provider") · \(body["model"].string ?? "")"
            } else if event.kind == "turn_started", let text = body["input"].string {
                result.append(.init(id: "event-\(event.id)", role: "You", text: text, attribution: "", provisional: false))
            } else if event.kind == "answered", let text = body["text"].string {
                if let request = event.requestId { completed.insert(request) }
                result.append(.init(id: "event-\(event.id)", role: "Charis", text: text,
                                    attribution: placement[event.requestId ?? ""] ?? "", provisional: false))
            } else if event.kind == "stream", let request = event.requestId, request == activeRequest {
                partial += body["text"].string ?? ""
            }
        }
        if !partial.isEmpty, let request = activeRequest, !completed.contains(request) {
            result.append(.init(id: "stream-\(request)", role: "Charis", text: partial,
                                attribution: placement[request] ?? "", provisional: true))
        }
        return result
    }
}
