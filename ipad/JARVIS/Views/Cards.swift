import EventKit
import SwiftUI

/// All that is worth knowing besides the conversation.
struct Cards: View {
    var body: some View {
        ScrollView {
            VStack(spacing: 12) { Self.all }
        }
        .scrollBounceBehavior(.basedOnSize)
        .scrollIndicators(.never)
    }

    @ViewBuilder static var all: some View {
        TimeOfDay()
        Forecast()
        Plans()
        Coming()
        AtHome()
        Work()
        Load()
    }
}

private struct TimeOfDay: View {
    @ScaledMetric(relativeTo: .largeTitle) private var size = 64

    var body: some View {
        TimelineView(.everyMinute) { now in
            VStack(alignment: .leading, spacing: 0) {
                Text(now.date, format: .dateTime.hour().minute())
                    .font(.system(size: size, weight: .thin))
                    .monospacedDigit()
                    .minimumScaleFactor(0.5)
                    .lineLimit(1)
                Text(now.date, format: .dateTime.month().day().weekday(.wide))
                    .font(.title3)
                    .foregroundStyle(.dim)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .combine)
        }
    }
}

private struct Forecast: View {
    @Environment(Jarvis.self) private var jarvis

    var body: some View {
        if let weather = jarvis.board.weather {
            GroupBox {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 14) {
                        now(weather)
                        Spacer(minLength: 0)
                        days(weather)
                    }
                    VStack(alignment: .leading, spacing: 12) {
                        now(weather)
                        days(weather)
                    }
                }
            } label: {
                HStack {
                    Label(weather.place, systemImage: "location.fill")
                    Spacer()
                    if let link = URL(string: "https://open-meteo.com/") {
                        Link(weather.source, destination: link)
                            .fontWeight(.regular)
                            .foregroundStyle(.dim)
                    }
                }
            }
            .groupBoxStyle(.panel)
        }
    }

    private func now(_ weather: Weather) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 8) {
                Image(systemName: Self.symbol(weather.code)).symbolRenderingMode(.multicolor)
                Text("\(weather.temperature, format: .number.precision(.fractionLength(0)))°")
            }
            .font(.title.weight(.light))
            Text(weather.words).font(.caption).foregroundStyle(.dim)
        }
        .accessibilityElement(children: .combine)
    }

    private func days(_ weather: Weather) -> some View {
        Grid(alignment: .leading, horizontalSpacing: 8, verticalSpacing: 6) {
            row("今日", weather.today)
            row("明日", weather.tomorrow)
        }
        .font(.footnote)
    }

    private func row(_ name: String, _ day: Weather.Day) -> some View {
        GridRow {
            Text(name).foregroundStyle(.dim)
            Image(systemName: Self.symbol(day.code))
                .symbolRenderingMode(.multicolor)
                .accessibilityLabel(day.words)
            Text("\(day.high, format: .number.precision(.fractionLength(0)))°").foregroundStyle(.thought)
            Text("\(day.low, format: .number.precision(.fractionLength(0)))°").foregroundStyle(.glow)
            if let rain = day.rain {
                Text("\(rain, format: .number.precision(.fractionLength(0)))%")
                    .foregroundStyle(.dim)
                    .accessibilityLabel("降水確率 \(Int(rain))%")
            }
        }
        .monospacedDigit()
    }

    static func symbol(_ code: Int) -> String {
        switch code {
        case 0, 1: "sun.max.fill"
        case 2: "cloud.sun.fill"
        case 3: "cloud.fill"
        case 45, 48: "cloud.fog.fill"
        case 51...57: "cloud.drizzle.fill"
        case 65, 67, 82: "cloud.heavyrain.fill"
        case 61...66, 80, 81: "cloud.rain.fill"
        case 71...77, 85, 86: "cloud.snow.fill"
        case 95...99: "cloud.bolt.rain.fill"
        default: "cloud.fill"
        }
    }
}

private struct Plans: View {
    private static let most = 5

    @Environment(Jarvis.self) private var jarvis

