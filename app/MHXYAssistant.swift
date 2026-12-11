import SwiftUI
import AppKit
import Foundation

// MARK: - Task Runner ViewModel

enum RunState: Equatable {
    case idle
    case running(String)
    case succeeded(String)
    case needsHelp(String)
    case stopped(String)
    case failed(String, Int32)

    var isRunning: Bool {
        if case .running = self { return true }
        return false
    }
}

enum ShovelMode: String, CaseIterable, Identifiable {
    case all = "all"
    case dig = "dig"
    case sell = "sell"

    var id: String { rawValue }
    var label: String {
        switch self {
        case .all: return "挖 + 卖"
        case .dig: return "仅挖铲子"
        case .sell: return "仅卖古董"
        }
    }
}

@MainActor
final class ScriptRunner: ObservableObject {
    @Published var state: RunState = .idle
    @Published var logs: String = "准备就绪。所有任务均在本机离线通过 Apple Vision OCR 执行，0 代理流量。\n"
    @Published var elapsedSeconds: Int = 0

    // Daily options
    @Published var taskShimen = true
    @Published var taskBaotu = true
    @Published var taskMijing = true
    @Published var taskYunbiao = true
    @Published var claimChests = true
    @Published var dryRun = false

    // Shovel option
    @Published var shovelMode: ShovelMode = .all

    private var process: Process?
    private var timer: Timer?
    private var stopRequested = false

    private let skillDir = (NSHomeDirectory() as NSString).appendingPathComponent(".gemini/config/skills/mhxy-daily-runner")
    private let pythonCandidates = [
        "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3",
        "/opt/homebrew/bin/python3",
        "/usr/local/bin/python3",
        "/usr/bin/python3",
    ]

    private func resolvePythonPath() -> String {
        for path in pythonCandidates {
            if FileManager.default.isExecutableFile(atPath: path) {
                return path
            }
        }
        return "/usr/bin/python3"
    }

    var logsDirURL: URL {
        URL(fileURLWithPath: (skillDir as NSString).appendingPathComponent("logs"))
    }

    var formattedElapsed: String {
        let m = elapsedSeconds / 60
        let s = elapsedSeconds % 60
        return String(format: "%02d:%02d", m, s)
    }

    func runDaily() {
        var selected: [String] = []
        if taskShimen { selected.append("shimen") }
        if taskBaotu { selected.append("baotu") }
        if taskMijing { selected.append("mijing") }
        if taskYunbiao { selected.append("yunbiao") }
        guard !selected.isEmpty else {
            appendLog("⚠️ 请至少勾选一项日常任务。\n")
            return
        }

        let script = (skillDir as NSString).appendingPathComponent("scripts/mhxy_daily.py")
        var args = ["-u", script, "--tasks", selected.joined(separator: ",")]
        if !claimChests { args.append("--no-claim-chests") }
        if dryRun { args.append("--dry-run") }

        let title = dryRun ? "日常安全测试" : "每日日常 (\(selected.count)项)"
        launch(title: title, args: args)
    }

    func runWeeklyKaogu() {
        let script = (skillDir as NSString).appendingPathComponent("scripts/mhxy_weekly_kaogu.py")
        launch(title: "每周考古 (20环)", args: ["-u", script])
    }

    func runShovels() {
        let script = (skillDir as NSString).appendingPathComponent("scripts/mhxy_shovels.py")
        launch(title: "铲子与古董 (\(shovelMode.label))", args: ["-u", script, "--mode", shovelMode.rawValue])
    }

    private func launch(title: String, args: [String]) {
        guard !state.isRunning else { return }
        stopRequested = false
        elapsedSeconds = 0
        state = .running(title)

        let timestamp = Self.timeNow()
        logs = "[\(timestamp)] ▶ 启动任务：\(title)\n"

        let proc = Process()
        let pyExec = resolvePythonPath()
        proc.executableURL = URL(fileURLWithPath: pyExec)
        proc.arguments = args
        proc.currentDirectoryURL = URL(fileURLWithPath: skillDir)

        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        env["PATH"] = "/Library/Frameworks/Python.framework/Versions/3.12/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:" + (env["PATH"] ?? "")
        proc.environment = env

        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = pipe

        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty, let chunk = String(data: data, encoding: .utf8) else { return }
            Task { @MainActor in
                self?.appendLog(chunk)
            }
        }

