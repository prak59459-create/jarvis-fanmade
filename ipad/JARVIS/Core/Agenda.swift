import EventKit
import Observation
import SwiftUI

/// What the user has planned, from the calendars on this iPad.
@Observable
final class Agenda {
    struct Appointment: Identifiable, Equatable {
        let id: String
        let title: String
        let begins: Date
        let ends: Date
        let wholeDay: Bool
        let place: String
        let color: Color
    }

    /// An appointment as the PC gets to know it, so that JARVIS can answer 「明日の予定は？」.
    nonisolated struct Plan: Encodable, Equatable {
        let title: String
        /// The time as the clock of this iPad shows it.
        let begins: String
        let ends: String
        let wholeDay: Bool
        let place: String
    }

    /// The PC is told of so many days, and of no more appointments than this.
    private static let days = 32
    private static let most = 300

    private(set) var today: [Appointment] = []
    private(set) var tomorrow: [Appointment] = []
    private(set) var access = EKEventStore.authorizationStatus(for: .event)
    /// All that is to come. Nothing if the user does not want to let anybody look.
    @ObservationIgnored private(set) var plans: [Plan]? {
        didSet { if plans != oldValue { changed() } }
    }
    @ObservationIgnored var changed: () -> Void = {}
    @ObservationIgnored private let store = EKEventStore()

    func ask() async {
        _ = try? await store.requestFullAccessToEvents()
        look()
    }

    /// Goes on until it is cancelled.
    func keepLooking() async {
        while !Task.isCancelled {
            look()
            try? await Task.sleep(for: .seconds(60))
        }
    }

    func look(at now: Date = .now) {
        access = EKEventStore.authorizationStatus(for: .event)
        guard access == .fullAccess else {
            plans = nil
            return
        }
        let calendar = Calendar.current
        let midnight = calendar.startOfDay(for: now)
        guard let next = calendar.date(byAdding: .day, value: 1, to: midnight),
            let last = calendar.date(byAdding: .day, value: 2, to: midnight),
            let end = calendar.date(byAdding: .day, value: Self.days, to: midnight)
        else { return }
        // With one glance: every look at the calendars takes a moment.
        let all = appointments(from: midnight, to: end)
        let ahead = all.filter { $0.begins < next && $0.ends > now }
        if ahead != today { today = ahead }
        let later = all.filter { $0.begins >= next && $0.begins < last }
        if later != tomorrow { tomorrow = later }
        plans = all.prefix(Self.most).map { Plan($0) }
    }

    private func appointments(from begin: Date, to end: Date) -> [Appointment] {
        store.events(matching: store.predicateForEvents(withStart: begin, end: end, calendars: nil))
            .filter { $0.status != .canceled }
            .sorted { ($0.isAllDay ? 0 : 1, $0.startDate) < ($1.isAllDay ? 0 : 1, $1.startDate) }
            .map {
                Appointment(
                    // The same event comes again and again if it is repeated.
                    id: "\($0.eventIdentifier ?? "") \($0.startDate.timeIntervalSince1970)",
                    title: $0.title ?? "",
                    begins: $0.startDate,
                    ends: $0.endDate,
                    wholeDay: $0.isAllDay,
                    place: $0.location ?? "",
                    color: Color(cgColor: $0.calendar.cgColor)
                )
            }
    }
}

extension Agenda.Plan {
    nonisolated private static let clock = Date.ISO8601FormatStyle(timeZone: .current)
        .year().month().day().dateTimeSeparator(.standard).time(includingFractionalSeconds: false)

    nonisolated init(_ appointment: Agenda.Appointment) {
        self.init(
            title: appointment.title, begins: appointment.begins.formatted(Self.clock),
            ends: appointment.ends.formatted(Self.clock), wholeDay: appointment.wholeDay, place: appointment.place)
    }
}
