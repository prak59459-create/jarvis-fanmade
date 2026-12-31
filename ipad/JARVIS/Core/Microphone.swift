import AVFoundation

/// The microphone of the iPad, in the form that the PC wants: one channel, 16 bits, 16 kHz.
actor Microphone {
    struct Unusable: Error {}

    private let engine = AVAudioEngine()
    private var out: AsyncStream<Data>.Continuation?

    /// Asks the user, but only the first time.
    static func mayListen() async -> Bool {
        await AVAudioApplication.requestRecordPermission()
    }

    /// What is heard from now on, until `stop`.
    func listen() throws -> AsyncStream<Data> {
        stop()
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.record)
        try session.setActive(true)
        guard session.isInputAvailable else { throw Unusable() }
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0, let converter = Converter(from: format)
        else { throw Unusable() }
        let (sounds, out) = AsyncStream.makeStream(of: Data.self)
        self.out = out
        input.installTap(onBus: 0, bufferSize: 2048, format: format, block: Self.pass(converter, to: out))
        engine.prepare()
        try engine.start()
        return sounds
    }

    func stop() {
        guard let out else { return }
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        out.finish()
        self.out = nil
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    /// This runs in the thread of the sound system.
    private static func pass(
        _ converter: Converter, to out: AsyncStream<Data>.Continuation
    ) -> AVAudioNodeTapBlock {
        { buffer, _ in out.yield(converter.convert(buffer)) }
    }
}

/// Turns what a microphone gives into what the PC wants. One thread at a time may use it.
nonisolated final class Converter: @unchecked Sendable {
    static let rate = 16_000.0

    private let wanted: AVAudioFormat
    private let converter: AVAudioConverter

    init?(from format: AVAudioFormat) {
        guard
            let wanted = AVAudioFormat(
                commonFormat: .pcmFormatInt16, sampleRate: Self.rate, channels: 1, interleaved: true),
            let converter = AVAudioConverter(from: format, to: wanted)
        else { return nil }
        self.wanted = wanted
        self.converter = converter
    }

    func convert(_ sound: AVAudioPCMBuffer) -> Data {
        let share = Self.rate / sound.format.sampleRate
        let room = AVAudioFrameCount(Double(sound.frameLength) * share) + 32
        guard let made = AVAudioPCMBuffer(pcmFormat: wanted, frameCapacity: room) else { return Data() }
        nonisolated(unsafe) var rest: AVAudioPCMBuffer? = sound
        converter.convert(to: made, error: nil) { _, status in
            defer { rest = nil }
            status.pointee = rest == nil ? .noDataNow : .haveData
            return rest
        }
        guard let samples = made.int16ChannelData else { return Data() }
        return Data(bytes: samples[0], count: Int(made.frameLength) * MemoryLayout<Int16>.size)
    }

    /// How loud it is, in dB below the loudest that there can be.
    static func loudness(_ sound: Data) -> Double {
        let squares = sound.withUnsafeBytes { bytes in
            bytes.bindMemory(to: Int16.self).reduce(0.0) { $0 + Double($1) * Double($1) }
        }
        let count = sound.count / MemoryLayout<Int16>.size
        guard count > 0, squares > 0 else { return -100 }
        return 10 * log10(squares / Double(count) / (32768 * 32768))
    }
}
