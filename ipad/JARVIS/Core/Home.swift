import Foundation

/// The things at home, room by room, and what can be done with them.
///
/// `src/jarvis/home/view.py` is the other side of this.
nonisolated struct Home: Decodable, Equatable {
    enum Status: String, Decodable {
        /// Nothing is connected to the PC.
        case none
        case connecting, online, unreachable, refused
    }

    struct Room: Decodable, Equatable, Identifiable {
        let name: String
        /// How warm it is there, and the like.
        let about: String
        let things: [Thing]

        var id: String { name }
    }

    struct Thing: Decodable, Equatable, Identifiable {
        /// What can be more or less.
        struct Level: Decodable, Equatable {
            let name: String
            let action: String
            let value: Double?
            let low: Double
            let high: Double
            let step: Double
            let unit: String
        }

        struct Modes: Decodable, Equatable {
            let action: String
            let value: String
            let choices: [String]
        }

        let id: String
        let name: String
        let kind: String
        /// Whether it shines, runs or stands open. Nothing if there is no such thing.
        let on: Bool?
        let text: String
        /// What a touch does: "on", "close", "unlock" …
        let tap: String?
        /// A touch would open the house, so the user has to be sure.
        let asks: Bool
        let level: Level?
        let modes: Modes?
    }

    struct Scene: Decodable, Equatable, Identifiable {
        let id: String
        let name: String
        let action: String
    }

    let status: Status
    /// The room in which JARVIS is.
    let room: String
    let rooms: [Room]
    let scenes: [Scene]
}

/// What the user wants done with something at home.
nonisolated struct Touch: Encodable, Equatable {
    enum Value: Encodable, Equatable {
        case number(Double)
        case word(String)

        func encode(to encoder: any Encoder) throws {
            var one = encoder.singleValueContainer()
            switch self {
            case .number(let number): try one.encode(number)
            case .word(let word): try one.encode(word)
            }
        }
    }

    let id: String
    let action: String
    var value: Value?
    /// The user has been asked whether they are sure.
    var agreed = false
}

extension Home.Thing {
    /// What a touch does, in one word.
    nonisolated var verb: String {
        switch (kind, tap ?? "") {
        case ("vacuum", "on"), (_, "clean"): "掃除"
        case ("plug", "on"): "入れる"
        case ("plug", "off"): "切る"
        case ("fan", "on"): "回す"
        case ("fan", "off"): "止める"
        case (_, "on"): "つける"
        case (_, "off"): "消す"
        case (_, "open"): "開ける"
        case (_, "close"): "閉める"
        case (_, "lock"): "施錠"
        case (_, "unlock"): "解錠"
        case (_, "return_to_base"): "戻す"
        case (_, let other): other
        }
    }

    /// Something that is only switched on and off.
    nonisolated var isSwitch: Bool { tap == "on" || tap == "off" }

    /// The SF Symbol for it, the way it is just now.
    nonisolated var symbol: String {
        let open = on == true
        return switch kind {
        case "light": open ? "lightbulb.fill" : "lightbulb"
        case "climate": "air.conditioner.horizontal"
        case "heater", "boiler": "heater.vertical"
        case "tv": "tv"
        case "speaker": "hifispeaker"
        case "curtain": open ? "curtains.open" : "curtains.closed"
        case "blind", "awning": open ? "blinds.horizontal.open" : "blinds.horizontal.closed"
        case "shutter": open ? "window.shade.open" : "window.shade.closed"
        case "garage": open ? "door.garage.open" : "door.garage.closed"
        case "gate": open ? "door.sliding.left.hand.open" : "door.sliding.left.hand.closed"
        case "door": open ? "door.left.hand.open" : "door.left.hand.closed"
        case "window": open ? "window.vertical.open" : "window.vertical.closed"
        case "lock": open ? "lock.open.fill" : "lock.fill"
        case "fan", "vent": "fan"
        case "purifier": "air.purifier"
        case "humidifier": "humidifier"
        case "dehumidifier": "dehumidifier"
        case "vacuum": "robotic.vacuum"
        case "valve": "spigot"
        case "alarm": "shield"
        case "person": open ? "person.fill" : "person"
        case "motion": "figure.walk.motion"
        case "leak": "drop.triangle"
        case "smoke": "smoke"
        case "gas": "carbon.monoxide.cloud"
        case "measure": "gauge.with.dots.needle.50percent"
        default: "powerplug"
        }
    }
}
