import Foundation
import Combine

/// Central view model connecting WebSocket events to conversation state.
final class ChatViewModel: ObservableObject {
    // Streaming state
    @Published var isStreaming = false
    @Published var streamingText = ""
    @Published var activeConversationId: UUID?

    // Approval state
    @Published var showApproval = false
    @Published var approvalRequestId = ""
    @Published var approvalSummary = ""
    @Published var approvalDetails = ""

    let ws = WebSocketService()
    private var store: ConversationStore?

    func bind(store: ConversationStore) {
        self.store = store
        setupCallbacks()
    }

    // MARK: - WebSocket

    func connectWebSocket(wsURL: String) {
        ws.connect(wsURL: wsURL)
    }

    // MARK: - Send

    func send(text: String, conversationId: UUID) {
        activeConversationId = conversationId
        streamingText = ""
        isStreaming = true
        ws.sendMessage(text)
    }

    // MARK: - Approval

    func respondToApproval(approved: Bool) {
        ws.sendApproval(requestId: approvalRequestId, approved: approved)
        showApproval = false
    }

    // MARK: - Callbacks

    private func setupCallbacks() {
        ws.onToken = { [weak self] text in
            guard let self else { return }
            self.streamingText += text
            // Live-update the conversation's last assistant message
            self.updateStreamingMessage()
        }

        ws.onTurnComplete = { [weak self] text, events in
            guard let self, let store = self.store, let convId = self.activeConversationId else { return }

            // Parse tool events
            let toolEvents = events.compactMap { dict -> ToolEvent? in
                guard let name = dict["name"] as? String else { return nil }
                return ToolEvent(
                    name: name,
                    input: dict["input"] as? String ?? "",
                    output: dict["output"] as? String ?? "",
                    approved: dict["approved"] as? Bool ?? true
                )
            }

            // Finalize assistant message
            if let idx = store.conversations.firstIndex(where: { $0.id == convId }) {
                var conv = store.conversations[idx]
                // Replace streaming message or append final
                if let lastIdx = conv.messages.lastIndex(where: { $0.role == .assistant }),
                   lastIdx == conv.messages.count - 1 {
                    conv.messages[lastIdx].text = text
                    conv.messages[lastIdx].toolEvents = toolEvents
                } else {
                    conv.messages.append(ChatMessage(role: .assistant, text: text, toolEvents: toolEvents))
                }
                store.update(conv)
            }

            self.isStreaming = false
            self.streamingText = ""
            self.activeConversationId = nil
        }

        ws.onApprovalRequest = { [weak self] id, summary, details in
            guard let self else { return }
            self.approvalRequestId = id
            self.approvalSummary = summary
            self.approvalDetails = details
            self.showApproval = true
        }

        ws.onProactive = { [weak self] text in
            // Deliver as notification if not in active chat
            NotificationService.shared.sendNotification(body: text)

            // Also append to latest conversation
            guard let self, let store = self.store else { return }
            if var conv = store.conversations.first {
                conv.messages.append(ChatMessage(role: .assistant, text: "[\u{1F43E} 主动关怀] \(text)"))
                store.update(conv)
            }
        }

        ws.onError = { [weak self] message in
            print("WebSocket error: \(message)")
            self?.isStreaming = false
        }
    }

    /// Update the in-progress assistant message with streaming text.
    private func updateStreamingMessage() {
        guard let store, let convId = activeConversationId else { return }
        guard let idx = store.conversations.firstIndex(where: { $0.id == convId }) else { return }

        var conv = store.conversations[idx]
        if let lastIdx = conv.messages.lastIndex(where: { $0.role == .assistant }),
           lastIdx == conv.messages.count - 1 {
            conv.messages[lastIdx].text = streamingText
        } else {
            conv.messages.append(ChatMessage(role: .assistant, text: streamingText))
        }
        store.update(conv)
    }
}
