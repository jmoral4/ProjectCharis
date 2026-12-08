import Darwin
import Foundation

public enum JSONValue: Codable, Sendable, Equatable {
    case object([String: JSONValue]), array([JSONValue]), string(String), int(Int64), double(Double), bool(Bool), null
    public init(from decoder: Decoder) throws {
        let value = try decoder.singleValueContainer()
        if value.decodeNil() { self = .null }
        else if let v = try? value.decode(Bool.self) { self = .bool(v) }
        else if let v = try? value.decode(Int64.self) { self = .int(v) }
        else if let v = try? value.decode(Double.self) { self = .double(v) }
        else if let v = try? value.decode(String.self) { self = .string(v) }
        else if let v = try? value.decode([String: JSONValue].self) { self = .object(v) }
        else { self = .array(try value.decode([JSONValue].self)) }
    }
    public func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .object(let v): try c.encode(v)
        case .array(let v): try c.encode(v)
        case .string(let v): try c.encode(v)
        case .int(let v): try c.encode(v)
        case .double(let v): try c.encode(v)
        case .bool(let v): try c.encode(v)
        case .null: try c.encodeNil()
        }
    }
    public subscript(_ key: String) -> JSONValue { if case .object(let v) = self { return v[key] ?? .null }; return .null }
    public var string: String? { if case .string(let v) = self { return v }; return nil }
    public var integer: Int64? { if case .int(let v) = self { return v }; return nil }
    public func decode<T: Decodable>(_ type: T.Type) throws -> T {
        let decoder = JSONDecoder(); decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(type, from: JSONEncoder().encode(self))
    }
}

public struct CoreError: LocalizedError, Sendable {
    public let message: String
    public init(_ message: String) { self.message = message }
    public var errorDescription: String? { message }
}

public protocol CoreTransport: Sendable {
    func call(_ command: String, _ args: [String: JSONValue]) async throws -> JSONValue
}

