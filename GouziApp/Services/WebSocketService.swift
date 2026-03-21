import Foundation
import Combine

/// Manages WebSocket connection to the Gouzi server for real-time chat.
final class WebSocketService: ObservableObject {
    @Published var isConnected = false

    private var webSocket: URLSessionWebSocketTask?
    private var session: URLSession?
    private var baseURL: String = ""
    private var reconnectTask: DispatchWorkItem?

    // Callbacks
    var onToken: ((String) -> Void)?
    var onTurnComplete: ((String, [[String: Any]]) -> Void)?
    var onApprovalRequest: ((String, String, String) -> Void)?  // id, summary, details
    var onProactive: ((String) -> Void)?
    var onError: ((String) -> Void)?

    // MARK: - Connection

    func connect(wsURL: String) {
        baseURL = wsURL
        let url = URL(string: "\(wsURL)/ws/chat")!
        session = URLSession(configuration: .default)
        webSocket = session?.webSocketTask(with: url)
        webSocket?.resume()

        DispatchQueue.main.async { self.isConnected = true }
        receiveLoop()
    }

    func disconnect() {
        reconnectTask?.cancel()
        webSocket?.cancel(with: .goingAway, reason: nil)
        webSocket = nil
        DispatchQueue.main.async { self.isConnected = false }
    }

    // MARK: - Send

    func sendMessage(_ text: String) {
        let msg = WsChatMessage(type: "message", text: text)
        send(msg)
    }

    func sendApproval(requestId: String, approved: Bool) {
        let msg = WsApprovalResponse(type: "approval_response", request_id: requestId, approved: approved)
        send(msg)
    }

    func sendCommand(name: String, args: [String: String] = [:]) {
        let msg = WsCommand(type: "command", name: name, args: args)
        send(msg)
    }

    private func send<T: Encodable>(_ value: T) {
        guard let data = try? JSONEncoder().encode(value),
              let str = String(data: data, encoding: .utf8) else { return }
        webSocket?.send(.string(str)) { [weak self] error in
            if let error {
                self?.onError?("Send failed: \(error.localizedDescription)")
            }
        }
    }

    // MARK: - Receive

    private func receiveLoop() {
        webSocket?.receive { [weak self] result in
            guard let self else { return }

            switch result {
            case .success(let message):
                switch message {
                case .string(let text):
                    if let data = text.data(using: .utf8) {
                        self.handleMessage(data)
                    }
                case .data(let data):
                    self.handleMessage(data)
                @unknown default:
                    break
                }
                self.receiveLoop()

            case .failure:
                DispatchQueue.main.async { self.isConnected = false }
                self.scheduleReconnect()
            }
        }
    }

    private func handleMessage(_ data: Data) {
        let msg = ServerMessage.parse(data)

        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            switch msg {
            case .token(let text):
                self.onToken?(text)
            case .turnComplete(let text, let events, _):
                self.onTurnComplete?(text, events)
            case .approvalRequest(let id, let summary, let details):
                self.onApprovalRequest?(id, summary, details)
            case .proactive(let text, _):
                self.onProactive?(text)
            case .error(let message):
                self.onError?(message)
            case .unknown:
                break
            }
        }
    }

    // MARK: - Reconnect

    private func scheduleReconnect() {
        reconnectTask?.cancel()
        let task = DispatchWorkItem { [weak self] in
            guard let self, !self.baseURL.isEmpty else { return }
            self.connect(wsURL: self.baseURL)
        }
        reconnectTask = task
        DispatchQueue.main.asyncAfter(deadline: .now() + 2, execute: task)
    }
}
