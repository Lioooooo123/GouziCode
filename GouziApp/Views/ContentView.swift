import SwiftUI

/// Main window: sidebar (conversation list) + chat area.
struct ContentView: View {
    @EnvironmentObject var store: ConversationStore
    @EnvironmentObject var server: ServerProcessManager
    @EnvironmentObject var chatVM: ChatViewModel

    @State private var selectedId: UUID?
    @State private var showSettings = false

    var body: some View {
        NavigationSplitView {
            SidebarView(selectedId: $selectedId)
        } detail: {
            if let id = selectedId,
               let conv = store.conversations.first(where: { $0.id == id }) {
                ChatView(conversation: conv)
            } else {
                VStack(spacing: 12) {
                    Image(systemName: "bubble.left.and.bubble.right")
                        .font(.system(size: 48))
                        .foregroundColor(GouziTheme.dimText)
                    Text("选择或创建一个对话")
                        .font(GouziTheme.monoBody)
                        .foregroundColor(GouziTheme.subtext)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(GouziTheme.background)
            }
        }
        .navigationSplitViewStyle(.balanced)
        .frame(minWidth: 800, minHeight: 500)
        .background(GouziTheme.background)
        .sheet(isPresented: $showSettings) {
            SettingsView()
        }
        .toolbar {
            ToolbarItem(placement: .automatic) {
                HStack(spacing: 8) {
                    // Server status indicator
                    Circle()
                        .fill(server.isRunning ? GouziTheme.green : GouziTheme.red)
                        .frame(width: 8, height: 8)

                    Button {
                        showSettings = true
                    } label: {
                        Image(systemName: "gear")
                    }
                }
            }
        }
        .onAppear {
            server.start()
        }
        .onChange(of: server.isRunning) { _, running in
            if running {
                chatVM.connectWebSocket(wsURL: server.wsURL)
            }
        }
    }
}
