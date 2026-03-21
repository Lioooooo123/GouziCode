import Foundation

/// REST API client for Gouzi server data queries.
final class APIService {
    private let baseURL: String

    init(baseURL: String = "http://127.0.0.1:9741") {
        self.baseURL = baseURL
    }

    // MARK: - Generic

    private func get<T: Decodable>(_ path: String) async throws -> T {
        let url = URL(string: "\(baseURL)\(path)")!
        let (data, response) = try await URLSession.shared.data(from: url)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200 else {
            throw APIError.badStatus((response as? HTTPURLResponse)?.statusCode ?? 0)
        }
        return try JSONDecoder().decode(T.self, from: data)
    }

    private func post<B: Encodable, R: Decodable>(_ path: String, body: B) async throws -> R {
        let url = URL(string: "\(baseURL)\(path)")!
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(body)

        let (data, response) = try await URLSession.shared.data(for: request)
        guard let http = response as? HTTPURLResponse, 200..<300 ~= http.statusCode else {
            throw APIError.badStatus((response as? HTTPURLResponse)?.statusCode ?? 0)
        }
        return try JSONDecoder().decode(R.self, from: data)
    }

    // MARK: - Endpoints

    func health() async throws -> HealthResponse {
        try await get("/api/health")
    }

    func status() async throws -> StatusResponse {
        try await get("/api/status")
    }

    func mood(days: Int = 7) async throws -> MoodResponse {
        try await get("/api/mood?days=\(days)")
    }

    func moodEntries(days: Int = 30) async throws -> MoodTrendSeriesResponse {
        try await get("/api/mood/entries?days=\(days)")
    }

    func journalList(days: Int = 7) async throws -> JournalListResponse {
        try await get("/api/journal?days=\(days)")
    }

    func journalDetail(date: String) async throws -> JournalDetailResponse {
        try await get("/api/journal/\(date)")
    }

    func memories(category: String? = nil) async throws -> MemoryListResponse {
        let path = category.map { "/api/memory?category=\($0)" } ?? "/api/memory"
        return try await get(path)
    }

    func soul() async throws -> SoulResponse {
        try await get("/api/soul")
    }

    func models() async throws -> ModelsResponse {
        try await get("/api/models")
    }

    struct SwitchModelBody: Codable { let spec: String }
    struct SwitchResult: Codable { let ok: Bool; let model: String? }

    func switchModel(spec: String) async throws -> String {
        let result: SwitchResult = try await post("/api/model", body: SwitchModelBody(spec: spec))
        return result.model ?? spec
    }

    // MARK: - Errors

    enum APIError: LocalizedError {
        case badStatus(Int)
        var errorDescription: String? {
            switch self {
            case .badStatus(let code): return "Server returned status \(code)"
            }
        }
    }
}
