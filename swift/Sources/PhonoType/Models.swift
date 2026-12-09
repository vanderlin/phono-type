import Foundation

/// The model catalog, where models live (the Hugging Face cache layout inside the app's
/// models folder, shared with the Python app), and downloading / deleting them (sayo/models.py).
enum Models {
    struct Entry {
        let id, kind, provider, name, note: String
        let sizeGB, ramGB: Double
        var dict: [String: Any] {
            ["id": id, "kind": kind, "provider": provider, "name": name, "note": note, "size_gb": sizeGB, "ram_gb": ramGB]
        }
    }

    static let localProviders: Set<String> = ["whisper", "parakeet", "mlx"]
    static let cloudProviders: Set<String> = ["claude", "openai"]

    static let catalog: [Entry] = [
        .init(id: "mlx-community/whisper-large-v3-turbo", kind: "speech", provider: "whisper", name: "Whisper large-v3 turbo",
              note: "Recommended. Fast and accurate in 99 languages.", sizeGB: 1.6, ramGB: 2),
        .init(id: "mlx-community/whisper-small.en-mlx", kind: "speech", provider: "whisper", name: "Whisper small (English)",
              note: "Smallest and fastest. English only, less accurate.", sizeGB: 0.5, ramGB: 1),
        .init(id: "mlx-community/whisper-large-v3-mlx", kind: "speech", provider: "whisper", name: "Whisper large-v3",
              note: "Slower; slightly more accurate on hard audio.", sizeGB: 3.1, ramGB: 4),
        .init(id: "apple:speech", kind: "speech", provider: "apple", name: "Apple on-device",
              note: "Built into macOS. Nothing to download.", sizeGB: 0, ramGB: 0),

        .init(id: "mlx-community/Qwen3-4B-Instruct-2507-4bit", kind: "cleanup", provider: "mlx", name: "Qwen3 4B",
              note: "Light. Older than Qwen3.5 4B; a little more likely to answer instead of edit.", sizeGB: 2.3, ramGB: 3),
        .init(id: "mlx-community/Qwen3.5-4B-MLX-4bit", kind: "cleanup", provider: "mlx", name: "Qwen3.5 4B",
              note: "Recommended. Small, fast and the best of the light models in our tests.", sizeGB: 3.1, ramGB: 4),
        .init(id: "mlx-community/gemma-4-e4b-it-4bit", kind: "cleanup", provider: "mlx", name: "Gemma 4 E4B",
              note: "Google's small model; good recall on fixes.", sizeGB: 5.2, ramGB: 6),
        .init(id: "mlx-community/Qwen3-8B-4bit", kind: "cleanup", provider: "mlx", name: "Qwen3 8B",
              note: "Middle ground for 16 GB Macs.", sizeGB: 4.6, ramGB: 6),
        .init(id: "mlx-community/Qwen3-30B-A3B-Instruct-2507-4bit", kind: "cleanup", provider: "mlx", name: "Qwen3 30B",
              note: "Best quality, heavy: holds about 18 GB of memory. Needs 32 GB or more.", sizeGB: 17.2, ramGB: 18),
        .init(id: "apple:intelligence", kind: "cleanup", provider: "apple", name: "Apple Intelligence",
              note: "Apple's on-device model. Free and private; nothing to download.", sizeGB: 0, ramGB: 0),
        .init(id: "claude:claude-haiku-5-5", kind: "cleanup", provider: "claude", name: "Claude Haiku 5.5",
              note: "Cloud. Fastest and cheapest Claude.", sizeGB: 0, ramGB: 0),
        .init(id: "claude:claude-sonnet-5-5", kind: "cleanup", provider: "claude", name: "Claude Sonnet 5.5",
              note: "Cloud. Smarter, a little slower.", sizeGB: 0, ramGB: 0),
        .init(id: "claude:claude-opus-5-5", kind: "cleanup", provider: "claude", name: "Claude Opus 5.5",
              note: "Cloud. Most capable; best for Command Mode, slowest.", sizeGB: 0, ramGB: 0),
        .init(id: "openai", kind: "cleanup", provider: "openai", name: "OpenAI",
              note: "Cloud. Uses the OpenAI model named below.", sizeGB: 0, ramGB: 0),
    ]
    static let byID: [String: Entry] = Dictionary(uniqueKeysWithValues: catalog.map { ($0.id, $0) })

    static func provider(_ id: String) -> String { byID[id]?.provider ?? "mlx" }
    static func downloadable(_ id: String) -> Bool { localProviders.contains(provider(id)) }

