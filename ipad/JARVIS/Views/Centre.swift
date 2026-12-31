import SwiftUI

/// What JARVIS is doing, and what it can be told at a touch.
struct Centre: View {
    @Environment(Jarvis.self) private var jarvis

    var body: some View {
        let mood = Mood(jarvis)
        ViewThatFits(in: .vertical) {
            content(mood, light: true)
            // The keyboard may leave no room for the light.
            content(mood, light: false)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .animation(.default, value: jarvis.contact)
    }

    private func content(_ mood: Mood, light: Bool) -> some View {
        VStack(spacing: 12) {
            if light {
                Orb(mood: mood, voices: jarvis.board.voices)
                    .frame(maxWidth: 420, minHeight: 170, idealHeight: 170, maxHeight: 420)
                    .contentShape(.circle)
                    .onTapGesture { jarvis.speech == .none ? jarvis.beginSpeech() : jarvis.endSpeech() }
            }
            VStack(spacing: 4) {
                Text(mood.words)
                    .font(.title2.weight(.semibold))
                    .foregroundStyle(mood.color == .rest ? .bright : mood.color)
                    .accessibilityIdentifier("state")
                if case .lost(let trouble) = jarvis.contact {
                    Advice(trouble: trouble)
                } else if !mood.hint.isEmpty {
                    Text(mood.hint).foregroundStyle(.dim)
                }
            }
            .multilineTextAlignment(.center)
            if jarvis.contact == .there {
                Waveform(color: mood.color, voices: jarvis.board.voices, moving: mood.lively)
                Controls()
            }
        }
    }
}

/// What can be done when the PC can't be talked to.
private struct Advice: View {
    let trouble: Trouble

    @Environment(\.openURL) private var open

    var body: some View {
        VStack(spacing: 12) {
            Text(words).foregroundStyle(.dim)
            if trouble == .notAllowed, let settings = URL(string: UIApplication.openSettingsURLString) {
                Button("「設定」を開く") { open(settings) }.buttonStyle(.borderedProminent).foregroundStyle(.ink)
            }
        }
        .frame(maxWidth: 420)
    }

    private var words: String {
        switch trouble {
        case .notAllowed:
            "「ローカルネットワーク」を許可してください。「設定」の「JARVIS」で変えられます。"
        case .wrongCode:
            "コードが変わりました。パソコンの JARVIS のメニュー「iPad をつなぐ…」で、QR コードをもう一度読み取ってください。"
        case .nobodyThere, .gone:
            "パソコンで JARVIS が動いているか、iPad が同じ Wi-Fi につながっているか確かめてください。つながるまで探し続けます。"
        case .full:
            "ほかの iPad が 4 台つながっています。"
        case .otherVersion:
            "パソコンの JARVIS と、このアプリの版が合いません。両方を新しくしてください。"
        }
    }
}

private struct Controls: View {
    @Environment(Jarvis.self) private var jarvis

    var body: some View {
        let state = jarvis.board.state
        VStack(spacing: 12) {
            TalkButton()
            HStack(spacing: 12) {
                Button("黙る", systemImage: "speaker.slash.fill") { jarvis.quiet() }
                    .disabled(!state.talking)
                Button("止める", systemImage: "stop.fill") { jarvis.stop() }
                    .disabled(!state.talking && Mood(state.doing) == nil)
            }
            .buttonStyle(.bordered)
            if let microphone = state.microphone {
                Picker(
                    "パソコンのマイク",
                    selection: Binding(get: { microphone }, set: { jarvis.turnMicrophone($0) })
                ) {
                    Text("オフ").tag(Doing.Microphone.off)
                    Text("待機").tag(Doing.Microphone.standby)
                    Text("会話").tag(Doing.Microphone.open)
                }
                .pickerStyle(.segmented)
                .frame(maxWidth: 300)
                .accessibilityLabel("パソコンのマイク")
            }
        }
        .controlSize(.large)
    }
}

/// Talks for as long as it is held down. After a short touch, until it is touched again.
private struct TalkButton: View {
    /// A touch that is shorter than this only switches.
    private static let short = 0.4

    @Environment(Jarvis.self) private var jarvis
    @State private var pressed: Date?

    var body: some View {
        let going = jarvis.speech != .none
        Label(going ? "送る" : "話す", systemImage: going ? "arrow.up.circle.fill" : "mic.fill")
            .font(.headline)
            .foregroundStyle(.ink)
            .frame(maxWidth: 300, minHeight: 50)
            .background(going ? .trouble : .glow, in: .capsule)
            .opacity(pressed == nil ? 1 : 0.7)
            .contentShape(.capsule)
            .gesture(
                DragGesture(minimumDistance: 0)
                    .onChanged { _ in press() }
                    .onEnded { _ in release() }
            )
            .accessibilityElement()
            .accessibilityLabel(going ? "送る" : "iPad に話す")
            .accessibilityAddTraits(.isButton)
            .accessibilityAction { going ? jarvis.endSpeech() : jarvis.beginSpeech() }
    }

    private func press() {
        guard pressed == nil else { return }
        pressed = .now
        if jarvis.speech == .none {
            jarvis.beginSpeech()
        } else {
            // It was switched on before.
            pressed = .distantPast
        }
    }

    private func release() {
        if let pressed, Date.now.timeIntervalSince(pressed) > Self.short { jarvis.endSpeech() }
        pressed = nil
    }
}
