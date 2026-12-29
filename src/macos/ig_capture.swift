import Foundation
import ScreenCaptureKit
import AVFoundation
import Vision
import CoreImage
import AppKit
import ApplicationServices

// MARK: - Helpers

func jsonPrint(_ obj: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys]),
       let str = String(data: data, encoding: .utf8) {
        print(str)
        fflush(stdout)
    } else {
        print("{\"ok\":false,\"error\":\"json_encode_failed\"}")
        fflush(stdout)
    }
}

func getArg(_ flag: String, default defaultValue: String? = nil) -> String? {
    let args = CommandLine.arguments
    if let idx = args.firstIndex(of: flag), idx + 1 < args.count {
        return args[idx + 1]
    }
    return defaultValue
}

func findTargetWindow(appName: String, windowIndex: Int = 1, windowID: UInt32? = nil) async throws -> (window: SCWindow, app: SCRunningApplication) {
    let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
    let candidates = content.windows.filter { win in
        guard let owner = win.owningApplication?.applicationName else { return false }
        let matchesApp = owner.localizedCaseInsensitiveContains(appName)
        let normalLayer = win.windowLayer == 0
        let bigEnough = win.frame.width >= 300 && win.frame.height >= 300
        return matchesApp && normalLayer && bigEnough
    }
    let chosen: SCWindow?
    if let wid = windowID {
        chosen = candidates.first(where: { $0.windowID == wid })
    } else {
        let sorted = candidates.sorted(by: { ($0.frame.width * $0.frame.height) > ($1.frame.width * $1.frame.height) })
        let idx = max(0, min(windowIndex - 1, max(0, sorted.count - 1)))
        chosen = sorted.isEmpty ? nil : sorted[idx]
    }
    guard let win = chosen, let runningApp = win.owningApplication else {
        throw NSError(
            domain: "ig_capture",
            code: 404,
            userInfo: [NSLocalizedDescriptionKey: "No visible window found for app '\(appName)' (index=\(windowIndex)). Make sure it is open and not minimized."]
        )
    }
    return (win, runningApp)
}

let alertKeywords: [String] = [
    "try again later",
    "we limit how often",
    "help us confirm it's you",
    "confirm your account",
    "suspicious activity",
    "verify you are human",
    "enter the code",
    "captcha",
    "account has been suspended",
    "log in to instagram",
    "попробуйте позже",
    "мы ограничиваем",
    "подтвердите, что это вы",
    "подтвердите свой аккаунт",
    "подозрительная активность",
    "введите код",
    "войти в instagram",
    "аккаунт заблокирован",
    "проверка безопасности"
]

func detectAlert(in texts: [String]) -> (Bool, String?) {
    let joined = texts.joined(separator: " ").lowercased()
    for kw in alertKeywords {
        if joined.contains(kw) {
            return (true, kw)
        }
    }
    return (false, nil)
}

func recognizeText(in cgImage: CGImage, cropRightFraction: CGFloat? = nil) -> [String] {
    var target = cgImage
    if let frac = cropRightFraction {
        let w = CGFloat(cgImage.width)
        let h = CGFloat(cgImage.height)
        let rect = CGRect(x: w * (1.0 - frac), y: 0, width: w * frac, height: h)
        if let cropped = cgImage.cropping(to: rect) {
            target = cropped
        }
    }

    var results: [String] = []
    let request = VNRecognizeTextRequest { req, _ in
        guard let obs = req.results as? [VNRecognizedTextObservation] else { return }
        for item in obs {
            if let top = item.topCandidates(1).first {
                results.append(top.string)
            }
        }
    }
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["en-US", "ru-RU"]
    request.usesLanguageCorrection = false

    let handler = VNImageRequestHandler(cgImage: target, options: [:])
    try? handler.perform([request])
    return results
}

