import Foundation
import MLX

/// Transcription loop, after mlx_whisper/transcribe.py and decoding.py: no timestamps,
/// temperature fallback, no-speech detection and an initial prompt (the dictionary).
/// Audio longer than 30 s is cut at the quietest point near each window's end.
final class WhisperTranscriber {
    let model: Whisper
    let tokenizer: WhisperTokenizer
    let dtype: DType
    private var suppressMask: MLXArray
    private var blankMask: MLXArray

    init(folder: URL, dtype: DType = .float16) throws {
        model = try Whisper.load(folder, dtype: dtype)
        self.dtype = dtype
        tokenizer = try WhisperTokenizer(multilingual: model.dims.isMultilingual, numLanguages: model.dims.numLanguages)
        let n = model.dims.n_vocab
        var suppress = Set(tokenizer.nonSpeechTokens)
        suppress.formUnion([tokenizer.transcribe, tokenizer.translate, tokenizer.sot, tokenizer.sotPrev,
                            tokenizer.sotLM, tokenizer.noSpeech])
        var m = [Float](repeating: 0, count: n)
        for t in suppress where t < n { m[t] = -.infinity }
        suppressMask = MLXArray(m)
        var b = [Float](repeating: 0, count: n)
        for t in tokenizer.encode(" ") + [tokenizer.eot] { b[t] = -.infinity }
        blankMask = MLXArray(b)
    }

    struct Result { var tokens: [Int]; var text: String; var avgLogprob: Float; var noSpeechProb: Float; var compression: Float }

    func transcribe(_ audio: [Float], language: String?, prompt: String?) -> String {
        let nMels = model.dims.n_mels
        let mel = WhisperAudio.logMel(audio, nMels: nMels, padding: WhisperAudio.nSamples)
        let contentFrames = audio.count / WhisperAudio.hop
        let promptTokens = prompt.map { tokenizer.encode(" " + $0.trimmingCharacters(in: .whitespaces)) } ?? []
        var lang = language
        var texts: [String] = []
        var seek = 0
        while seek < contentFrames {
            var end = min(seek + WhisperAudio.nFrames, contentFrames)
            if end < contentFrames { end = quietCut(audio, from: seek, to: end) }
            var seg = mel[seek ..< end]
            if seg.dim(0) < WhisperAudio.nFrames {
                seg = padded(seg, widths: [IntOrPair((0, WhisperAudio.nFrames - seg.dim(0))), IntOrPair((0, 0))])
            }
            let features = model.encoder(seg.expandedDimensions(axis: 0).asType(dtype))
            if tokenizer.multilingual && lang == nil { lang = detectLanguage(features) }
            var result: Result? = nil
            for t: Float in [0, 0.2, 0.4] {
                let r = decode(features, language: lang, prompt: promptTokens, temperature: t)
                result = r
                var fallback = r.compression > 2.4 || r.avgLogprob < -1
                if r.noSpeechProb > 0.6 { fallback = false }
                if !fallback { break }
            }
            let kept = result.map { !($0.noSpeechProb > 0.6 && $0.avgLogprob < -1) } ?? false
            if let r = result, kept {
                texts.append(r.text.trimmingCharacters(in: .whitespacesAndNewlines))
            }
            if contentFrames > WhisperAudio.nFrames, let r = result {
                // One line per 30 s window of a long dictation, to see where words go missing.
                log(String(format: "  window %.1f–%.1fs: %d words, no-speech %.2f, logprob %.2f%@",
                           Double(seek) / 100, Double(end) / 100, r.text.split(separator: " ").count,
                           r.noSpeechProb, r.avgLogprob, kept ? "" : " — DROPPED as silence"))
            }
            seek = end
        }
        return texts.filter { !$0.isEmpty }.joined(separator: " ")
    }

    /// Frame index (mel frames) to end a window at: the quietest 20 ms in its last 10 s.
    private func quietCut(_ audio: [Float], from: Int, to: Int) -> Int {
        let hop = WhisperAudio.hop
        let lo = max(from + 2000, to - 1000), frame = 320
        var best = to, bestE = Float.infinity
        var f = lo
        while f + 2 <= to {
            let s = f * hop
            var e: Float = 0
            for i in s ..< min(s + frame, audio.count) { e += audio[i] * audio[i] }
            if e < bestE { bestE = e; best = f }
            f += 2
        }
        return best
    }

    private func detectLanguage(_ features: MLXArray) -> String {
        let (logits, _) = model.decoder(MLXArray([Int32(tokenizer.sot)]).expandedDimensions(axis: 0), xa: features, cache: nil)
        let last = logits[0, -1].asType(.float32)
        let langs = tokenizer.languageTokens
        let idx = MLXArray(langs.map { Int32($0.1) })
        let best = argMax(last[idx]).item(Int.self)
        return langs[best].0
    }

    private func decode(_ features: MLXArray, language: String?, prompt: [Int], temperature: Float) -> Result {
        let ctx = model.dims.n_text_ctx
        var initial: [Int] = []
        if !prompt.isEmpty { initial = [tokenizer.sotPrev] + prompt.suffix(ctx / 2 - 1) }
        let sotIndex = initial.count
        initial += tokenizer.sotSequence(language: language) + [tokenizer.noTimestamps]
        let sampleBegin = initial.count
        let sampleLen = ctx / 2

        var cache: [WhisperBlock.Cache]? = nil
        var input = MLXArray(initial.map { Int32($0) }).expandedDimensions(axis: 0)
        var out: [Int] = []
        var sumLogprob: Float = 0
        var noSpeech: Float = 0
        for step in 0 ..< sampleLen {
            let (logits, c) = model.decoder(input, xa: features, cache: cache)
            cache = c
            if step == 0 {
                let probs = softmax(logits[0, sotIndex].asType(.float32), axis: -1)
                noSpeech = probs[tokenizer.noSpeech].item(Float.self)
            }
            var l = logits[0, -1].asType(.float32) + suppressMask
            if step == 0 { l = l + blankMask }
            let next: Int
            if temperature == 0 {
                next = argMax(l).item(Int.self)
            } else {
                next = MLXRandom.categorical(l / temperature).item(Int.self)
            }
            let lp = (l - logSumExp(l)).asType(.float32)[next].item(Float.self)
            if next == tokenizer.eot || sampleBegin + out.count >= ctx - 1 { break }
            sumLogprob += lp
            out.append(next)
            input = MLXArray([Int32(next)]).expandedDimensions(axis: 0)
        }
        let text = tokenizer.decode(out)
        return Result(tokens: out, text: text, avgLogprob: sumLogprob / Float(out.count + 1),
                      noSpeechProb: noSpeech, compression: compressionRatio(text))
    }

    private func compressionRatio(_ text: String) -> Float {
        let d = Data(text.utf8)
        guard !d.isEmpty, let c = try? (d as NSData).compressed(using: .zlib) else { return 0 }
        return Float(d.count) / Float(c.length)
    }
}
