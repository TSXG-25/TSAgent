import AppKit
import WebKit

// A single disposable target for Freefall's app-name based capture.
let page = URL(fileURLWithPath: CommandLine.arguments[1]).standardizedFileURL
guard page.lastPathComponent == "preview.html" else { exit(2) }
let app = NSApplication.shared
app.setActivationPolicy(.regular)
let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 800),
                      styleMask: [.titled, .closable], backing: .buffered, defer: false)
window.title = page.deletingLastPathComponent().lastPathComponent
window.center()
let config = WKWebViewConfiguration()
config.websiteDataStore = .nonPersistent()
let screen = WKWebView(frame: window.contentView!.bounds, configuration: config)
window.contentView = screen
screen.loadFileURL(page, allowingReadAccessTo: page)
class TrialDelegate: NSObject, NSWindowDelegate {
    func windowWillClose(_ notification: Notification) { NSApp.terminate(nil) }
}
let delegate = TrialDelegate()
window.delegate = delegate
window.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps: true)
app.run()
