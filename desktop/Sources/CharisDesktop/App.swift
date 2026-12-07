import CharisDesktopKit
import SwiftUI

@main
struct CharisDesktopApp: App {
    @StateObject private var store: ChatStore
    init() {
        let arguments = CommandLine.arguments
        let path: String
        if let index = arguments.firstIndex(of: "--state-dir"), arguments.indices.contains(index + 1) { path = arguments[index + 1] }
        else { path = UserDefaults.standard.string(forKey: "stateDirectory") ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Charis").path }
        _store = StateObject(wrappedValue: ChatStore(stateDirectory: path))
    }
    var body: some Scene {
        WindowGroup("Charis") {
            DesktopView(store: store).frame(minWidth: 960, minHeight: 640)
                .task { await store.poll() }
        }.defaultSize(width: 1140, height: 780)
    }
}
