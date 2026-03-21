import Foundation

// MARK: - WebSocket Client → Server

struct WsChatMessage: Codable {
    let type: String  // "message"
    let text: String
}

struct WsApprovalResponse: Codable {
    let type: String  // "approval_response"
    let request_id: String
    let approved: Bool
}

struct WsCommand: Codable {
    let type: String  // "command"
    let name: String
    let args: [String: String]
}

// MARK: - WebSocket Server → Client

enum ServerMessage {
    case token(text: String)
    case turnComplete(text: String, toolEvents: [[String: Any]], usage: [String: Any]?)
    case approvalRequest(requestId: String, summary: String, details: String)
    case proactive(text: String, source: String)
    case error(message: String)
    case unknown

    static func parse(_ data: Data) -> ServerMessage {
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let type = json["type"] as? String else {
            return .unknown
        }

        switch type {
        case "token":
            return .token(text: json["text"] as? String ?? "")

        case "turn_complete":
            let text = json["text"] as? String ?? ""
            let events = json["tool_events"] as? [[String: Any]] ?? []
            let usage = json["usage"] as? [String: Any]
            return .turnComplete(text: text, toolEvents: events, usage: usage)

        case "approval_request":
            return .approvalRequest(
                requestId: json["request_id"] as? String ?? "",
                summary: json["summary"] as? String ?? "",
                details: json["details"] as? String ?? ""
            )

        case "proactive":
            return .proactive(
                text: json["text"] as? String ?? "",
                source: json["source"] as? String ?? ""
            )

        case "error":
            return .error(message: json["message"] as? String ?? "Unknown error")

        default:
            return .unknown
        }
    }
}

// MARK: - REST Responses

struct HealthResponse: Codable {
    let status: String
}

struct StatusResponse: Codable {
    let message_count: Int
    let model_provider: String
    let model_id: String
    let approx_tokens: Int
}

struct MoodEntry: Codable, Identifiable {
    var id: String { date }
    let date: String
    let score: Double
    let label: String
}

struct MoodResponse: Codable {
    let trend: String
}

struct MoodTrendPoint: Codable, Identifiable {
    var id: String { date }
    let date: String
    let avg_intensity: Double
    let negative_ratio: Double
    let count: Int
}

struct MoodTrendSeriesResponse: Codable {
    let points: [MoodTrendPoint]
}

struct JournalEntry: Codable, Identifiable {
    var id: String { date }
    let date: String
    let preview: String
}

struct JournalListResponse: Codable {
    let entries: String
}

struct JournalDetailResponse: Codable {
    let date: String
    let content: String
}

struct MemoryItem: Codable, Identifiable {
    let id: String
    let category: String
    let content: String
    let importance: Double
}

struct MemoryListResponse: Codable {
    let memories: String
}

struct SoulResponse: Codable {
    let content: String
}

struct ModelInfo: Codable, Identifiable {
    var id: String { "\(provider)/\(model_id)" }
    let display_name: String
    let provider: String
    let model_id: String
    let active: Bool

    var spec: String { display_name }
    var model: String { model_id }
}

struct ModelsResponse: Codable {
    let models: [ModelInfo]
}
