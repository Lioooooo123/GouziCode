import SwiftUI

/// Chat input bar with text field and send button.
struct InputBar: View {
    @Binding var text: String
    let isWaiting: Bool
    let onSend: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            TextField("说点什么...", text: $text, axis: .vertical)
                .textFieldStyle(.plain)
                .font(GouziTheme.monoBody)
                .foregroundColor(GouziTheme.text)
                .lineLimit(1...6)
                .padding(.horizontal, 14)
                .padding(.vertical, 10)
                .background(GouziTheme.surface)
                .clipShape(RoundedRectangle(cornerRadius: GouziTheme.bubbleRadius))
                .onSubmit {
                    if !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !isWaiting {
                        onSend()
                    }
                }

            Button(action: onSend) {
                Image(systemName: isWaiting ? "stop.circle.fill" : "arrow.up.circle.fill")
                    .font(.title2)
                    .foregroundColor(
                        text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !isWaiting
                            ? GouziTheme.dimText
                            : GouziTheme.accent
                    )
            }
            .buttonStyle(.borderless)
            .disabled(text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !isWaiting)
            .keyboardShortcut(.return, modifiers: .command)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .background(GouziTheme.background)
    }
}