public actor CoreClient: CoreTransport {
    package static let peerChanged = "Core changed between requests. Reconnect before retrying."
    private var pingedPeer: Data?
    public let stateDirectory: String
    public init(stateDirectory: String) { self.stateDirectory = stateDirectory }

    package static func stateDirectorySpelling(_ path: String) throws -> String {
        let bytes = path.utf8
        let components = bytes.split(separator: UInt8(ascii: "/"))
        guard !bytes.contains(0), let leaf = components.last,
              !components.contains(where: { $0.elementsEqual(".".utf8) || $0.elementsEqual("..".utf8) }) else {
            throw CoreError("Choose a named state folder without '.' or '..' path components.")
        }
        // A trailing separator makes even lstat follow a directory link. Keep the actual leaf last.
        return String(decoding: bytes[..<leaf.endIndex], as: UTF8.self)
    }

    public func call(_ command: String, _ args: [String: JSONValue] = [:]) async throws -> JSONValue {
        try Task.checkCancellation()
        let spelling = try Self.stateDirectorySpelling(stateDirectory)
        let supplied = URL(fileURLWithPath: (spelling as NSString).expandingTildeInPath, isDirectory: false)
        let state = supplied.deletingLastPathComponent().resolvingSymlinksInPath()
            .appendingPathComponent(supplied.lastPathComponent, isDirectory: false)
        let path = state.appendingPathComponent("core.sock", isDirectory: false).path
        try checkPath(state.path, kind: mode_t(S_IFDIR), mode: 0o700)
        try checkPath(path, kind: mode_t(S_IFSOCK), mode: 0o600)
        let fd = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { throw CoreError("Could not open a local connection.") }
        defer { Darwin.close(fd) }
        var timeout = timeval(tv_sec: 3, tv_usec: 0)
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size))
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size))
        var noSignal: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSignal, socklen_t(MemoryLayout<Int32>.size))
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        let bytes = Array(path.utf8) + [0]
        guard bytes.count <= MemoryLayout.size(ofValue: address.sun_path) else { throw CoreError("The state folder path is too long.") }
        withUnsafeMutableBytes(of: &address.sun_path) { target in target.copyBytes(from: bytes) }
        address.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
        let connected = withUnsafePointer(to: &address) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) }
        }
        guard connected == 0 else { throw CoreError("Core is not connected. Start Core for this state folder, then reconnect.") }
        var uid: uid_t = 0, gid: gid_t = 0
        guard getpeereid(fd, &uid, &gid) == 0, uid == getuid() else { throw CoreError("The Core connection does not belong to your account.") }
        // Every call opens a new socket. Another Core under this same account
        // could have replaced the previous listener since the last refresh.
        // Compare the kernel audit token (including PID generation) on the
        // connected descriptor before writing even the frame header.
        var token = audit_token_t()
        var tokenSize = socklen_t(MemoryLayout<audit_token_t>.size)
        guard getsockopt(fd, SOL_LOCAL, LOCAL_PEERTOKEN, &token, &tokenSize) == 0,
              tokenSize == MemoryLayout<audit_token_t>.size else {
            throw CoreError("Cannot verify the Core process identity.")
        }
        let peer = withUnsafeBytes(of: &token) { Data($0) }
        guard command == "ping" || peer == pingedPeer else { throw CoreError(Self.peerChanged) }
        let raw = try JSONEncoder().encode(JSONValue.object(["v": .int(2), "command": .string(command), "args": .object(args)]))
        guard raw.count <= 512 * 1024 else { throw CoreError("This command is too large.") }
        var size = UInt32(raw.count).bigEndian
        var message = withUnsafeBytes(of: &size) { Data($0) }; message.append(raw)
        try write(fd, message)
        let header = try read(fd, 4)
        let length = header.reduce(UInt32(0)) { ($0 << 8) | UInt32($1) }
        guard length > 0, length <= 8 * 1024 * 1024 else { throw CoreError("Core returned an invalid response size.") }
        let result = try JSONDecoder().decode(JSONValue.self, from: read(fd, Int(length)))
        guard result["v"] == .int(2), case .bool(let ok) = result["ok"] else { throw CoreError("Incompatible Core response. Restart Core and update clients.") }
        guard ok else { throw CoreError(result["error"].string ?? "Core could not handle that command.") }
        if command == "ping" {
            guard let identity = result["result"]["store_id"].string, !identity.isEmpty else {
                throw CoreError("Core did not return a store identity.")
            }
            pingedPeer = peer
        }
        return result["result"]
    }

    private func checkPath(_ path: String, kind: mode_t, mode: mode_t) throws {
        var info = stat()
        guard let security = filesec_init() else { throw CoreError("Cannot verify the Core state permissions.") }
        defer { filesec_free(security) }
        // Read permissions and ACL presence for the same object without following a final link.
        guard lstatx_np(path, &info, security) == 0 else { throw CoreError("Cannot verify the state folder or socket. Check that Core is running.") }
        var hasACL: Int32 = 0
        guard filesec_query_property(security, FILESEC_ACL, &hasACL) == 0, hasACL == 0 else {
            throw CoreError("The state folder and socket must not have a macOS extended ACL.")
        }
        guard info.st_uid == getuid(), info.st_mode & mode_t(S_IFMT) == kind,
              kind != mode_t(S_IFSOCK) || info.st_nlink == 1,
              info.st_mode & 0o7777 == mode else { throw CoreError("The state folder or socket has unsafe ownership or permissions.") }
    }
    private func write(_ fd: Int32, _ data: Data) throws {
        try data.withUnsafeBytes { buffer in
            var offset = 0
            while offset < buffer.count {
                let count = Darwin.send(fd, buffer.baseAddress!.advanced(by: offset), buffer.count - offset, 0)
                if count < 0 && errno == EINTR { continue }
                guard count > 0 else { throw CoreError("Connection lost. Inspect the chat before retrying.") }
                offset += count
            }
        }
    }
    private func read(_ fd: Int32, _ length: Int) throws -> Data {
        var data = Data(count: length)
        try data.withUnsafeMutableBytes { buffer in
            var offset = 0
            while offset < length {
                let count = Darwin.recv(fd, buffer.baseAddress!.advanced(by: offset), length - offset, 0)
                if count < 0 && errno == EINTR { continue }
                guard count > 0 else { throw CoreError("Connection lost. Work already accepted by Core continues independently.") }
                offset += count
            }
        }
        return data
    }
}
