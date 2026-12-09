import Foundation
import Security

/// API keys for the cloud engines in the Keychain (sayo/keys.py uses keyring with the same
/// service and account names, so keys carry over).
enum Keys {
    static let service = Config.appName
    static let providers = ["claude": "Anthropic API key", "openai": "OpenAI API key"]

    private static func query(_ service: String, _ account: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: account]
    }

    private static func read(_ service: String, _ account: String) -> String? {
        var q = query(service, account)
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
        return String(data: d, encoding: .utf8)
    }

    static func get(_ provider: String) -> String? {
        if let k = read(service, provider), !k.isEmpty { return k }
        if let k = read(Config.oldName, provider), !k.isEmpty {
            set(provider, k)
            SecItemDelete(query(Config.oldName, provider) as CFDictionary)
            return k
        }
        return nil
    }

    static func set(_ provider: String, _ key: String) {
        let k = key.trimmingCharacters(in: .whitespacesAndNewlines)
        clear(provider)
        guard !k.isEmpty else { return }
        var q = query(service, provider)
        q[kSecValueData as String] = Data(k.utf8)
        SecItemAdd(q as CFDictionary, nil)
    }

    static func clear(_ provider: String) { SecItemDelete(query(service, provider) as CFDictionary) }

    static func masked(_ provider: String) -> String? { get(provider).map { "…" + $0.suffix(4) } }
}