func parseHumanNumber(_ raw: String) -> Int? {
    var s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        .lowercased()
        .replacingOccurrences(of: "\u{00a0}", with: " ")
        .replacingOccurrences(of: "likes", with: "")
        .replacingOccurrences(of: "like", with: "")
        .replacingOccurrences(of: "лайков", with: "")
        .replacingOccurrences(of: "отметок", with: "")
        .trimmingCharacters(in: .whitespacesAndNewlines)

    if s.isEmpty { return nil }

    var multiplier: Double = 1.0
    if s.hasSuffix("млн") {
        multiplier = 1_000_000
        s = String(s.dropLast(3)).trimmingCharacters(in: .whitespaces)
    } else if s.hasSuffix("тыс.") || s.hasSuffix("тыс") {
        multiplier = 1_000
        s = s.replacingOccurrences(of: "тыс.", with: "").replacingOccurrences(of: "тыс", with: "").trimmingCharacters(in: .whitespaces)
    } else if s.hasSuffix("m") {
        multiplier = 1_000_000
        s = String(s.dropLast(1)).trimmingCharacters(in: .whitespaces)
    } else if s.hasSuffix("k") {
        multiplier = 1_000
        s = String(s.dropLast(1)).trimmingCharacters(in: .whitespaces)
    } else if s.hasSuffix("b") {
        multiplier = 1_000_000_000
        s = String(s.dropLast(1)).trimmingCharacters(in: .whitespaces)
    }

    // Handle grouped digits like "12 345" or "12,345" when no suffix
    if multiplier == 1.0 {
        let digitsOnly = s.filter { $0.isNumber }
        if digitsOnly.isEmpty { return nil }
        // Reject obvious non-counts like timestamps ("0:12") or leading-zero badges ("01 21")
        if s.contains(":") || s.contains("/") { return nil }
        if s.hasPrefix("0") && s.count > 1 && !s.hasPrefix("0.") && !s.hasPrefix("0,") { return nil }
        // Allow only digits, spaces, commas, dots
        let allowed = CharacterSet(charactersIn: "0123456789 ,.")
        if s.rangeOfCharacter(from: allowed.inverted) != nil { return nil }
        return Int(digitsOnly)
    } else {
        s = s.replacingOccurrences(of: ",", with: ".").replacingOccurrences(of: " ", with: "")
        guard let val = Double(s) else { return nil }
        return Int((val * multiplier).rounded())
    }
}

func extractLikes(from texts: [String]) -> (Int?, String?) {
    // Pattern priority: tokens with K/M/тыс/млн, or standalone plausible integers in the Reels right action bar
    let pattern = try? NSRegularExpression(
        pattern: #"^\s*(\d[\d\s,\.]*\s*(?:[kmb]|тыс\.?|млн)?)\s*$"#,
        options: [.caseInsensitive]
    )

    var candidates: [(Int, String)] = []
    for t in texts {
        let trimmed = t.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let regex = pattern else { continue }
        let range = NSRange(trimmed.startIndex..<trimmed.endIndex, in: trimmed)
        if regex.firstMatch(in: trimmed, range: range) != nil,
           let val = parseHumanNumber(trimmed),
           val >= 0 && val <= 500_000_000 {
            candidates.append((val, trimmed))
        }
    }

    // On Instagram Reels desktop, the action bar top-to-bottom is usually: Likes, Comments, Share, Save.
    // Likes is normally the FIRST numeric item in the right column.
    if let first = candidates.first {
        return (first.0, first.1)
    }
    return (nil, nil)
}

func computeDHash(from pixelBuffer: CVPixelBuffer, context: CIContext) -> UInt64 {
    let ciImage = CIImage(cvPixelBuffer: pixelBuffer)
    let w = ciImage.extent.width
    let h = ciImage.extent.height
    guard w > 0, h > 0 else { return 0 }

    // Crop to center vertical Reel area (avoid black sidebars on wide desktop browser windows)
    let insetRect = CGRect(x: w * 0.34, y: h * 0.14, width: w * 0.32, height: h * 0.72)
    let cropped = ciImage.cropped(to: insetRect)

    let scaleX = 9.0 / cropped.extent.width
    let scaleY = 8.0 / cropped.extent.height
    let scaled = cropped
        .transformed(by: CGAffineTransform(translationX: -cropped.extent.minX, y: -cropped.extent.minY))
        .transformed(by: CGAffineTransform(scaleX: scaleX, y: scaleY))

    var bytes = [UInt8](repeating: 0, count: 9 * 8)
    let colorSpace = CGColorSpaceCreateDeviceGray()
    context.render(
        scaled,
        toBitmap: &bytes,
        rowBytes: 9,
        bounds: CGRect(x: 0, y: 0, width: 9, height: 8),
        format: .L8,
        colorSpace: colorSpace
    )

    var hash: UInt64 = 0
    var bit: UInt64 = 0
    for y in 0..<8 {
        for x in 0..<8 {
            let left = bytes[y * 9 + x]
            let right = bytes[y * 9 + x + 1]
            if left > right {
                hash |= (1 << bit)
            }
            bit += 1
        }
    }
    return hash
}

func hammingDistance(_ a: UInt64, _ b: UInt64) -> Int {
    return (a ^ b).nonzeroBitCount
}

