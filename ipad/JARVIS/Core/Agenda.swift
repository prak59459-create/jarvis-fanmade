import EventKit
import Observation
import SwiftUI

/// What the user has planned for today and tomorrow, from the calendars on this iPad.
@Observable
final class Agenda {
    struct Appointment: Identifiable, Equatable {
        let id: String
        let title: String
        let begins: Date
        let ends: Date
        let wholeDay: Bool
        let color: Color
    }

    private(set) var today: [Appointment] = []
    private(set) var tomorrow: [Appointment] = []
    private(set) var access = EKEventStore.authorizationStatus(for: .event)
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
        guard access == .fullAccess else { return }
        let calendar = Calendar.current
        let midnight = calendar.startOfDay(for: now)
        guard let next = calendar.date(byAdding: .day, value: 1, to: midnight),
            let last = calendar.date(byAdding: .day, value: 2, to: midnight)
        else { return }
        let ahead = appointments(from: now, to: next)
        if ahead != today { today = ahead }
        let later = appointments(from: next, to: last).filter { $0.begins >= next }
        if later != tomorrow { tomorrow = later }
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
                    color: Color(cgColor: $0.calendar.cgColor)
                )
            }
    }
}
