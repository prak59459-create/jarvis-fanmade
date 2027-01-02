import SwiftUI

/// How to connect the iPad to the PC.
struct Welcome: View {
    @State private var types = false

    var body: some View {
        ScrollView {
            VStack(spacing: 28) {
                Orb(mood: Mood(words: "", color: .glow, pace: 0.3), voices: Voices())
                    .frame(width: 240, height: 240)
                VStack(spacing: 8) {
                    Text("パソコンの JARVIS とつなぎます").font(.largeTitle.weight(.semibold))
                    Text("iPad とパソコンを、同じ Wi-Fi につないでください。").foregroundStyle(.dim)
                }
                .multilineTextAlignment(.center)
                VStack(alignment: .leading, spacing: 18) {
                    step(1, "パソコンの JARVIS で、メニューの「iPad をつなぐ…」を選びます。")
                    step(2, "iPad の「カメラ」アプリで、パソコンに出た QR コードを写します。")
                    step(3, "「JARVIS」で開くボタンが出たら、押します。")
                }
                .font(.title3)
                .frame(maxWidth: 560, alignment: .leading)
                Button("カメラを使わずに入力する…") { types = true }
                    .buttonStyle(.bordered)
                    .controlSize(.large)
            }
            .padding(32)
            .frame(maxWidth: .infinity)
        }
        .defaultScrollAnchor(.center)
        .scrollBounceBehavior(.basedOnSize)
        .sheet(isPresented: $types) { TypedInvitation() }
    }

    private func step(_ number: Int, _ text: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 14) {
            Image(systemName: "\(number).circle.fill").foregroundStyle(.glow).accessibilityLabel("\(number)")
            Text(text)
        }
        .accessibilityElement(children: .combine)
    }
}

private struct TypedInvitation: View {
    private enum Field {
        case address, code
    }

    @Environment(Jarvis.self) private var jarvis
    @Environment(\.dismiss) private var dismiss
    @State private var address = ""
    @State private var code = ""
    @FocusState private var field: Field?

    var body: some View {
        let invitation = Invitation(address: address, code: code)
        NavigationStack {
            Form {
                Section {
                    TextField("アドレス（例: 192.168.1.5）", text: $address)
                        .keyboardType(.URL)
                        .focused($field, equals: .address)
                        .submitLabel(.next)
                        .onSubmit { field = .code }
                    TextField("コード（英数字 25 文字）", text: $code)
                        .textInputAutocapitalization(.characters)
                        .keyboardType(.asciiCapable)
                        .monospaced()
                        .focused($field, equals: .code)
                        .submitLabel(.done)
                } footer: {
                    Text("パソコンの JARVIS のメニュー「iPad をつなぐ…」に、アドレスとコードが出ています。「-」は入れなくてもかまいません。")
                }
                .autocorrectionDisabled()
                .textInputAutocapitalization(.never)
            }
            .navigationTitle("入力してつなぐ")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("やめる", role: .cancel) { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("つなぐ") {
                        if let invitation { jarvis.connect(to: invitation) }
                        dismiss()
                    }
                    .disabled(invitation == nil)
                }
            }
            .onAppear { field = .address }
        }
        .presentationDetents([.medium, .large])
    }
}
