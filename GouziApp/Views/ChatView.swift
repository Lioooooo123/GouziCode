import SwiftUI

/// Main chat view for a single conversation.
struct ChatView: View {
    let conversation: Conversation

    @EnvironmentObject var store: ConversationStore
    @EnvironmentObject var chatVM: ChatViewModel

    @State private var inputText = ""

    var body: some View {
        VStack(spacing: 0) {
            // Messages
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(conversation.messages) { msg in
                            let isLast = msg.id == conversation.messages.last?.id
                            let streaming = isLast && chatVM.isStreaming && chatVM.activeConversationId == conversation.id
                            MessageBubble(message: msg, isStreaming: streaming)
                                .id(msg.id)
                        }

                        // Streaming message (new assistant message being built)
                        if chatVM.isStreaming,
                           chatVM.activeConversationId == conversation.id,
                           conversation.messages.last?.role != .assistant {
                            MessageBubble(
                                message: ChatMessage(role: .assistant, text: chatVM.streamingText),
                                isStreaming: true
                            )
                            .id("streaming")
                        }
                    }
                    .padding(.vertical, 16)
                }
                .scrollContentBackground(.hidden)
                .background(GouziTheme.background)
                .onChange(of: conversation.messages.count) { _, _ in
                    scrollToBottom(proxy)
                }
                .onChange(of: chatVM.streamingText) { _, _ in
                    scrollToBottom(proxy)
                }
            }

            Divider().background(GouziTheme.overlay)

            // Input
            InputBar(text: $inputText, isWaiting: chatVM.isStreaming) {
                send()
            }
        }
        .background(GouziTheme.background)
        .sheet(isPresented: $chatVM.showApproval) {
            ApprovalSheet(
                requestId: chatVM.approvalRequestId,
                summary: chatVM.approvalSummary,
                details: chatVM.approvalDetails
            ) { approved in
                chatVM.respondToApproval(approved: approved)
            }
        }
    }

    private func send() {
        let text = inputText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        inputText = ""

        // Append user message to conversation
        var conv = conversation
        conv.messages.append(ChatMessage(role: .user, text: text))
        conv.autoTitle()
        store.update(conv)

        // Send via WebSocket
        chatVM.send(text: text, conversationId: conversation.id)
    }

    private func scrollToBottom(_ proxy: ScrollViewProxy) {
        withAnimation(.easeOut(duration: 0.2)) {
            if chatVM.isStreaming {
                proxy.scrollTo("streaming", anchor: .bottom)
            } else if let last = conversation.messages.last {
                proxy.scrollTo(last.id, anchor: .bottom)
            }
        }
    }
}
