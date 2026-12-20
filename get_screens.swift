import AppKit

let screens = NSScreen.screens
for (index, screen) in screens.enumerated() {
    let frame = screen.frame
    print("\(index) \(Int(frame.origin.x)) \(Int(frame.origin.y))")
}
