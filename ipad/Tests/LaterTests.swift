import Foundation
import Testing

@testable import JARVIS

struct LaterTests {
    private let board = Board()
    private let calendar: Calendar = {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Asia/Tokyo") ?? .gmt
        return calendar
    }()
    /// Wednesday, 6 January 2027, 15:20 in Tokyo
    private let now = Date(timeIntervalSince1970: 1_799_216_400)

    private func tell(_ json: String) throws {
        board.take(try News(Data(json.utf8)))
    }

    private func rule(due seconds: Double?) -> Rule {
        Rule(
            id: 1, kind: .alarm, what: "アラーム", when: "", due: seconds.map { now.addingTimeInterval($0) }, length: 0,
            active: true, pauses: false)
    }

    /// As `src/jarvis/routines/view.py` writes it.
    @Test func whatIsToCome() throws {
        try tell(
            """
            {"later":{"rules":[
                {"id":1,"kind":"timer","what":"パスタ","when":"","due":1799216490.5,"length":480.0,"active":true,"pauses":false},
                {"id":2,"kind":"task","what":"電気をつける","when":"玄関のドアが開いたら","due":null,"length":0.0,"active":false,
                 "pauses":true}]}}
            """)
        let (timer, door) = (board.rules[0], board.rules[1])
        #expect(timer.kind == .timer && timer.length == 480 && !timer.pauses)
        #expect(timer.due == now.addingTimeInterval(90.5))
        #expect(door.kind == .task && door.due == nil && !door.active && door.pauses)
        try tell(#"{"later":{"rules":[]}}"#)
        #expect(board.rules.isEmpty)
    }

    @Test(
        arguments: [
            (30, "あと1分以内"), (90, "あと1分"), (3600, "あと1時間"), (5400, "あと1時間30分"), (31_000, "あと8時間36分"),
        ])
    func howLongThereIsLeft(seconds: Double, words: String) {
        #expect(rule(due: seconds).left(from: now) == words)
    }

    @Test(
        arguments: [
            (3600, nil), (31_199, nil), (31_200, "明日（木）"), (56_400, "明日（木）"), (117_600, "明後日（金）"),
            (1_618_800, "1月25日（月）"),
        ])
    func onWhichDay(seconds: Double, words: String?) {
        #expect(rule(due: seconds).day(from: now, calendar: calendar) == words)
        #expect(rule(due: nil).day(from: now, calendar: calendar) == nil)
    }

    @Test func theClocksMayDiffer() throws {
        let there = Date.now.addingTimeInterval(120).timeIntervalSince1970
        try tell(#"{"hello":{"protocol":1,"version":"1","addresses":[],"clock":\#(there)}}"#)
        #expect(abs(board.ahead - 120) < 1)
    }

    @Test func whatRings() throws {
        #expect(board.rings.tone.isEmpty)
        try tell(#"{"rings":{"tone":"alarm","text":"7時です。","later":300}}"#)
        #expect(board.rings == Rings(tone: "alarm", text: "7時です。", later: 300))
        #expect(board.rings.laterName == "あと5分" && !board.rings.isNote)
        try tell(#"{"rings":{"tone":"note","text":"薬を飲む","later":600}}"#)
        #expect(board.rings.isNote)
        try tell(#"{"rings":{"tone":"","text":"","later":0}}"#)
        #expect(board.rings == Rings())
    }

    @Test func whetherJarvisSpeaksByItself() throws {
        try tell(
            #"{"suggest":{"quiet":true,"until":1799272800.0,"refused":[{"about":"downloads","text":"30GBあります。"}]}}"#)
        let suggest = try #require(board.suggest)
        #expect(suggest.quiet && suggest.until == now.addingTimeInterval(56_400))
        #expect(suggest.refused.map(\.text) == ["30GBあります。"])
        try tell(#"{"suggest":{"quiet":true,"until":null,"refused":[]}}"#)
        #expect(board.suggest?.until == nil)
    }

    @Test func aChangeSaysOneThing() throws {
        func written(_ change: Change) throws -> String {
            let encoder = JSONEncoder()
            encoder.outputFormatting = .sortedKeys
            return String(decoding: try encoder.encode(change), as: UTF8.self)
        }
        #expect(try written(Change(drop: 3)) == #"{"drop":3}"#)
        #expect(try written(Change(pause: 3, now: false)) == #"{"now":false,"pause":3}"#)
    }
}
