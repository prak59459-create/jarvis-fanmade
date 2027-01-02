import XCTest

/// Uses the app the way somebody does who has the iPad in front of them.
///
/// The PC is played by `e2e/for_the_ipad.py`, which has to run on the same Mac.
final class DisplayTests: XCTestCase {
    private static let code = "ABCDEFGHJKMNPQRSTVWXYZ012"
    private static let invitation =
        "jarvis-fanmade://pair?name=DESKTOP-JARVIS&port=11437&code=\(code)&host=127.0.0.1"
    /// How long something may take. A Mac that plays an iPad for the tests is slow at times.
    private static let patience: TimeInterval = 40

    override func setUp() async throws {
        continueAfterFailure = false
        try await tell(["code": "", "microphone": "standby", "talking": false, "later": ""])
    }

    @MainActor func testTheFirstTime() async throws {
        let app = launch()
        if app.buttons["設定"].waitForExistence(timeout: 2) { try forget(app) }
        take("welcome")
        app.buttons["カメラを使わずに入力する…"].tap()
        let connect = app.buttons["つなぐ"]
        try comes(connect)
        XCTAssertFalse(connect.isEnabled)
        for (field, text) in [
            ("アドレス（例: 192.168.1.5）", "127.0.0.1"), ("コード（英数字 25 文字）", "abcde-fghjk-mnpqr-stvwx-yz012"),
        ] {
            app.textFields[field].tap()
            app.textFields[field].typeText(text)
        }
        take("typed")
        connect.tap()
        try shows(app, "待機中")
        try comes(app.staticTexts["起動しました。ご用件をどうぞ。"].firstMatch)
        try forget(app)
    }

    @MainActor func testAConversation() async throws {
        let app = try connected()
        try ask(app, "17かける23は？")
        try comes(app.staticTexts["391です。"].firstMatch)
        try shows(app, "待機中")

        // Nobody on the PC knows, and somebody else may be asked.
        try ask(app, "空はなぜ青いの？")
        let yes = app.buttons["はい"]
        try comes(yes)
        take("question")
        yes.tap()
        try comes(app.staticTexts["太陽の光のうち、青い光がいちばん散らばりやすいからです。"].firstMatch)
        XCTAssertFalse(yes.exists)
    }

    @MainActor func testTheHome() async throws {
        let app = try connected()
        let rooms = app.buttons["rooms"]
        try comes(rooms)
        rooms.tap()
        let light = app.switches["スタンドライト"].firstMatch
        try comes(light)
        take("home")
        XCTAssertEqual(light.value as? String, "0")
        light.tap()
        // It is on once the lamp says so itself.
        try comes(
            app.staticTexts.containing(NSPredicate(format: "label BEGINSWITH 'スタンドライト' AND label CONTAINS 'オン'"))
                .firstMatch)
        XCTAssertEqual(light.value as? String, "1")

        let lock = app.buttons["スマートロックを解錠"]
        for _ in 1...6 where !lock.isHittable { app.swipeUp() }
        lock.tap()
        let yes = app.buttons["開ける"].firstMatch
        try comes(yes)
        take("sure")
        yes.tap()
        try comes(app.buttons["スマートロックを施錠"])
        app.buttons["スマートロックを施錠"].tap()
        try comes(lock)
        app.buttons["完了"].tap()
        try comes(rooms)
    }

