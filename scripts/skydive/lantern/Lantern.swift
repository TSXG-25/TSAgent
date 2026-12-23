import AppKit
import WebKit

// Observe the unchanged game after each UI action. Never send the telemetry to the player.
let observer = """
const send = (kind) => {
  const byId = id => document.getElementById(id).textContent;
  const screen = document.querySelector('.screen.active').id;
  const result = screen === 'result-screen';
  window.webkit.messageHandlers.progress.postMessage({
    kind, screen, seed: +byId('tb-seed'), battle: +byId('tb-stage'), turn: +byId('tb-turn'),
    title: result ? byId('result-title') : '', button: result ? byId('result-btn') : ''
  });
};
document.addEventListener('click', e => {
  const b = e.target.closest('button');
  const kind = b?.id === 'btn-play-combo' ? 'combo' :
    b?.getAttribute('onclick') === 'startGame()' ? 'start' : 'click';
  send(kind);
});
send('ready');
"""
class Observer: NSObject, WKScriptMessageHandler, NSWindowDelegate {
    func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
        let data = try! JSONSerialization.data(withJSONObject: message.body)
        FileHandle.standardOutput.write(data + Data([10]))
    }
    func windowWillClose(_ notification: Notification) { NSApp.terminate(nil) }
}
let app = NSApplication.shared
app.setActivationPolicy(.regular)
let window = NSWindow(contentRect: NSRect(x:0, y:0, width:1280, height:800),
                      styleMask: [.titled,.closable], backing:.buffered, defer:false)
let delegate = Observer()
window.delegate = delegate
window.title = "灯下异闻录 · Aelia"
window.center()
let config = WKWebViewConfiguration()
config.websiteDataStore = .nonPersistent()
config.userContentController.add(delegate, contentWorld: .defaultClient, name: "progress")
config.userContentController.addUserScript(WKUserScript(source: observer, injectionTime: .atDocumentEnd,
                                                       forMainFrameOnly: true, in: .defaultClient))
let web = WKWebView(frame: window.contentView!.bounds, configuration: config)
window.contentView = web
let page = URL(fileURLWithPath: CommandLine.arguments[1])
web.loadFileURL(page, allowingReadAccessTo: page)
window.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps: true)
app.run()