    static func repoDir(_ repo: String, root: URL = Config.modelsDir) -> URL {
        root.appendingPathComponent("models--" + repo.replacingOccurrences(of: "/", with: "--"))
    }

    /// Folder of a fully downloaded model, or nil. Built-in and cloud engines return nil
    /// too; callers check downloadable() first.
    static func localPath(_ repo: String) -> URL? {
        let ref = repoDir(repo).appendingPathComponent("refs/main")
        guard let sha = try? String(contentsOf: ref, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines) else { return nil }
        let snap = repoDir(repo).appendingPathComponent("snapshots/\(sha)")
        return complete(snap) ? snap : nil
    }

    static func ready(_ id: String) -> Bool { !downloadable(id) || localPath(id) != nil }

    static func complete(_ snap: URL) -> Bool {
        let fm = FileManager.default
        guard fm.fileExists(atPath: snap.appendingPathComponent("config.json").path),
              let files = try? fm.contentsOfDirectory(atPath: snap.path) else { return false }
        let weights = files.filter { $0.hasSuffix(".safetensors") || $0.hasSuffix(".npz") }
        if weights.isEmpty { return false }
        for f in files where !fm.fileExists(atPath: snap.appendingPathComponent(f).path) { return false }  // broken link
        for idx in files where idx.hasSuffix(".safetensors.index.json") {
            guard let d = try? Data(contentsOf: snap.appendingPathComponent(idx)),
                  let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
                  let map = j["weight_map"] as? [String: String] else { return false }
            for s in Set(map.values) where !fm.fileExists(atPath: snap.appendingPathComponent(s).path) { return false }
        }
        return true
    }

    /// Real files a model folder uses (its own plus linked shared blobs).
    static func files(_ dir: URL) -> Set<URL> {
        var out = Set<URL>()
        guard let en = FileManager.default.enumerator(at: dir, includingPropertiesForKeys: [.isSymbolicLinkKey, .isRegularFileKey]) else { return out }
        let root = Config.modelsDir.resolvingSymlinksInPath().path
        for case let f as URL in en {
            let v = try? f.resourceValues(forKeys: [.isSymbolicLinkKey, .isRegularFileKey])
            if v?.isSymbolicLink == true {
                let t = f.resolvingSymlinksInPath()
                if t.path.hasPrefix(root), (try? t.resourceValues(forKeys: [.isRegularFileKey]))?.isRegularFile == true { out.insert(t) }
            } else if v?.isRegularFile == true {
                out.insert(f.resolvingSymlinksInPath())
            }
        }
        return out
    }

    static func diskSize(_ id: String) -> Int {
        guard downloadable(id) else { return 0 }
        return files(repoDir(id)).reduce(0) { $0 + ((try? $1.resourceValues(forKeys: [.fileSizeKey]))?.fileSize ?? 0) }
    }

    static func sweep() -> Int {
        let shared = Config.modelsDir.appendingPathComponent("blobs")
        let fm = FileManager.default
        guard fm.fileExists(atPath: shared.path) else { return 0 }
        var used = Set<URL>()
        for d in (try? fm.contentsOfDirectory(at: Config.modelsDir, includingPropertiesForKeys: nil)) ?? [] where d.lastPathComponent.hasPrefix("models--") {
            used.formUnion(files(d))
        }
        var freed = 0
        let blob = try! NSRegularExpression(pattern: "^([0-9a-f]{40}|[0-9a-f]{64})$")
        for case let f as URL in fm.enumerator(at: shared, includingPropertiesForKeys: nil)! {
            let name = f.lastPathComponent
            guard blob.firstMatch(in: name, range: NSRange(name.startIndex..., in: name)) != nil,
                  !used.contains(f.resolvingSymlinksInPath()) else { continue }
            freed += (try? f.resourceValues(forKeys: [.fileSizeKey]))?.fileSize ?? 0
            try? fm.removeItem(at: f)
        }
        return freed
    }

    @discardableResult
    static func delete(_ id: String, sweepBlobs: Bool = true) -> Int {
        guard downloadable(id) else { return 0 }
        let before = diskSize(id)
        try? FileManager.default.removeItem(at: repoDir(id))
        if sweepBlobs { _ = sweep() }
        return before
    }
}

/// Background downloads from huggingface.co into the HF cache layout, with progress.
final class Downloads {
    struct Progress { var done: Int; var total: Int }
    private(set) var active: [String: Progress] = [:]
    private let lock = NSLock()
    var onProgress: (String, Int, Int) -> Void = { _, _, _ in }
    var onFinished: (String, String?) -> Void = { _, _ in }

