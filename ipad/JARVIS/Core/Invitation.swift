import Foundation

/// What the iPad has to know to be let in by the PC: where it is, and the secret that only the two of them have.
nonisolated struct Invitation: Codable, Equatable {
    static let usualPort: UInt16 = 11437
    static let lengthOfCode = 25

    var name: String
    /// The likeliest first.
    var addresses: [String]
    var port: UInt16
    var code: String

    /// Reads the link in the QR code that the PC shows.
    init?(link: URL) {
        guard let parts = URLComponents(url: link, resolvingAgainstBaseURL: false),
            parts.scheme?.lowercased() == "jarvis-fanmade", parts.host == "pair"
        else { return nil }
        let items = parts.queryItems ?? []
        func value(_ name: String) -> String? {
            items.first { $0.name == name }?.value
        }
        self.init(
            name: value("name") ?? "",
            addresses: items.filter { $0.name == "host" }.compactMap(\.value),
            port: value("port").flatMap(UInt16.init) ?? Self.usualPort,
            code: Self.tidy(value("code") ?? "")
        )
        if addresses.isEmpty || code.isEmpty { return nil }
    }

    /// Takes what somebody has typed. The address may come with a port, as in 192.168.1.5:11437.
    init?(address: String, code: String) {
        let parts = address.trimmingCharacters(in: .whitespaces).split(separator: ":", omittingEmptySubsequences: false)
        guard let host = parts.first, !host.isEmpty, parts.count <= 2 else { return nil }
        var port = Self.usualPort
        if parts.count == 2 {
            guard let named = UInt16(parts[1]) else { return nil }
            port = named
        }
        let code = Self.tidy(code)
        guard code.count == Self.lengthOfCode else { return nil }
        self.init(name: String(host), addresses: [String(host)], port: port, code: code)
    }

    init(name: String, addresses: [String], port: UInt16, code: String) {
        self.name = name.isEmpty ? addresses.first ?? "" : name
        self.addresses = addresses
        self.port = port
        self.code = code
    }

    /// The code however it was typed. Letters that look alike are the same.
    static func tidy(_ typed: String) -> String {
        let alike: [Character: Character] = ["O": "0", "I": "1", "L": "1"]
        return String(typed.uppercased().filter { $0.isASCII && ($0.isLetter || $0.isNumber) }.map { alike[$0] ?? $0 })
    }

    /// The same PC, which has been found at this address and says that it has these.
    func found(at address: String, others: [String]) -> Invitation {
        var now = self
        now.addresses = [address] + others.filter { $0 != address }
        return now
    }
}
