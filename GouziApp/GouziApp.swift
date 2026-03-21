import SwiftUI

@main
struct GouziApp: App {
    @StateObject private var server = ServerProcessManager()
    @StateObject private var store = ConversationStore()
    @StateObject private var chatVM = ChatViewModel()

    @Environment(\.openWindow) private var openWindow

    var body: some Scene {
        // Main window
        WindowGroup(id: "main") {
            ContentView()
                .environmentObject(server)
                .environmentObject(store)
                .environmentObject(chatVM)
                .onAppear {
                    chatVM.bind(store: store)
                    NotificationService.shared.requestPermission()
                }
                .preferredColorScheme(.dark)
        }
        .defaultSize(width: 1000, height: 700)
        .windowStyle(.titleBar)
        .windowToolbarStyle(.unified(showsTitle: false))

        // Menu bar icon — persists when window is closed
        MenuBarExtra("狗子", systemImage: "pawprint.fill") {
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Circle()
                        .fill(server.isRunning ? .green : .red)
                        .frame(width: 8, height: 8)
                    Text(server.isRunning ? "Server 运行中" : "Server 未运行")
                }

                Divider()

                Button("打开狗子") {
                    openWindow(id: "main")
                    NSApplication.shared.activate(ignoringOtherApps: true)
                }
                .keyboardShortcut("o")

                Divider()

                Button("退出") {
                    server.stop()
                    NSApplication.shared.terminate(nil)
                }
                .keyboardShortcut("q")
            }
            .padding(8)
        }
    }
}

// MARK: - App Delegate for window close behavior

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        // Keep running in menu bar when window is closed
        return false
    }
}
