// Local attachment decoding only. No inference, network, credentials or task scheduling.
import AppKit
import AVFoundation
import PDFKit

@main struct MediaPreview {
    @MainActor static func main() async {
do {
    guard CommandLine.arguments.count == 5 else { throw NSError(domain: "arguments", code: 1) }
    let mode = CommandLine.arguments[1]
    let source = URL(fileURLWithPath: CommandLine.arguments[2])
    let destination = URL(fileURLWithPath: CommandLine.arguments[3])
    let position = Double(CommandLine.arguments[4]) ?? 0
    var image: NSImage
    var metadata: [String: Any] = [:]
    if mode == "video" {
        let asset = AVURLAsset(url: source)
        let duration = CMTimeGetSeconds(try await asset.load(.duration))
        guard duration.isFinite, duration > 0, position >= 0, position < duration else {
            throw NSError(domain: "video_position", code: 2)
        }
        let generator = AVAssetImageGenerator(asset: asset)
        generator.appliesPreferredTrackTransform = true
        generator.maximumSize = CGSize(width: 1600, height: 1600)
        generator.requestedTimeToleranceBefore = .zero
        generator.requestedTimeToleranceAfter = .zero
        let frame = try await generator.image(at: CMTime(seconds: position, preferredTimescale: 600))
        image = NSImage(cgImage: frame.image, size: .zero)
        metadata = ["duration_seconds": duration, "requested_seconds": position, "actual_seconds": CMTimeGetSeconds(frame.actualTime)]
    } else if mode == "pdf" {
        guard let document = PDFDocument(url: source), position >= 0,
              let page = document.page(at: Int(position)) else { throw NSError(domain: "pdf_page", code: 3) }
        image = page.thumbnail(of: NSSize(width: 1600, height: 1600), for: .mediaBox)
        metadata = ["page_count": document.pageCount, "page_index": Int(position)]
    } else {
        guard let loaded = NSImage(contentsOf: source) else { throw NSError(domain: "image_decode", code: 4) }
        image = loaded
    }
    let scale = min(1, 1600 / max(image.size.width, image.size.height))
    let target = NSImage(size: NSSize(width: max(1, image.size.width * scale), height: max(1, image.size.height * scale)))
    target.lockFocus()
    NSColor.white.setFill()
    NSRect(origin: .zero, size: target.size).fill()
    image.draw(in: NSRect(origin: .zero, size: target.size))
    target.unlockFocus()
    guard let tiff = target.tiffRepresentation, let bitmap = NSBitmapImageRep(data: tiff),
          let data = bitmap.representation(using: .jpeg, properties: [.compressionFactor: 0.8]) else {
        throw NSError(domain: "image_encode", code: 5)
    }
    try data.write(to: destination, options: .atomic)
    try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: destination.path)
    let result = try JSONSerialization.data(withJSONObject: metadata)
    print(String(data: result, encoding: .utf8)!)
} catch {
    fputs("Unable to decode this attachment or requested position.\n", stderr)
    exit(1)
}

    }
}
