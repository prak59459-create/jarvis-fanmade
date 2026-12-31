import XCTest

/// Uses the app the way somebody does who has the iPad in front of them.
///
/// The PC is played by `e2e/for_the_ipad.py`, which has to run on the same Mac.
final class DisplayTests: XCTestCase {
    private static let code = "ABCDEFGHJKMNPQRSTVWXYZ012"
    private static let invitation =
        "jarvis-fanmade://pair?name=DESKTOP-JARVIS&port=11437&code=\(code)&host=127.0.0.1"

    override func setUp() async throws {
        continueAfterFailure = false
        try await tell(["code": "", "microphone": "standby", "talking": false])
    }

    @MainActor func testTheFirstTime() async throws {
        let app = launch()
        if app.buttons["設定"].waitForExistence(timeout: 2) { forget(app) }
        take("welcome")
        app.buttons["カメラを使わずに入力する…"].tap()
        let connect = app.buttons["つなぐ"]
        XCTAssert(connect.waitForExistence(timeout: 5))
        XCTAssertFalse(connect.isEnabled)
        for (field, text) in [
            ("アドレス（例: 192.168.1.5）", "127.0.0.1"), ("コード（英数字 25 文字）", "abcde-fghjk-mnpqr-stvwx-yz012"),
        ] {
            app.textFields[field].tap()
            app.textFields[field].typeText(text)
        }
        take("typed")
        connect.tap()
        shows(app, "待機中")
        XCTAssert(app.staticTexts["起動しました。ご用件をどうぞ。"].waitForExistence(timeout: 5))
        forget(app)
    }

    @MainActor func testAConversation() async throws {
        let app = connected()
        ask(app, "17かける23は？")
        shows(app, "考えています")
        XCTAssert(app.staticTexts["391です。"].firstMatch.waitForExistence(timeout: 10))
        shows(app, "待機中")

        // Nobody on the PC knows, and somebody else may be asked.
        ask(app, "空はなぜ青いの？")
        let yes = app.buttons["はい"]
        XCTAssert(yes.waitForExistence(timeout: 10))
        take("question")
        yes.tap()
        XCTAssert(app.staticTexts["太陽の光のうち、青い光がいちばん散らばりやすいからです。"].waitForExistence(timeout: 10))
        XCTAssertFalse(yes.exists)
    }

    @MainActor func testThePictures() async throws {
        let app = connected()
        ask(app, "今日の東京の天気を教えて")
        // Whether a link counts as a link or as a button depends on the version of iPadOS.
        let page = app.descendants(matching: .any)["東京の天気"].firstMatch
        XCTAssert(page.waitForExistence(timeout: 10))
        ask(app, "富士山の高さを教えて")
        XCTAssert(app.staticTexts["静岡県と山梨県にまたがっています。"].firstMatch.waitForExistence(timeout: 10))
        ask(app, "PythonでCSVを読み込むコードを書いて")
        try await tell(["microphone": "open", "talking": true])
        shows(app, "話しています")
        XCUIDevice.shared.orientation = .landscapeLeft
        try await Task.sleep(for: .seconds(1))
        take("landscape")
        XCUIDevice.shared.orientation = .portrait
        try await Task.sleep(for: .seconds(2))
        take("portrait")
    }

    @MainActor func testTheConnectionBreaks() async throws {
        let app = connected()
        try await tell(["door": false])
        shows(app, "つながっていません")
        take("alone")
        try await tell(["door": true])
        shows(app, "待機中")
        // The user has made another code on the PC.
        try await tell(["code": "0123456789ABCDEFGHJKMNPQR"])
        shows(app, "つながっていません")
        let advice = app.staticTexts.containing(NSPredicate(format: "label BEGINSWITH 'コードが変わりました'"))
        XCTAssert(advice.firstMatch.waitForExistence(timeout: 10))
        try await tell(["code": ""])
        shows(app, "待機中")
    }

    // Steps

    @MainActor private func launch() -> XCUIApplication {
        XCUIDevice.shared.orientation = .landscapeLeft
        let app = XCUIApplication()
        app.launchArguments = ["-AppleLanguages", "(ja)", "-AppleLocale", "ja_JP"]
        app.launch()
        return app
    }

    @MainActor private func connected() -> XCUIApplication {
        let app = launch()
        if let link = URL(string: Self.invitation) { app.open(link) }
        shows(app, "待機中")
        return app
    }

    @MainActor private func forget(_ app: XCUIApplication) {
        app.buttons["設定"].tap()
        app.buttons["このパソコンとつなぐのをやめる"].tap()
        app.buttons["やめる"].firstMatch.tap()
        XCTAssert(app.buttons["カメラを使わずに入力する…"].waitForExistence(timeout: 5))
    }

    @MainActor private func ask(_ app: XCUIApplication, _ text: String) {
        let field = app.textFields["JARVIS に話しかける"]
        field.tap()
        field.typeText(text + "\n")
    }

    /// Waits until this is what JARVIS is doing.
    @MainActor private func shows(_ app: XCUIApplication, _ words: String, line: UInt = #line) {
        let state = app.staticTexts["state"]
        let expected = NSPredicate(format: "exists == true AND label == %@", words)
        let seen = XCTNSPredicateExpectation(predicate: expected, object: state)
        if XCTWaiter().wait(for: [seen], timeout: 15) != .completed {
            take("not what was expected")
            XCTFail("\(state.exists ? state.label : "nothing") is shown, and not \(words)", line: line)
        }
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