func savePNG(_ cgImage: CGImage, to path: String) -> Bool {
    let url = URL(fileURLWithPath: path)
    let rep = NSBitmapImageRep(cgImage: cgImage)
    guard let data = rep.representation(using: .png, properties: [:]) else { return false }
    do {
        try data.write(to: url)
        return true
    } catch {
        return false
    }
}

// MARK: - Single Frame Capture

func captureWindowImage(appName: String, windowIndex: Int = 1, windowID: UInt32? = nil) async throws -> (CGImage, SCWindow) {
    let (win, _) = try await findTargetWindow(appName: appName, windowIndex: windowIndex, windowID: windowID)
    let filter = SCContentFilter(desktopIndependentWindow: win)
    let cfg = SCStreamConfiguration()
    cfg.width = Int(win.frame.width * 2)
    cfg.height = Int(win.frame.height * 2)
    cfg.showsCursor = false
    let img = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg)
    return (img, win)
}

// MARK: - Video + Audio Recorder

final class ClipRecorder: NSObject, SCStreamOutput, SCStreamDelegate {
    private let outURL: URL
    private let minSeconds: Double
    private let maxSeconds: Double
    private let queue = DispatchQueue(label: "ig_capture.writer")
    private let ciContext = CIContext(options: [.useSoftwareRenderer: false])

    private var writer: AVAssetWriter?
    private var videoInput: AVAssetWriterInput?
    private var audioInput: AVAssetWriterInput?
    private var sessionStarted = false
    private var finished = false

    private var startPTS: CMTime?
    private var lastPTS: CMTime?
    private var videoFrames = 0
    private var audioBuffers = 0

    private var referenceHash: UInt64?
    private var lastHashCheckTime: Double = 0
    private var consecutiveMatches = 0
    private var stopReason = "unknown"

    private let doneSemaphore = DispatchSemaphore(value: 0)
    private let outputWidth: Int
    private let outputHeight: Int

    init(outURL: URL, width: Int, height: Int, minSeconds: Double, maxSeconds: Double) {
        self.outURL = outURL
        self.outputWidth = max(2, (width / 2) * 2)
        self.outputHeight = max(2, (height / 2) * 2)
        self.minSeconds = minSeconds
        self.maxSeconds = maxSeconds
        super.init()
    }

    func prepareWriter() throws {
        try? FileManager.default.removeItem(at: outURL)
        let w = try AVAssetWriter(outputURL: outURL, fileType: .mp4)

        let videoSettings: [String: Any] = [
            AVVideoCodecKey: AVVideoCodecType.h264,
            AVVideoWidthKey: outputWidth,
            AVVideoHeightKey: outputHeight,
            AVVideoCompressionPropertiesKey: [
                AVVideoAverageBitRateKey: 1_500_000,
                AVVideoProfileLevelKey: AVVideoProfileLevelH264HighAutoLevel,
                AVVideoExpectedSourceFrameRateKey: 15
            ]
        ]
        let vIn = AVAssetWriterInput(mediaType: .video, outputSettings: videoSettings)
        vIn.expectsMediaDataInRealTime = true
        if w.canAdd(vIn) { w.add(vIn) }

        let audioSettings: [String: Any] = [
            AVFormatIDKey: kAudioFormatMPEG4AAC,
            AVSampleRateKey: 44100,
            AVNumberOfChannelsKey: 2,
            AVEncoderBitRateKey: 128_000
        ]
        let aIn = AVAssetWriterInput(mediaType: .audio, outputSettings: audioSettings)
        aIn.expectsMediaDataInRealTime = true
        if w.canAdd(aIn) { w.add(aIn) }

        w.startWriting()
        self.writer = w
        self.videoInput = vIn
        self.audioInput = aIn
    }

    func finish(reason: String) {
        queue.async {
            guard !self.finished else { return }
            self.finished = true
            self.stopReason = reason
            self.videoInput?.markAsFinished()
            self.audioInput?.markAsFinished()
            if let w = self.writer, w.status == .writing {
                w.finishWriting {
                    self.doneSemaphore.signal()
                }
            } else {
                self.doneSemaphore.signal()
            }
        }
    }

    func waitUntilDone(timeout: Double) {
        _ = doneSemaphore.wait(timeout: .now() + timeout)
    }

