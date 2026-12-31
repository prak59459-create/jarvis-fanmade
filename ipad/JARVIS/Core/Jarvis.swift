import Foundation
import Observation

/// JARVIS on the PC, as this iPad knows it: what is to be seen of it, and what it can be asked to do.
@Observable
final class Jarvis {
    enum Contact: Equatable {
        case searching
        case there
        case lost(Trouble)
    }

    /// The user talks to the iPad.
    enum Speech {
        case none
        /// The microphone is not on yet.
        case starting
        case going
    }

    /// Nobody talks longer than this in one go. The PC would not listen any longer either.
    private static let longest = Duration.seconds(60)

    let board = Board()
    let agenda = Agenda()
    private(set) var invitation = Safe.read()
    private(set) var contact = Contact.searching
    private(set) var speech = Speech.none
    /// What went wrong on this iPad. It is shown until the user has seen it.
    var problem: String?
    /// A link to another PC than the one there is. The user has to say whether that is right.
    var another: Invitation?

    @ObservationIgnored private let line = Line()
    @ObservationIgnored private let microphone = Microphone()
    @ObservationIgnored private var keeping: Task<Void, Never>?
    @ObservationIgnored private var talking: Task<Void, Never>?

    // The connection

    /// While nobody sees the app, there is no need for a connection.
    func comeForward() {
        guard keeping == nil, invitation != nil else { return }
        contact = .searching
        keeping = Task { [weak self] in await self?.keepInTouch() }
    }

    func goBack() {
        cancelSpeech()
        keeping?.cancel()
        keeping = nil
    }

    func open(_ link: URL) {
        guard let new = Invitation(link: link) else {
            problem = "この QR コードは読み取れません。"
            return
        }
        if let invitation, invitation.name != new.name {
            another = new
        } else {
            connect(to: new)
        }
    }

    func connect(to new: Invitation) {
        goBack()
        invitation = new
        if !Safe.keep(new) {
            problem = "コードをこの iPad に保存できません。次にアプリを開いたときは、もう一度 QR コードを読み取ってください。"
        }
        comeForward()
    }

    func forget() {
        goBack()
        invitation = nil
        Safe.keep(nil)
    }

    private func keepInTouch() async {
        await line.keep {
            self.invitation ?? Invitation(name: "", addresses: [], port: 0, code: "")
        } failed: { trouble in
            contact = .lost(trouble)
            cancelSpeech()
        } take: { (words, address) throws(Trouble) in
            guard var news = try? News(words) else { throw .otherVersion }
            if let hello = news.hello { try greet(hello, at: address) }
            // What is to be seen now is the voice at the iPad.
            if speech == .going { news.levels = nil }
            board.take(news)
        }
    }

    private func greet(_ hello: Hello, at address: String) throws(Trouble) {
        guard hello.protocol == News.version else { throw .otherVersion }
        contact = .there
        if let now = invitation?.found(at: address, others: hello.addresses), now != invitation {
            invitation = now
            Safe.keep(now)
        }
    }

    // What JARVIS can be asked to do

    func say(_ text: String) { wish(["say": text]) }

    /// Ends what JARVIS is saying; the work goes on.
    func quiet() { wish(["do": "quiet"]) }

    /// Ends everything.
    func stop() { wish(["do": "stop"]) }

    func turnMicrophone(_ how: Doing.Microphone) { wish(["microphone": how.rawValue]) }

    /// Chooses who answers first: "local", "cloud" or the id of a service.
    func prefer(_ who: String) { wish(["prefer": who]) }

    private func wish(_ what: [String: String]) {
        guard let json = try? JSONEncoder().encode(what) else { return }
        line.send(String(decoding: json, as: UTF8.self))
    }

    // Talking to the iPad

    func beginSpeech() {
        guard speech == .none, contact == .there else { return }
        speech = .starting
        talking = Task { await listen() }
    }

    /// The user has said what they wanted.
    func endSpeech() {
        switch speech {
        case .none: break
        case .starting: cancelSpeech()
        case .going: Task { await microphone.stop() }
        }
    }

    func cancelSpeech() {
        guard speech != .none else { return }
        talking?.cancel()
        Task { await microphone.stop() }
    }

    private func listen() async {
        defer { speech = .none }
        guard await Microphone.mayListen() else {
            problem = "マイクを使えません。「設定」アプリの「JARVIS」で、マイクをオンにしてください。"
            return
        }
        let sounds: AsyncStream<Data>
        do {
            sounds = try await microphone.listen()
        } catch {
            await microphone.stop()
            problem = "iPad のマイクを使えません。ほかのアプリが使っていないか確かめてください。"
            return
        }
        guard !Task.isCancelled else {
            await microphone.stop()
            return
        }
        speech = .going
        wish(["voice": "begin"])
        let began = ContinuousClock.now
        for await sound in sounds {
            line.send(sound)
            board.voices.take(heard: Converter.loudness(sound), said: -100, talking: false)
            if ContinuousClock.now - began > Self.longest { break }
        }
        await microphone.stop()
        wish(["voice": Task.isCancelled ? "cancel" : "end"])
    }
}

#if DEBUG
    extension Jarvis {
        /// For the previews: a PC that has just been talked to.
        static var sample: Jarvis {
            let jarvis = Jarvis()
            jarvis.invitation = Invitation(name: "DESKTOP-JARVIS", addresses: [], port: 0, code: "")
            jarvis.contact = .there
            if let news = try? News(Data(whatThePCTells.utf8)) { jarvis.board.take(news) }
            return jarvis
        }

        private static let whatThePCTells = """
            {"state": {"doing": "GENERATING", "talking": true, "microphone": "open", "asks": false},
             "experts": {"here": "gemma4:12b-it-qat", "services": [["groq", "Groq"]], "first": "local"},
             "tasks": [{"id": 1, "title": "富士山の高さを教えて", "doing": "GENERATING", "who": "gemma4:12b-it-qat", "seconds": 3}],
             "entries": [
                {"id": 1, "kind": "user", "name": "", "parts": [{"text": "富士山の高さを教えて", "code": false}],
                 "pages": [], "at": 1798700000},
                {"id": 2, "kind": "jarvis", "name": "JARVIS", "pages": [], "at": 1798700002,
                 "parts": [{"text": "富士山の高さは **3776 メートル**です。\\n- 日本でいちばん高い山です。", "code": false}]}],
             "computer": {"cpu": 23, "memory": 14900, "memory_total": 32600,
                          "gpu": {"name": "NVIDIA GeForce RTX 3060", "percent": 71, "memory": 11050,
                                  "memory_total": 12288, "temperature": 61}},
             "weather": {"place": "東京都 千代田区", "code": 2, "temperature": 8.4, "words": "晴れ時々くもり",
                         "source": "Open-Meteo",
                         "today": {"code": 2, "high": 11, "low": 3, "rain": 10, "words": "晴れ時々くもり"},
                         "tomorrow": {"code": 61, "high": 9, "low": 4, "rain": 80, "words": "雨"}}}
            """
    }
#endif
