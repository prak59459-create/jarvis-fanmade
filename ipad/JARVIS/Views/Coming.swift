import SwiftUI

/// What JARVIS is to do next. A touch shows all of it.
struct Coming: View {
    private static let most = 4

    @Environment(Jarvis.self) private var jarvis
    @State private var showsAll = false

    var body: some View {
        let rules = jarvis.board.rules.filter(\.active)
        let next = rules.filter { $0.due != nil }.prefix(Self.most)
        GroupBox {
            Button {
                showsAll = true
            } label: {
                VStack(alignment: .leading, spacing: 8) {
                    if rules.isEmpty { Text("予約はありません").foregroundStyle(.dim) }
                    ForEach(next) { row($0) }
                    if rules.count > next.count {
                        Text("\(next.isEmpty ? "" : "ほか ")\(rules.count - next.count) 件")
                            .font(.caption)
                            .foregroundStyle(.dim)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(.rect)
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("coming")
            .accessibilityHint("予約を足したり消したりする画面を開きます")
        } label: {
            HStack {
                Label("予約", systemImage: "alarm")
                Spacer()
                Image(systemName: "chevron.right").font(.caption).foregroundStyle(.dim)
            }
            .contentShape(.rect)
            .onTapGesture { showsAll = true }
        }
        .groupBoxStyle(.panel)
        .font(.subheadline)
        .animation(.default, value: rules)
        .sheet(isPresented: $showsAll) { Planned() }
    }

    private func row(_ rule: Rule) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Clock(rule: rule)
                .foregroundStyle(rule.kind == .timer ? .glow : .dim)
                .frame(minWidth: 44, alignment: .leading)
            Image(systemName: rule.kind.symbol).font(.caption).foregroundStyle(.dim).accessibilityHidden(true)
            Text(rule.what).lineLimit(2)
            Spacer(minLength: 0)
            TimelineView(.everyMinute) { now in
                if let day = rule.day(from: now.date.addingTimeInterval(jarvis.board.ahead)) {
                    Text(day).font(.caption).foregroundStyle(.dim)
                }
            }
        }
        .accessibilityElement(children: .combine)
    }
}

/// The time of day when it comes. A timer says how long it still takes.
private struct Clock: View {
    let rule: Rule

    @Environment(Jarvis.self) private var jarvis

    var body: some View {
        if let due = rule.due {
            Group {
                if rule.kind == .timer {
                    // The clocks of the two may differ.
                    Text(
                        timerInterval: .now...max(.now, due.addingTimeInterval(-jarvis.board.ahead)), countsDown: true)
                } else {
                    Text(due, format: .dateTime.hour().minute())
                }
            }
            .monospacedDigit()
            .fixedSize()
        }
    }
}

/// All that is to be done later, with a place to add more, and whether JARVIS speaks by itself.
struct Planned: View {
    @Environment(Jarvis.self) private var jarvis
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Group {
                if jarvis.contact == .there {
                    list
                } else {
                    ContentUnavailableView(
                        "パソコンにつながっていません", systemImage: "desktopcomputer.trianglebadge.exclamationmark",
                        description: Text("つながると、ここに予約が出ます。"))
                }
            }
            .navigationTitle("予約")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完了") { dismiss() }
                }
            }
        }
        .presentationSizing(.page)
    }

    private var list: some View {
        let rules = jarvis.board.rules
        return List {
            Add()
            group("これから", rules.filter { $0.active && $0.due != nil })
            group("そうなったら", rules.filter { $0.active && $0.due == nil })
            group("止めているもの", rules.filter { !$0.active })
            if let suggest = jarvis.board.suggest { Speaks(suggest: suggest) }
        }
        .listStyle(.insetGrouped)
        .animation(.default, value: rules)
        .ringing()
    }

    @ViewBuilder private func group(_ name: String, _ rules: [Rule]) -> some View {
        if !rules.isEmpty {
            Section(name) {
                ForEach(rules) { RuleRow(rule: $0) }
            }
        }
    }
}

