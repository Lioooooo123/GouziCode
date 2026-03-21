import SwiftUI

/// Settings panel for server configuration and model selection.
struct SettingsView: View {
    @EnvironmentObject var server: ServerProcessManager
    @Environment(\.dismiss) private var dismiss

    @State private var projectPath: String = ""
    @State private var models: [ModelInfo] = []
    @State private var moodPoints: [MoodTrendPoint] = []
    @State private var loadingModels = false

    var body: some View {
        VStack(spacing: 0) {
            // Header
            HStack {
                Text("设置")
                    .font(GouziTheme.titleFont)
                    .foregroundColor(GouziTheme.text)
                Spacer()
                Button("完成") { dismiss() }
                    .keyboardShortcut(.escape)
                    .foregroundColor(GouziTheme.accent)
            }
            .padding()

            Divider().background(GouziTheme.overlay)

            Form {
                // Server section
                Section {
                    HStack {
                        TextField("Gouzi 项目路径", text: $projectPath)
                            .textFieldStyle(.roundedBorder)
                        Button("选择...") { pickFolder() }
                    }

                    HStack {
                        Circle()
                            .fill(server.isRunning ? GouziTheme.green : GouziTheme.red)
                            .frame(width: 8, height: 8)
                        Text(server.isRunning ? "Server 运行中" : "Server 未运行")
                            .font(GouziTheme.monoSmall)
                            .foregroundColor(GouziTheme.subtext)
                        Spacer()
                        if server.isRunning {
                            Button("重启") {
                                server.stop()
                                DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
                                    server.start()
                                }
                            }
                            .foregroundColor(GouziTheme.yellow)
                        } else {
                            Button("启动") { server.start() }
                                .foregroundColor(GouziTheme.green)
                        }
                    }

                    if let err = server.lastError {
                        Text(err)
                            .font(GouziTheme.monoSmall)
                            .foregroundColor(GouziTheme.red)
                            .lineLimit(3)
                    }
                } header: {
                    Text("Server")
                }

                // Models section
                Section {
                    if loadingModels {
                        ProgressView()
                    } else if models.isEmpty {
                        Text("Server 未连接")
                            .foregroundColor(GouziTheme.dimText)
                    } else {
                        ForEach(models) { model in
                            HStack {
                                VStack(alignment: .leading) {
                                    Text(model.spec)
                                        .font(GouziTheme.monoBody)
                                        .foregroundColor(GouziTheme.text)
                                    Text("\(model.provider) / \(model.model)")
                                        .font(GouziTheme.monoSmall)
                                        .foregroundColor(GouziTheme.dimText)
                                }
                                Spacer()
                                if model.active {
                                    Image(systemName: "checkmark.circle.fill")
                                        .foregroundColor(GouziTheme.green)
                                }
                            }
                        }
                    }
                } header: {
                    Text("模型")
                }

                Section {
                    MoodTrendView(points: moodPoints)
                } header: {
                    Text("情绪可视化")
                }
            }
            .formStyle(.grouped)
            .scrollContentBackground(.hidden)
        }
        .frame(width: 500, height: 400)
        .background(GouziTheme.background)
        .onAppear {
            projectPath = server.projectPath
            loadModels()
            loadMoodSeries()
        }
        .onChange(of: projectPath) { _, newValue in
            server.projectPath = newValue
        }
    }

    private func pickFolder() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.message = "选择包含 agent/ 目录的 Gouzi 项目文件夹"
        if panel.runModal() == .OK, let url = panel.url {
            projectPath = url.path
        }
    }

    private func loadModels() {
        guard server.isRunning else { return }
        loadingModels = true
        Task {
            do {
                let api = APIService(baseURL: server.baseURL)
                let resp = try await api.models()
                await MainActor.run {
                    models = resp.models
                    loadingModels = false
                }
            } catch {
                await MainActor.run { loadingModels = false }
            }
        }
    }

    private func loadMoodSeries() {
        guard server.isRunning else { return }
        Task {
            do {
                let api = APIService(baseURL: server.baseURL)
                let resp = try await api.moodEntries(days: 30)
                await MainActor.run { moodPoints = resp.points }
            } catch {
                await MainActor.run { moodPoints = [] }
            }
        }
    }
}
