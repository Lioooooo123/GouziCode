import Foundation
import Combine

/// Manages the Python Gouzi server as a child process.
final class ServerProcessManager: ObservableObject {
    @Published var isRunning = false
    @Published var lastError: String?

    private var process: Process?
    private var healthTimer: Timer?

    let host: String
    let port: Int
    var baseURL: String { "http://\(host):\(port)" }
    var wsURL: String   { "ws://\(host):\(port)" }

    /// Path to the Gouzi project directory (contains .venv and agent/).
    var projectPath: String {
        get { UserDefaults.standard.string(forKey: "gouziProjectPath") ?? "" }
        set { UserDefaults.standard.set(newValue, forKey: "gouziProjectPath") }
    }

    init(host: String = "127.0.0.1", port: Int = 9741) {
        self.host = host
        self.port = port
    }

    // MARK: - Lifecycle

    func start() {
        guard !isRunning else { return }
        guard !projectPath.isEmpty else {
            lastError = "请先在设置中指定 Gouzi 项目路径"
            return
        }

        let proj = projectPath
        let venvPython = "\(proj)/.venv/bin/python"
        let systemPython = "/usr/bin/python3"

        let pythonPath = FileManager.default.fileExists(atPath: venvPython) ? venvPython : systemPython

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: pythonPath)
        proc.arguments = ["-m", "agent", "--server", "--host", host, "--port", String(port), "--workdir", proj]
        proc.currentDirectoryURL = URL(fileURLWithPath: proj)

        // Inherit environment + ensure project is in PYTHONPATH
        var env = ProcessInfo.processInfo.environment
        env["PYTHONPATH"] = proj
        proc.environment = env

        // Capture stderr for diagnostics
        let errPipe = Pipe()
        proc.standardError = errPipe

        proc.terminationHandler = { [weak self] p in
            DispatchQueue.main.async {
                self?.isRunning = false
                if p.terminationStatus != 0 {
                    let data = errPipe.fileHandleForReading.readDataToEndOfFile()
                    self?.lastError = String(data: data, encoding: .utf8) ?? "Server exited with code \(p.terminationStatus)"
                }
            }
        }

        do {
            try proc.run()
            process = proc
            pollHealth()
        } catch {
            lastError = "启动 Server 失败: \(error.localizedDescription)"
        }
    }

    func stop() {
        healthTimer?.invalidate()
        healthTimer = nil
        process?.terminate()
        process = nil
        isRunning = false
    }

    // MARK: - Health Polling

    private func pollHealth(attempts: Int = 30) {
        var remaining = attempts
        healthTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] timer in
            guard let self else { timer.invalidate(); return }
            remaining -= 1

            let url = URL(string: "\(self.baseURL)/api/health")!
            URLSession.shared.dataTask(with: url) { data, response, _ in
                if let http = response as? HTTPURLResponse, http.statusCode == 200 {
                    DispatchQueue.main.async {
                        timer.invalidate()
                        self.healthTimer = nil
                        self.isRunning = true
                        self.lastError = nil
                    }
                } else if remaining <= 0 {
                    DispatchQueue.main.async {
                        timer.invalidate()
                        self.healthTimer = nil
                        self.lastError = "Server 启动超时 (15s)"
                    }
                }
            }.resume()
        }
    }

    deinit {
        stop()
    }
}
