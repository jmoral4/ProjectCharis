import CharisDesktopKit
import SwiftUI

@main
struct CharisDesktopApp: App {
    @NSApplicationDelegateAdaptor(DesktopDelegate.self) private var delegate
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

@MainActor
private final class DesktopDelegate: NSObject, NSApplicationDelegate {
    private var statusItem: NSStatusItem?

    func applicationDidFinishLaunching(_ notification: Notification) {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.image = NSImage(systemSymbolName: "bubble.left.and.bubble.right",
                                     accessibilityDescription: "Charis Desktop")
        item.button?.toolTip = "Charis Desktop is running — View and manage chats"
        let menu = NSMenu()
        menu.addItem(withTitle: "Charis Desktop is running", action: nil, keyEquivalent: "")
        menu.addItem(withTitle: "Core and Relay run independently", action: nil, keyEquivalent: "")
        menu.addItem(.separator())
        let quit = menu.addItem(withTitle: "Quit Charis Desktop",
                                action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        quit.target = NSApp
        item.menu = menu
        statusItem = item
    }
}
