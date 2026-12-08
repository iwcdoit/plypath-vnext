import AppKit
import Foundation

guard CommandLine.arguments.count == 2 else { fatalError("Expected an output PNG path") }
let size = NSSize(width: 1024, height: 1024)
let image = NSImage(size: size)
image.lockFocus()
NSColor.clear.setFill()
NSRect(origin: .zero, size: size).fill()

let background = NSBezierPath(roundedRect: NSRect(x: 42, y: 42, width: 940, height: 940), xRadius: 215, yRadius: 215)
NSColor(calibratedRed: 0.145, green: 0.149, blue: 0.169, alpha: 1).setFill()
background.fill()

let white = NSColor(calibratedRed: 0.988, green: 0.988, blue: 0.984, alpha: 1)
let letter: [NSAttributedString.Key: Any] = [
    .font: NSFont.systemFont(ofSize: 680, weight: .bold),
    .foregroundColor: white,
]
let arrow: [NSAttributedString.Key: Any] = [
    .font: NSFont.systemFont(ofSize: 320, weight: .semibold),
    .foregroundColor: white,
]
("p" as NSString).draw(at: NSPoint(x: 222, y: 111), withAttributes: letter)
("↗" as NSString).draw(at: NSPoint(x: 556, y: 532), withAttributes: arrow)
image.unlockFocus()
guard let tiff = image.tiffRepresentation,
    let bitmap = NSBitmapImageRep(data: tiff),
    let png = bitmap.representation(using: .png, properties: [:])
else { fatalError("Could not draw the application icon") }
try png.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
