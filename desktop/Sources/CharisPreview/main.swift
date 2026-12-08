import AppKit
import CharisDesktopKit
import SwiftUI

@main
struct PreviewMain {
    @MainActor static func main() throws {
        _ = NSApplication.shared
        NSApplication.shared.setActivationPolicy(.accessory)
        let reviewing = CommandLine.arguments.contains("--review")
        let model = reviewing ? ChatStore.reviewPreview() : ChatStore.preview()
        let root = DesktopView(store: model).preferredColorScheme(.light)
        let view = NSHostingView(rootView: root)
        let bounds = NSRect(x: 0, y: 0, width: 1140, height: reviewing ? 1000 : 800)
        let window = NSWindow(contentRect: bounds, styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
        window.contentView = view
        view.frame = bounds
        window.orderFrontRegardless()
        view.layoutSubtreeIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(1))
        window.display()
        let captureBounds = view.bounds
        guard let bitmap = view.bitmapImageRepForCachingDisplay(in: captureBounds) else {
            throw CoreError("Could not render Desktop preview.")
        }
        view.cacheDisplay(in: captureBounds, to: bitmap)
        guard let png = bitmap.representation(using: .png, properties: [:]) else { throw CoreError("Could not encode preview.") }
        window.orderOut(nil)
        let path = CommandLine.arguments.dropFirst().first ?? "/private/tmp/charis-desktop-preview.png"
        try png.write(to: URL(fileURLWithPath: path))
        print(path)
    }
}
