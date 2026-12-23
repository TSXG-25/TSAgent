import AppKit

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 420, height: 280),
                      styleMask: [.titled, .closable], backing: .buffered, defer: false)
window.title = "Aelia Counter"
window.center()
let count = NSTextField(labelWithString: "0")
count.font = .monospacedDigitSystemFont(ofSize: 78, weight: .medium)
count.alignment = .center
count.frame = NSRect(x: 30, y: 136, width: 360, height: 108)
count.setAccessibilityLabel("Counter value")
class Counter: NSObject, NSWindowDelegate {
    @objc func add() {
        count.integerValue += 1
    }
    func windowWillClose(_ notification: Notification) { NSApp.terminate(nil) }
}
let counter = Counter()
let button = NSButton(title: "Add 1", target: counter, action: #selector(Counter.add))
button.bezelStyle = .regularSquare
button.font = .systemFont(ofSize: 24, weight: .semibold)
button.frame = NSRect(x: 96, y: 44, width: 228, height: 72)
window.contentView!.addSubview(count)
window.contentView!.addSubview(button)
window.delegate = counter
window.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps: true)
app.run()
