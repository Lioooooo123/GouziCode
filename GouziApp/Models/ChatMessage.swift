import Foundation

/// A single message in a conversation.
struct ChatMessage: Identifiable, Codable, Equatable {
    let id: UUID
    let role: Role
    var text: String
    let timestamp: Date
    var toolEvents: [ToolEvent]

    enum Role: String, Codable {
        case user
        case assistant
    }

    init(role: Role, text: String, toolEvents: [ToolEvent] = []) {
        self.id = UUID()
        self.role = role
        self.text = text
        self.timestamp = Date()
        self.toolEvents = toolEvents
    }
}

/// A tool invocation event (for display in the chat).
struct ToolEvent: Codable, Equatable, Identifiable {
    var id: String { name + String(describing: timestamp) }
    let name: String
    let input: String
    let output: String
    let approved: Bool
    let timestamp: Date

    init(name: String, input: String = "", output: String = "", approved: Bool = true) {
        self.name = name
        self.input = input
        self.output = output
        self.approved = approved
        self.timestamp = Date()
    }
}
