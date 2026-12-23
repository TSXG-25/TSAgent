// Dedicated WebKit window. The game file remains byte-for-byte the candidate.
import AppKit
import WebKit

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let directory = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
let rect = NSRect(x:0, y:0, width:1280, height:800)
let window = NSWindow(contentRect:rect, styleMask:[.titled], backing:.buffered, defer:false)
let config = WKWebViewConfiguration()
config.websiteDataStore = .nonPersistent()
let web = WKWebView(frame:rect, configuration:config)

@MainActor
class Trial: NSObject, WKNavigationDelegate {
    func js(_ source:String) async throws -> Any? {
        try await web.evaluateJavaScript(source)
    }
    func reset() async throws {
        _ = try await js("initRng(123);initGameState(123);G.gold=20;G.hp=46;openShop();document.getElementById('bank-amount').value='10';0")
    }
    func press(_ selector:String) async throws {
        let point = try await js("""
        (() => {const r=document.querySelector('\(selector)').getBoundingClientRect();
        return [r.x+r.width/2,r.y+r.height/2]})()
        """) as! [Double]
        let local = NSPoint(x:point[0], y:web.isFlipped ? point[1] : web.bounds.height-point[1])
        let pos = web.convert(local, to:nil)
        for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
            window.sendEvent(NSEvent.mouseEvent(with:type, location:pos, modifierFlags:[],
                timestamp:ProcessInfo.processInfo.systemUptime, windowNumber:window.windowNumber,
                context:nil, eventNumber:0, clickCount:1, pressure:1)!)
        }
    }
    func capture(_ name:String) async throws {
        try await Task.sleep(nanoseconds:600_000_000)
        let record = try await js("""
        (() => {
          const el=s=>document.querySelector(s), heal=el('.shop-item:last-child');
          const watched=document.querySelectorAll('#shop-screen .balance-pill,.shop-item .price,#interest-note,.bank-controls button,[data-leave-shop]');
          const issues=[], styles=[];
          for (const e of watched) {
            const r=e.getBoundingClientRect(), c=getComputedStyle(e), t=e.textContent;
            const parent=e.closest('.shop-item')||e;
            const hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
            if (!r.width || !r.height || r.x<0 || r.right>innerWidth || r.y<0 || r.bottom>innerHeight ||
                e.scrollWidth>e.clientWidth+1 || e.scrollHeight>e.clientHeight+1 ||
                !parent.contains(hit) || c.visibility!=='visible' || +c.opacity===0 ||
                +getComputedStyle(parent).opacity===0) issues.push(t);
            styles.push([t,c.fontSize,c.color,c.backgroundColor,getComputedStyle(parent).opacity]);
          }
          return {state:[+el('#shop-gold').textContent,+el('#shop-bank').textContent,
              el('#interest-note').textContent,heal.querySelector('.price').textContent,heal.disabled],
              issues,styles,viewport:[innerWidth,innerHeight]};
        })()
        """) as! [String:Any]
        let snapshot = WKSnapshotConfiguration()
        snapshot.snapshotWidth = 1280
        let image = try await web.takeSnapshot(configuration:snapshot)
        let png = NSBitmapImageRep(data:image.tiffRepresentation!)!.representation(using:.png,properties:[:])!
        try png.write(to:directory.appendingPathComponent(name + ".png"))
        try JSONSerialization.data(withJSONObject:record).write(to:directory.appendingPathComponent(name + ".json"))
    }
    func webView(_ webView:WKWebView, didFinish navigation:WKNavigation!) {
        Task { @MainActor in
            do {
                try await reset()
                try await capture("open")
                try await press(".shop-item:last-child")
                try await capture("bought")
                try await reset()
                try await Task.sleep(nanoseconds:500_000_000)
                try await press(".bank-controls button:first-of-type")
                try await capture("saved")
                try await press(".bank-controls button:last-of-type")
                try await capture("withdrawn")
                try await press("[data-leave-shop]")
                try await Task.sleep(nanoseconds:500_000_000)
                let left = try await js("document.getElementById('battle-preview-screen').classList.contains('active')") as! Bool
                try Data((left ? "true":"false").utf8).write(to:directory.appendingPathComponent("left.json"))
                exit(0)
            } catch { print(error); exit(1) }
        }
    }
}
let delegate = MainActor.assumeIsolated { Trial() }
web.navigationDelegate = delegate
window.title = "Aelia · 集市核验"
window.contentView = web
window.center()
window.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps:true)
let page = directory.appendingPathComponent("index.html")
web.loadFileURL(page,allowingReadAccessTo:page)
app.run()