        proc.terminationHandler = { [weak self] p in
            pipe.fileHandleForReading.readabilityHandler = nil
            let code = p.terminationStatus
            Task { @MainActor in
                guard let self else { return }
                self.timer?.invalidate()
                self.timer = nil
                self.process = nil
                let ts = Self.timeNow()
                if self.stopRequested {
                    self.state = .stopped(title)
                    self.appendLog("\n[\(ts)] ⏹ 已手动中止任务。\n")
                } else if code == 0 {
                    self.state = .succeeded(title)
                    self.appendLog("\n[\(ts)] ✅ \(title) 执行完成！\n")
                } else if code == 2 && title.contains("考古") {
                    self.state = .needsHelp("考古遇答题/双选")
                    self.appendLog("\n[\(ts)] ⏸ 遇到需要人工判断的答题或古籍双选界面！请在游戏内选择后，重新点击「开始 / 续跑考古」。\n")
                } else {
                    self.state = .failed(title, code)
                    self.appendLog("\n[\(ts)] ❌ 任务异常退出（退出码：\(code)）。若首次运行，请确认已为「梦幻助手」开启录屏与辅助功能权限，且游戏窗口已打开。\n")
                }
            }
        }

        do {
            try proc.run()
            self.process = proc
            timer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
                Task { @MainActor in
                    self?.elapsedSeconds += 1
                }
            }
        } catch {
            state = .failed(title, -1)
            appendLog("❌ 启动失败：\(error.localizedDescription)\n")
        }
    }

    func stop() {
        guard let proc = process, proc.isRunning else { return }
        stopRequested = true
        let pid = proc.processIdentifier
        // Terminate child processes spawned by the script (caffeinate, vision_ocr, etc.)
        _ = try? Process.run(URL(fileURLWithPath: "/usr/bin/pkill"), arguments: ["-P", "\(pid)"])
        proc.terminate()
    }

    func clearLogs() {
        logs = ""
    }

    func openLogsFolder() {
        try? FileManager.default.createDirectory(at: logsDirURL, withIntermediateDirectories: true)
        NSWorkspace.shared.open(logsDirURL)
    }

    func openPrivacySettings(pane: String) {
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)") {
            NSWorkspace.shared.open(url)
        }
    }

    private func appendLog(_ text: String) {
        logs.append(text)
        if logs.count > 80_000 {
            logs = String(logs.suffix(60_000))
        }
    }

    private static func timeNow() -> String {
        let f = DateFormatter()
        f.dateFormat = "HH:mm:ss"
        return f.string(from: Date())
    }
}

// MARK: - UI Views

struct StatusBadge: View {
    let state: RunState

    var body: some View {
        HStack(spacing: 6) {
            switch state {
            case .idle:
                Circle().fill(Color.secondary.opacity(0.6)).frame(width: 8, height: 8)
                Text("待命中").font(.caption.weight(.medium)).foregroundStyle(.secondary)
            case .running(let title):
                ProgressView().controlSize(.small).scaleEffect(0.7)
                Text("运行中 · \(title)").font(.caption.weight(.semibold)).foregroundStyle(.blue)
            case .succeeded:
                Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                Text("已完成").font(.caption.weight(.semibold)).foregroundStyle(.green)
            case .needsHelp(let msg):
                Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                Text(msg).font(.caption.weight(.semibold)).foregroundStyle(.orange)
            case .stopped:
                Image(systemName: "stop.circle.fill").foregroundStyle(.secondary)
                Text("已中止").font(.caption.weight(.medium)).foregroundStyle(.secondary)
            case .failed(_, let code):
                Image(systemName: "xmark.circle.fill").foregroundStyle(.red)
                Text("退出码 \(code)").font(.caption.weight(.semibold)).foregroundStyle(.red)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 5)
        .background(.regularMaterial, in: Capsule())
        .overlay(Capsule().strokeBorder(Color.primary.opacity(0.08), lineWidth: 1))
    }
}

struct TaskChip: View {
    let title: String
    @Binding var isOn: Bool
    let disabled: Bool