    func summary() -> [String: Any] {
        var duration: Double = 0
        if let s = startPTS, let e = lastPTS {
            duration = CMTimeGetSeconds(CMTimeSubtract(e, s))
        }
        return [
            "ok": true,
            "output": outURL.path,
            "stop_reason": stopReason,
            "duration_seconds": (duration * 100).rounded() / 100,
            "video_frames": videoFrames,
            "audio_buffers": audioBuffers,
            "has_audio": audioBuffers > 0
        ]
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard sampleBuffer.isValid else { return }
        queue.async {
            guard !self.finished, let w = self.writer else { return }
            let pts = CMSampleBufferGetPresentationTimeStamp(sampleBuffer)

            switch type {
            case .screen:
                // Only process complete frames
                guard let attachments = CMSampleBufferGetSampleAttachmentsArray(sampleBuffer, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]],
                      let statusRaw = attachments.first?[.status] as? Int,
                      statusRaw == SCFrameStatus.complete.rawValue else {
                    return
                }

                if !self.sessionStarted {
                    w.startSession(atSourceTime: pts)
                    self.startPTS = pts
                    self.sessionStarted = true
                }

                if let vIn = self.videoInput, vIn.isReadyForMoreMediaData {
                    if vIn.append(sampleBuffer) {
                        self.videoFrames += 1
                        self.lastPTS = pts
                    }
                }

                if let s = self.startPTS {
                    let elapsed = CMTimeGetSeconds(CMTimeSubtract(pts, s))

                    // Capture reference hash at ~1.0s after transition settles
                    if self.referenceHash == nil && elapsed >= 1.0,
                       let pb = CMSampleBufferGetImageBuffer(sampleBuffer) {
                        self.referenceHash = self.computeHash(pb)
                        self.lastHashCheckTime = elapsed
                    }

                    // Check for loop every 0.5s after minSeconds
                    if let refHash = self.referenceHash,
                       elapsed >= self.minSeconds,
                       elapsed - self.lastHashCheckTime >= 0.5,
                       let pb = CMSampleBufferGetImageBuffer(sampleBuffer) {
                        self.lastHashCheckTime = elapsed
                        let curHash = self.computeHash(pb)
                        let dist = hammingDistance(refHash, curHash)
                        if dist <= 3 {
                            self.consecutiveMatches += 1
                            if self.consecutiveMatches >= 2 {
                                self.finish(reason: "loop_detected")
                                return
                            }
                        } else {
                            self.consecutiveMatches = 0
                        }
                    }

                    if elapsed >= self.maxSeconds {
                        self.finish(reason: "max_seconds")
                        return
                    }
                }

            case .audio:
                guard self.sessionStarted else { return }
                if let aIn = self.audioInput, aIn.isReadyForMoreMediaData {
                    if aIn.append(sampleBuffer) {
                        self.audioBuffers += 1
                    }
                }

            default:
                break
            }
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        finish(reason: "stream_error: \(error.localizedDescription)")
    }

    private func computeHash(_ pb: CVPixelBuffer) -> UInt64 {
        return computeDHash(from: pb, context: ciContext)
    }
}

// MARK: - Commands

