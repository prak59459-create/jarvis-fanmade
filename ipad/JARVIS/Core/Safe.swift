import Foundation
import Security

/// Keeps the invitation where only this app on this iPad can read it.
enum Safe {
    private static let place: [CFString: Any] = [
        kSecClass: kSecClassGenericPassword,
        kSecAttrService: "jarvis-fanmade",
        kSecAttrAccount: "pc",
    ]

    static func read() -> Invitation? {
        var found: CFTypeRef?
        let query = place.merging([kSecReturnData: true]) { $1 }
        guard SecItemCopyMatching(query as CFDictionary, &found) == errSecSuccess, let data = found as? Data
        else { return nil }
        return try? JSONDecoder().decode(Invitation.self, from: data)
    }

    /// Returns false if it can't be kept. It has to be given again then when the app is opened the next time.
    @discardableResult
    static func keep(_ invitation: Invitation?) -> Bool {
        guard let invitation else {
            SecItemDelete(place as CFDictionary)
            return true
        }
        guard let data = try? JSONEncoder().encode(invitation) else { return false }
        let new: [CFString: Any] = [
            kSecValueData: data,
            kSecAttrAccessible: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        let done = SecItemUpdate(place as CFDictionary, new as CFDictionary)
        if done == errSecItemNotFound {
            return SecItemAdd(place.merging(new) { $1 } as CFDictionary, nil) == errSecSuccess
        }
        return done == errSecSuccess
    }
}
