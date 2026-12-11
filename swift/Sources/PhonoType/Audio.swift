import AVFoundation
import CoreAudio
import Foundation

/// Microphone capture (sayo/audio.py): opens the mic only while recording, 16 kHz mono.
final class Recorder {
    static let targetRate = 16000.0
    var deviceName: String?
    private var engine: AVAudioEngine?
    private var converter: AVAudioConverter?
    private var samples: [Float] = []
    private let lock = NSLock()
    /// Recent loudness (0..1), newest last, for the pill's waveform.
    private(set) var levels = [Float](repeating: 0, count: 48)

    var recording: Bool { lock.lock(); defer { lock.unlock() }; return engine != nil }

    func levelsSnapshot() -> [Float] { lock.lock(); defer { lock.unlock() }; return levels }

    func start() throws {
        lock.lock()
        if let e = engine { e.inputNode.removeTap(onBus: 0); e.stop(); engine = nil }
        samples = []
        lock.unlock()

        let e = AVAudioEngine()
        if let name = deviceName, let id = Recorder.deviceID(named: name) {
            var dev = id
            if let unit = e.inputNode.audioUnit {
                AudioUnitSetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0,
                                     &dev, UInt32(MemoryLayout<AudioDeviceID>.size))
            }
        }
        let input = e.inputNode
        let fmt = input.outputFormat(forBus: 0)
        guard fmt.sampleRate > 0, fmt.channelCount > 0 else {
            throw NSError(domain: "audio", code: 1, userInfo: [NSLocalizedDescriptionKey: "No microphone input"])
        }
        let out = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: Recorder.targetRate, channels: 1, interleaved: false)!
        let conv = AVAudioConverter(from: fmt, to: out)
        converter = conv
        input.installTap(onBus: 0, bufferSize: 1024, format: fmt) { [weak self] buf, _ in
            self?.consume(buf, out: out)
        }
        e.prepare()
        try e.start()
        lock.lock(); engine = e; lock.unlock()
    }

    private func consume(_ buf: AVAudioPCMBuffer, out: AVAudioFormat) {
        guard let conv = converter else { return }
        let cap = AVAudioFrameCount(Double(buf.frameLength) * out.sampleRate / buf.format.sampleRate) + 32
        guard let dst = AVAudioPCMBuffer(pcmFormat: out, frameCapacity: cap) else { return }
        var fed = false
        var err: NSError?
        conv.convert(to: dst, error: &err) { _, status in
            if fed { status.pointee = .noDataNow; return nil }
            fed = true
            status.pointee = .haveData
            return buf
        }
        guard let ch = dst.floatChannelData else { return }
        let n = Int(dst.frameLength)
        let chunk = Array(UnsafeBufferPointer(start: ch[0], count: n))
        var sum: Float = 0
        for v in chunk { sum += v * v }
        let rms = (sum / Float(max(n, 1))).squareRoot() + 1e-9
        let db = 20 * log10(rms)
        let lv = min(max((db + 60) / 50, 0), 1)
        lock.lock()
        samples += chunk
        levels.removeFirst(); levels.append(lv)
        lock.unlock()
    }

    func stop() -> [Float] {
        lock.lock()
        let e = engine
        engine = nil
        lock.unlock()
        e?.inputNode.removeTap(onBus: 0)
        e?.stop()
        lock.lock(); defer { lock.unlock() }
        let out = samples
        samples = []
        levels = [Float](repeating: 0, count: levels.count)
        return out
    }

    // MARK: devices
    static func inputDevices() -> [(AudioDeviceID, String)] {
        var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDevices,
                                              mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        var size: UInt32 = 0
        AudioObjectGetPropertyDataSize(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size)
        var ids = [AudioDeviceID](repeating: 0, count: Int(size) / MemoryLayout<AudioDeviceID>.size)
        AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &ids)
        var out: [(AudioDeviceID, String)] = []
        for id in ids {
            var sa = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyStreamConfiguration,
                                                mScope: kAudioDevicePropertyScopeInput, mElement: kAudioObjectPropertyElementMain)
            var s: UInt32 = 0
            AudioObjectGetPropertyDataSize(id, &sa, 0, nil, &s)
            let bl = UnsafeMutableRawPointer.allocate(byteCount: Int(s), alignment: 16)
            defer { bl.deallocate() }
            AudioObjectGetPropertyData(id, &sa, 0, nil, &s, bl)
            let list = UnsafeMutableAudioBufferListPointer(bl.assumingMemoryBound(to: AudioBufferList.self))
            let channels = list.reduce(0) { $0 + Int($1.mNumberChannels) }
            guard channels > 0 else { continue }
            var na = AudioObjectPropertyAddress(mSelector: kAudioObjectPropertyName,
                                                mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
            var name: Unmanaged<CFString>?
            var ns = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
            AudioObjectGetPropertyData(id, &na, 0, nil, &ns, &name)
            if let n = name?.takeRetainedValue() { out.append((id, n as String)) }
        }
        return out
    }

    static func deviceID(named: String) -> AudioDeviceID? { inputDevices().first { $0.1 == named }?.0 }

    /// Read any audio file as 16 kHz mono (for tests and the CLI).
    static func load(_ url: URL) throws -> [Float] {
        let f = try AVAudioFile(forReading: url)
        let out = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: targetRate, channels: 1, interleaved: false)!
        let src = AVAudioPCMBuffer(pcmFormat: f.processingFormat, frameCapacity: AVAudioFrameCount(f.length))!
        try f.read(into: src)
        let conv = AVAudioConverter(from: f.processingFormat, to: out)!
        let dst = AVAudioPCMBuffer(pcmFormat: out, frameCapacity: AVAudioFrameCount(Double(f.length) * targetRate / f.processingFormat.sampleRate) + 64)!
        var fed = false
        var err: NSError?
        conv.convert(to: dst, error: &err) { _, st in
            if fed { st.pointee = .endOfStream; return nil }
            fed = true; st.pointee = .haveData; return src
        }
        if let err { throw err }
        return Array(UnsafeBufferPointer(start: dst.floatChannelData![0], count: Int(dst.frameLength)))
    }
}

