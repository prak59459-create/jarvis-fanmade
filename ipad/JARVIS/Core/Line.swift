import Foundation

/// Keeps in touch with the PC: looks for it at all its addresses, and comes back whenever the connection breaks.
final class Line {
    /// The PC tells something every two seconds. If it does not, it is gone, whatever the network thinks.
    private static let patience = Duration.seconds(8)
    /// How long an address may take before the next one is tried as well.
    private static let headStart = Duration.milliseconds(700)

    private var wire: Wire?
    private var heard = ContinuousClock.now

    /// Goes on until it is cancelled. `take` gets everything that the PC tells, and the address it is at.
    func keep(
        _ invitation: () -> Invitation, failed: (Trouble) -> Void, take: (Data, String) throws(Trouble) -> Void
    ) async {
        var pause = Duration.seconds(1)
        while !Task.isCancelled {
            do {
                let (wire, address) = try await Self.find(invitation())
                self.wire = wire
                defer { hangUp() }
                try await listen(to: wire) { news throws(Trouble) in
                    try take(news, address)
                    pause = .seconds(1)
                }
            } catch let trouble as Trouble {
                failed(trouble)
            } catch {}
            try? await Task.sleep(for: pause)
            pause = min(pause * 2, .seconds(4))
        }
    }

    func send(_ words: String) { wire?.send(words) }

    func send(_ sound: Data) { wire?.send(sound) }

    private func hangUp() {
        wire?.close()
        wire = nil
    }

    /// The first of the addresses at which the PC answers.
    private static func find(_ invitation: Invitation) async throws -> (Wire, String) {
        try await withThrowingTaskGroup { group in
            for (number, address) in invitation.addresses.enumerated() {
                group.addTask { try await call(address, invitation, after: headStart * number) }
            }
            var found: (Wire, String)?
            var why = Trouble.nobodyThere
            while let answer = await group.nextResult() {
                switch answer {
                case .success(let other) where found != nil:
                    other.0.close()
                case .success(let first):
                    found = first
                    group.cancelAll()
                case .failure(let trouble as Trouble) where trouble != .nobodyThere:
                    why = trouble
                case .failure:
                    break
                }
            }
            if let found { return found }
            try Task.checkCancellation()
            throw why
        }
    }

    private static func call(
        _ address: String, _ invitation: Invitation, after pause: Duration
    ) async throws -> (Wire, String) {
        try await Task.sleep(for: pause)
        guard let wire = Wire(to: address, invitation) else { throw Trouble.nobodyThere }
        try await wire.open()
        return (wire, address)
    }

    private func listen(to wire: Wire, _ take: (Data) throws(Trouble) -> Void) async throws {
        heard = .now
        let guardian = Task {
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                if ContinuousClock.now - heard > Self.patience { wire.close() }
            }
        }
        defer { guardian.cancel() }
        try await withTaskCancellationHandler {
            while !Task.isCancelled {
                try take(await wire.next())
                heard = .now
            }
        } onCancel: {
            Task { @MainActor in wire.close() }
        }
    }
}
