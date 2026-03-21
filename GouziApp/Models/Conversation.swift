import Foundation

/// A single conversation (like a ChatGPT "chat").
struct Conversation: Identifiable, Codable {
    let id: UUID
    var title: String
    var messages: [ChatMessage]
    let createdAt: Date
    var updatedAt: Date

    init(title: String = "新对话") {
        self.id = UUID()
        self.title = title
        self.messages = []
        self.createdAt = Date()
        self.updatedAt = Date()
    }

    /// Auto-generate title from first user message.
    mutating func autoTitle() {
        guard title == "新对话",
              let first = messages.first(where: { $0.role == .user }) else { return }
        let preview = first.text.prefix(30)
        title = preview.count < first.text.count ? "\(preview)..." : String(preview)
    }
}
