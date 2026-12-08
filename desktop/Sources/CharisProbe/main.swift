import CharisDesktopKit
import Foundation

@main
struct ProbeMain {
    @MainActor static func main() async throws {
        guard let index = CommandLine.arguments.firstIndex(of: "--state-dir"), CommandLine.arguments.indices.contains(index + 1) else { throw CoreError("Pass --state-dir.") }
        let path = CommandLine.arguments[index + 1]
        let client = CoreClient(stateDirectory: path)
        if CommandLine.arguments.contains("--exercise-replacement") {
            let original = try await client.call("ping")
            FileHandle.standardOutput.write(Data("ready\n".utf8))
            guard readLine() == "replaced" else { throw CoreError("Missing replacement signal") }
            do {
                _ = try await client.call("new", ["objective": .string("STALE_WORKSPACE_CANARY")])
                throw CoreError("A stale draft crossed into a replacement Core.")
            } catch let error as CoreError where error.message == CoreClient.peerChanged {
                let next = try await client.call("ping")
                guard next["store_id"] != original["store_id"],
                      try await client.call("status") == .array([]) else {
                    throw CoreError("Replacement Core received unexpected work.")
                }
                print("replacement denied")
                return
            }
        }
        if !CommandLine.arguments.contains("--exercise") {
            let result = try await client.call("ping")
            print(String(data: try JSONEncoder().encode(result), encoding: .utf8)!)
            return
        }
        let original = ChatStore(stateDirectory: path)
        await original.refresh()
        guard original.connected else { throw CoreError(original.error ?? "Not connected") }
        original.draft = "NATIVE_FIRST_ONLY: synthetic research exercise"
        await original.send()
        guard let first = original.selectedId else { throw CoreError("First chat was not created") }
        original.newChat(); original.newProvider = "scripted-b"
        original.draft = "NATIVE_SECOND_ONLY: synthetic development exercise"
        await original.send()
        guard let second = original.selectedId else { throw CoreError("Second chat was not created") }
        try await Task.sleep(for: .milliseconds(650))
        // Recreate the native model without sharing its transcript or cursors.
        let reopened = ChatStore(stateDirectory: path)
        reopened.selectedId = first; await reopened.refresh()
        guard reopened.selected?.state == "running", reopened.lines.contains(where: \.provisional),
              !reopened.lines.contains(where: { $0.text.contains("NATIVE_SECOND_ONLY") }) else { throw CoreError("First chat did not recover independently") }
        let cursor = reopened.ledgers[first]?.cursor
        await reopened.refresh()
        guard reopened.ledgers[first]?.cursor == cursor else { throw CoreError("Unexpected duplicate history") }
        await reopened.cancel()
        reopened.selectedId = second; await reopened.refresh()
        guard reopened.selected?.state == "running" else { throw CoreError("Cancelling the first chat affected the second") }
        for _ in 0..<100 {
            if reopened.selected?.state == "waiting" { break }
            try await Task.sleep(for: .milliseconds(50)); await reopened.refresh()
        }
        guard reopened.selected?.state == "waiting", !reopened.lines.contains(where: \.provisional),
              !reopened.lines.contains(where: { $0.text.contains("NATIVE_FIRST_ONLY") }) else { throw CoreError("Second chat did not complete independently") }
        print("{\"native_client\":\"pass\",\"reconnect\":\"pass\",\"concurrent_streams\":\"pass\",\"scoped_cancel\":\"pass\"}")
    }
}
