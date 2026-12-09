import Foundation

/// Whisper's tiktoken BPE tokenizer (gpt2 for .en models, multilingual otherwise), as
/// mlx_whisper/tokenizer.py.
final class WhisperTokenizer {
    static let languages = "en,zh,de,es,ru,ko,fr,ja,pt,tr,pl,ca,nl,ar,sv,it,id,hi,fi,vi,he,uk,el,ms,cs,ro,da,hu,ta,no,th,ur,hr,bg,lt,la,mi,ml,cy,sk,te,fa,lv,bn,sr,az,sl,kn,et,mk,br,eu,is,hy,ne,mn,bs,kk,sq,sw,gl,mr,pa,si,km,sn,yo,so,af,oc,ka,be,tg,sd,gu,am,yi,lo,uz,fo,ht,ps,tk,nn,mt,sa,lb,my,bo,tl,mg,as,tt,haw,ln,ha,ba,jw,su,yue".split(separator: ",").map(String.init)

    private var ranks: [[UInt8]: Int] = [:]
    private var bytesFor: [Int: [UInt8]] = [:]
    private(set) var special: [String: Int] = [:]
    let multilingual: Bool
    let numLanguages: Int
    private let pattern = try! NSRegularExpression(
        pattern: #"'s|'t|'re|'ve|'m|'ll|'d| ?\p{L}+| ?\p{N}+| ?[^\s\p{L}\p{N}]+|\s+(?!\S)|\s+"#)

    init(multilingual: Bool, numLanguages: Int) throws {
        self.multilingual = multilingual
        self.numLanguages = numLanguages
        let file = Config.resource(multilingual ? "multilingual.tiktoken" : "gpt2.tiktoken")
        let text = try String(contentsOf: file, encoding: .utf8)
        for line in text.split(separator: "\n") {
            let parts = line.split(separator: " ")
            guard parts.count == 2, let d = Data(base64Encoded: String(parts[0])), let r = Int(parts[1]) else { continue }
            let b = [UInt8](d)
            ranks[b] = r
            bytesFor[r] = b
        }
        var n = ranks.count
        var specials = ["<|endoftext|>", "<|startoftranscript|>"]
        specials += Self.languages.prefix(numLanguages).map { "<|\($0)|>" }
        specials += ["<|translate|>", "<|transcribe|>", "<|startoflm|>", "<|startofprev|>", "<|nospeech|>", "<|notimestamps|>"]
        for s in specials { special[s] = n; n += 1 }
        timestampBegin = n
    }

    private(set) var timestampBegin = 0
    var eot: Int { special["<|endoftext|>"]! }
    var sot: Int { special["<|startoftranscript|>"]! }
    var sotPrev: Int { special["<|startofprev|>"]! }
    var sotLM: Int { special["<|startoflm|>"]! }
    var noSpeech: Int { special["<|nospeech|>"]! }
    var noTimestamps: Int { special["<|notimestamps|>"]! }
    var transcribe: Int { special["<|transcribe|>"]! }
    var translate: Int { special["<|translate|>"]! }
    func languageToken(_ code: String) -> Int? { special["<|\(code)|>"] }
    var languageTokens: [(String, Int)] {
        Self.languages.prefix(numLanguages).compactMap { c in special["<|\(c)|>"].map { (c, $0) } }
    }

    func sotSequence(language: String?) -> [Int] {
        guard multilingual else { return [sot] }
        return [sot, languageToken(language ?? "en") ?? languageToken("en")!, transcribe]
    }

    func encode(_ text: String) -> [Int] {
        var out: [Int] = []
        let ns = text as NSString
        for m in pattern.matches(in: text, range: NSRange(location: 0, length: ns.length)) {
            out += bpe([UInt8](ns.substring(with: m.range).utf8))
        }
        return out
    }

    private func bpe(_ piece: [UInt8]) -> [Int] {
        if let r = ranks[piece] { return [r] }
        var parts = piece.map { [$0] }
        while parts.count > 1 {
            var best = Int.max, at = -1
            for i in 0 ..< parts.count - 1 {
                if let r = ranks[parts[i] + parts[i + 1]], r < best { best = r; at = i }
            }
            if at < 0 { break }
            parts[at] += parts[at + 1]
            parts.remove(at: at + 1)
        }
        return parts.compactMap { ranks[$0] }
    }

    /// Text tokens only (special and timestamp tokens are skipped).
    func decode(_ tokens: [Int]) -> String {
        var bytes: [UInt8] = []
        for t in tokens where t < eot { bytes += bytesFor[t] ?? [] }
        return String(decoding: bytes, as: UTF8.self)
    }

    /// Tokens that would print speaker tags, music notes or bracketed annotations.
    lazy var nonSpeechTokens: [Int] = {
        var symbols = "\"#()*+/:;<=>@[\\]^_`{|}~「」『』".map { String($0) }
        symbols += "<< >> <<< >>> -- --- -( -[ (' (\" (( )) ((( ))) [[ ]] {{ }} ♪♪ ♪♪♪".split(separator: " ").map(String.init)
        let misc = "♩♪♫♬♭♮♯".map { String($0) }
        var result: Set<Int> = [encode(" -")[0], encode(" '")[0]]
        for s in symbols + misc {
            for toks in [encode(s), encode(" " + s)] where toks.count == 1 || misc.contains(s) {
                result.insert(toks[0])
            }
        }
        return result.sorted()
    }()
}
