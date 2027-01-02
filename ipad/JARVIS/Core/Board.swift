import Foundation
import Observation

/// All that is to be seen of JARVIS. It is put together from what the PC tells.
@Observable
final class Board {
    /// The PC keeps as many.
    private static let most = 100

    private(set) var state = Doing()
    private(set) var experts = Experts()
    private(set) var errands: [Errand] = []
    private(set) var entries: [Entry] = []
    private(set) var computer: Computer?
    private(set) var weather: Weather?
    private(set) var home: Home?
    private(set) var rules: [Rule] = []
    private(set) var rings = Rings()
    private(set) var suggest: Suggest?
    /// How far the clock of the PC is ahead of the one here, in seconds.
    private(set) var ahead = 0.0
    @ObservationIgnored let voices = Voices()

    func take(_ news: News) {
        if let clock = news.hello?.clock { ahead = clock.timeIntervalSinceNow }
        if let now = news.state, now != state { state = now }
        if let now = news.experts, now != experts { experts = now }
        if let now = news.tasks { errands = now }
        if let now = news.entries { entries = now }
        if let entry = news.entry { put(entry) }
        if let more = news.more, let at = entries.lastIndex(where: { $0.id == more.id }) { entries[at].add(more) }
        if let now = news.computer, now != computer { computer = now }
        if let now = news.weather, now != weather { weather = now }
        if let now = news.home, now != home { home = now }
        if let now = news.later, now.rules != rules { rules = now.rules }
        if let now = news.rings, now != rings { rings = now }
        if let now = news.suggest, now != suggest { suggest = now }
        if let levels = news.levels, levels.count == 2 {
            voices.take(heard: levels[0], said: levels[1], talking: state.talking)
        }
    }

    private func put(_ entry: Entry) {
        if let at = entries.lastIndex(where: { $0.id == entry.id }) {
            entries[at] = entry
            return
        }
        entries.append(entry)
        if entries.count > Self.most { entries.removeFirst(entries.count - Self.most) }
    }
}
