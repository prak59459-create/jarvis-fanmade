import SwiftUI

/// The home at a glance: the scenes, how warm it is, and what is on or open. A touch shows the rest.
struct AtHome: View {
    /// What is on or open shows itself with as many signs as there is room for, but not with more than that.
    private static let counts = [6, 4, 3, 2, 1, 0]

    @Environment(Jarvis.self) private var jarvis
    @State private var showsAll = false

    var body: some View {
        if let home = jarvis.board.home, home.status != .none {
            GroupBox {
                switch home.status {
                case .none, .connecting:
                    Text("Home Assistant とつないでいます…").foregroundStyle(.dim)
                case .unreachable:
                    Text("Home Assistant につながりません。つながるまで、パソコンが何度でも試します。").foregroundStyle(.dim)
                case .refused:
                    Text("パソコンの JARVIS の「家電をつなぐ」で、もう一度つないでください。").foregroundStyle(.dim)
                case .online where home.rooms.isEmpty && home.scenes.isEmpty:
                    Text("使う家電を、パソコンの JARVIS の「家電をつなぐ」で選んでください。").foregroundStyle(.dim)
                case .online:
                    VStack(alignment: .leading, spacing: 10) {
                        if !home.scenes.isEmpty { Scenes(scenes: home.scenes) }
                        if !home.rooms.isEmpty { all(home) }
                    }
                }
            } label: {
                if home.status == .online, !home.rooms.isEmpty {
                    HStack {
                        Label("家電", systemImage: "house.fill")
                        Spacer()
                        Image(systemName: "chevron.right").font(.caption).foregroundStyle(.dim)
                    }
                    .contentShape(.rect)
                    .onTapGesture { showsAll = true }
                } else {
                    Label("家電", systemImage: "house.fill")
                }
            }
            .groupBoxStyle(.panel)
            .font(.subheadline)
            .sheet(isPresented: $showsAll) { Things() }
        }
    }

    private func all(_ home: Home) -> some View {
        Button {
            showsAll = true
        } label: {
            VStack(alignment: .leading, spacing: 7) {
                ForEach(home.rooms) { row($0) }
            }
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("rooms")
        .accessibilityHint("家電を操作する画面を開きます")
    }

    private func row(_ room: Home.Room) -> some View {
        let on = room.things.filter { $0.on == true }
        return HStack(spacing: 8) {
            Text(room.name).lineLimit(1).layoutPriority(1)
            if !room.about.isEmpty {
                Text(room.about).font(.caption).monospacedDigit().foregroundStyle(.dim).lineLimit(1)
                    .layoutPriority(1)
            }
            Spacer(minLength: 0)
            ViewThatFits(in: .horizontal) {
                ForEach(Self.counts, id: \.self) { signs(on, most: $0) }
            }
        }
        .frame(minHeight: 22)
        .accessibilityElement()
        .accessibilityLabel(
            ([room.name, room.about] + on.map { "\($0.name) \($0.text)" }).filter { !$0.isEmpty }
                .joined(separator: "、"))
    }

    private func signs(_ things: [Home.Thing], most: Int) -> some View {
        HStack(spacing: 6) {
            ForEach(things.prefix(most)) { thing in
                Image(systemName: thing.symbol).foregroundStyle(thing.color)
            }
            if things.count > most {
                Text("+\(things.count - most)").font(.caption).foregroundStyle(.dim)
            }
        }
    }
}

extension Home.Thing {
    private static let warnings: Set = [
        "lock", "door", "window", "garage", "gate", "leak", "smoke", "gas", "alarm",
    ]

    /// What stands open is worth a second look.
    fileprivate var color: Color {
        guard on == true else { return .dim }
        return Self.warnings.contains(kind) ? .trouble : .thought
    }
}

/// After this time the PC has either done it, or it does not work.
private let patience = Duration.seconds(5)

private struct Scenes: View {
    let scenes: [Home.Scene]

