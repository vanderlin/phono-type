import Foundation
import MLX
import MLXFast
import MLXNN

// Whisper in MLX Swift, a port of mlx_whisper/whisper.py. Same parameter names, so the
// mlx-community/whisper-* weights load directly.

struct WhisperDims: Codable {
    let n_mels: Int
    let n_audio_ctx: Int
    let n_audio_state: Int
    let n_audio_head: Int
    let n_audio_layer: Int
    let n_vocab: Int
    let n_text_ctx: Int
    let n_text_state: Int
    let n_text_head: Int
    let n_text_layer: Int

    var isMultilingual: Bool { n_vocab >= 51865 }
    var numLanguages: Int { n_vocab - 51765 - (isMultilingual ? 1 : 0) }
}

/// Holds an array outside Module reflection (so it is not treated as a parameter).
final class Constant { var value: MLXArray; init(_ v: MLXArray) { value = v } }

final class WhisperAttention: Module {
    let nHead: Int
    @ModuleInfo var query: Linear
    @ModuleInfo var key: Linear
    @ModuleInfo var value: Linear
    @ModuleInfo var out: Linear

    init(_ nState: Int, _ nHead: Int) {
        self.nHead = nHead
        _query.wrappedValue = Linear(nState, nState)
        _key.wrappedValue = Linear(nState, nState, bias: false)
        _value.wrappedValue = Linear(nState, nState)
        _out.wrappedValue = Linear(nState, nState)
    }

    /// kv: cached (k, v). For self-attention new keys are appended; for cross-attention a
    /// cache is reused as is.
    func callAsFunction(_ x: MLXArray, xa: MLXArray? = nil, mask: MLXArray? = nil,
                        kv: (MLXArray, MLXArray)? = nil) -> (MLXArray, (MLXArray, MLXArray)) {
        let q = query(x)
        var k: MLXArray, v: MLXArray
        if let xa {
            if let kv { (k, v) = kv } else { k = key(xa); v = value(xa) }
        } else {
            k = key(x); v = value(x)
            if let kv {
                k = concatenated([kv.0, k], axis: 1)
                v = concatenated([kv.1, v], axis: 1)
            }
        }
        let (b, l, s) = (q.dim(0), q.dim(1), q.dim(2))
        let hd = s / nHead
        let qh = q.reshaped(b, l, nHead, hd).transposed(0, 2, 1, 3)
        let kh = k.reshaped(b, k.dim(1), nHead, hd).transposed(0, 2, 1, 3)
        let vh = v.reshaped(b, v.dim(1), nHead, hd).transposed(0, 2, 1, 3)
        let o = MLXFast.scaledDotProductAttention(
            queries: qh, keys: kh, values: vh, scale: 1 / Float(hd).squareRoot(), mask: mask)
        return (out(o.transposed(0, 2, 1, 3).reshaped(b, l, s)), (k, v))
    }
}

final class WhisperBlock: Module {
    @ModuleInfo var attn: WhisperAttention
    @ModuleInfo(key: "attn_ln") var attnLn: LayerNorm
    @ModuleInfo(key: "cross_attn") var crossAttn: WhisperAttention?
    @ModuleInfo(key: "cross_attn_ln") var crossAttnLn: LayerNorm?
    @ModuleInfo var mlp1: Linear
    @ModuleInfo var mlp2: Linear
    @ModuleInfo(key: "mlp_ln") var mlpLn: LayerNorm

    init(_ nState: Int, _ nHead: Int, cross: Bool) {
        _attn.wrappedValue = WhisperAttention(nState, nHead)
        _attnLn.wrappedValue = LayerNorm(dimensions: nState)
        _crossAttn.wrappedValue = cross ? WhisperAttention(nState, nHead) : nil
        _crossAttnLn.wrappedValue = cross ? LayerNorm(dimensions: nState) : nil
        _mlp1.wrappedValue = Linear(nState, nState * 4)
        _mlp2.wrappedValue = Linear(nState * 4, nState)
        _mlpLn.wrappedValue = LayerNorm(dimensions: nState)
    }

    typealias Cache = (own: (MLXArray, MLXArray)?, cross: (MLXArray, MLXArray)?)

    func callAsFunction(_ x: MLXArray, xa: MLXArray? = nil, mask: MLXArray? = nil,
                        cache: Cache = (nil, nil)) -> (MLXArray, Cache) {
        var x = x
        let (y, kv) = attn(attnLn(x), mask: mask, kv: cache.own)
        x = x + y
        var crossKV = cache.cross
        if let crossAttn, let crossAttnLn, let xa {
            let (y2, ckv) = crossAttn(crossAttnLn(x), xa: xa, kv: cache.cross)
            x = x + y2
            crossKV = ckv
        }
        x = x + mlp2(gelu(mlp1(mlpLn(x))))
        return (x, (kv, crossKV))
    }
}

