import Foundation

/// How loud the voices were in the last seconds, from 0 to 1.
///
/// The pictures of them are drawn again many times a second anyway. They read this, and are not told of it.
final class Voices {
    /// How many there are in a second.
    static let pace = 25.0
    private static let most = 150
    /// The pictures are a little behind, so that the next level has come before it is needed.
    private static let behind = 2.0

    private var levels: [Double] = []
    private var latest = Date.distantPast

    /// Takes how loud it is at the microphone and at the loudspeaker, in dB.
    func take(heard: Double, said: Double, talking: Bool, at now: Date = .now) {
        let level = talking ? (said + 42) / 32 : (heard + 58) / 42
        // Time may have passed without a sound.
        let gap = Int((now.timeIntervalSince(latest) * Self.pace).rounded()) - 1
        if gap > 2 { levels += Array(repeating: 0, count: min(gap, Self.most)) }
        latest = now
        // It rises at once and falls slowly, as the needle of a meter does.
        levels.append(max(min(max(level, 0), 1), 0.75 * (levels.last ?? 0)))
        if levels.count > 2 * Self.most { levels.removeFirst(levels.count - Self.most) }
    }

    /// How loud it was so many levels ago, as seen from this moment. There are no steps between them.
    func level(_ ago: Double, at now: Date) -> Double {
        let place = Double(levels.count - 1) - Self.behind - ago + now.timeIntervalSince(latest) * Self.pace
        let before = Int(place.rounded(.down))
        func value(_ at: Int) -> Double { levels.indices.contains(at) ? levels[at] : 0 }
        return value(before) + (value(before + 1) - value(before)) * (place - Double(before))
    }
}
