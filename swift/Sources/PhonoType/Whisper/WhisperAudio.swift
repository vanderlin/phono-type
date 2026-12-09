import Foundation
import MLX

/// Log-mel spectrogram, as mlx_whisper/audio.py.
enum WhisperAudio {
    static let sampleRate = 16000, nFFT = 400, hop = 160, chunkSeconds = 30
    static let nSamples = 30 * 16000, nFrames = 3000

    private static var filters: [Int: MLXArray] = [:]
    private static let filterLock = NSLock()

    static func melFilters(_ n: Int) -> MLXArray {
        filterLock.lock(); defer { filterLock.unlock() }
        if let f = filters[n] { return f }
        let data = try! Data(contentsOf: Config.resource("mel_\(n).f32"))
        let f = MLXArray(data, [n, nFFT / 2 + 1], type: Float.self)
        filters[n] = f
        return f
    }

    static func hanning(_ n: Int) -> MLXArray {
        // periodic Hann window, np.hanning(n + 1)[:-1]
        MLXArray((0 ..< n).map { 0.5 - 0.5 * cos(2 * Float.pi * Float($0) / Float(n)) })
    }

    /// audio: 16 kHz mono samples. Returns (frames, nMels).
    static func logMel(_ samples: [Float], nMels: Int, padding: Int = 0) -> MLXArray {
        var x = MLXArray(samples + [Float](repeating: 0, count: padding))
        // reflect pad by nFFT/2 on both sides
        let p = nFFT / 2
        let n = x.dim(0)
        let prefix = x[1 ..< (p + 1)][.stride(by: -1)]
        let suffix = x[(n - p - 1) ..< (n - 1)][.stride(by: -1)]
        x = concatenated([prefix, x, suffix])
        let t = (x.dim(0) - nFFT + hop) / hop
        let frames = asStrided(x, [t, nFFT], strides: [hop, 1])
        let freqs = rfft(frames * hanning(nFFT))
        let mags = abs(freqs[0 ..< (t - 1)]).square()
        let mel = matmul(mags, melFilters(nMels).T)
        var logSpec = log10(maximum(mel, MLXArray(Float(1e-10))))
        logSpec = maximum(logSpec, logSpec.max() - 8.0)
        return (logSpec + 4.0) / 4.0
    }
}
