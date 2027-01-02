import Foundation

/// What JARVIS is to do later: at a time, after a while, or when something happens.
///
/// `src/jarvis/routines/view.py` is the other side of this.
nonisolated struct Later: Decodable, Equatable {
    /// What comes first stands first, and then what waits for something.
    let rules: [Rule]
}

nonisolated struct Rule: Decodable, Equatable, Identifiable {
    enum Kind: String, Decodable, CaseIterable {
        case timer, alarm, reminder, task
    }

    let id: Int
    let kind: Kind
    /// What is said or done then.
    let what: String
    /// In words, if it comes again or waits for something: 「平日の7時」, 「玄関のドアが開いたら」.
    let when: String
    /// When it is due next, by the clock of the PC. Nothing if something has to happen first, or while it is at rest.
    let due: Date?
    /// How long it takes in all, in seconds, if it is a timer.
    let length: Double
    let active: Bool
    /// Whether it can be at rest for a while. What comes only once is either wanted or not.
    let pauses: Bool
}

nonisolated extension Rule.Kind {
    var symbol: String {
        switch self {
        case .timer: "timer"
        case .alarm: "alarm"
        case .reminder: "bell"
        case .task: "gearshape"
        }
    }

    var name: String {
        switch self {
        case .timer: "タイマー"
        case .alarm: "アラーム"
        case .reminder: "お知らせ"
        case .task: "予約"
        }
    }
}

nonisolated extension Rule {
    /// 「明日（木）」, 「1月25日（月）」. Nothing if it comes today. `now` is the time on the PC.
    func day(from now: Date, calendar: Calendar = .current) -> String? {
        guard let due else { return nil }
        let days = calendar.dateComponents(
            [.day], from: calendar.startOfDay(for: now), to: calendar.startOfDay(for: due)
        ).day
        guard let days, days > 0 else { return nil }
        let date = calendar.dateComponents([.month, .day, .weekday], from: due)
        let name =
            switch days {
            case 1: "明日"
            case 2: "明後日"
            default: "\(date.month ?? 0)月\(date.day ?? 0)日"
            }
        return "\(name)（\(Self.weekdays[((date.weekday ?? 1) - 1) % 7])）"
    }

    /// 「あと1時間30分」: as exactly as anybody wants to know it.
    func left(from now: Date) -> String {
        guard let seconds = due?.timeIntervalSince(now) else { return "" }
        guard seconds >= 60 else { return "あと1分以内" }
        let (hours, minutes) = (Int(seconds) / 3600, Int(seconds) / 60 % 60)
        return "あと" + (hours > 0 ? "\(hours)時間" : "") + (minutes > 0 ? "\(minutes)分" : "")
    }

    private static let weekdays = ["日", "月", "火", "水", "木", "金", "土"]
}

/// What the user wants to change about it: one of these at a time.
nonisolated struct Change: Encodable {
    var add: String?
    var drop: Int?
    var pause: Int?
    var now: Bool?
}

/// What rings on the PC just now. Without a tone nothing does.
nonisolated struct Rings: Decodable, Equatable {
    var tone = ""
    var text = ""
    /// After so many seconds it can ring again.
    var later = 0.0
}

nonisolated extension Rings {
    /// It only wants to be seen, and does not go on until somebody stops it.
    var isNote: Bool { tone == "note" }

    /// 「あと5分」
    var laterName: String { "あと\(Int(later / 60))分" }
}

/// Whether JARVIS speaks without having been asked, and what it is not to speak of.
nonisolated struct Suggest: Decodable, Equatable {
    struct Refused: Decodable, Equatable, Identifiable {
        let about: String
        let text: String

        var id: String { about }
    }

    let quiet: Bool
    /// When it may speak again. Nothing if the user has to say so.
    let until: Date?
    let refused: [Refused]
}