final class AudioEncoder: Module {
    @ModuleInfo var conv1: Conv1d
    @ModuleInfo var conv2: Conv1d
    @ModuleInfo var blocks: [WhisperBlock]
    @ModuleInfo(key: "ln_post") var lnPost: LayerNorm
    let positional: Constant

    init(_ d: WhisperDims, dtype: DType) {
        _conv1.wrappedValue = Conv1d(inputChannels: d.n_mels, outputChannels: d.n_audio_state, kernelSize: 3, padding: 1)
        _conv2.wrappedValue = Conv1d(inputChannels: d.n_audio_state, outputChannels: d.n_audio_state,
                                     kernelSize: 3, stride: 2, padding: 1)
        _blocks.wrappedValue = (0..<d.n_audio_layer).map { _ in WhisperBlock(d.n_audio_state, d.n_audio_head, cross: false) }
        _lnPost.wrappedValue = LayerNorm(dimensions: d.n_audio_state)
        positional = Constant(sinusoids(d.n_audio_ctx, d.n_audio_state).asType(dtype))
    }

    func callAsFunction(_ mel: MLXArray) -> MLXArray {
        var x = gelu(conv1(mel))
        x = gelu(conv2(x))
        x = x + positional.value
        for b in blocks { x = b(x).0 }
        return lnPost(x)
    }
}

final class TextDecoder: Module {
    @ModuleInfo(key: "token_embedding") var tokenEmbedding: Embedding
    @ParameterInfo(key: "positional_embedding") var positionalEmbedding: MLXArray
    @ModuleInfo var blocks: [WhisperBlock]
    @ModuleInfo var ln: LayerNorm

    init(_ d: WhisperDims) {
        _tokenEmbedding.wrappedValue = Embedding(embeddingCount: d.n_vocab, dimensions: d.n_text_state)
        _positionalEmbedding.wrappedValue = MLXArray.zeros([d.n_text_ctx, d.n_text_state])
        _blocks.wrappedValue = (0..<d.n_text_layer).map { _ in WhisperBlock(d.n_text_state, d.n_text_head, cross: true) }
        _ln.wrappedValue = LayerNorm(dimensions: d.n_text_state)
    }

    func callAsFunction(_ tokens: MLXArray, xa: MLXArray, cache: [WhisperBlock.Cache]?) -> (MLXArray, [WhisperBlock.Cache]) {
        let offset = cache?.first?.own?.0.dim(1) ?? 0
        let n = tokens.dim(-1)
        var x = tokenEmbedding(tokens) + positionalEmbedding[offset ..< offset + n]
        var mask: MLXArray? = nil
        if n > 1 {
            // causal over the new tokens, everything cached is visible
            let i = MLXArray(Int32(0) ..< Int32(n)).expandedDimensions(axis: 1)
            let j = MLXArray(Int32(0) ..< Int32(offset + n)).expandedDimensions(axis: 0)
            mask = MLX.where(j .> (i + Int32(offset)), MLXArray(-Float.infinity), MLXArray(Float(0))).asType(x.dtype)
        }
        var newCache: [WhisperBlock.Cache] = []
        for (e, b) in blocks.enumerated() {
            let (y, c) = b(x, xa: xa, mask: mask, cache: cache?[e] ?? (nil, nil))
            x = y
            newCache.append(c)
        }
        x = ln(x)
        return (tokenEmbedding.asLinear(x), newCache)
    }
}

final class Whisper: Module {
    let dims: WhisperDims
    @ModuleInfo var encoder: AudioEncoder
    @ModuleInfo var decoder: TextDecoder

    init(_ dims: WhisperDims, dtype: DType = .float16) {
        self.dims = dims
        _encoder.wrappedValue = AudioEncoder(dims, dtype: dtype)
        _decoder.wrappedValue = TextDecoder(dims)
    }

