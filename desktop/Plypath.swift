import AppKit
import Foundation
import WebKit

final class DesktopApp: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate,
    WKUIDelegate, WKScriptMessageHandler, WKScriptMessageHandlerWithReply, WKDownloadDelegate
{
    private let dataDirectory: URL
    private var window: NSWindow!
    private var webView: WKWebView?
    private var auxiliaryWindows: [NSWindow] = []
    private var backend: Process?
    private var serviceURL: URL?
    private var ownsBackend = false
    private var shuttingDown = false
    private var startupFailureShown = false
    private var logHandle: FileHandle?
    private var appearancePreference = "system"

    override init() {
        let home = FileManager.default.homeDirectoryForCurrentUser
        if let override = ProcessInfo.processInfo.environment["PLYPATH_DESKTOP_DATA_DIR"], !override.isEmpty {
            dataDirectory = URL(fileURLWithPath: override, isDirectory: true).standardizedFileURL
        } else {
            dataDirectory = home.appendingPathComponent(".plypath-vnext", isDirectory: true)
        }
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        applyAppearance(UserDefaults.standard.string(forKey: "appearance") ?? "system")
        installMenus()
        makeWindow()
        start()
    }

    private func makeWindow() {
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1320, height: 820),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "Plypath"
        window.minSize = NSSize(width: 750, height: 520)
        window.center()
        window.delegate = self
        window.isReleasedWhenClosed = false
        showLoading()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func applyAppearance(_ preference: String) {
        switch preference {
        case "light": NSApp.appearance = NSAppearance(named: .aqua)
        case "dark": NSApp.appearance = NSAppearance(named: .darkAqua)
        case "system": NSApp.appearance = nil
        default: return
        }
        appearancePreference = preference
        UserDefaults.standard.set(preference, forKey: "appearance")
        if let view = webView {
            installAppearanceScript(on: view.configuration.userContentController)
        }
    }

    private func installAppearanceScript(on content: WKUserContentController) {
        content.removeAllUserScripts()
        content.addUserScript(WKUserScript(
            source: "window.plypathDesktopTheme = '\(appearancePreference)';",
            injectionTime: .atDocumentStart,
            forMainFrameOnly: true
        ))
    }

    private func showLoading() {
        let container = NSView()
        container.wantsLayer = true
        container.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor
        let spinner = NSProgressIndicator()
        spinner.style = .spinning
        spinner.controlSize = .regular
        spinner.translatesAutoresizingMaskIntoConstraints = false
        spinner.startAnimation(nil)
        let label = NSTextField(labelWithString: "正在打开工作台…")
        label.font = .systemFont(ofSize: 15, weight: .medium)
        label.textColor = .secondaryLabelColor
        label.translatesAutoresizingMaskIntoConstraints = false
        container.addSubview(spinner)
        container.addSubview(label)
        NSLayoutConstraint.activate([
            spinner.centerXAnchor.constraint(equalTo: container.centerXAnchor),
            spinner.centerYAnchor.constraint(equalTo: container.centerYAnchor, constant: -14),
            label.centerXAnchor.constraint(equalTo: container.centerXAnchor),
            label.topAnchor.constraint(equalTo: spinner.bottomAnchor, constant: 18),
        ])
        window.contentView = container
    }

    private func start() {
        startupFailureShown = false
        showLoading()
        // A compatible command-line service may already own the same task data.
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            let existingURL = URL(string: "http://127.0.0.1:8787")!
            let health = self.readJSON(existingURL.appendingPathComponent("api/health")) as? [String: Any]
            let sameData = (health?["data_dir"] as? String).map {
                URL(fileURLWithPath: $0).standardizedFileURL.resolvingSymlinksInPath()
                    == self.dataDirectory.standardizedFileURL.resolvingSymlinksInPath()
            } ?? false
            if health?["service"] as? String == "plypath", sameData,
                health?["native_runs_enabled"] as? Bool == true
            {
                DispatchQueue.main.async {
                    if (health?["desktop_protocol"] as? Int ?? 0) >= 1,
                        (health?["interface_protocol"] as? Int ?? 0) == 7 {
                        self.serviceURL = existingURL
                        self.showWorkbench()
                    } else {
                        self.showOldServiceAlert()
                    }
                }
            } else {
                DispatchQueue.main.async { self.launchBackend() }
            }
        }
    }

    private func launchBackend() {
        guard let resourceURL = Bundle.main.resourceURL else {
            showFailure("应用文件不完整，请重新安装 Plypath。")
            return
        }
        let executable = resourceURL.appendingPathComponent("backend/plypath-backend")
        guard FileManager.default.isExecutableFile(atPath: executable.path) else {
            showFailure("应用文件不完整，请重新安装 Plypath。")
            return
        }
        let logDirectory = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs/Plypath", isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: logDirectory, withIntermediateDirectories: true)
            let log = logDirectory.appendingPathComponent("desktop.log")
            if !FileManager.default.fileExists(atPath: log.path) {
                FileManager.default.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600])
            }
            logHandle = try FileHandle(forWritingTo: log)
            try logHandle?.seekToEnd()
            let process = Process()
            process.executableURL = executable
            process.arguments = ["--desktop-serve", "--data-dir", dataDirectory.path]
            process.currentDirectoryURL = FileManager.default.homeDirectoryForCurrentUser
            var environment = ProcessInfo.processInfo.environment
            let userBin = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/bin").path
            let standardPaths = [userBin, "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
            environment["PATH"] = (standardPaths + [environment["PATH"] ?? ""]).joined(separator: ":")
            process.environment = environment
            let pipe = Pipe()
            process.standardOutput = pipe
            process.standardError = logHandle
            process.terminationHandler = { [weak self] process in
                DispatchQueue.main.async {
                    guard let self = self, !self.shuttingDown, self.backend === process else { return }
                    self.showFailure("工作台服务已停止。请重试，或查看 ~/Library/Logs/Plypath/desktop.log。")
                }
            }
            try process.run()
            backend = process
            ownsBackend = true
            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                guard let self = self else { return }
                let handle = pipe.fileHandleForReading
                defer { try? handle.close() }
                var line = Data()
                while line.count < 4096 {
                    let byte = handle.readData(ofLength: 1)
                    if byte.isEmpty || byte == Data([10]) { break }
                    line.append(byte)
                }
                guard let payload = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
                    let port = payload["port"] as? Int, (1...65535).contains(port)
                else {
                    DispatchQueue.main.async { self.showFailure("无法打开工作台，请检查应用日志后重试。") }
                    return
                }
                let url = URL(string: "http://127.0.0.1:\(port)")!
                self.waitForService(url, process: process)
            }
        } catch {
            showFailure("无法启动工作台。请确认应用文件完整，然后重试。")
        }
    }

    private func waitForService(_ url: URL, process: Process) {
        for _ in 0..<100 {
            if !process.isRunning { break }
            if let health = readJSON(url.appendingPathComponent("api/health")) as? [String: Any],
                health["service"] as? String == "plypath", health["status"] as? String == "ok",
                health["native_runs_enabled"] as? Bool == true,
                (health["desktop_protocol"] as? Int ?? 0) >= 1,
                (health["interface_protocol"] as? Int ?? 0) == 7
            {
                DispatchQueue.main.async { [weak self] in
                    guard let self = self, self.backend === process, !self.shuttingDown else { return }
                    self.serviceURL = url
                    self.showWorkbench()
                }
                return
            }
            Thread.sleep(forTimeInterval: 0.15)
        }
        DispatchQueue.main.async { [weak self] in
            self?.showFailure("工作台启动超时。请确认没有其他 Plypath 服务占用同一份数据，然后重试。")
        }
    }

    private func readJSON(_ url: URL) -> Any? {
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        config.timeoutIntervalForRequest = 1
        let session = URLSession(configuration: config)
        let semaphore = DispatchSemaphore(value: 0)
        var result: Any?
        let task = session.dataTask(with: url) { data, response, _ in
            defer { semaphore.signal() }
            guard let response = response as? HTTPURLResponse, response.statusCode == 200,
                let data = data, data.count < 16 * 1024 * 1024
            else { return }
            result = try? JSONSerialization.jsonObject(with: data)
        }
        task.resume()
        if semaphore.wait(timeout: .now() + 2) == .timedOut { task.cancel() }
        session.invalidateAndCancel()
        return result
    }

    private func showWorkbench() {
        guard let url = serviceURL else { return }
        let content = WKUserContentController()
        content.add(self, name: "plypathDesktop")
        content.addScriptMessageHandler(self, contentWorld: .page, name: "plypathDesktopClipboard")
        installAppearanceScript(on: content)
        let config = WKWebViewConfiguration()
        config.userContentController = content
        let view = WKWebView(frame: .zero, configuration: config)
        view.navigationDelegate = self
        view.uiDelegate = self
        view.setValue(false, forKey: "drawsBackground")
        webView = view
        window.contentView = view
        view.load(URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData))
    }

    private func showOldServiceAlert() {
        let alert = NSAlert()
        alert.messageText = "请先关闭旧版工作台"
        alert.informativeText = "在之前运行 Plypath 的终端按 Ctrl+C，停止旧服务，然后点“重试”。"
        alert.addButton(withTitle: "重试")
        alert.addButton(withTitle: "退出")
        if alert.runModal() == .alertFirstButtonReturn { start() } else { NSApp.terminate(nil) }
    }

    private func showFailure(_ message: String) {
        guard !startupFailureShown, !shuttingDown else { return }
        startupFailureShown = true
        if let process = backend, process.isRunning { process.terminate() }
        backend = nil
        ownsBackend = false
        serviceURL = nil
        showLoading()
        let alert = NSAlert()
        alert.messageText = "无法打开 Plypath"
        alert.informativeText = message
        alert.addButton(withTitle: "重试")
        alert.addButton(withTitle: "退出")
        if alert.runModal() == .alertFirstButtonReturn { start() } else { NSApp.terminate(nil) }
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "plypathDesktop", message.frameInfo.isMainFrame,
            let origin = serviceURL, message.frameInfo.securityOrigin.host == origin.host,
            message.frameInfo.securityOrigin.port == origin.port,
            let body = message.body as? [String: String]
        else { return }
        if body["action"] == "setAppearance" {
            if let preference = body["theme"] { applyAppearance(preference) }
            return
        }
        if body["action"] == "chooseAttachments" {
            let panel = NSOpenPanel()
            panel.title = "添加任务附件"
            panel.prompt = "添加附件"
            panel.canChooseDirectories = false
            panel.canChooseFiles = true
            panel.allowsMultipleSelection = true
            panel.beginSheetModal(for: window) { [weak self] response in
                if response == .OK { self?.sendFiles(panel.urls) }
            }
            return
        }
        guard body["action"] == "chooseProject" else { return }
        let panel = NSOpenPanel()
        panel.title = "选择项目文件夹"
        panel.prompt = "选择项目"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.beginSheetModal(for: window) { [weak self] response in
            guard response == .OK, let path = panel.url?.path,
                let data = try? JSONSerialization.data(withJSONObject: ["path": path]),
                let json = String(data: data, encoding: .utf8)
            else { return }
            self?.webView?.evaluateJavaScript(
                "window.dispatchEvent(new CustomEvent('plypath:project-selected', {detail: \(json)}))"
            )
        }
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        guard message.name == "plypathDesktopClipboard", message.frameInfo.isMainFrame,
              let origin = serviceURL, message.frameInfo.securityOrigin.host == origin.host,
              message.frameInfo.securityOrigin.port == origin.port,
              let text = message.body as? String, text.utf8.count <= 1024 * 1024
        else { replyHandler(nil, "无法复制此内容"); return }
        let board = NSPasteboard.general
        board.clearContents()
        replyHandler(board.setString(text, forType: .string), nil)
    }

    private func sendFiles(_ urls: [URL]) {
        guard !urls.isEmpty,
              let data = try? JSONSerialization.data(withJSONObject: ["paths": urls.map(\.path)]),
              let json = String(data: data, encoding: .utf8) else { return }
        webView?.evaluateJavaScript("window.dispatchEvent(new CustomEvent('plypath:files-selected', {detail: \(json)}))")
    }

    @objc private func pasteIntoWorkspace(_ sender: Any?) {
        guard let view = webView else { return }
        // Keep normal paste in native controls, settings fields and the conflict editor.
        view.evaluateJavaScript("['工程目标','补充要求'].includes(document.activeElement?.getAttribute('aria-label'))") { [weak self] result, _ in
            guard let self = self else { return }
            guard result as? Bool == true else {
                NSApp.sendAction(#selector(NSText.paste(_:)), to: nil, from: sender)
                return
            }
            let board = NSPasteboard.general
            if let urls = board.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL], !urls.isEmpty {
                self.sendFiles(urls)
                return
            }
            if let image = NSImage(pasteboard: board), let tiff = image.tiffRepresentation,
               let bitmap = NSBitmapImageRep(data: tiff), let png = bitmap.representation(using: .png, properties: [:]) {
                let folder = FileManager.default.temporaryDirectory.appendingPathComponent("Plypath-clipboard-\(UUID().uuidString)", isDirectory: true)
                let file = folder.appendingPathComponent("粘贴的图片.png")
                do {
                    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
                    try png.write(to: file, options: .atomic)
                    try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
                    self.sendFiles([file])
                } catch {
                    NSApp.sendAction(#selector(NSText.paste(_:)), to: nil, from: sender)
                }
                return
            }
            NSApp.sendAction(#selector(NSText.paste(_:)), to: nil, from: sender)
        }
    }

    private func isInternal(_ url: URL) -> Bool {
        guard let service = serviceURL else { return false }
        return url.scheme == service.scheme && url.host == service.host && url.port == service.port
    }

    func webView(
        _ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        guard let url = navigationAction.request.url else { decisionHandler(.cancel); return }
        if isInternal(url), navigationAction.shouldPerformDownload {
            decisionHandler(.download)
            return
        }
        if isInternal(url) || url.absoluteString == "about:blank" {
            decisionHandler(.allow)
        } else {
            if navigationAction.navigationType == .linkActivated && ["http", "https"].contains(url.scheme ?? "") {
                NSWorkspace.shared.open(url)
            }
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        guard let url = navigationResponse.response.url, isInternal(url) else {
            decisionHandler(.cancel)
            return
        }
        let attachment = (navigationResponse.response as? HTTPURLResponse)?
            .value(forHTTPHeaderField: "Content-Disposition")?.lowercased().hasPrefix("attachment") == true
        decisionHandler(attachment ? .download : .allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        guard let url = response.url, isInternal(url) else { completionHandler(nil); return }
        let panel = NSSavePanel()
        panel.title = "保存交付文档"
        panel.nameFieldStringValue = (suggestedFilename as NSString).lastPathComponent
        panel.canCreateDirectories = true
        panel.beginSheetModal(for: window) { result in
            completionHandler(result == .OK ? panel.url : nil)
        }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        guard (error as NSError).code != NSURLErrorCancelled else { return }
        let alert = NSAlert()
        alert.messageText = "文档下载未完成"
        alert.informativeText = error.localizedDescription
        alert.beginSheetModal(for: window)
    }

    func webView(
        _ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        guard let url = navigationAction.request.url, isInternal(url) else {
            if let url = navigationAction.request.url, ["http", "https"].contains(url.scheme ?? "") {
                NSWorkspace.shared.open(url)
            }
            return nil
        }
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.navigationDelegate = self
        view.uiDelegate = self
        let child = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 960, height: 720),
            styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false
        )
        child.title = "Plypath · 交付详情"
        child.contentView = view
        child.isReleasedWhenClosed = false
        child.center()
        auxiliaryWindows.append(child)
        child.makeKeyAndOrderFront(nil)
        return view
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if sender === window {
            sender.orderOut(nil)
            return false
        }
        return true
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil)
        sender.activate(ignoringOtherApps: true)
        return true
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard ownsBackend, backend?.isRunning == true, let url = serviceURL else { return .terminateNow }
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let status = self?.readJSON(url.appendingPathComponent("api/desktop/status")) as? [String: Any]
            let activeRuns = status?["active_runs"] as? Int
            DispatchQueue.main.async {
                if activeRuns == nil || activeRuns! > 0 {
                    let alert = NSAlert()
                    alert.messageText = "退出 Plypath？"
                    alert.informativeText = "退出会停止仍在运行的任务，已保存的进展会保留。"
                    alert.addButton(withTitle: "继续工作")
                    alert.addButton(withTitle: "退出")
                    if alert.runModal() == .alertFirstButtonReturn {
                        sender.reply(toApplicationShouldTerminate: false)
                        return
                    }
                }
                sender.reply(toApplicationShouldTerminate: true)
            }
        }
        return .terminateLater
    }

    func applicationWillTerminate(_ notification: Notification) {
        shuttingDown = true
        if ownsBackend, let process = backend, process.isRunning { process.terminate() }
        try? logHandle?.close()
    }

    @objc private func reloadWorkspace(_ sender: Any?) { webView?.reload() }

    private func installMenus() {
        let bar = NSMenu()
        let appItem = NSMenuItem()
        bar.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "关于 Plypath", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "隐藏 Plypath", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let hideOthers = appMenu.addItem(withTitle: "隐藏其他应用", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        hideOthers.keyEquivalentModifierMask = [.option, .command]
        appMenu.addItem(withTitle: "显示全部", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "退出 Plypath", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        let editItem = NSMenuItem()
        bar.addItem(editItem)
        let edit = NSMenu(title: "编辑")
        edit.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        let redo = edit.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "z")
        redo.keyEquivalentModifierMask = [.command, .shift]
        edit.addItem(.separator())
        edit.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "复制", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        let paste = edit.addItem(withTitle: "粘贴", action: #selector(pasteIntoWorkspace(_:)), keyEquivalent: "v")
        paste.target = self
        edit.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        let viewItem = NSMenuItem()
        bar.addItem(viewItem)
        let view = NSMenu(title: "显示")
        let reload = view.addItem(withTitle: "重新加载工作台", action: #selector(reloadWorkspace(_:)), keyEquivalent: "r")
        reload.target = self
        viewItem.submenu = view
        let windowItem = NSMenuItem()
        bar.addItem(windowItem)
        let windowMenu = NSMenu(title: "窗口")
        windowMenu.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowItem.submenu = windowMenu
        NSApp.mainMenu = bar
        NSApp.windowsMenu = windowMenu
    }
}

let app = NSApplication.shared
let delegate = DesktopApp()
app.delegate = delegate
app.run()