    var body: some View {
        let agenda = jarvis.agenda
        GroupBox {
            switch agenda.access {
            case .fullAccess:
                VStack(alignment: .leading, spacing: 8) {
                    if agenda.today.isEmpty {
                        Text("このあとの予定はありません").foregroundStyle(.dim)
                    }
                    ForEach(agenda.today.prefix(Self.most)) { row($0) }
                    if !agenda.tomorrow.isEmpty {
                        Text("明日").font(.caption.weight(.semibold)).foregroundStyle(.dim)
                        ForEach(agenda.tomorrow.prefix(max(2, Self.most - agenda.today.count))) { row($0) }
                    }
                }
                .task { await agenda.keepLooking() }
                .onReceive(NotificationCenter.default.publisher(for: .EKEventStoreChanged)) { _ in agenda.look() }
            case .notDetermined, .writeOnly:
                VStack(alignment: .leading, spacing: 8) {
                    Button("この iPad の予定を使う", systemImage: "calendar.badge.plus") {
                        Task { await agenda.ask() }
                    }
                    .buttonStyle(.bordered)
                    Text("ここに出し、「明日の予定は？」と聞かれたときに答えます。").font(.caption).foregroundStyle(.dim)
                }
            default:
                Text("「設定」の「JARVIS」で、カレンダーの「フルアクセス」を許可すると出せます。").foregroundStyle(.dim)
            }
        } label: {
            Label("今日の予定", systemImage: "calendar")
        }
        .groupBoxStyle(.panel)
        .font(.subheadline)
    }

    private func row(_ appointment: Agenda.Appointment) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Group {
                if appointment.wholeDay {
                    Text("終日")
                } else {
                    Text(appointment.begins, format: .dateTime.hour().minute())
                }
            }
            .monospacedDigit()
            .foregroundStyle(.dim)
            .frame(minWidth: 44, alignment: .leading)
            Capsule().fill(appointment.color).frame(width: 3, height: 14).accessibilityHidden(true)
            Text(appointment.title).lineLimit(2)
        }
        .accessibilityElement(children: .combine)
    }
}

/// Who answers, and what is going on in the background.
private struct Work: View {
    @Environment(Jarvis.self) private var jarvis

    var body: some View {
        let board = jarvis.board
        GroupBox {
            VStack(alignment: .leading, spacing: 12) {
                WhoAnswers()
                if board.errands.isEmpty {
                    Text("作業はありません").foregroundStyle(.dim)
                }
                ForEach(board.errands) { row($0) }
            }
        } label: {
            Label("AI と作業", systemImage: "cpu")
        }
        .groupBoxStyle(.panel)
        .font(.subheadline)
        .animation(.default, value: board.errands)
    }

    private func row(_ errand: Errand) -> some View {
        let mood = Mood(errand.doing)
        return HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: Self.symbol(errand.doing))
                .foregroundStyle(mood?.color ?? .dim)
                .symbolEffect(.pulse, isActive: mood != nil)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(errand.title).lineLimit(2)
                HStack {
                    Text([mood?.words ?? "順番を待っています", errand.who].filter { !$0.isEmpty }.joined(separator: "・"))
                        .lineLimit(1)
                    Spacer()
                    Text(errand.began, style: .timer).monospacedDigit()
                }
                .font(.caption)
                .foregroundStyle(.dim)
            }
        }
        .accessibilityElement(children: .combine)
    }

    private static func symbol(_ work: Doing.Work) -> String {
        switch work {
        case .idle, .listening: "hourglass"
        case .thinking: "brain"
        case .searching: "magnifyingglass"
        case .executing: "gearshape.fill"
        case .generating: "text.bubble"
        }
    }
}

private struct WhoAnswers: View {
    @Environment(Jarvis.self) private var jarvis

    var body: some View {
        let experts = jarvis.board.experts
        Menu {
            Picker("最初に答える AI", selection: Binding(get: { experts.first }, set: { jarvis.prefer($0) })) {
                Text("手元のモデル（\(experts.here)）").tag("local")
                if !experts.services.isEmpty {
                    Text("クラウドの AI（自動で選ぶ）").tag("cloud")
                }
                ForEach(experts.services, id: \.first) { service in
                    Text(service.last ?? "").tag(service.first ?? "")
                }
            }
        } label: {
            HStack {
                Text(name(experts)).lineLimit(1).truncationMode(.middle)
                Spacer()
                Image(systemName: "chevron.up.chevron.down").font(.caption)
            }
        }
        .buttonStyle(.bordered)
        .disabled(jarvis.contact != .there)
        .accessibilityLabel("最初に答える AI: \(name(experts))")
    }

