import SwiftUI

/// Tool approval dialog.
struct ApprovalSheet: View {
    let requestId: String
    let summary: String
    let details: String
    let onDecision: (Bool) -> Void

    var body: some View {
        VStack(spacing: 16) {
            // Header
            HStack {
                Image(systemName: "shield.lefthalf.filled")
                    .font(.title2)
                    .foregroundColor(GouziTheme.yellow)
                Text("工具请求授权")
                    .font(GouziTheme.titleFont)
                    .foregroundColor(GouziTheme.text)
            }

            Divider()
                .background(GouziTheme.overlay)

            // Summary
            VStack(alignment: .leading, spacing: 8) {
                Text(summary)
                    .font(.system(.body, design: .monospaced).bold())
                    .foregroundColor(GouziTheme.text)

                if !details.isEmpty {
                    ScrollView {
                        Text(details)
                            .font(GouziTheme.monoSmall)
                            .foregroundColor(GouziTheme.subtext)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .frame(maxHeight: 200)
                    .padding(10)
                    .background(GouziTheme.surface)
                    .clipShape(RoundedRectangle(cornerRadius: GouziTheme.cardRadius))
                }
            }

            Divider()
                .background(GouziTheme.overlay)

            // Buttons
            HStack(spacing: 16) {
                Button("拒绝") { onDecision(false) }
                    .keyboardShortcut(.escape)
                    .foregroundColor(GouziTheme.red)

                Button("允许") { onDecision(true) }
                    .keyboardShortcut(.return)
                    .foregroundColor(GouziTheme.green)
                    .buttonStyle(.borderedProminent)
                    .tint(GouziTheme.green.opacity(0.2))
            }
        }
        .padding(24)
        .frame(width: 440)
        .background(GouziTheme.background)
    }
}
