import Foundation
import Testing

@testable import JARVIS

struct HomeTests {
    private let board = Board()

    private func tell(_ json: String) throws {
        board.take(try News(Data(json.utf8)))
    }

    @Test func whatThePCTells() throws {
        try tell(
            """
            {"home":{"status":"online","name":"うち","room":"リビング",
              "rooms":[{"name":"リビング","about":"21.4°  38%","things":[
                {"id":"climate.living","name":"エアコン","kind":"climate","on":true,"text":"暖房 22°","tap":"off",
                 "asks":false,"level":{"name":"温度","action":"set_temperature","value":22.0,"low":16,"high":30,
                 "step":0.5,"unit":"°"},"modes":{"action":"set_mode","value":"暖房","choices":["冷房","暖房"]}},
                {"id":"sensor.power","name":"消費電力","kind":"measure","on":null,"text":"412 W","tap":null,"asks":false},
                {"id":"light.stand","name":"スタンド","kind":"light","on":false,"text":"オフ","tap":"on","asks":false,
                 "level":{"name":"明るさ","action":"set_brightness","value":null,"low":0,"high":100,"step":1,"unit":"%"}}
              ]}],
              "scenes":[{"id":"scene.movie","name":"映画モード","action":"run_scene"}]}}
            """)
        let home = try #require(board.home)
        #expect(home.status == .online)
        #expect(home.scenes.map(\.name) == ["映画モード"])
        let things = home.rooms[0].things
        #expect(things.map(\.on) == [true, nil, false])
        #expect(things.map(\.verb) == ["消す", "", "つける"])
        #expect(things.map(\.isSwitch) == [true, false, true])
        #expect(things[0].level?.step == 0.5)
        #expect(things[0].modes?.choices == ["冷房", "暖房"])
        #expect(things[2].level?.value == nil)
        // The other news leaves the home as it is, until there is none any more.
        try tell(#"{"tasks":[]}"#)
        #expect(board.home?.status == .online)
        try tell(#"{"home":{"status":"none","name":"","room":"","rooms":[],"scenes":[]}}"#)
        #expect(board.home?.status == Home.Status.none)
    }

    @Test func whatThePCIsTold() throws {
        func written(_ touch: Touch) throws -> String {
            let encoder = JSONEncoder()
            encoder.outputFormatting = .sortedKeys
            return String(decoding: try encoder.encode(touch), as: UTF8.self)
        }
        #expect(
            try written(Touch(id: "light.a", action: "set_brightness", value: .number(40)))
                == #"{"action":"set_brightness","agreed":false,"id":"light.a","value":40}"#)
        #expect(
            try written(Touch(id: "climate.a", action: "set_mode", value: .word("暖房")))
                == #"{"action":"set_mode","agreed":false,"id":"climate.a","value":"暖房"}"#)
        #expect(
            try written(Touch(id: "lock.a", action: "unlock", agreed: true))
                == #"{"action":"unlock","agreed":true,"id":"lock.a"}"#)
    }
}
