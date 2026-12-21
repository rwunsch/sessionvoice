// ears-dot: a small dot on the screen that shows what the ears are doing.
//
//   ears-dot POSITION_FILE    one word a line on stdin: off | listening | hearing | speaking
//
// Top right until it is dragged; where it was dropped is kept in POSITION_FILE. It takes no
// focus and floats over every space. It quits at end of file. Built and run by ears_dot.py.
import AppKit

let positionFile = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : ""
let side = 30.0

final class DotView: NSView {
    var word = "off" { didSet { restyle() } }
    private var blink: Timer?

    private func restyle() {
        blink?.invalidate()
        blink = nil
        if word == "hearing" {   // the only state that redraws by itself
            blink = Timer.scheduledTimer(withTimeInterval: 1.0 / 15, repeats: true) { [weak self] _ in
                self?.needsDisplay = true
            }
        }
        setAccessibilityLabel("Ears: \(word)")
        needsDisplay = true
    }

    // Moved by hand, not by the window's background: mouseUp then says where it was dropped.
    private var grip = NSPoint.zero
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func mouseDown(with event: NSEvent) { grip = event.locationInWindow }
    override func mouseDragged(with event: NSEvent) {
        let at = NSEvent.mouseLocation
        window?.setFrameOrigin(NSPoint(x: at.x - grip.x, y: at.y - grip.y))
    }
    override func mouseUp(with event: NSEvent) {
        guard let at = window?.frame.origin else { return }
        try? "\(at.x) \(at.y)\n".write(toFile: positionFile, atomically: true, encoding: .utf8)
    }

    override func draw(_ dirtyRect: NSRect) {
        let color: NSColor, alpha: Double, size: Double
        switch word {
        case "listening": (color, alpha, size) = (.systemGreen, 0.45, 14)
        case "hearing": (color, alpha, size) = (.systemGreen, 0.6 + 0.4 * sin(Date.timeIntervalSinceReferenceDate * 7), 22)
        case "speaking": (color, alpha, size) = (.systemBlue, 0.95, 18)
        default: (color, alpha, size) = (.systemGray, 0.55, 14)
        }
        let dot = NSBezierPath(ovalIn: NSRect(x: bounds.midX - size / 2, y: bounds.midY - size / 2, width: size, height: size))
        color.withAlphaComponent(alpha).setFill()
        dot.fill()
        NSColor.white.withAlphaComponent(0.7).setStroke()
        dot.lineWidth = 1.5
        dot.stroke()
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: side, height: side),
                    styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
panel.isOpaque = false
panel.backgroundColor = .clear
panel.hasShadow = false
panel.hidesOnDeactivate = false
panel.level = .statusBar
panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
let view = DotView(frame: NSRect(x: 0, y: 0, width: side, height: side))
panel.contentView = view

func place() {
    if let text = try? String(contentsOfFile: positionFile, encoding: .utf8) {
        let xy = text.split(whereSeparator: { $0.isWhitespace }).compactMap { Double($0) }
        if xy.count == 2, NSScreen.screens.contains(where: { $0.frame.contains(NSPoint(x: xy[0] + side / 2, y: xy[1] + side / 2)) }) {
            panel.setFrameOrigin(NSPoint(x: xy[0], y: xy[1]))
            return
        }
    }   // no file, or that screen is gone
    if let area = NSScreen.screens.first?.visibleFrame {
        panel.setFrameOrigin(NSPoint(x: area.maxX - side - 12, y: area.maxY - side - 12))
    }
}
place()
panel.orderFrontRegardless()

NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main) { _ in place() }

Thread.detachNewThread {
    while let line = readLine() {
        DispatchQueue.main.async { view.word = line }
    }
    DispatchQueue.main.async { app.terminate(nil) }
}
app.run()