    var body: some View {
        Button {
            isOn.toggle()
        } label: {
            HStack(spacing: 4) {
                Image(systemName: isOn ? "checkmark.circle.fill" : "circle")
                    .font(.system(size: 11))
                Text(title)
                    .font(.system(size: 12, weight: .medium))
            }
            .padding(.horizontal, 9)
            .padding(.vertical, 5)
            .background(
                isOn
                    ? Color.orange.opacity(0.18)
                    : Color.primary.opacity(0.05),
                in: RoundedRectangle(cornerRadius: 7, style: .continuous)
            )
            .foregroundStyle(isOn ? Color.orange : Color.secondary)
            .overlay(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .strokeBorder(isOn ? Color.orange.opacity(0.45) : Color.primary.opacity(0.08), lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
        .disabled(disabled)
    }
}

struct ContentView: View {
    @ObservedObject var runner: ScriptRunner
    @State private var showPermPopover = false

    var body: some View {
        VStack(spacing: 14) {
            // MARK: Header
            HStack(alignment: .center, spacing: 12) {
                ZStack {
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .fill(
                            LinearGradient(
                                colors: [Color(red: 0.16, green: 0.14, blue: 0.42), Color(red: 0.42, green: 0.18, blue: 0.48)],
                                startPoint: .topLeading,
                                endPoint: .bottomTrailing
                            )
                        )
                        .frame(width: 44, height: 44)
                        .shadow(color: .purple.opacity(0.25), radius: 6, y: 2)
                    Text("梦")
                        .font(.system(size: 22, weight: .bold))
                        .foregroundStyle(Color(red: 1.0, green: 0.90, blue: 0.60))
                }

                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 8) {
                        Text("梦幻西游 · 本地助手")
                            .font(.title3.weight(.bold))
                        Text("纯本地 · 0 流量")
                            .font(.system(size: 10.5, weight: .semibold))
                            .padding(.horizontal, 7)
                            .padding(.vertical, 2)
                            .background(Color.green.opacity(0.15), in: Capsule())
                            .foregroundStyle(.green)
                    }
                    Text("Apple Vision 本地识别 · 自动日常 / 考古 / 挖铲子卖古董")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                Spacer()

                StatusBadge(state: runner.state)

                Button {
                    showPermPopover.toggle()
                } label: {
                    Image(systemName: "lock.shield")
                        .font(.system(size: 14))
                }
                .buttonStyle(.bordered)
                .help("系统权限设置")
                .popover(isPresented: $showPermPopover, arrowEdge: .bottom) {
                    VStack(alignment: .leading, spacing: 10) {
                        Text("首次运行权限指引")
                            .font(.headline)
                        Text("本软件通过系统自带 OCR 识别游戏画面并模拟点击，首次运行请在系统设置中勾选「梦幻助手」：")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                        HStack(spacing: 8) {
                            Button("打开录屏权限") {
                                runner.openPrivacySettings(pane: "Privacy_ScreenCapture")
                            }
                            Button("打开辅助功能") {
                                runner.openPrivacySettings(pane: "Privacy_Accessibility")
                            }
                        }
                        .controlSize(.small)
                    }
                    .padding(14)
                    .frame(width: 280)
                }

                Button {
                    runner.openLogsFolder()
                } label: {
                    Image(systemName: "folder")
                        .font(.system(size: 14))
                }
                .buttonStyle(.bordered)
                .help("打开日志文件夹")
            }
            .padding(.horizontal, 18)
            .padding(.top, 14)

            // MARK: Action Cards
            HStack(alignment: .top, spacing: 12) {
                // Card 1: Daily
                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 6) {
                        Image(systemName: "sun.max.fill")
                            .foregroundStyle(.orange)
                        Text("每日四项日常")
                            .font(.headline)
                        Spacer()
                    }

                    HStack(spacing: 6) {
                        TaskChip(title: "师门", isOn: $runner.taskShimen, disabled: runner.state.isRunning)
                        TaskChip(title: "宝图", isOn: $runner.taskBaotu, disabled: runner.state.isRunning)
                        TaskChip(title: "秘境", isOn: $runner.taskMijing, disabled: runner.state.isRunning)
                        TaskChip(title: "运镖", isOn: $runner.taskYunbiao, disabled: runner.state.isRunning)
                    }

                    HStack(spacing: 14) {
                        Toggle("自动领宝箱", isOn: $runner.claimChests)
                            .toggleStyle(.checkbox)
                            .font(.caption)
                        Toggle("仅测试不点击", isOn: $runner.dryRun)
                            .toggleStyle(.checkbox)
                            .font(.caption)
                    }
                    .disabled(runner.state.isRunning)

                    Spacer(minLength: 2)

                    Button {
                        runner.runDaily()
                    } label: {
                        HStack {
                            Image(systemName: "play.fill")
                            Text(runner.dryRun ? "测试识别" : "开始跑日常")
                                .fontWeight(.semibold)
                        }
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 4)
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(.orange)
                    .disabled(runner.state.isRunning)
                }
                .padding(14)
                .frame(maxWidth: .infinity, minHeight: 158)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(Color.orange.opacity(0.22), lineWidth: 1))

                // Right Column: Kaogu + Shovels stacked or side-by-side
                VStack(spacing: 12) {
                    // Card 2: Weekly Kaogu
                    HStack(alignment: .center, spacing: 10) {
                        VStack(alignment: .leading, spacing: 4) {
                            HStack(spacing: 6) {
                                Image(systemName: "map.fill")
                                    .foregroundStyle(.teal)
                                Text("每周考古（20 环）")
                                    .font(.subheadline.weight(.semibold))
                            }
                            Text("先在游戏接取任务；遇答题暂停后可续跑")
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        Button {
                            runner.runWeeklyKaogu()
                        } label: {
                            Text("开始 / 续跑")
                                .font(.caption.weight(.semibold))
                                .padding(.horizontal, 6)
                                .padding(.vertical, 3)
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(.teal)
                        .disabled(runner.state.isRunning)
                    }
                    .padding(12)
                    .frame(maxWidth: .infinity)
                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(Color.teal.opacity(0.22), lineWidth: 1))

                    // Card 3: Shovels & Antiques
                    VStack(alignment: .leading, spacing: 8) {
                        HStack(spacing: 6) {
                            Image(systemName: "hammer.fill")
                                .foregroundStyle(.indigo)
                            Text("挖铲子 & 卖古董")
                                .font(.subheadline.weight(.semibold))
                            Spacer()
                            Button {
                                runner.runShovels()
                            } label: {
                                Text("开始执行")
                                    .font(.caption.weight(.semibold))
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 3)
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(.indigo)
                            .disabled(runner.state.isRunning)
                        }
                        Picker("", selection: $runner.shovelMode) {
                            ForEach(ShovelMode.allCases) { mode in
                                Text(mode.label).tag(mode)
                            }
                        }
                        .pickerStyle(.segmented)
                        .labelsHidden()
                        .disabled(runner.state.isRunning)
                    }
                    .padding(12)
                    .frame(maxWidth: .infinity)
                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(Color.indigo.opacity(0.22), lineWidth: 1))
                }
                .frame(width: 280)
            }
            .padding(.horizontal, 18)

            // MARK: Console Panel
            VStack(spacing: 0) {
                HStack(spacing: 10) {
                    Image(systemName: "terminal")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Text("实时运行日志")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(.secondary)

                    if runner.state.isRunning || runner.elapsedSeconds > 0 {
                        Text("耗时 \(runner.formattedElapsed)")
                            .font(.system(.caption, design: .monospaced))
                            .foregroundStyle(.secondary)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 2)
                            .background(Color.primary.opacity(0.06), in: Capsule())
                    }

                    Spacer()

                    Button("清空") {
                        runner.clearLogs()
                    }
                    .buttonStyle(.plain)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .disabled(runner.logs.isEmpty)

                    if runner.state.isRunning {
                        Button {
                            runner.stop()
                        } label: {
                            HStack(spacing: 4) {
                                Image(systemName: "stop.fill")
                                Text("停止任务")
                            }
                            .font(.caption.weight(.semibold))
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(.red)
                        .controlSize(.small)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(Color.black.opacity(0.22))

                ScrollViewReader { proxy in
                    ScrollView {
                        Text(runner.logs)
                            .font(.system(size: 11.5, design: .monospaced))
                            .foregroundStyle(Color(white: 0.90))
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .textSelection(.enabled)
                            .padding(10)
                            .id("LOG_END")
                    }
                    .onChange(of: runner.logs) { _, _ in
                        withAnimation(.easeOut(duration: 0.15)) {
                            proxy.scrollTo("LOG_END", anchor: .bottom)
                        }
                    }
                }
            }
            .background(Color(red: 0.10, green: 0.11, blue: 0.14))
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(Color.primary.opacity(0.12), lineWidth: 1))
            .padding(.horizontal, 18)
            .padding(.bottom, 16)
        }
        .frame(minWidth: 680, minHeight: 520)
    }
}

// MARK: - App Delegate & Entry

@MainActor
class AppDelegate: NSObject, NSApplicationDelegate {
    let runner = ScriptRunner()
    var window: NSWindow?

    func applicationDidFinishLaunching(_ notification: Notification) {
        let contentView = ContentView(runner: runner)
        let win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 700, height: 540),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        win.title = "梦幻助手"
        win.titlebarAppearsTransparent = false
        win.center()
        win.contentView = NSHostingView(rootView: contentView)
        win.isReleasedWhenClosed = false
        win.makeKeyAndOrderFront(nil)
        self.window = win
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        runner.stop()
    }
}

@main
@MainActor
struct MHXYAssistantApp {
    static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.regular)
        let delegate = AppDelegate()
        app.delegate = delegate
        app.run()
    }
}