@main
struct IGCaptureCLI {
    static func main() async {
        // Ensure CoreGraphics WindowServer connection is initialized before SCScreenshotManager
        _ = NSApplication.shared
        _ = CGMainDisplayID()

        let args = CommandLine.arguments
        let cmd = args.count >= 2 ? args[1] : "help"
        let appName = getArg("--app", default: "Google Chrome") ?? "Google Chrome"
        let windowIndex = Int(getArg("--window-index", default: "1") ?? "1") ?? 1
        let windowID: UInt32? = getArg("--window-id").flatMap { UInt32($0) }

        do {
            switch cmd {
            case "list-windows":
                let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
                let wins = content.windows.compactMap { win -> [String: Any]? in
                    guard let owner = win.owningApplication?.applicationName else { return nil }
                    guard win.windowLayer == 0 && win.frame.width >= 200 && win.frame.height >= 200 else { return nil }
                    return [
                        "window_id": win.windowID,
                        "app": owner,
                        "title": win.title ?? "",
                        "width": Int(win.frame.width),
                        "height": Int(win.frame.height)
                    ]
                }
                jsonPrint(["ok": true, "windows": wins])

            case "ocr-likes":
                let (img, _) = try await captureWindowImage(appName: appName, windowIndex: windowIndex, windowID: windowID)
                if let savePath = getArg("--save-frame") {
                    _ = savePNG(img, to: savePath)
                }
                // Reels desktop action bar (likes/comments/share) sits around x=58%..72% of wide browser windows
                let w = CGFloat(img.width)
                let h = CGFloat(img.height)
                let actionRect = CGRect(x: w * 0.57, y: h * 0.35, width: w * 0.16, height: h * 0.60)
                let actionImg = img.cropping(to: actionRect) ?? img
                let rightTexts = recognizeText(in: actionImg, cropRightFraction: nil)
                var (likes, likesRaw) = extractLikes(from: rightTexts)
                // Full-frame OCR only for alert/CAPTCHA detection (avoid false badge matches like '65' or '01 21')
                let fullTexts = recognizeText(in: img, cropRightFraction: nil)
                let (alert, reason) = detectAlert(in: fullTexts)
                jsonPrint([
                    "ok": true,
                    "likes_estimate": likes as Any,
                    "likes_raw": likesRaw as Any,
                    "right_texts": rightTexts,
                    "alert_detected": alert,
                    "alert_reason": reason as Any
                ])

            case "check-alert":
                let (img, _) = try await captureWindowImage(appName: appName, windowIndex: windowIndex, windowID: windowID)
                let fullTexts = recognizeText(in: img, cropRightFraction: nil)
                let (alert, reason) = detectAlert(in: fullTexts)
                jsonPrint([
                    "ok": true,
                    "alert_detected": alert,
                    "alert_reason": reason as Any
                ])

            case "press-down":
                let promptOpt = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
                let trusted = AXIsProcessTrustedWithOptions(promptOpt)
                if !trusted {
                    jsonPrint(["ok": false, "error": "accessibility_required", "trusted": false])
                    exit(2)
                }
                if let downEvent = CGEvent(keyboardEventSource: nil, virtualKey: 125, keyDown: true),
                   let upEvent = CGEvent(keyboardEventSource: nil, virtualKey: 125, keyDown: false) {
                    downEvent.post(tap: .cghidEventTap)
                    usleep(50_000)
                    upEvent.post(tap: .cghidEventTap)
                    jsonPrint(["ok": true, "trusted": true])
                } else {
                    jsonPrint(["ok": false, "error": "cgevent_failed"])
                    exit(1)
                }

            case "record":
                guard let outPath = getArg("--out") else {
                    jsonPrint(["ok": false, "error": "Missing --out <path.mp4>"])
                    exit(1)
                }
                let minSec = Double(getArg("--min-seconds", default: "6") ?? "6") ?? 6
                let maxSec = Double(getArg("--max-seconds", default: "90") ?? "90") ?? 90

                let (win, _) = try await findTargetWindow(appName: appName, windowIndex: windowIndex, windowID: windowID)
                let aspect = win.frame.height / max(1, win.frame.width)
                let targetW = min(720, Int(win.frame.width))
                let targetH = Int(Double(targetW) * Double(aspect))

                let outURL = URL(fileURLWithPath: outPath)
                let recorder = ClipRecorder(
                    outURL: outURL,
                    width: targetW,
                    height: targetH,
                    minSeconds: minSec,
                    maxSeconds: maxSec
                )
                try recorder.prepareWriter()

                let filter = SCContentFilter(desktopIndependentWindow: win)
                let cfg = SCStreamConfiguration()
                cfg.width = max(2, (targetW / 2) * 2)
                cfg.height = max(2, (targetH / 2) * 2)
                cfg.minimumFrameInterval = CMTime(value: 1, timescale: 15) // 15 fps is plenty for analysis & light on 8GB RAM
                cfg.queueDepth = 4
                cfg.showsCursor = false
                cfg.capturesAudio = true
                cfg.excludesCurrentProcessAudio = true
                cfg.sampleRate = 44100
                cfg.channelCount = 2

                let stream = SCStream(filter: filter, configuration: cfg, delegate: recorder)
                let videoQ = DispatchQueue(label: "ig_capture.video")
                let audioQ = DispatchQueue(label: "ig_capture.audio")
                try stream.addStreamOutput(recorder, type: .screen, sampleHandlerQueue: videoQ)
                try stream.addStreamOutput(recorder, type: .audio, sampleHandlerQueue: audioQ)

                try await stream.startCapture()
                recorder.waitUntilDone(timeout: maxSec + 10)
                try? await stream.stopCapture()

                jsonPrint(recorder.summary())

            default:
                jsonPrint([
                    "ok": false,
                    "usage": [
                        "ig_capture list-windows",
                        "ig_capture ocr-likes [--app 'Google Chrome'] [--save-frame frame.png]",
                        "ig_capture check-alert [--app 'Google Chrome']",
                        "ig_capture record --out clip.mp4 [--min-seconds 6] [--max-seconds 90] [--app 'Google Chrome']"
                    ]
                ])
            }
        } catch {
            jsonPrint(["ok": false, "error": error.localizedDescription])
            exit(1)
        }
    }
}