    @Environment(Jarvis.self) private var jarvis

    var body: some View {
        ScrollView(.horizontal) {
            HStack(spacing: 8) {
                ForEach(scenes) { scene in
                    Button(scene.name) { jarvis.touch(Touch(id: scene.id, action: scene.action)) }
                        .buttonStyle(.bordered)
                }
            }
        }
        .scrollIndicators(.never)
        .disabled(jarvis.contact != .there)
    }
}

/// Everything at home, room by room, with what it takes to work it.
struct Things: View {
    @Environment(Jarvis.self) private var jarvis
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        let home = jarvis.board.home
        NavigationStack {
            Group {
                if let home, home.status == .online, jarvis.contact == .there {
                    list(home)
                } else {
                    ContentUnavailableView(
                        "家電につながっていません", systemImage: "house.slash",
                        description: Text("つながると、ここに家電が出ます。"))
                }
            }
            .navigationTitle("家電")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完了") { dismiss() }
                }
            }
        }
        .presentationSizing(.page)
    }

    private func list(_ home: Home) -> some View {
        List {
            if !home.scenes.isEmpty {
                Section("シーン") {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 150))], spacing: 10) {
                        ForEach(home.scenes) { scene in
                            Button {
                                jarvis.touch(Touch(id: scene.id, action: scene.action))
                            } label: {
                                Text(scene.name).lineLimit(1).frame(maxWidth: .infinity)
                            }
                            .buttonStyle(.bordered)
                        }
                    }
                    .padding(.vertical, 4)
                }
            }
            ForEach(home.rooms) { room in
                Section {
                    ForEach(room.things) { ThingRow(thing: $0) }
                } header: {
                    HStack {
                        Text(room.name)
                        if !room.about.isEmpty { Text(room.about).monospacedDigit() }
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .ringing()
    }
}

/// One thing: how it is, and what can be done with it.
private struct ThingRow: View {
    let thing: Home.Thing

    @Environment(Jarvis.self) private var jarvis
    @State private var asks = false
    /// What the user has just switched it to. The news of it takes a moment.
    @State private var switched: Bool?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 12) {
                Image(systemName: thing.symbol)
                    .foregroundStyle(thing.color)
                    .frame(width: 30)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text(thing.name)
                    if !thing.text.isEmpty {
                        Text(thing.text).font(.footnote).monospacedDigit().foregroundStyle(.dim)
                    }
                }
                .accessibilityElement(children: .combine)
                Spacer(minLength: 8)
                what
            }
            if let level = thing.level {
                if level.unit == "°" {
                    Steps(thing: thing, level: level)
                } else {
                    Slide(thing: thing, level: level)
                }
            }
            if let modes = thing.modes { Modes(thing: thing, modes: modes) }
        }
        .padding(.vertical, 4)
        .confirmationDialog("\(thing.name)を開けますか？", isPresented: $asks, titleVisibility: .visible) {
            Button("開ける") { touch(agreed: true) }
            Button("やめる", role: .cancel) {}
        }
        .onChange(of: thing) { switched = nil }
        .task(id: switched) {
            guard switched != nil else { return }
            try? await Task.sleep(for: patience)
            if !Task.isCancelled { switched = nil }
        }
    }

    @ViewBuilder private var what: some View {
        if thing.isSwitch {
            Toggle(
                thing.name,
                isOn: Binding(
                    get: { switched ?? (thing.on == true) },
                    set: {
                        switched = $0
                        touch()
                    })
            )
            .labelsHidden()
        } else if thing.tap != nil {
            Button(thing.verb) { if thing.asks { asks = true } else { touch() } }
                .buttonStyle(.bordered)
                .accessibilityLabel("\(thing.name)を\(thing.verb)")
        }
    }

    private func touch(agreed: Bool = false) {
        guard let tap = thing.tap else { return }
        jarvis.touch(Touch(id: thing.id, action: tap, agreed: agreed))
    }
}

