import SwiftUI

/// The display, or how to connect it if there is no PC yet.
struct Root: View {
    @Environment(Jarvis.self) private var jarvis
    @AppStorage(Options.staysOn) private var staysOn = true

    var body: some View {
        @Bindable var jarvis = jarvis
        Group {
            if jarvis.invitation == nil {
                Welcome()
            } else {
                Display().ringing()
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(.ground)
        .foregroundStyle(.bright)
        .onChange(of: staysOn && jarvis.contact == .there, initial: true) { _, on in
            UIApplication.shared.isIdleTimerDisabled = on
        }
        .confirmationDialog(
            "「\(jarvis.another?.name ?? "")」につなぎ替えますか？",
            isPresented: Binding(get: { jarvis.another != nil }, set: { if !$0 { jarvis.another = nil } }),
            titleVisibility: .visible, presenting: jarvis.another
        ) { other in
            Button("つなぎ替える") { jarvis.connect(to: other) }
            Button("やめる", role: .cancel) {}
        } message: { _ in
            Text("今は「\(jarvis.invitation?.name ?? "")」につなぐことになっています。自分で QR コードを読み取ったときだけ、つなぎ替えてください。")
        }
        .alert(
            jarvis.problem ?? "",
            isPresented: Binding(get: { jarvis.problem != nil }, set: { if !$0 { jarvis.problem = nil } })
        ) {
            Button("OK") {}
        }
    }
}

/// Everything at a glance. How it is arranged depends on how much room there is.
struct Display: View {
    @State private var isUpright = false

    var body: some View {
        GeometryReader { room in
            if room.size.width < 700 {
                Narrow()
            } else if room.size.width < 1000 || isUpright {
                HStack(spacing: 16) {
                    Cards().frame(width: 290)
                    VStack(spacing: 16) {
                        Centre().frame(height: min(520, room.size.height * 0.46))
                        Talk()
                    }
                }
                .padding(16)
            } else {
                HStack(spacing: 16) {
                    Cards().frame(width: max(290, room.size.width * 0.25))
                    Centre()
                    Talk().frame(width: max(370, room.size.width * 0.34))
                }
                .padding(16)
            }
        }
        // The keyboard takes room away, but it does not turn the iPad. If everything were arranged anew then,
        // it would be gone again before the first letter.
        .background {
            Color.clear
                .onGeometryChange(for: Bool.self) {
                    $0.size.height > $0.size.width
                } action: {
                    isUpright = $0
                }
                .ignoresSafeArea(.keyboard)
        }
    }
}

#if DEBUG
    #Preview("横向き", traits: .landscapeLeft) { Root().environment(Jarvis.sample) }
    #Preview("縦向き") { Root().environment(Jarvis.sample) }
    #Preview("大きな文字", traits: .landscapeLeft) {
        Root().environment(Jarvis.sample).dynamicTypeSize(.accessibility3)
    }
    #Preview("最初の画面") { Root().environment(Jarvis()) }
#endif

/// For a part of the screen, next to another app.
private struct Narrow: View {
    var body: some View {
        TabView {
            Tab("状況", systemImage: "circle.hexagongrid") {
                ScrollView {
                    VStack(spacing: 16) {
                        Centre().frame(height: 520)
                        Cards.all
                    }
                    .padding(16)
                }
                .background(.ground)
            }
            Tab("会話", systemImage: "bubble.left.and.bubble.right") {
                Talk()
                    .padding(16)
                    .background(.ground)
            }
        }
    }
}
