import CryptoKit
import Foundation
import Network

/// Why the PC can't be talked to.
nonisolated enum Trouble: Error, Equatable {
    /// The user has not (yet) allowed the app to use the local network.
    case notAllowed
    /// The PC has another code by now.
    case wrongCode
    case nobodyThere
    /// So many iPads are there that the PC lets no more in.
    case full
    /// The PC has ended the connection, or has not been heard of for a while.
    case gone
    /// The PC and this app don't understand each other.
    case otherVersion
}

/// One encrypted connection to the PC, for as long as it holds.
final class Wire {
    /// The first one keeps what was said secret even from somebody who finds out the code later.
    private static let ciphers: [UInt16] = [0xCCAC, 0x00A9, 0x00A8]
    /// The PC closes with this when too many iPads are there.
    private nonisolated static let full: UInt16 = 4000
    private static let patience = Duration.seconds(4)

    private let connection: NWConnection
    private var opening: CheckedContinuation<Void, any Error>?

    init?(to address: String, _ invitation: Invitation) {
        guard let url = URL(string: "wss://\(address):\(invitation.port)/") else { return nil }
        connection = NWConnection(to: .url(url), using: Self.parameters(secret: Self.secret(invitation.code)))
    }

    /// What everything is encrypted with. Both sides make it from the code.
    static func secret(_ code: String) -> Data {
        Data(SHA256.hash(data: Data("jarvis-fanmade ipad 1 \(code)".utf8)))
    }

    private static func parameters(secret: Data) -> NWParameters {
        let tls = NWProtocolTLS.Options()
        let security = tls.securityProtocolOptions
        // A shared secret takes this version.
        sec_protocol_options_set_min_tls_protocol_version(security, .TLSv12)
        sec_protocol_options_set_max_tls_protocol_version(security, .TLSv12)
        sec_protocol_options_add_pre_shared_key(security, secret.forDispatch, Data("jarvis".utf8).forDispatch)
        for cipher in ciphers {
            if let suite = tls_ciphersuite_t(rawValue: cipher) {
                sec_protocol_options_append_tls_ciphersuite(security, suite)
            }
        }
        let tcp = NWProtocolTCP.Options()
        tcp.noDelay = true
        let parameters = NWParameters(tls: tls, tcp: tcp)
        // The PC is in the same house.
        parameters.prohibitedInterfaceTypes = [.cellular]
        let websocket = NWProtocolWebSocket.Options()
        websocket.autoReplyPing = true
        websocket.maximumMessageSize = 8 << 20
        parameters.defaultProtocolStack.applicationProtocols.insert(websocket, at: 0)
        return parameters
    }

    /// Waits until the PC has let the iPad in.
    func open() async throws {
        let alarm = Task {
            try await Task.sleep(for: Self.patience)
            answer(.failure(Trouble.nobodyThere))
        }
        defer { alarm.cancel() }
        do {
            try await withTaskCancellationHandler {
                try await withCheckedThrowingContinuation { opening in
                    self.opening = opening
                    connection.stateUpdateHandler = { state in
                        MainActor.assumeIsolated { self.become(state) }
                    }
                    connection.start(queue: .main)
                }
            } onCancel: {
                connection.cancel()
            }
            try Task.checkCancellation()
        } catch {
            close()
            throw error
        }
    }

    private func become(_ state: NWConnection.State) {
        switch state {
        case .ready:
            answer(.success(()))
        case .waiting(let error), .failed(let error):
            answer(.failure(trouble(error)))
        case .cancelled:
            answer(.failure(CancellationError()))
        default:
            break
        }
    }

    private func answer(_ how: Result<Void, any Error>) {
        opening?.resume(with: how)
        opening = nil
    }

    private func trouble(_ error: NWError) -> Trouble {
        if connection.currentPath?.unsatisfiedReason == .localNetworkDenied { return .notAllowed }
        if case .tls = error { return .wrongCode }
        return .nobodyThere
    }

    /// The next thing the PC tells.
    func next() async throws -> Data {
        while true {
            let message: Message = await withCheckedContinuation { waiting in
                connection.receiveMessage { content, context, _, _ in
                    waiting.resume(returning: Self.message(content, context))
                }
            }
            switch message {
            case .words(let words): return words
            case .end(let trouble): throw trouble
            case .other: continue
            }
        }
    }

    private nonisolated enum Message {
        case words(Data)
        case end(Trouble)
        case other
    }

    private nonisolated static func message(_ content: Data?, _ context: NWConnection.ContentContext?) -> Message {
        let about = context?.protocolMetadata(definition: NWProtocolWebSocket.definition)
        guard let about = about as? NWProtocolWebSocket.Metadata else { return .end(.gone) }
        switch about.opcode {
        case .text:
            return .words(content ?? Data())
        case .close:
            if case .privateCode(full) = about.closeCode { return .end(.full) }
            return .end(.gone)
        default:
            return .other
        }
    }

    func send(_ words: String) {
        send(Data(words.utf8), as: .text)
    }

    func send(_ sound: Data) {
        send(sound, as: .binary)
    }

    private func send(_ content: Data, as kind: NWProtocolWebSocket.Opcode) {
        let about = NWProtocolWebSocket.Metadata(opcode: kind)
        let context = NWConnection.ContentContext(identifier: "to the PC", metadata: [about])
        // If it does not arrive, whoever waits for the next message finds out.
        connection.send(content: content, contentContext: context, completion: .contentProcessed { _ in })
    }

    func close() {
        connection.cancel()
    }
}

extension Data {
    fileprivate var forDispatch: __DispatchData {
        withUnsafeBytes { DispatchData(bytes: $0) } as __DispatchData
    }
}
