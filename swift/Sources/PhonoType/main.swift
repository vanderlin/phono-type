import AppKit
import Foundation
import MLX

if let i = CommandLine.arguments.firstIndex(of: "--render-icon"), i + 1 < CommandLine.arguments.count {
    Brand.renderIcon(to: CommandLine.arguments[i + 1])
    exit(0)
}

let args = CommandLine.arguments

/// Headless check of the whole pipeline with the user's settings and models:
/// phono --pipeline <audio file>... (transcribe + cleanup, with timings).
func runPipeline(_ files: [String]) async throws {
    let store = try Store()
    var cfg = AppState.engineConfig(store)
    if let m = ProcessInfo.processInfo.environment["PHONO_LLM"] { cfg.llmModel = m }
    if let m = ProcessInfo.processInfo.environment["PHONO_WHISPER"] { cfg.whisperModel = m }
    let engine = Engine()
    let t0 = Date()
    try await engine.load(cfg) { log($0) }
    print("load: \(Int(Date().timeIntervalSince(t0) * 1000)) ms (\(cfg.whisperModel), \(cfg.llmModel))")
    for f in files {
        let audio = try Recorder.load(URL(fileURLWithPath: f))
        let t1 = Date()
        let raw = try await engine.transcribe(AudioUtil.normalize(audio), cfg)
        let t2 = Date()
        let text = await engine.cleanup(raw, style: "default", app: "TextEdit", cfg)
        let t3 = Date()
        print(String(format: "%.1fs audio | whisper %d ms | llm %d ms\n  raw:  %@\n  text: %@", Double(audio.count) / 16000,
                     Int(t2.timeIntervalSince(t1) * 1000), Int(t3.timeIntervalSince(t2) * 1000), raw, text))
    }
    print("MLX active memory: \(Memory.activeMemory / 1_000_000) MB")
}

if let i = args.firstIndex(of: "--pipeline") {
    let files = Array(args[(i + 1)...])
    let sem = DispatchSemaphore(value: 0)
    Task.detached {
        do { try await runPipeline(files) } catch { print("error: \(error)") }
        sem.signal()
    }
    sem.wait()
    exit(0)
}

AppMain.run()
