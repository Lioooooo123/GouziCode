import SwiftUI

/// A single chat message bubble.
struct MessageBubble: View {
    let message: ChatMessage
    let isStreaming: Bool

    var body: some View {
        HStack(alignment: .top, spacing: 0) {
            if message.role == .user { Spacer(minLength: 80) }

            VStack(alignment: message.role == .user ? .trailing : .leading, spacing: 6) {
                // Role label
                Text(message.role == .user ? "你" : "狗子")
                    .font(GouziTheme.monoSmall)
                    .foregroundColor(GouziTheme.dimText)

                // Message body
                Text(message.text + (isStreaming ? "▊" : ""))
                    .font(GouziTheme.monoBody)
                    .foregroundColor(GouziTheme.text)
                    .textSelection(.enabled)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .background(
                        message.role == .user ? GouziTheme.userBubble : GouziTheme.assistantBubble
                    )
                    .clipShape(RoundedRectangle(cornerRadius: GouziTheme.bubbleRadius))

                // Tool events
                if !message.toolEvents.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(message.toolEvents) { event in
                            HStack(spacing: 6) {
                                Image(systemName: event.approved ? "checkmark.circle.fill" : "xmark.circle.fill")
                                    .foregroundColor(event.approved ? GouziTheme.green : GouziTheme.red)
                                    .font(.caption)
                                Text(event.name)
                                    .font(GouziTheme.monoSmall)
                                    .foregroundColor(GouziTheme.subtext)
                            }
                        }
                    }
                    .padding(.leading, 4)
                }
            }

            if message.role == .assistant { Spacer(minLength: 80) }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 4)
    }
}