    /// Load a model folder (config.json + weights.safetensors or weights.npz).
    static func load(_ dir: URL, dtype: DType = .float16) throws -> Whisper {
        let cfgData = try Data(contentsOf: dir.appendingPathComponent("config.json"))
        let dims = try JSONDecoder().decode(WhisperDims.self, from: cfgData)
        let raw = try JSONSerialization.jsonObject(with: cfgData) as? [String: Any]
        let st = dir.appendingPathComponent("weights.safetensors")
        var weights: [String: MLXArray]
        if FileManager.default.fileExists(atPath: st.path) {
            weights = try loadArrays(url: st)
        } else {
            weights = try NPZ.load(dir.appendingPathComponent("weights.npz"))
        }
        let model = Whisper(dims, dtype: dtype)
        if let q = raw?["quantization"] as? [String: Any] {
            let gs = (q["group_size"] as? Int) ?? 64, bits = (q["bits"] as? Int) ?? 4
            quantize(model: model, groupSize: gs, bits: bits) { path, m in
                (m is Linear || m is Embedding) && weights["\(path).scales"] != nil
            }
        }
        let known = Set(model.parameters().flattened().map { $0.0 })
        var params: [String: MLXArray] = [:]
        for (k, v) in weights where known.contains(k) {
            params[k] = (v.dtype == .float32 || v.dtype == .float16 || v.dtype == .bfloat16) ? v.asType(dtype) : v
        }
        try model.update(parameters: ModuleParameters.unflattened(params), verify: [.allModelKeysSet])
        eval(model.parameters())
        return model
    }
}

func sinusoids(_ length: Int, _ channels: Int, maxTimescale: Float = 10000) -> MLXArray {
    let inc = log(maxTimescale) / Float(channels / 2 - 1)
    let inv = exp(-inc * MLXArray(0 ..< Int32(channels / 2)).asType(.float32))
    let scaled = MLXArray(0 ..< Int32(length)).asType(.float32).expandedDimensions(axis: 1) * inv.expandedDimensions(axis: 0)
    return concatenated([sin(scaled), cos(scaled)], axis: 1)
}

/// .npz reader for NumPy archives stored without compression (how MLX saves them).
enum NPZ {
    static func load(_ url: URL) throws -> [String: MLXArray] {
        let data = try Data(contentsOf: url, options: .mappedIfSafe)
        var out: [String: MLXArray] = [:]
        var p = 0
        func u16(_ o: Int) -> Int { Int(data[o]) | Int(data[o + 1]) << 8 }
        func u32(_ o: Int) -> Int { u16(o) | u16(o + 2) << 16 }
        while p + 30 <= data.count, u32(p) == 0x04034b50 {
            let method = u16(p + 8)
            var csize = u32(p + 18)
            let nameLen = u16(p + 26), extraLen = u16(p + 28)
            let name = String(data: data[(p + 30) ..< (p + 30 + nameLen)], encoding: .utf8) ?? ""
            let start = p + 30 + nameLen + extraLen
            if csize == 0xFFFFFFFF {  // zip64: sizes in the extra field
                var e = p + 30 + nameLen
                while e < start {
                    let id = u16(e), sz = u16(e + 2)
                    if id == 1 { csize = u32(e + 12) | u32(e + 16) << 32 }
                    e += 4 + sz
                }
            }
            guard method == 0 else { throw NSError(domain: "npz", code: 1, userInfo: [NSLocalizedDescriptionKey: "compressed npz not supported"]) }
            let key = name.hasSuffix(".npy") ? String(name.dropLast(4)) : name
            out[key] = try npy(data.subdata(in: start ..< start + csize))
            p = start + csize
        }
        return out
    }

    static func npy(_ d: Data) throws -> MLXArray {
        let major = d[6]
        let hlen = major == 1 ? Int(d[8]) | Int(d[9]) << 8 : Int(d[8]) | Int(d[9]) << 8 | Int(d[10]) << 16 | Int(d[11]) << 24
        let hstart = major == 1 ? 10 : 12
        let header = String(data: d[hstart ..< hstart + hlen], encoding: .ascii) ?? ""
        func field(_ name: String) -> String? {
            guard let r = header.range(of: "'\(name)': ") else { return nil }
            return String(header[r.upperBound...])
        }
        let descr = field("descr").map { String($0.dropFirst().prefix(while: { $0 != "'" })) } ?? "<f4"
        let shapeStr = field("shape").map { String($0.dropFirst().prefix(while: { $0 != ")" })) } ?? ""
        let shape = shapeStr.split(separator: ",").compactMap { Int($0.trimmingCharacters(in: .whitespaces)) }
        let dtype: DType
        switch descr {
        case "<f2": dtype = .float16
        case "<f4": dtype = .float32
        case "<i4": dtype = .int32
        case "<u4": dtype = .uint32
        case "<i8": dtype = .int64
        case "|u1": dtype = .uint8
        case "|b1": dtype = .bool
        case "<V2": dtype = .bfloat16
        default: throw NSError(domain: "npz", code: 2, userInfo: [NSLocalizedDescriptionKey: "dtype \(descr)"])
        }
        return MLXArray(d.subdata(in: hstart + hlen ..< d.count), shape, dtype: dtype)
    }
}