    private func name(_ experts: Experts) -> String {
        switch experts.first {
        case "local": experts.here.isEmpty ? "手元のモデル" : experts.here
        case "cloud": "クラウドの AI"
        default: experts.services.first { $0.first == experts.first }?.last ?? experts.first
        }
    }
}

/// How busy the PC is.
private struct Load: View {
    @Environment(Jarvis.self) private var jarvis
    @State private var showsMore = false

    var body: some View {
        if let computer = jarvis.board.computer {
            GroupBox {
                Button {
                    showsMore = true
                } label: {
                    ViewThatFits(in: .horizontal) {
                        HStack {
                            Dial(name: "CPU", share: computer.cpu / 100)
                            Spacer(minLength: 0)
                            Dial(name: "メモリ", share: computer.memory / computer.memoryTotal)
                            if let gpu = computer.gpu {
                                Spacer(minLength: 0)
                                Dial(name: "GPU", share: gpu.percent / 100)
                                Spacer(minLength: 0)
                                Dial(name: "VRAM", share: gpu.memory / gpu.memoryTotal)
                            }
                        }
                        meters(computer)
                    }
                    .contentShape(.rect)
                }
                .buttonStyle(.plain)
                .accessibilityHint("詳しく表示します")
                .popover(isPresented: $showsMore) {
                    meters(jarvis.board.computer ?? computer)
                        .padding(20)
                        .frame(minWidth: 320)
                        .presentationBackground(.panel)
                }
            } label: {
                Label(jarvis.invitation?.name ?? "パソコン", systemImage: "desktopcomputer")
            }
            .groupBoxStyle(.panel)
            .font(.subheadline)
        }
    }

    private func meters(_ computer: Computer) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Meter(name: "CPU", share: computer.cpu / 100)
            Meter(
                name: "メモリ", share: computer.memory / computer.memoryTotal,
                words: amount(computer.memory, computer.memoryTotal))
            if let gpu = computer.gpu {
                Meter(name: "GPU", share: gpu.percent / 100, words: gpu.temperature.map { "\(Int($0))°C" } ?? "")
                Meter(
                    name: "GPU メモリ", share: gpu.memory / gpu.memoryTotal,
                    words: amount(gpu.memory, gpu.memoryTotal))
                Text(gpu.name).font(.caption).foregroundStyle(.dim)
            }
        }
        .font(.subheadline)
        .foregroundStyle(.bright)
    }

    /// From MiB to GB, the way Windows counts them.
    private func amount(_ used: Double, _ all: Double) -> String {
        let form = FloatingPointFormatStyle<Double>.number.precision(.fractionLength(1))
        return "\((used / 1024).formatted(form)) / \((all / 1024).formatted(form)) GB"
    }
}

extension Double {
    /// The colour of something that is full by this share.
    fileprivate var warning: Color { self > 0.95 ? .trouble : self > 0.85 ? .thought : .glow }
}

private struct Dial: View {
    let name: String
    let share: Double

    var body: some View {
        VStack(spacing: 2) {
            Gauge(value: min(max(share, 0), 1)) {
                Text(name)
            } currentValueLabel: {
                Text("\(Int((share * 100).rounded()))").monospacedDigit()
            }
            .gaugeStyle(.accessoryCircularCapacity)
            .tint(share.warning)
            .animation(.default, value: share)
            Text(name).font(.caption2).foregroundStyle(.dim).accessibilityHidden(true)
        }
    }
}

private struct Meter: View {
    let name: String
    let share: Double
    var words = ""

    var body: some View {
        Gauge(value: min(max(share, 0), 1)) {
            HStack {
                Text(name)
                Spacer()
                if !words.isEmpty { Text(words).font(.caption).foregroundStyle(.dim) }
                Text(share, format: .percent.precision(.fractionLength(0)))
                    .frame(minWidth: 44, alignment: .trailing)
            }
            .monospacedDigit()
        }
        .gaugeStyle(.linearCapacity)
        .tint(share.warning)
        .animation(.default, value: share)
    }
}
