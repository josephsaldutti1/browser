import Foundation
import Security

enum Vault {
    private static var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: Bundle.main.bundleIdentifier ?? "AgentBrowser",
         kSecAttrAccount as String: "huggingface"]
    }

    static func load() throws -> String? {
        var q = query
        q[kSecReturnData as String] = true
        var result: CFTypeRef?
        let status = SecItemCopyMatching(q as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = result as? Data else {
            throw AppError("Unlock the iPhone to access the saved token.")
        }
        return String(data: data, encoding: .utf8)
    }

    static func save(_ text: String) throws {
        let token = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard token.range(of: #"^hf_[A-Za-z0-9_-]+$"#, options: .regularExpression) != nil else {
            throw AppError("Enter a single Hugging Face token beginning with hf_.")
        }
        let values: [String: Any] = [
            kSecValueData as String: Data(token.utf8),
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        ]
        var status = SecItemUpdate(query as CFDictionary, values as CFDictionary)
        if status == errSecItemNotFound {
            status = SecItemAdd(query.merging(values) { _, new in new } as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw AppError("Could not save the token to Keychain.") }
    }

    static func remove() throws {
        let status = SecItemDelete(query as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw AppError("Could not remove the token from Keychain.")
        }
    }
}

struct AppError: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}
