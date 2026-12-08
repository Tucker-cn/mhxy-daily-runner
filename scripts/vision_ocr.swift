import Foundation
import Vision
import AppKit

struct OCRItem: Codable {
    let text: String
    let x: Double
    let y: Double
    let w: Double
    let h: Double
    let cx: Double
    let cy: Double
    let conf: Float
}

func loadScaledCGImage(path: String, maxWidth: Int = 1400) -> CGImage? {
    let url = URL(fileURLWithPath: path)
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
    let opts: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceCreateThumbnailWithTransform: true,
        kCGImageSourceThumbnailMaxPixelSize: maxWidth,
    ]
    return CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary)
}

func recognize(path: String, encoder: JSONEncoder) -> String {
    guard let cgImage = loadScaledCGImage(path: path) else {
        return "[]"
    }
    var results: [OCRItem] = []
    let request = VNRecognizeTextRequest { req, _ in
        guard let observations = req.results as? [VNRecognizedTextObservation] else { return }
        for obs in observations {
            guard let top = obs.topCandidates(1).first else { continue }
            let box = obs.boundingBox
            let x = Double(box.origin.x)
            let y = Double(1.0 - box.origin.y - box.size.height)
            let w = Double(box.size.width)
            let h = Double(box.size.height)
            results.append(OCRItem(
                text: top.string,
                x: x,
                y: y,
                w: w,
                h: h,
                cx: x + w / 2.0,
                cy: y + h / 2.0,
                conf: top.confidence
            ))
        }
    }
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["zh-Hans", "zh-Hant", "en-US"]
    request.usesLanguageCorrection = false

    let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
    do {
        try handler.perform([request])
        let data = try encoder.encode(results)
        return String(data: data, encoding: .utf8) ?? "[]"
    } catch {
        return "[]"
    }
}

let encoder = JSONEncoder()
if CommandLine.arguments.count >= 2 && CommandLine.arguments[1] == "--server" {
    while let line = readLine() {
        let path = line.trimmingCharacters(in: .whitespacesAndNewlines)
        if path.isEmpty { continue }
        if path == "QUIT" { break }
        let out = recognize(path: path, encoder: encoder)
        print(out)
        fflush(stdout)
    }
} else if CommandLine.arguments.count >= 2 {
    print(recognize(path: CommandLine.arguments[1], encoder: encoder))
} else {
    fputs("Usage: vision_ocr <image_path> | vision_ocr --server\n", stderr)
    exit(1)
}