    @MainActor func testWhatIsToCome() async throws {
        let app = try connected()
        let card = app.buttons["coming"]
        try comes(card)
        card.tap()
        let five = app.buttons["5分のタイマーを始める"]
        try comes(five)
        five.tap()
        let timer = app.staticTexts["タイマー"].firstMatch
        try comes(timer)
        let promise = app.staticTexts["毎日23時に、「薬を飲む」とお知らせします。"].firstMatch
        try write(app, "毎晩11時に薬を飲むように言って", into: "例: 平日の7時に起こして") {
            promise.waitForExistence(timeout: 5)
        }
        let use = app.switches["薬を飲むを使う"].firstMatch
        try comes(use)
        take("later")
        // It is put to rest, and stays there.
        use.tap()
        try comes(app.staticTexts["止めているもの"].firstMatch)
        XCTAssertEqual(use.value as? String, "0")
        // To swipe over the name alone is too short a way.
        app.cells.containing(.staticText, identifier: "タイマー").firstMatch.swipeLeft()
        let drop = app.buttons["消す"].firstMatch
        try comes(drop)
        drop.tap()
        try goes(timer)
        app.buttons["完了"].tap()

        try await tell(["say": "2秒タイマー"])
        let rings = app.otherElements["rings"]
        try comes(rings)
        try comes(rings.staticTexts["2秒経ちました。"].firstMatch)
        take("rings")
        rings.buttons["あと1分"].tap()
        try goes(rings)
        try await tell(["later": ""])
        try await tell(["say": "1秒後に教えて"])
        try comes(rings)
        rings.buttons["止める"].tap()
        try goes(rings)
    }

    @MainActor func testThePictures() async throws {
        let app = try connected()
        try ask(app, "今日の大阪の天気を教えて")
        // Whether a link counts as a link or as a button depends on the version of iPadOS.
        try comes(app.descendants(matching: .any)["大阪の天気"].firstMatch)
        try ask(app, "明日の予定は？")
        try comes(app.staticTexts["明日の予定は、12時から映画です。"].firstMatch)
        try ask(app, "PythonでCSVを読み込むコードを書いて")
        try comes(app.staticTexts["1 行目を見出しとして使います。"].firstMatch)
        for plan in ["パスタのタイマーを8分で", "平日の7時に起こして", "玄関のドアが開いたら寝室の電気をつけて"] {
            try await tell(["later": plan])
        }
        // Everything is there again after a start, and the keyboard is gone.
        app.terminate()
        try await tell(["microphone": "open", "talking": true])
        app.launch()
        try shows(app, "話しています")
        try await Task.sleep(for: .seconds(2))
        take("landscape")
        showsTheEnd(app)
        XCUIDevice.shared.orientation = .portrait
        try await Task.sleep(for: .seconds(2))
        take("portrait")
        showsTheEnd(app)
    }

    /// What was said last stands right above the field to type in.
    @MainActor private func showsTheEnd(_ app: XCUIApplication, line: UInt = #line) {
        let last = app.staticTexts["1 行目を見出しとして使います。"].firstMatch.frame
        let field = app.textFields["JARVIS に話しかける"].frame
        XCTAssertLessThan(last.maxY, field.minY, line: line)
        XCTAssertGreaterThan(last.maxY, field.minY - 60, line: line)
    }

    @MainActor func testTheConnectionBreaks() async throws {
        let app = try connected()
        try await tell(["door": false])
        try shows(app, "つながっていません")
        take("alone")
        try await tell(["door": true])
        try shows(app, "待機中")
        // The user has made another code on the PC.
        try await tell(["code": "0123456789ABCDEFGHJKMNPQR"])
        try shows(app, "つながっていません")
        try comes(app.staticTexts.containing(NSPredicate(format: "label BEGINSWITH 'コードが変わりました'")).firstMatch)
        try await tell(["code": ""])
        try shows(app, "待機中")
    }

    // Steps

    /// What follows would make no sense any more.
    private struct Stop: Error {}

    @MainActor private func launch() -> XCUIApplication {
        XCUIDevice.shared.orientation = .landscapeLeft
        let app = XCUIApplication()
        app.launchArguments = ["-AppleLanguages", "(ja)", "-AppleLocale", "ja_JP"]
        app.launch()
        return app
    }

    @MainActor private func connected() throws -> XCUIApplication {
        let app = launch()
        if let link = URL(string: Self.invitation) { app.open(link) }
        try shows(app, "待機中")
        return app
    }

