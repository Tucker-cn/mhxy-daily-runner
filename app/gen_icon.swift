import Cocoa
import CoreGraphics

let iconsetPath = CommandLine.arguments[1]
let fm = FileManager.default
try? fm.createDirectory(atPath: iconsetPath, withIntermediateDirectories: true)

func renderIcon(size: Int) -> NSImage {
    let s = CGFloat(size)
    let img = NSImage(size: NSSize(width: s, height: s))
    img.lockFocus()
    guard let ctx = NSGraphicsContext.current?.cgContext else {
        img.unlockFocus()
        return img
    }

    // macOS standard squircle padding (~10% inset)
    let inset = s * 0.08
    let rect = CGRect(x: inset, y: inset, width: s - inset * 2, height: s - inset * 2)
    let radius = rect.width * 0.225
    let path = CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)

    // Soft drop shadow
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -s * 0.025), blur: s * 0.04, color: NSColor.black.withAlphaComponent(0.35).cgColor)
    ctx.addPath(path)
    ctx.setFillColor(NSColor(calibratedRed: 0.12, green: 0.10, blue: 0.28, alpha: 1.0).cgColor)
    ctx.fillPath()
    ctx.restoreGState()

    // Clip to rounded rect
    ctx.saveGState()
    ctx.addPath(path)
    ctx.clip()

    // Deep indigo -> royal violet -> warm dusk gradient
    let colors = [
        NSColor(calibratedRed: 0.09, green: 0.12, blue: 0.32, alpha: 1.0).cgColor,
        NSColor(calibratedRed: 0.22, green: 0.15, blue: 0.48, alpha: 1.0).cgColor,
        NSColor(calibratedRed: 0.42, green: 0.18, blue: 0.45, alpha: 1.0).cgColor
    ] as CFArray
    let space = CGColorSpaceCreateDeviceRGB()
    if let grad = CGGradient(colorsSpace: space, colors: colors, locations: [0.0, 0.55, 1.0]) {
        ctx.drawLinearGradient(grad,
                               start: CGPoint(x: rect.minX, y: rect.maxY),
                               end: CGPoint(x: rect.maxX, y: rect.minY),
                               options: [])
    }

    // Radial golden aura glow behind center
    let glowColors = [
        NSColor(calibratedRed: 1.0, green: 0.84, blue: 0.38, alpha: 0.42).cgColor,
        NSColor(calibratedRed: 1.0, green: 0.65, blue: 0.25, alpha: 0.0).cgColor
    ] as CFArray
    if let glow = CGGradient(colorsSpace: space, colors: glowColors, locations: [0.0, 1.0]) {
        let center = CGPoint(x: rect.midX, y: rect.midY + rect.height * 0.04)
        ctx.drawRadialGradient(glow, startCenter: center, startRadius: 0, endCenter: center, endRadius: rect.width * 0.48, options: [])
    }

    // Subtle golden inner ring
    let ringRect = rect.insetBy(dx: rect.width * 0.06, dy: rect.height * 0.06)
    let ringPath = CGPath(roundedRect: ringRect, cornerWidth: ringRect.width * 0.20, cornerHeight: ringRect.height * 0.20, transform: nil)
    ctx.addPath(ringPath)
    ctx.setStrokeColor(NSColor(calibratedRed: 1.0, green: 0.86, blue: 0.52, alpha: 0.45).cgColor)
    ctx.setLineWidth(max(1.5, s * 0.012))
    ctx.strokePath()

    // Golden decorative circle emblem
    let emblemSize = rect.width * 0.64
    let emblemRect = CGRect(x: rect.midX - emblemSize / 2, y: rect.midY - emblemSize / 2, width: emblemSize, height: emblemSize)
    ctx.setStrokeColor(NSColor(calibratedRed: 1.0, green: 0.85, blue: 0.45, alpha: 0.55).cgColor)
    ctx.setLineWidth(max(1.5, s * 0.018))
    ctx.strokeEllipse(in: emblemRect)

    // Draw "梦" character in crisp bold PingFang SC with golden gradient / glow
    let font = NSFont(name: "PingFangSC-Semibold", size: rect.width * 0.44) ?? NSFont.boldSystemFont(ofSize: rect.width * 0.44)
    let para = NSMutableParagraphStyle()
    para.alignment = .center
    let attrs: [NSAttributedString.Key: Any] = [
        .font: font,
        .foregroundColor: NSColor(calibratedRed: 1.0, green: 0.92, blue: 0.65, alpha: 1.0),
        .paragraphStyle: para
    ]
    let str = NSAttributedString(string: "梦", attributes: attrs)
    let textSize = str.size()
    let textRect = CGRect(
        x: rect.midX - textSize.width / 2,
        y: rect.midY - textSize.height / 2 - rect.height * 0.02,
        width: textSize.width,
        height: textSize.height
    )
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -s * 0.012), blur: s * 0.03, color: NSColor(calibratedRed: 0.85, green: 0.45, blue: 0.05, alpha: 0.7).cgColor)
    str.draw(in: textRect)
    ctx.restoreGState()

    // Small golden star sparkles
    func drawSparkle(cx: CGFloat, cy: CGFloat, r: CGFloat) {
        ctx.saveGState()
        ctx.setFillColor(NSColor(calibratedRed: 1.0, green: 0.95, blue: 0.75, alpha: 0.9).cgColor)
        let p = CGMutablePath()
        p.move(to: CGPoint(x: cx, y: cy + r))
        p.addQuadCurve(to: CGPoint(x: cx + r, y: cy), control: CGPoint(x: cx + r * 0.2, y: cy + r * 0.2))
        p.addQuadCurve(to: CGPoint(x: cx, y: cy - r), control: CGPoint(x: cx + r * 0.2, y: cy - r * 0.2))
        p.addQuadCurve(to: CGPoint(x: cx - r, y: cy), control: CGPoint(x: cx - r * 0.2, y: cy - r * 0.2))
        p.addQuadCurve(to: CGPoint(x: cx, y: cy + r), control: CGPoint(x: cx - r * 0.2, y: cy + r * 0.2))
        ctx.addPath(p)
        ctx.fillPath()
        ctx.restoreGState()
    }
    drawSparkle(cx: rect.minX + rect.width * 0.22, cy: rect.maxY - rect.height * 0.22, r: rect.width * 0.055)
    drawSparkle(cx: rect.maxX - rect.width * 0.20, cy: rect.minY + rect.height * 0.24, r: rect.width * 0.04)

    ctx.restoreGState()
    img.unlockFocus()
    return img
}

let sizes: [(Int, String)] = [
    (16, "icon_16x16.png"),
    (32, "icon_16x16@2x.png"),
    (32, "icon_32x32.png"),
    (64, "icon_32x32@2x.png"),
    (128, "icon_128x128.png"),
    (256, "icon_128x128@2x.png"),
    (256, "icon_256x256.png"),
    (512, "icon_256x256@2x.png"),
    (512, "icon_512x512.png"),
    (1024, "icon_512x512@2x.png")
]

for (px, name) in sizes {
    let img = renderIcon(size: px)
    if let tiff = img.tiffRepresentation,
       let rep = NSBitmapImageRep(data: tiff),
       let png = rep.representation(using: .png, properties: [:]) {
        let out = (iconsetPath as NSString).appendingPathComponent(name)
        try? png.write(to: URL(fileURLWithPath: out))
    }
}
print("Iconset generated at \(iconsetPath)")