enum AudioUtil {
    static let recordingsDir = Config.appDir.appendingPathComponent("recordings")

    /// Keep the original audio of each dictation as a 16 kHz WAV, so a bad transcript can be
    /// checked or run again. `keep`: how many to keep, newest first; nil keeps them all.
    /// Returns the file, or nil if it couldn't be written.
    @discardableResult
    static func saveRecording(_ a: [Float], keep: Int?) -> URL? {
        let fm = FileManager.default
        try? fm.createDirectory(at: recordingsDir, withIntermediateDirectories: true)
        let df = DateFormatter(); df.dateFormat = "yyyy-MM-dd HH.mm.ss"
        let url = recordingsDir.appendingPathComponent(df.string(from: Date()) + ".wav")
        var pcm = Data(capacity: a.count * 2)
        for v in a {
            var i = Int16(max(-1, min(1, v)) * 32767).littleEndian
            withUnsafeBytes(of: &i) { pcm.append(contentsOf: $0) }
        }
        func le32(_ v: UInt32) -> Data { withUnsafeBytes(of: v.littleEndian) { Data($0) } }
        func le16(_ v: UInt16) -> Data { withUnsafeBytes(of: v.littleEndian) { Data($0) } }
        var d = Data("RIFF".utf8); d += le32(UInt32(36 + pcm.count)); d += Data("WAVEfmt ".utf8)
        d += le32(16); d += le16(1); d += le16(1); d += le32(16000); d += le32(32000); d += le16(2); d += le16(16)
        d += Data("data".utf8); d += le32(UInt32(pcm.count)); d += pcm
        guard (try? d.write(to: url)) != nil else { return nil }
        if let files = try? fm.contentsOfDirectory(at: recordingsDir, includingPropertiesForKeys: nil)
            .filter({ $0.pathExtension == "wav" }).sorted(by: { $0.lastPathComponent > $1.lastPathComponent }),
           let keep, files.count > keep {
            for f in files[keep...] { try? fm.removeItem(at: f) }
        }
        return url
    }

    /// True when there is no real speech, which is when Whisper makes things up.
    static func isSilent(_ a: [Float]) -> Bool {
        let sr = Int(Recorder.targetRate)
        if a.count < sr / 5 { return true }
        let frame = sr / 50, n = a.count / frame
        var rms: [Float] = []
        rms.reserveCapacity(n)
        for i in 0 ..< n {
            var s: Float = 0
            for j in i * frame ..< (i + 1) * frame { s += a[j] * a[j] }
            rms.append((s / Float(frame)).squareRoot())
        }
        rms.sort()
        // numpy percentile(…, 95) with linear interpolation
        let pos = 0.95 * Float(n - 1), lo = Int(pos), hi = min(lo + 1, n - 1)
        let p95 = rms[lo] + (rms[hi] - rms[lo]) * (pos - Float(lo))
        return p95 < 0.006
    }

    /// Boost quiet speech (whispering) to a consistent level.
    static func normalize(_ a: [Float]) -> [Float] {
        let peak = a.reduce(0) { max($0, abs($1)) }
        if peak < 1e-4 { return a }
        let g = min(0.9 / peak, 30)
        return a.map { $0 * g }
    }
}
