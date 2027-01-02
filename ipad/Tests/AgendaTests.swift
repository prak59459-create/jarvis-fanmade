import EventKit
import Foundation
import Testing

@testable import JARVIS

/// It takes a calendar that may be used: `xcrun simctl privacy booted grant calendar jarvis.fanmade.ipad`.
@Suite(.enabled(if: EKEventStore.authorizationStatus(for: .event) == .fullAccess))
struct AgendaTests {
    @Test func whatIsPlanned() throws {
        let store = EKEventStore()
        let calendar = Calendar.current
        let midnight = calendar.startOfDay(for: .now)
        let noon = try #require(calendar.date(byAdding: .hour, value: 12, to: midnight))
        let hour: TimeInterval = 3600
        let day: TimeInterval = 24 * hour

        func plan(_ title: String, _ begins: Date, _ length: TimeInterval, wholeDay: Bool = false) throws -> EKEvent {
            let event = EKEvent(eventStore: store)
            event.title = title
            event.startDate = begins
            event.endDate = begins + length
            event.isAllDay = wholeDay
            event.calendar = store.defaultCalendarForNewEvents
            try store.save(event, span: .thisEvent, commit: true)
            return event
        }
        let made = [
            try plan("歯医者", noon + 4 * hour, hour),
            try plan("打ち合わせ", noon + hour, hour),
            try plan("朝の散歩", noon - 5 * hour, hour),
            try plan("ごみの日", midnight, hour, wholeDay: true),
            try plan("映画", noon + day, 2 * hour),
            try plan("旅行", noon + 2 * day, hour),
        ]
        // The pictures of the app are nicer with something in them.
        defer {
            if ProcessInfo.processInfo.environment["KEEP_APPOINTMENTS"] == nil {
                for event in made { try? store.remove(event, span: .thisEvent, commit: true) }
            }
        }

        // Somebody in the contacts of the simulator may have a birthday.
        func ours(_ appointments: [Agenda.Appointment]) -> [Agenda.Appointment] {
            appointments.filter { one in made.contains { $0.title == one.title } }
        }
        let agenda = Agenda()
        var told = 0
        agenda.changed = { told += 1 }
        agenda.look(at: noon)
        agenda.look(at: noon)
        #expect(ours(agenda.today).map(\.title) == ["ごみの日", "打ち合わせ", "歯医者"])
        #expect(ours(agenda.today).map(\.wholeDay) == [true, false, false])
        #expect(ours(agenda.tomorrow).map(\.title) == ["映画"])

        // The PC hears of all that is to come, once, and with the time that the clock on the wall shows.
        #expect(told == 1)
        let plans = try #require(agenda.plans)
        #expect(Set(plans.map(\.title)).isSuperset(of: made.map(\.title)))
        let film = try #require(plans.first { $0.title == "映画" })
        #expect(film.begins.hasSuffix("T12:00:00"))
        #expect(film.ends.hasSuffix("T14:00:00"))
        #expect(film.begins.count == "2026-12-31T12:00:00".count)
        #expect(!film.wholeDay)
        #expect(plans.first { $0.title == "ごみの日" }?.wholeDay == true)
    }
}
