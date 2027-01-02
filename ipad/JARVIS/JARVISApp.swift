import SwiftUI

@main
struct JARVISApp: App {
    @State private var jarvis = Jarvis()
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            Root()
                .environment(jarvis)
                .preferredColorScheme(.dark)
                .tint(.glow)
                .onOpenURL { jarvis.open($0) }
        }
        .onChange(of: phase, initial: true) {
            switch phase {
            case .active: jarvis.comeForward()
            case .background: jarvis.goBack()
            default: break
            }
        }
    }
}
