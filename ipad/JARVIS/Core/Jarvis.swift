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

    init() {
        agenda.changed = { [weak self] in self?.tellPlans() }
    }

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
        tellPlans()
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

    /// Has something done at home.
    func touch(_ touch: Touch) { wish(["home": touch]) }

    /// What rings is to ring again later.
    func putOff(_ seconds: Double) { wish(["put_off": Int(seconds)]) }

    /// Something is to be done later, such as 「平日の7時に起こして」. What came of it is told in the conversation.
    func plan(_ text: String) { wish(["later": Change(add: text)]) }

    func drop(_ rule: Rule) { wish(["later": Change(drop: rule.id)]) }

    /// Puts it to rest, or has it go on.
    func pause(_ rule: Rule, _ now: Bool) { wish(["later": Change(pause: rule.id, now: now)]) }

    /// Whether JARVIS is to be silent for the rest of the day unless it is asked.
    func hush(_ now: Bool) { wish(["suggest": ["hush": now]]) }

    /// What the user did not want to hear of may be told again.
    func allow(_ refused: Suggest.Refused) { wish(["suggest": ["again": refused.about]]) }

    /// Lets the PC know what is planned, or that it is not to know any more.
    func tellPlans() {
        guard contact == .there else { return }
        wish(["agenda": UserDefaults.standard.sharesPlans ? agenda.plans : nil])
    }

    private func wish(_ what: [String: some Encodable]) {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        guard let json = try? encoder.encode(what) else { return }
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

extension UserDefaults {
    static let sharesPlans = "sharesPlans"

    /// Whether the PC may know what is in the calendars. The user has been told so when they were asked for them.
    var sharesPlans: Bool { object(forKey: Self.sharesPlans) as? Bool ?? true }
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

        /// The same while the alarm goes off.
        static var ringing: Jarvis {
            let jarvis = sample
            let alarm = #"{"rings": {"tone": "alarm", "text": "7時です。", "later": 300}}"#
            if let news = try? News(Data(alarm.utf8)) { jarvis.board.take(news) }
            return jarvis
        }

        private static let now = Int(Date.now.timeIntervalSince1970)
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
                         "tomorrow": {"code": 61, "high": 9, "low": 4, "rain": 80, "words": "雨"}},
             "home": {"status": "online", "name": "うち", "room": "リビング",
                "rooms": [
                   {"name": "リビング", "about": "21.4°  38%", "things": [
                      {"id": "light.ceiling", "name": "シーリングライト", "kind": "light", "on": true, "text": "60%",
                       "tap": "off", "asks": false,
                       "level": {"name": "明るさ", "action": "set_brightness", "value": 60, "low": 1, "high": 100,
                                 "step": 1, "unit": "%"}},
                      {"id": "climate.living", "name": "エアコン", "kind": "climate", "on": true, "text": "暖房 22°",
                       "tap": "off", "asks": false,
                       "level": {"name": "温度", "action": "set_temperature", "value": 22, "low": 16, "high": 30,
                                 "step": 0.5, "unit": "°"},
                       "modes": {"action": "set_mode", "value": "暖房", "choices": ["冷房", "暖房", "除湿", "自動"]}},
                      {"id": "cover.living", "name": "カーテン", "kind": "curtain", "on": false, "text": "閉",
                       "tap": "open", "asks": false}]},
                   {"name": "玄関", "about": "", "things": [
                      {"id": "lock.entrance", "name": "スマートロック", "kind": "lock", "on": false, "text": "施錠",
                       "tap": "unlock", "asks": true}]}],
                "scenes": [{"id": "scene.movie", "name": "映画モード", "action": "run_scene"},
                           {"id": "script.bed", "name": "寝る準備", "action": "run_scene"}]},
             "later": {"rules": [
                {"id": 1, "kind": "timer", "what": "パスタ", "when": "", "due": \(now + 277), "length": 480,
                 "active": true, "pauses": false},
                {"id": 2, "kind": "reminder", "what": "洗濯物を取り込む", "when": "", "due": \(now + 5400), "length": 0,
                 "active": true, "pauses": false},
                {"id": 3, "kind": "alarm", "what": "アラーム", "when": "平日の7時", "due": \(now + 56000), "length": 0,
                 "active": true, "pauses": true},
                {"id": 4, "kind": "task", "what": "リビングの電気をつける", "when": "玄関のドアが開いたら", "due": null,
                 "length": 0, "active": true, "pauses": true},
                {"id": 5, "kind": "alarm", "what": "アラーム", "when": "土日の9時", "due": null, "length": 0,
                 "active": false, "pauses": true}]},
             "rings": {"tone": "", "text": "", "later": 0},
             "suggest": {"quiet": false, "until": null,
                         "refused": [{"about": "downloads", "text": "ダウンロードのフォルダに、30GBたまっています。"}]}}
            """
    }
#endif
