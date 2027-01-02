import Testing
import UIKit

@testable import JARVIS

struct SymbolTests {
    /// As they are called in `src/jarvis/home/things.py`.
    @Test(
        arguments: [
            "light", "climate", "curtain", "blind", "shutter", "awning", "garage", "gate", "door", "window", "lock",
            "tv", "speaker", "fan", "vent", "purifier", "humidifier", "dehumidifier", "heater", "boiler", "vacuum",
            "plug", "valve", "alarm", "person", "motion", "leak", "smoke", "gas", "measure",
        ], [true, false])
    func everyKindHasASymbol(kind: String, on: Bool) {
        let thing = Home.Thing(
            id: "", name: "", kind: kind, on: on, text: "", tap: nil, asks: false, level: nil, modes: nil)
        #expect(UIImage(systemName: thing.symbol) != nil, "\(thing.symbol)")
        #expect((thing.symbol == "powerplug") == (kind == "plug"))
    }

    @Test(arguments: Rule.Kind.allCases) func everythingForLaterHasASymbol(kind: Rule.Kind) {
        #expect(UIImage(systemName: kind.symbol) != nil, "\(kind.symbol)")
    }
}