    func snapshot() -> [String: Progress] { lock.lock(); defer { lock.unlock() }; return active }
    func isActive(_ id: String) -> Bool { snapshot()[id] != nil }

    func start(_ repo: String) {
        lock.lock()
        if active[repo] != nil { lock.unlock(); return }
        active[repo] = Progress(done: 0, total: Int((Models.byID[repo]?.sizeGB ?? 1) * 1e9))
        lock.unlock()
        Task.detached { [self] in
            var failure: String? = nil
            do { try await run(repo) } catch { failure = error.localizedDescription }
            lock.lock(); active[repo] = nil; lock.unlock()
            onFinished(repo, failure)
        }
    }

    private func set(_ repo: String, done: Int? = nil, total: Int? = nil) {
        lock.lock()
        if var p = active[repo] {
            if let done { p.done = done }
            if let total { p.total = total }
            active[repo] = p
            lock.unlock()
            onProgress(repo, p.done, p.total)
        } else { lock.unlock() }
    }

    private func run(_ repo: String) async throws {
        let api = URL(string: "https://huggingface.co/api/models/\(repo)/revision/main?blobs=true")!
        let (data, resp) = try await URLSession.shared.data(from: api)
        guard (resp as? HTTPURLResponse)?.statusCode == 200,
              let info = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              let sha = info["sha"] as? String, let siblings = info["siblings"] as? [[String: Any]] else {
            throw NSError(domain: "download", code: 1, userInfo: [NSLocalizedDescriptionKey: "Couldn't read \(repo) from huggingface.co"])
        }
        let files: [(name: String, size: Int, blob: String?)] = siblings.compactMap { s in
            guard let n = s["rfilename"] as? String else { return nil }
            let lfs = s["lfs"] as? [String: Any]
            return (n, (s["size"] as? Int) ?? 0, (lfs?["sha256"] as? String) ?? (s["blobId"] as? String))
        }
        let total = files.reduce(0) { $0 + $1.size }
        set(repo, total: max(total, 1))
        let dir = Models.repoDir(repo)
        let fm = FileManager.default
        let blobs = dir.appendingPathComponent("blobs"), snap = dir.appendingPathComponent("snapshots/\(sha)")
        try fm.createDirectory(at: blobs, withIntermediateDirectories: true)
        try fm.createDirectory(at: snap, withIntermediateDirectories: true)
        var done = 0
        for f in files {
            let blobName = f.blob ?? UUID().uuidString
            let blob = blobs.appendingPathComponent(blobName)
            if !fm.fileExists(atPath: blob.path) {
                let url = URL(string: "https://huggingface.co/\(repo)/resolve/\(sha)/\(f.name)")!
                let base = done
                let delegate = ProgressDelegate { [weak self] n in self?.set(repo, done: base + n) }
                let (tmp, r) = try await URLSession.shared.download(from: url, delegate: delegate)
                guard let code = (r as? HTTPURLResponse)?.statusCode, code == 200 else {
                    throw NSError(domain: "download", code: 2, userInfo: [NSLocalizedDescriptionKey: "\(f.name): HTTP error"])
                }
                try? fm.removeItem(at: blob)
                try fm.moveItem(at: tmp, to: blob)
            }
            done += f.size
            set(repo, done: done)
            let link = snap.appendingPathComponent(f.name)
            try fm.createDirectory(at: link.deletingLastPathComponent(), withIntermediateDirectories: true)
            try? fm.removeItem(at: link)
            let depth = f.name.split(separator: "/").count - 1
            let rel = String(repeating: "../", count: depth + 2) + "blobs/" + blobName
            try fm.createSymbolicLink(atPath: link.path, withDestinationPath: rel)
        }
        try fm.createDirectory(at: dir.appendingPathComponent("refs"), withIntermediateDirectories: true)
        try sha.write(to: dir.appendingPathComponent("refs/main"), atomically: true, encoding: .utf8)
    }
}

private final class ProgressDelegate: NSObject, URLSessionDownloadDelegate {
    let cb: (Int) -> Void
    var last = Date.distantPast
    init(_ cb: @escaping (Int) -> Void) { self.cb = cb }
    func urlSession(_ s: URLSession, downloadTask: URLSessionDownloadTask, didWriteData _: Int64,
                    totalBytesWritten: Int64, totalBytesExpectedToWrite _: Int64) {
        if Date().timeIntervalSince(last) > 0.5 { last = Date(); cb(Int(totalBytesWritten)) }
    }
    func urlSession(_ s: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {}
}
