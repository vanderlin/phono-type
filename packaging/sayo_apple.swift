// sayo-apple: Apple's on-device speech recognizer (SpeechAnalyzer) and language model
// (Foundation Models) for Sayo. A long-lived helper: one JSON request per line on stdin,
// one JSON reply per line on stdout.
//
//   {"op":"status"}                                   -> {"ok":true,"speech":true,"llm":"available"}
//   {"op":"prepare","locale":"en"}                    -> {"ok":true}  (downloads the language once)
//   {"op":"transcribe","path":"/x.wav","locale":"en"} -> {"ok":true,"text":"..."}
//   {"op":"chat","system":"...","prompt":"..."}       -> {"ok":true,"text":"..."}
//
// Build: swiftc -O packaging/sayo_apple.swift -o <out>
import AVFoundation
import Foundation
import FoundationModels
import Speech

func reply(_ obj: [String: Any]) {
    let data = try! JSONSerialization.data(withJSONObject: obj)
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write("\n".data(using: .utf8)!)
}

func llmStatus() -> String {
    switch SystemLanguageModel.default.availability {
    case .available: return "available"
    case .unavailable(let reason):
        switch reason {
        case .deviceNotEligible: return "This Mac can't run Apple Intelligence."
        case .appleIntelligenceNotEnabled: return "Turn on Apple Intelligence in System Settings."
        case .modelNotReady: return "Apple Intelligence is still downloading."
        @unknown default: return "Apple Intelligence is unavailable."
        }
    }
}

func makeTranscriber(_ locale: String?) async throws -> SpeechTranscriber {
    let wanted = locale.map { Locale(identifier: $0) } ?? Locale.current
    guard let loc = await SpeechTranscriber.supportedLocale(equivalentTo: wanted) else {
        throw NSError(domain: "sayo", code: 1,
                      userInfo: [NSLocalizedDescriptionKey: "Apple speech doesn't support \(wanted.identifier)"])
    }
    return SpeechTranscriber(locale: loc, transcriptionOptions: [],
                             reportingOptions: [], attributeOptions: [])
}

// First use of a language downloads its on-device model; done once at load time.
func prepare(locale: String?) async throws {
    let transcriber = try await makeTranscriber(locale)
    if let req = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) {
        try await req.downloadAndInstall()
    }
}

func transcribe(path: String, locale: String?) async throws -> String {
    let transcriber = try await makeTranscriber(locale)
    let analyzer = SpeechAnalyzer(modules: [transcriber])
    let file = try AVAudioFile(forReading: URL(fileURLWithPath: path))
    let collect = Task { () -> String in
        var out = ""
        for try await r in transcriber.results where r.isFinal {
            out += String(r.text.characters)
        }
        return out
    }
    if let last = try await analyzer.analyzeSequence(from: file) {
        try await analyzer.finalizeAndFinish(through: last)
    } else {
        await analyzer.cancelAndFinishNow()
    }
    return try await collect.value.trimmingCharacters(in: .whitespacesAndNewlines)
}

func chat(system: String, prompt: String) async throws -> String {
    let session = LanguageModelSession(instructions: system)
    let res = try await session.respond(to: prompt, options: GenerationOptions(temperature: 0))
    return res.content
}

@main
struct Main {
    static func main() async {
        while let line = readLine() {
            guard let data = line.data(using: .utf8),
                  let req = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let op = req["op"] as? String else {
                reply(["ok": false, "error": "bad request"])
                continue
            }
            do {
                switch op {
                case "status":
                    reply(["ok": true, "speech": SpeechTranscriber.isAvailable, "llm": llmStatus()])
                case "prepare":
                    try await prepare(locale: req["locale"] as? String)
                    reply(["ok": true])
                case "transcribe":
                    let text = try await transcribe(path: req["path"] as? String ?? "",
                                                    locale: req["locale"] as? String)
                    reply(["ok": true, "text": text])
                case "chat":
                    let text = try await chat(system: req["system"] as? String ?? "",
                                              prompt: req["prompt"] as? String ?? "")
                    reply(["ok": true, "text": text])
                default:
                    reply(["ok": false, "error": "unknown op \(op)"])
                }
            } catch {
                reply(["ok": false, "error": error.localizedDescription])
            }
        }
    }
}
