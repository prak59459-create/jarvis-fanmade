import SwiftUI

/// The settings of the app. Everything else is set on the PC.
struct Options: View {
    static let staysOn = "staysOn"

    @Environment(Jarvis.self) private var jarvis
    @Environment(\.dismiss) private var dismiss
    @AppStorage(staysOn) private var staysOn = true
    @State private var forgets = false

    var body: some View {
        NavigationStack {
            Form {
                Section("つないでいるパソコン") {
                    LabeledContent("名前", value: jarvis.invitation?.name ?? "")
                    LabeledContent("アドレス", value: jarvis.invitation?.addresses.first ?? "")
                    LabeledContent("状態", value: jarvis.contact == .there ? "つながっています" : "つながっていません")
                    Button("このパソコンとつなぐのをやめる", role: .destructive) { forgets = true }
                        .confirmationDialog(
                            "つなぐのをやめますか？", isPresented: $forgets, titleVisibility: .visible
                        ) {
                            Button("やめる", role: .destructive) {
                                dismiss()
                                jarvis.forget()
                            }
                            Button("つないだままにする", role: .cancel) {}
                        } message: {
                            Text("またつなぐには、パソコンに出る QR コードをもう一度読み取ります。")
                        }
                }
                Section {
                    Toggle("画面をつけたままにする", isOn: $staysOn)
                } footer: {
                    Text("JARVIS とつながっている間、iPad は自動でロックしません。充電しながら使ってください。")
                }
                Section("このアプリについて") {
                    LabeledContent(
                        "版", value: Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "")
                    if let link = URL(string: "https://github.com/prak59459-create/jarvis-fanmade") {
                        Link("使い方とプログラム", destination: link)
                    }
                }
            }
            .navigationTitle("設定")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完了") { dismiss() }
                }
            }
        }
    }
}
