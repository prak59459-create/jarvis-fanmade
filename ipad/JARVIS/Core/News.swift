import Foundation

/// What the PC tells: everything at first, and from then on whatever has changed.
///
/// `src/jarvis/ipad/board.py` is the other side of this.
nonisolated struct News: Decodable {
    /// What both sides have to understand. A PC that says another number needs another app.
    static let version = 1

    var hello: Hello?
    var state: Doing?
    var experts: Experts?
    var tasks: [Errand]?
    var entries: [Entry]?
    /// A new entry, or one that has changed.
    var entry: Entry?
    /// The entry that JARVIS is still at goes on.
    var more: More?
    /// How loud it is at the microphone and at the loudspeaker of the PC, in dB.
    var levels: [Double]?
    var computer: Computer?
    var weather: Weather?
    var home: Home?
    var later: Later?
    var rings: Rings?
    var suggest: Suggest?

    init(_ json: Data) throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        decoder.dateDecodingStrategy = .secondsSince1970
        self = try decoder.decode(News.self, from: json)
    }
}

nonisolated struct Hello: Decodable {
    let `protocol`: Int
    let version: String
    let addresses: [String]
    /// What time it is on the PC.
    let clock: Date?
}

nonisolated struct Doing: Decodable, Equatable {
    enum Work: String, Decodable {
        case idle = "IDLE"
        case listening = "LISTENING"
        case thinking = "THINKING"
        case searching = "SEARCHING"
        case executing = "EXECUTING"
        case generating = "GENERATING"
    }

    enum Microphone: String, Decodable, CaseIterable {
        case off, standby, open
    }

    var doing = Work.idle
    var talking = false
    /// Nothing if the PC has none.
    var microphone: Microphone?
    /// Whether JARVIS waits for a yes or a no.
    var asks = false
}

nonisolated struct Experts: Decodable, Equatable {
    /// The model on the PC itself.
    var here = ""
    /// The AI services on the internet, as id and name.
    var services: [[String]] = []
    /// Who answers first: "local", "cloud" or the id of a service.
    var first = "local"
}

/// Something that goes on in the background.
nonisolated struct Errand: Decodable, Identifiable, Equatable {
    let id: Int
    let title: String
    /// `idle` while it waits for its turn.
    let doing: Doing.Work
    let who: String
    let began: Date

    private enum Key: CodingKey {
        case id, title, doing, who, seconds
    }

    init(from decoder: any Decoder) throws {
        let values = try decoder.container(keyedBy: Key.self)
        id = try values.decode(Int.self, forKey: .id)
        title = try values.decode(String.self, forKey: .title)
        doing = try values.decode(Doing.Work.self, forKey: .doing)
        who = try values.decode(String.self, forKey: .who)
        // The clocks of the two may differ, so the PC says how long ago it was.
        began = Date(timeIntervalSinceNow: -(try values.decode(Double.self, forKey: .seconds)))
    }
}

/// One thing that was said.
nonisolated struct Entry: Decodable, Identifiable, Equatable {
    enum Kind: String, Decodable {
        case user, jarvis, opinion, aside, problem
    }

    struct Part: Decodable, Equatable {
        var text: String
        var code: Bool
    }

    struct Page: Decodable, Equatable {
        let title: String
        let address: String

        init(from decoder: any Decoder) throws {
            var values = try decoder.unkeyedContainer()
            title = try values.decode(String.self)
            address = try values.decode(String.self)
        }
    }

    let id: Int
    let kind: Kind
    let name: String
    var parts: [Part]
    /// The web pages it is based on.
    let pages: [Page]
    let at: Date

    mutating func add(_ more: More) {
        if let last = parts.indices.last, parts[last].code == more.code {
            parts[last].text += more.text
        } else {
            parts.append(Part(text: more.text, code: more.code))
        }
    }
}

nonisolated struct More: Decodable {
    let id: Int
    let text: String
    let code: Bool
}

/// How busy the PC is: in percent, and in MiB.
nonisolated struct Computer: Decodable, Equatable {
    struct Gpu: Decodable, Equatable {
        let name: String
        let percent: Double
        let memory: Double
        let memoryTotal: Double
        let temperature: Double?
    }

    let cpu: Double
    let memory: Double
    let memoryTotal: Double
    let gpu: Gpu?
}

nonisolated struct Weather: Decodable, Equatable {
    struct Day: Decodable, Equatable {
        /// What the weather is like, as the World Meteorological Organization counts it.
        let code: Int
        let high: Double
        let low: Double
        /// How likely it is to rain, in percent.
        let rain: Double?
        let words: String
    }

    let place: String
    let code: Int
    let temperature: Double
    let words: String
    let source: String
    let today: Day
    let tomorrow: Day
}