/// Where something new is written, or a timer begun at a touch.
private struct Add: View {
    private static let minutes = [1, 3, 5, 10, 15, 30]

    @Environment(Jarvis.self) private var jarvis
    @State private var text = ""
    /// The newest entry of the conversation when it was sent: the answer comes after it.
    @State private var sent: Int?

    var body: some View {
        Section {
            HStack {
                TextField("例: 平日の7時に起こして", text: $text)
                    .submitLabel(.done)
                    .onSubmit(send)
                Button("予約する", action: send)
                    .buttonStyle(.borderless)
                    .disabled(text.allSatisfy(\.isWhitespace))
            }
            // Otherwise the line below begins at the button, whose text is the first.
            .alignmentGuide(.listRowSeparatorLeading) { $0[.leading] }
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 84))], spacing: 10) {
                ForEach(Self.minutes, id: \.self) { minutes in
                    Button {
                        wish("\(minutes)分タイマー")
                    } label: {
                        Text("\(minutes)分").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.bordered)
                    .accessibilityLabel("\(minutes)分のタイマーを始める")
                }
            }
            .padding(.vertical, 4)
        } footer: {
            if let answer {
                Text(answer.parts.map(\.text).joined())
                    .foregroundStyle(answer.kind == .problem ? .thought : .dim)
            } else {
                Text("予約を消すには、行を左にスワイプします。")
            }
        }
    }

    private var answer: Entry? {
        guard let sent else { return nil }
        return jarvis.board.entries.first { $0.id > sent && [.aside, .problem].contains($0.kind) }
    }

    private func send() {
        let wanted = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !wanted.isEmpty else { return }
        wish(wanted)
        text = ""
    }

    private func wish(_ what: String) {
        sent = jarvis.board.entries.last?.id ?? 0
        jarvis.plan(what)
    }
}

private struct RuleRow: View {
    let rule: Rule

    @Environment(Jarvis.self) private var jarvis
    /// What the user has just switched it to. The news of it takes a moment.
    @State private var switched: Bool?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 12) {
                Image(systemName: rule.kind.symbol)
                    .foregroundStyle(rule.active ? .glow : .dim)
                    .frame(width: 30)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text(rule.what).foregroundStyle(rule.active ? .primary : .secondary)
                    if !rule.when.isEmpty {
                        Text(rule.when).font(.footnote).foregroundStyle(.dim)
                    }
                }
                .accessibilityElement(children: .combine)
                Spacer(minLength: 8)
                if rule.due != nil { time }
                if rule.pauses { use }
            }
            if rule.kind == .timer, let due = rule.due {
                let end = due.addingTimeInterval(-jarvis.board.ahead)
                ProgressView(timerInterval: end.addingTimeInterval(-max(rule.length, 1))...end, countsDown: true) {
                } currentValueLabel: {
                }
                .tint(.glow)
                .accessibilityHidden(true)
            }
        }
        .padding(.vertical, 4)
        .swipeActions {
            // It is gone as soon as the PC says so, and not before.
            Button("消す", systemImage: "trash") { jarvis.drop(rule) }.tint(.red)
        }
        .contextMenu {
            Button("消す", systemImage: "trash", role: .destructive) { jarvis.drop(rule) }
        }
        .onChange(of: rule) { switched = nil }
        .task(id: switched) {
            guard switched != nil else { return }
            try? await Task.sleep(for: .seconds(5))
            if !Task.isCancelled { switched = nil }
        }
    }

    private var time: some View {
        VStack(alignment: .trailing, spacing: 2) {
            Clock(rule: rule).foregroundStyle(rule.kind == .timer ? .glow : .bright)
            if rule.kind != .timer {
                TimelineView(.everyMinute) { now in
                    let now = now.date.addingTimeInterval(jarvis.board.ahead)
                    Text(rule.day(from: now) ?? rule.left(from: now)).font(.footnote).foregroundStyle(.dim)
                }
            }
        }
        .accessibilityElement(children: .combine)
    }

    private var use: some View {
        Toggle(
            "\(rule.what)を使う",
            isOn: Binding(
                get: { switched ?? rule.active },
                set: {
                    switched = $0
                    jarvis.pause(rule, !$0)
                })
        )
        .labelsHidden()
    }
}

