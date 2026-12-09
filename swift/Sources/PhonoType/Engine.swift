import Foundation
import FoundationModels
import MLX
import MLXHuggingFace
import MLXLLM
import MLXLMCommon
import Speech
import Tokenizers
import AVFoundation

/// What the engine needs from the settings, copied so the worker never reads shared state.
struct EngineConfig {
    var whisperModel: String
    var llmModel: String
    var language: String?
    var aiCleanup: Bool
    var dictionary: [String]
    var replacements: [(String, String)]
    var snippets: [(String, String)]
    var stylePrompts: [String: String]
    var styles: [String: [String]]
    var openaiModel: String
}

struct MissingModel: Error { let repos: [String] }
struct EngineError: LocalizedError { let message: String; var errorDescription: String? { message } }

/// Speech and cleanup engines (sayo/engine.py). Used from one worker task at a time.
final class Engine {
    private(set) var ready = false
    private(set) var loaded: (String, String)?
    private var whisper: WhisperTranscriber?
    private var llm: ModelContainer?
    var lastError: String?
    var lastUsed = Date()

    var speech: String { Models.provider(loaded?.0 ?? "") }
    var brain: String { Models.provider(loaded?.1 ?? "") }

    func markStale() { ready = false }

    func load(_ cfg: EngineConfig, status: (String) -> Void) async throws {
        let sid = cfg.whisperModel, cid = cfg.llmModel
        let missing = [sid, cid].filter { !Models.ready($0) }
        if !missing.isEmpty { throw MissingModel(repos: missing) }
        if let l = loaded, l != (sid, cid) { unload() }
        status("Loading speech model…")
        switch Models.provider(sid) {
        case "whisper":
            if whisper == nil || loaded?.0 != sid {
                whisper = try WhisperTranscriber(folder: Models.localPath(sid)!)
                _ = whisper!.transcribe([Float](repeating: 0, count: 16000), language: cfg.language, prompt: nil)
            }
        case "apple":
            whisper = nil
            status("Getting Apple speech ready (the first time downloads the language)…")
            try await AppleSpeech.prepare(cfg.language)
        default:
            throw EngineError(message: "\(Models.byID[sid]?.name ?? sid) isn't available in this build yet")
        }
        status("Loading cleanup model…")
        switch Models.provider(cid) {
        case "mlx":
            if llm == nil || loaded?.1 != cid {
                llm = try await LLMModelFactory.shared.loadContainer(
                    from: Models.localPath(cid)!, using: #huggingFaceTokenizerLoader())
                loaded = (sid, cid)
                _ = try await mlxChat("Say OK.", "OK?", maxTokens: 2, shots: [])  // compile kernels
            }
        case "apple":
            llm = nil
            if case .unavailable(let why) = SystemLanguageModel.default.availability {
                throw EngineError(message: "Apple Intelligence is unavailable (\(why))")
            }
        default:
            llm = nil
        }
        loaded = (sid, cid)
        ready = true
        lastUsed = Date()
    }

    func unload() {
        ready = false
        loaded = nil
        whisper = nil
        llm = nil
        Memory.clearCache()
    }

    // MARK: speech
    func transcribe(_ audio: [Float], _ cfg: EngineConfig) async throws -> String {
        var text: String
        if speech == "apple" {
            text = try await AppleSpeech.transcribe(audio, locale: cfg.language)
        } else {
            guard let w = whisper else { throw EngineError(message: "Speech model isn't loaded") }
            let prompt = cfg.dictionary.isEmpty ? nil : "Vocabulary: " + cfg.dictionary.joined(separator: ", ") + "."
            text = w.transcribe(audio, language: cfg.language, prompt: prompt)
        }
        text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if speech == "whisper" && TextRules.whisperJunk.contains(text.lowercased()) && audio.count < Int(16000 * 2.5) {
            return ""
        }
        return TextRules.applyReplacements(text, cfg.replacements)
    }

    // MARK: LLM
    private func mlxChat(_ system: String, _ user: String, maxTokens: Int, shots: [(String, String)]) async throws -> String {
        guard let llm else { throw EngineError(message: "Cleanup model isn't loaded") }
        var msgs: [Chat.Message] = [.system(system)]
        for (q, a) in shots { msgs += [.user(q), .assistant(a)] }
        msgs.append(.user(user))
        let input = try await llm.prepare(input: UserInput(chat: msgs, additionalContext: ["enable_thinking": false]))
        let stream = try await llm.generate(input: input, parameters: GenerateParameters(maxTokens: maxTokens, temperature: 0))
        var out = ""
        for await g in stream { if case .chunk(let s) = g { out += s } }
        return out
    }

    private func chat(_ system: String, _ user: String, maxTokens: Int, shots: [(String, String)] = [], cfg: EngineConfig) async throws -> String {
        var out: String
        switch brain {
        case "claude": out = try await Cloud.claude(model: String((loaded?.1 ?? "").split(separator: ":", maxSplits: 1).last ?? ""),
                                                   system: system, user: user, maxTokens: maxTokens, shots: shots)
        case "openai": out = try await Cloud.openai(model: cfg.openaiModel, system: system, user: user, shots: shots)
        case "apple":
            var sys = system
            if !shots.isEmpty {
                sys += "\n\nExamples (input → output):\n" + shots.map { "\($0.0)\n→ \($0.1)\n" }.joined(separator: "\n")
            }
            let session = LanguageModelSession(instructions: sys)
            out = try await session.respond(to: user, options: GenerationOptions(temperature: 0)).content
        default: out = try await mlxChat(system, user, maxTokens: maxTokens, shots: shots)
        }
        return TextRules.stripThink(out)
    }

    func cleanup(_ raw: String, style: String, app: String?, _ cfg: EngineConfig) async -> String {
        if !cfg.aiCleanup || (brain == "mlx" && llm == nil) { return raw }
        if raw.split(separator: " ").count <= 2,
           !TextRules.matches(TextRules.re(#"\b(um|uh|new line|period|comma)\b"#, .caseInsensitive), raw) { return raw }
        let sp = cfg.stylePrompts[style] ?? cfg.stylePrompts["default"] ?? ""
        var parts = ["Style: \(sp)"]
        if let app { parts.append("The text will be typed into: \(app).") }
        if !cfg.dictionary.isEmpty { parts.append("Dictionary (spell exactly like this): " + cfg.dictionary.joined(separator: ", ")) }
        let system = TextRules.cleanupSystem + "\n\n" + parts.joined(separator: "\n")
        let shots = TextRules.fewShot.map { ("<transcript>\($0.0)</transcript>", $0.1) }
        var out: String
        do {
            out = try await chat(system, "<transcript>\(raw)</transcript>", maxTokens: raw.count / 2 + 64, shots: shots, cfg: cfg)
        } catch {
            log("cleanup failed (\(brain)): \(error.localizedDescription)")
            lastError = error.localizedDescription
            return TextRules.basicTidy(raw)
        }
        out = TextRules.sub(TextRules.re(#"^\s*</?transcript>\s*|\s*</?transcript>\s*$"#), out, "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        out = out.split(separator: "\n", omittingEmptySubsequences: false)
            .map { String($0).replacingOccurrences(of: #"\s+$"#, with: "", options: .regularExpression) }
            .joined(separator: "\n")
        if !TextRules.looksLikeEdit(raw, out) {
            log("cleanup rejected, using raw: \(out.debugDescription)")
            return TextRules.basicTidy(raw)
        }
        return out
    }

    func command(_ instruction: String, selection: String?, app: String?, _ cfg: EngineConfig) async throws -> String {
        let ctx = app.map { "\nThe result will be inserted into: \($0)." } ?? ""
        if let sel = selection, !sel.isEmpty {
            let user = "<selected_text>\n\(sel)\n</selected_text>\n\nInstruction: \(instruction)\(ctx)"
            return try await chat(TextRules.commandSystem, user, maxTokens: max(256, sel.count), cfg: cfg)
        }
        return try await chat(TextRules.generateSystem, "Request: \(instruction)\(ctx)", maxTokens: 600, cfg: cfg)
    }
}

/// Apple's on-device recognizer (packaging/sayo_apple.swift, now in-process).
enum AppleSpeech {
    static func transcriber(_ locale: String?) async throws -> SpeechTranscriber {
        let wanted = locale.map { Locale(identifier: $0) } ?? Locale.current
        guard let loc = await SpeechTranscriber.supportedLocale(equivalentTo: wanted) else {
            throw EngineError(message: "Apple speech doesn't support \(wanted.identifier)")
        }
        return SpeechTranscriber(locale: loc, transcriptionOptions: [], reportingOptions: [], attributeOptions: [])
    }

    static func prepare(_ locale: String?) async throws {
        let t = try await transcriber(locale)
        if let req = try await AssetInventory.assetInstallationRequest(supporting: [t]) { try await req.downloadAndInstall() }
    }

    static func transcribe(_ audio: [Float], locale: String?) async throws -> String {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("phono-\(UUID().uuidString).wav")
        defer { try? FileManager.default.removeItem(at: url) }
        let fmt = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 16000, channels: 1, interleaved: false)!
        do {
            let file = try AVAudioFile(forWriting: url, settings: fmt.settings)
            let buf = AVAudioPCMBuffer(pcmFormat: fmt, frameCapacity: AVAudioFrameCount(audio.count))!
            buf.frameLength = AVAudioFrameCount(audio.count)
            audio.withUnsafeBufferPointer { buf.floatChannelData![0].update(from: $0.baseAddress!, count: audio.count) }
            try file.write(from: buf)
        }
        let t = try await transcriber(locale)
        let analyzer = SpeechAnalyzer(modules: [t])
        let file = try AVAudioFile(forReading: url)
        let collect = Task { () -> String in
            var out = ""
            for try await r in t.results where r.isFinal { out += String(r.text.characters) }
            return out
        }
        if let last = try await analyzer.analyzeSequence(from: file) {
            try await analyzer.finalizeAndFinish(through: last)
        } else {
            await analyzer.cancelAndFinishNow()
        }
        return try await collect.value
    }
}

/// Claude and OpenAI over HTTPS. Only the transcript is sent, never audio.
enum Cloud {
    static func post(_ url: String, headers: [String: String], body: [String: Any]) async throws -> [String: Any] {
        var req = URLRequest(url: URL(string: url)!, timeoutInterval: 30)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "content-type")
        for (k, v) in headers { req.setValue(v, forHTTPHeaderField: k) }
        req.httpBody = try JSONSerialization.data(withJSONObject: body)
        let (data, resp) = try await URLSession.shared.data(for: req)
        let j = (try? JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
        guard (resp as? HTTPURLResponse)?.statusCode == 200 else {
            let msg = ((j["error"] as? [String: Any])?["message"] as? String) ?? String(data: data, encoding: .utf8) ?? "HTTP error"
            throw EngineError(message: String(msg.prefix(200)))
        }
        return j
    }

    static func messages(_ user: String, _ shots: [(String, String)]) -> [[String: String]] {
        shots.flatMap { [["role": "user", "content": $0.0], ["role": "assistant", "content": $0.1]] } + [["role": "user", "content": user]]
    }

    static func claude(model: String, system: String, user: String, maxTokens: Int, shots: [(String, String)]) async throws -> String {
        guard let key = Keys.get("claude") ?? ProcessInfo.processInfo.environment["ANTHROPIC_API_KEY"] else {
            throw EngineError(message: "Add your Anthropic API key in Settings › Models")
        }
        var body: [String: Any] = ["model": model, "max_tokens": max(4096, maxTokens * 2), "system": system,
                                   "messages": messages(user, shots), "output_config": ["effort": "low"]]
        var headers = ["x-api-key": key, "anthropic-version": "2023-06-01"]
        if model.hasPrefix("claude-haiku") {
            body["thinking"] = ["type": "disabled"]
        } else {
            headers["anthropic-beta"] = "server-side-fallback-2026-07-01"
            body["fallbacks"] = "default"
        }
        let j = try await post("https://api.anthropic.com/v1/messages", headers: headers, body: body)
        if (j["stop_reason"] as? String) == "refusal" { throw EngineError(message: "Claude declined this request") }
        return ((j["content"] as? [[String: Any]]) ?? []).filter { $0["type"] as? String == "text" }
            .compactMap { $0["text"] as? String }.joined()
    }

    static func openai(model: String, system: String, user: String, shots: [(String, String)]) async throws -> String {
        guard let key = Keys.get("openai") else { throw EngineError(message: "Add your OpenAI API key in Settings › Models") }
        let msgs = [["role": "system", "content": system]] + messages(user, shots)
        let headers = ["authorization": "Bearer \(key)"]
        var j: [String: Any]
        do {
            j = try await post("https://api.openai.com/v1/chat/completions", headers: headers,
                               body: ["model": model, "messages": msgs, "reasoning_effort": "minimal"])
        } catch {
            j = try await post("https://api.openai.com/v1/chat/completions", headers: headers, body: ["model": model, "messages": msgs])
        }
        let choice = (j["choices"] as? [[String: Any]])?.first
        return ((choice?["message"] as? [String: Any])?["content"] as? String) ?? ""
    }
}