    @MainActor private func forget(_ app: XCUIApplication) throws {
        app.buttons["設定"].tap()
        app.buttons["このパソコンとつなぐのをやめる"].tap()
        app.buttons["やめる"].firstMatch.tap()
        try comes(app.buttons["カメラを使わずに入力する…"])
    }

    @MainActor private func ask(_ app: XCUIApplication, _ text: String, line: UInt = #line) throws {
        try write(app, text, into: "JARVIS に話しかける", line: line) {
            app.staticTexts[text].firstMatch.waitForExistence(timeout: 5)
        }
    }

    /// Types it into the field with this name, until JARVIS has it. The first keyboard after the start of the iPad
    /// takes its time, and what is typed meanwhile gets lost.
    @MainActor private func write(
        _ app: XCUIApplication, _ text: String, into name: String, line: UInt = #line, until hasArrived: () -> Bool
    ) throws {
        let field = app.textFields[name]
        try comes(field, line: line)
        for _ in 1...5 {
            field.tap()
            guard isReady(field) else { continue }
            // As long as nothing is typed, the name of the field stands there.
            if let rest = field.value as? String, rest != name, !rest.isEmpty {
                field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: rest.count))
            }
            field.typeText(text)
            guard field.value as? String == text, isReady(field) else { continue }
            field.typeText("\n")
            if hasArrived() { return }
        }
        take("not typed")
        XCTFail("「\(text)」 does not get to JARVIS", line: line)
        throw Stop()
    }

    @MainActor private func comes(_ element: XCUIElement, line: UInt = #line) throws {
        if !element.waitForExistence(timeout: Self.patience) {
            take("missing")
            XCTFail("\(element) does not come", line: line)
            throw Stop()
        }
    }

    @MainActor private func goes(_ element: XCUIElement, line: UInt = #line) throws {
        if !element.waitForNonExistence(timeout: Self.patience) {
            take("still there")
            XCTFail("\(element) does not go away", line: line)
            throw Stop()
        }
    }

    /// Waits until this is what JARVIS is doing.
    @MainActor private func shows(_ app: XCUIApplication, _ words: String, line: UInt = #line) throws {
        let state = app.staticTexts["state"]
        let expected = NSPredicate(format: "exists == true AND label == %@", words)
        let seen = XCTNSPredicateExpectation(predicate: expected, object: state)
        if XCTWaiter().wait(for: [seen], timeout: Self.patience) != .completed {
            take("not what was expected")
            XCTFail("\(state.exists ? state.label : "nothing") is shown, and not \(words)", line: line)
            throw Stop()
        }
    }

    /// Whether the keyboard writes there, and goes on to do so: the one for the last question may be just leaving.
    @MainActor private func isReady(_ field: XCUIElement) -> Bool {
        func comes(_ focus: Bool, within seconds: TimeInterval) -> Bool {
            let so = NSPredicate(format: "hasKeyboardFocus == %@", NSNumber(value: focus))
            let seen = XCTNSPredicateExpectation(predicate: so, object: field)
            return XCTWaiter().wait(for: [seen], timeout: seconds) == .completed
        }
        return comes(true, within: 10) && !comes(false, within: 2)
    }

    @MainActor private func take(_ name: String) {
        let picture = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        // The screen is taken the way it is built in, however the iPad is held.
        picture.name = XCUIDevice.shared.orientation == .landscapeLeft ? "\(name) turned" : name
        picture.lifetime = .keepAlways
        add(picture)
    }

    /// Lets something happen on the PC.
    private func tell(_ what: [String: any Sendable]) async throws {
        var request = URLRequest(url: try XCTUnwrap(URL(string: "http://127.0.0.1:11439/")))
        request.httpMethod = "POST"
        request.httpBody = try JSONSerialization.data(withJSONObject: what)
        _ = try await URLSession.shared.data(for: request)
    }
}
