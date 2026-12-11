// Vẽ mỗi dòng phụ đề thành PNG trong suốt 1920x160 (chữ trắng, viền đen, bóng nhẹ).
// Dùng: swift subpng.swift cues.json outdir [tên-font] [cỡ-chữ]
// cues.json: [{"id": 1, "text": "..."}, ...]  → outdir/001.png ...
import AppKit
import Foundation

let args = CommandLine.arguments
let cues = try! JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: args[1]))) as! [[String: Any]]
let outDir = args[2]
let fontName = args.count > 3 ? args[3] : "HiraginoSans-W6"
let fontSize = args.count > 4 ? CGFloat(Double(args[4]) ?? 54) : 54
let W = 1920, H = 160
let font = NSFont(name: fontName, size: fontSize) ?? NSFont.boldSystemFont(ofSize: fontSize)

for c in cues {
    let id = c["id"] as! Int
    let text = c["text"] as! String
    let path = "\(outDir)/\(String(format: "%03d", id)).png"
    if FileManager.default.fileExists(atPath: path) { continue }   // resume
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: W, pixelsHigh: H, bitsPerSample: 8,
                               samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                               colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let para = NSMutableParagraphStyle(); para.alignment = .center
    let base: [NSAttributedString.Key: Any] = [.font: font, .paragraphStyle: para]
    let size = (text as NSString).size(withAttributes: base)
    let rect = NSRect(x: 40, y: (CGFloat(H) - size.height) / 2, width: CGFloat(W - 80), height: size.height)
    // 1) viền đen dày + bóng
    let sh = NSShadow(); sh.shadowColor = NSColor.black.withAlphaComponent(0.6)
    sh.shadowOffset = NSSize(width: 0, height: -3); sh.shadowBlurRadius = 6
    var stroke = base
    stroke[.strokeColor] = NSColor.black; stroke[.strokeWidth] = 14.0; stroke[.shadow] = sh
    (text as NSString).draw(in: rect, withAttributes: stroke)
    // 2) chữ trắng phủ lên
    var fill = base; fill[.foregroundColor] = NSColor.white
    (text as NSString).draw(in: rect, withAttributes: fill)
    NSGraphicsContext.restoreGraphicsState()
    try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: path))
}
print("done \(cues.count)")
