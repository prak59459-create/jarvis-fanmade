import Foundation
import Testing

@testable import JARVIS

struct BoardTests {
    private let board = Board()

    private func tell(_ json: String) throws {
        board.take(try News(Data(json.utf8)))
    }

    @Test func everythingAtFirst() throws {
        try tell(
            """
            {"hello":{"protocol":1,"version":"0.1.0","addresses":["192.168.1.5","PC.local"]},
             "state":{"doing":"THINKING","talking":false,"microphone":"standby","asks":false},
             "experts":{"here":"big","services":[["groq","Groq"]],"first":"cloud"},
             "tasks":[{"id":1,"title":"17かける23は?","doing":"IDLE","who":"","seconds":2.5}],
             "entries":[{"id":7,"kind":"jarvis","name":"JARVIS","parts":[{"text":"はい。","code":false}],
                         "pages":[["天気","https://example.com/"]],"at":1798700000.5}],
             "weather":{"place":"東京都","code":3,"temperature":6.6,"words":"くもり","source":"Open-Meteo",
                        "today":{"code":61,"high":7.8,"low":2.3,"rain":98,"words":"弱い雨"},
                        "tomorrow":{"code":0,"high":14.2,"low":1.0,"rain":null,"words":"快晴"}}}
            """)
        #expect(board.state == Doing(doing: .thinking, talking: false, microphone: .standby, asks: false))
        #expect(board.experts.services == [["groq", "Groq"]])
        let errand = try #require(board.errands.first)
        #expect(errand.doing == .idle)
        #expect(abs(errand.began.timeIntervalSinceNow + 2.5) < 1)
        let entry = try #require(board.entries.first)
        #expect(entry.parts == [Entry.Part(text: "はい。", code: false)])
        #expect(entry.pages.first?.title == "天気")
        #expect(entry.at == Date(timeIntervalSince1970: 1_798_700_000.5))
        #expect(board.weather?.today.rain == 98)
        #expect(board.weather?.tomorrow.rain == nil)
    }

    @Test func anAnswerGrows() throws {
        try tell(#"{"entries":[]}"#)
        try tell(
            """
            {"entry":{"id":1,"kind":"jarvis","name":"JARVIS","parts":[{"text":"こうします。","code":false}],
                      "pages":[],"at":1}}
            """)
        try tell(#"{"more":{"id":1,"text":"どうぞ。","code":false}}"#)
        try tell(#"{"more":{"id":1,"text":"print(1)","code":true}}"#)
        try tell(#"{"more":{"id":1,"text":"\nprint(2)","code":true}}"#)
        #expect(
            board.entries[0].parts == [
                Entry.Part(text: "こうします。どうぞ。", code: false), Entry.Part(text: "print(1)\nprint(2)", code: true),
            ])
        // The pages it is based on come at the end.
        try tell(
            """
            {"entry":{"id":1,"kind":"jarvis","name":"JARVIS","parts":[{"text":"晴れ。","code":false}],
                      "pages":[["a","https://a"]],"at":1}}
            """)
        #expect(board.entries.count == 1)
        #expect(board.entries[0].pages.count == 1)
        // What has made room for others does not come back.
        try tell(#"{"more":{"id":99,"text":"?","code":false}}"#)
        #expect(board.entries.count == 1)
    }

    @Test func oldEntriesMakeRoom() throws {
        for id in 1...120 {
            try tell(#"{"entry":{"id":\#(id),"kind":"user","name":"","parts":[],"pages":[],"at":1}}"#)
        }
        #expect(board.entries.count == 100)
        #expect(board.entries.first?.id == 21)
    }

    @Test func howBusyThePCIs() throws {
        try tell(#"{"computer":{"cpu":12.5,"memory":8000,"memory_total":32000,"gpu":null}}"#)
        #expect(board.computer?.memoryTotal == 32000)
        #expect(board.computer?.gpu == nil)
        try tell(
            """
            {"computer":{"cpu":1,"memory":8000,"memory_total":32000,
                         "gpu":{"name":"RTX 3060","percent":90,"memory":7000,"memory_total":12288,"temperature":64}}}
            """)
        #expect(board.computer?.gpu?.temperature == 64)
    }

    @Test func whatIsNotKnownHereDoesNoHarm() throws {
        try tell(#"{"something":{"new":1},"state":{"doing":"IDLE","talking":true,"microphone":null,"asks":false}}"#)
        #expect(board.state.talking)
        #expect(throws: (any Error).self) { try tell("[1") }
    }
}

struct VoicesTests {
    private let voices = Voices()
    private let begin = Date(timeIntervalSince1970: 1000)

    private func after(_ steps: Double) -> Date { begin.addingTimeInterval(steps / Voices.pace) }

    private func level(_ ago: Double, after steps: Double) -> Double {
        (voices.level(ago, at: after(steps)) * 100).rounded() / 100
    }

    @Test func theNewestIsSeenAfterAMoment() {
        for step in 0..<10 {
            voices.take(heard: step == 9 ? -16 : -100, said: 0, talking: false, at: after(Double(step)))
        }
        #expect(level(0, after: 9) == 0)
        #expect(level(0, after: 10.5) == 0.5)
        #expect(level(0, after: 11) == 1)
        #expect(level(2, after: 13) == 1)
        // Nothing has been heard since then.
        #expect(level(0, after: 20) == 0)
    }

    @Test func aPauseStaysAPause() {
        voices.take(heard: -16, said: 0, talking: false, at: after(0))
        voices.take(heard: -16, said: 0, talking: false, at: after(20))
        #expect(level(0, after: 22) == 1)
        #expect(level(10, after: 22) == 0)
        #expect(level(20, after: 22) == 1)
    }

    @Test func whoTalksIsSeen() {
        voices.take(heard: -16, said: -100, talking: true, at: after(0))
        #expect(level(0, after: 2) == 0)
        voices.take(heard: -100, said: -10, talking: true, at: after(1))
        #expect(level(0, after: 3) == 1)
        // It falls slowly.
        voices.take(heard: -100, said: -100, talking: true, at: after(2))
        #expect(level(0, after: 4) == 0.75)
    }
}