/// For what goes from nothing to everything.
private struct Slide: View {
    let thing: Home.Thing
    let level: Home.Thing.Level

    @Environment(Jarvis.self) private var jarvis
    /// Where the finger is, or was. What comes from the PC meanwhile would pull it away.
    @State private var held: Double?
    @State private var sliding = false

    var body: some View {
        HStack(spacing: 12) {
            Text(level.name).font(.footnote).foregroundStyle(.dim)
            Slider(
                value: Binding(get: { held ?? level.value ?? 0 }, set: { held = $0 }),
                in: level.low...max(level.high, level.low + 1)
            ) {
                Text("\(thing.name)の\(level.name)")
            } onEditingChanged: { editing in
                sliding = editing
                guard !editing, let held else { return }
                jarvis.touch(Touch(id: thing.id, action: level.action, value: .number(held.rounded())))
            }
            Text("\(Int((held ?? level.value ?? 0).rounded()))\(level.unit)")
                .font(.footnote)
                .monospacedDigit()
                .foregroundStyle(.dim)
                .frame(minWidth: 44, alignment: .trailing)
        }
        .onChange(of: level) { if !sliding { held = nil } }
        .task(id: sliding) {
            guard !sliding, held != nil else { return }
            try? await Task.sleep(for: patience)
            if !Task.isCancelled { held = nil }
        }
    }
}

/// For a temperature: a little more, a little less.
private struct Steps: View {
    /// Somebody who wants three degrees more touches it several times.
    private static let settles = Duration.milliseconds(700)

    let thing: Home.Thing
    let level: Home.Thing.Level

    @Environment(Jarvis.self) private var jarvis
    @State private var wanted: Double?

    var body: some View {
        let now = wanted ?? level.value
        Stepper {
            HStack {
                Text(level.name).font(.footnote).foregroundStyle(.dim)
                Spacer()
                Text(now.map { "\($0.formatted(.number.precision(.fractionLength(0...1))))°" } ?? "—").monospacedDigit()
            }
        } onIncrement: {
            step(by: level.step)
        } onDecrement: {
            step(by: -level.step)
        }
        .accessibilityLabel("\(thing.name)の\(level.name)")
        .onChange(of: level) { wanted = nil }
        .task(id: wanted) {
            guard let wanted else { return }
            try? await Task.sleep(for: Self.settles)
            guard !Task.isCancelled else { return }
            jarvis.touch(Touch(id: thing.id, action: level.action, value: .number(wanted)))
            try? await Task.sleep(for: patience)
            if !Task.isCancelled { self.wanted = nil }
        }
    }

    private func step(by way: Double) {
        let now = wanted ?? level.value ?? (level.low + level.high) / 2
        wanted = min(max(now + way, level.low), level.high)
    }
}

private struct Modes: View {
    let thing: Home.Thing
    let modes: Home.Thing.Modes

    @Environment(Jarvis.self) private var jarvis

    var body: some View {
        Picker(
            selection: Binding(
                get: { modes.value },
                set: { jarvis.touch(Touch(id: thing.id, action: modes.action, value: .word($0))) })
        ) {
            // While it is off, it does none of these.
            if !modes.choices.contains(modes.value) { Text("—").tag(modes.value) }
            ForEach(modes.choices, id: \.self) { Text($0) }
        } label: {
            Text("運転").font(.footnote).foregroundStyle(.dim)
        }
        .pickerStyle(.menu)
        .accessibilityLabel("\(thing.name)の運転")
    }
}

#if DEBUG
    #Preview("家電") { Things().environment(Jarvis.sample).preferredColorScheme(.dark) }
    #Preview("家電、大きな文字") {
        Things().environment(Jarvis.sample).preferredColorScheme(.dark).dynamicTypeSize(.accessibility3)
    }
    #Preview("カード") {
        AtHome().padding().frame(width: 300).environment(Jarvis.sample).preferredColorScheme(.dark)
    }
#endif