/// Whether JARVIS speaks without having been asked, and what it is not to speak of.
private struct Speaks: View {
    let suggest: Suggest

    @Environment(Jarvis.self) private var jarvis

    var body: some View {
        Section {
            Toggle(
                "JARVIS から話しかけてよい",
                isOn: Binding(get: { !suggest.quiet }, set: { jarvis.hush(!$0) }))
            ForEach(suggest.refused) { refused in
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("もう知らせないこと").font(.footnote).foregroundStyle(.dim)
                        Text(refused.text)
                    }
                    .accessibilityElement(children: .combine)
                    Spacer(minLength: 8)
                    Button("また知らせる") { jarvis.allow(refused) }
                        .buttonStyle(.bordered)
                        .accessibilityLabel("「\(refused.text)」を、また知らせる")
                }
            }
        } header: {
            Text("自分から話しかけること")
        } footer: {
            Text(words)
        }
    }

    private var words: String {
        guard suggest.quiet else {
            return "気づいたことがあれば話しかけます。話題と時間は、パソコンの設定の「記憶と提案」で選べます。"
        }
        guard let until = suggest.until else { return "自分からは話しかけません。" }
        let form = Date.FormatStyle.dateTime.month().day().hour().minute()
        return "\(until.formatted(form)) まで、自分からは話しかけません。"
    }
}

/// What rings on the PC stands above everything for as long as it does.
private struct Ringing: ViewModifier {
    @Environment(Jarvis.self) private var jarvis

    func body(content: Content) -> some View {
        let rings = jarvis.contact == .there ? jarvis.board.rings : Rings()
        content
            .safeAreaInset(edge: .top, spacing: 0) {
                if !rings.tone.isEmpty {
                    Banner(rings: rings)
                        .padding([.horizontal, .top], 16)
                        .transition(.move(edge: .top).combined(with: .opacity))
                }
            }
            .animation(.default, value: rings)
    }
}

extension View {
    func ringing() -> some View { modifier(Ringing()) }
}

private struct Banner: View {
    let rings: Rings

    @Environment(Jarvis.self) private var jarvis

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 20) {
                words
                Spacer(minLength: 0)
                buttons
            }
            VStack(alignment: .leading, spacing: 12) {
                words
                buttons
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.panel, in: .rect(cornerRadius: 14))
        .overlay { RoundedRectangle(cornerRadius: 14).strokeBorder(.thought, lineWidth: 2) }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("rings")
    }

    private var words: some View {
        Label {
            Text(rings.text)
        } icon: {
            Image(systemName: rings.isNote ? "bell" : "bell.and.waves.left.and.right")
                .foregroundStyle(.thought)
                .symbolEffect(.pulse, isActive: !rings.isNote)
        }
        .font(.title3.weight(.semibold))
    }

    private var buttons: some View {
        HStack(spacing: 12) {
            if rings.later > 0 {
                Button(rings.laterName) { jarvis.putOff(rings.later) }.buttonStyle(.bordered)
            }
            Button(rings.isNote ? "わかった" : "止める") { jarvis.quiet() }
                .buttonStyle(.borderedProminent)
                .foregroundStyle(.ink)
        }
        .controlSize(.large)
    }
}

#if DEBUG
    #Preview("予約") { Planned().environment(Jarvis.sample).preferredColorScheme(.dark) }
    #Preview("予約、大きな文字") {
        Planned().environment(Jarvis.sample).preferredColorScheme(.dark).dynamicTypeSize(.accessibility3)
    }
    #Preview("カード") {
        Coming().padding().frame(width: 300).environment(Jarvis.sample).preferredColorScheme(.dark)
    }
    #Preview("鳴っている", traits: .landscapeLeft) {
        Root().environment(Jarvis.ringing).preferredColorScheme(.dark).tint(.glow)
    }
#endif
