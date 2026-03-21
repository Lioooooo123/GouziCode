import SwiftUI

/// Conversation list sidebar.
struct SidebarView: View {
    @EnvironmentObject var store: ConversationStore
    @Binding var selectedId: UUID?

    var body: some View {
        List(selection: $selectedId) {
            ForEach(store.conversations) { conv in
                VStack(alignment: .leading, spacing: 4) {
                    Text(conv.title)
                        .font(.system(.body, design: .monospaced))
                        .foregroundColor(GouziTheme.text)
                        .lineLimit(1)

                    Text(conv.updatedAt, style: .relative)
                        .font(GouziTheme.monoSmall)
                        .foregroundColor(GouziTheme.dimText)
                }
                .padding(.vertical, 4)
                .tag(conv.id)
                .contextMenu {
                    Button(role: .destructive) {
                        store.delete(conv)
                        if selectedId == conv.id {
                            selectedId = nil
                        }
                    } label: {
                        Label("删除对话", systemImage: "trash")
                    }
                }
            }
        }
        .listStyle(.sidebar)
        .scrollContentBackground(.hidden)
        .background(GouziTheme.background)
        .safeAreaInset(edge: .bottom) {
            Button {
                let conv = store.create()
                selectedId = conv.id
            } label: {
                Label("新对话", systemImage: "plus.bubble")
                    .font(.system(.body, design: .monospaced))
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 8)
            }
            .buttonStyle(.borderless)
            .foregroundColor(GouziTheme.accent)
            .padding(.horizontal)
            .padding(.bottom, 8)
        }
        .frame(minWidth: 200)
    }
}
