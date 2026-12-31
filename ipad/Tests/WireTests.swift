import AVFoundation
import Foundation
import Testing

@testable import JARVIS

struct WireTests {
    /// The PC makes the same from it: see `tests/test_ipad.py`.
    @Test func theSecret() {
        let secret = Wire.secret("ABCDEFGHJKMNPQRSTVWXYZ012").map { String(format: "%02x", $0) }.joined()
        #expect(secret == "ab2c16f0bd6552fe9ac923d7ae7dbbefabcf1ec360a491e0581fbf8f2791ac38")
    }
}

struct ConverterTests {
    @Test func whatTheMicrophoneHearsBecomesWhatThePCWants() throws {
        let format = try #require(AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 1))
        let converter = try #require(Converter(from: format))
        var made = Data()
        var angle = 0.0
        // One second of a tone, piece by piece.
        for _ in 0..<20 {
            let sound = try #require(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 2400))
            sound.frameLength = 2400
            let samples = try #require(sound.floatChannelData)[0]
            for number in 0..<2400 {
                samples[number] = Float(0.5 * sin(angle))
                angle += 2 * .pi * 440 / 48_000
            }
            made += converter.convert(sound)
        }
        let samples = made.withUnsafeBytes { Array($0.bindMemory(to: Int16.self)) }
        #expect(abs(samples.count - 16_000) < 200)
        // The tone is still the same: it goes up through the middle 440 times.
        let rises = zip(samples, samples.dropFirst()).count { $0 < 0 && $1 >= 0 }
        #expect(abs(rises - 440) <= 5)
        // Half as loud as possible, and a tone: 9 dB below the loudest.
        #expect(abs(Converter.loudness(made) + 9.03) < 0.3)
        #expect(Converter.loudness(Data(count: 640)) == -100)
    }
}
