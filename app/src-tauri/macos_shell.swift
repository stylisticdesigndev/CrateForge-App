import Cocoa
import WebKit

class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    var window: NSWindow!
    var webView: WKWebView!
    var bridgeProcess: Process?

    let bridgeURL = URL(string: "http://127.0.0.1:8765/")!
    let healthURL = URL(string: "http://127.0.0.1:8765/api/state")!

    func resolveRuntimeRoot() -> String {
        let fm = FileManager.default
        let devWorkspace = fm.homeDirectoryForCurrentUser.appendingPathComponent("Documents/DJ Music App")
        let devBridge = devWorkspace.appendingPathComponent("engine/bridge.py").path
        if fm.fileExists(atPath: devBridge) {
            return devWorkspace.path
        }
        if let resourceURL = Bundle.main.resourceURL {
            return resourceURL.appendingPathComponent("runtime").path
        }
        return Bundle.main.bundleURL.appendingPathComponent("Contents/Resources/runtime").path
    }

    func resolvePythonBin() -> String {
        let fm = FileManager.default
        let candidates = [
            fm.homeDirectoryForCurrentUser.appendingPathComponent("Documents/DJ Music App/engine/venv/bin/python").path,
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/usr/bin/python3",
        ]
        for candidate in candidates {
            if fm.isExecutableFile(atPath: candidate) {
                return candidate
            }
        }
        return "/usr/bin/python3"
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        setupMainMenu()

        if let iconPath = Bundle.main.path(forResource: "AppIcon", ofType: "icns"),
           let appIcon = NSImage(contentsOfFile: iconPath) {
            NSApp.applicationIconImage = appIcon
        }

        let screenFrame = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1520, height: 960)
        let width: CGFloat = min(1480, screenFrame.width - 40)
        let height: CGFloat = min(940, screenFrame.height - 40)
        let rect = NSRect(
            x: screenFrame.origin.x + (screenFrame.width - width) / 2,
            y: screenFrame.origin.y + (screenFrame.height - height) / 2,
            width: width,
            height: height
        )

        window = NSWindow(
            contentRect: rect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "CrateForge"
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = NSColor(calibratedRed: 0.04, green: 0.04, blue: 0.05, alpha: 1.0)
        window.titlebarAppearsTransparent = false
        window.minSize = NSSize(width: 1120, height: 720)

        let config = WKWebViewConfiguration()
        config.preferences.setValue(false, forKey: "developerExtrasEnabled")

        webView = WKWebView(frame: window.contentView!.bounds, configuration: config)
        webView.autoresizingMask = [.width, .height]
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.setValue(false, forKey: "drawsBackground")

        window.contentView?.addSubview(webView)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        ensureBridgeAndLoad()
    }

    func ensureBridgeAndLoad() {
        var req = URLRequest(url: healthURL)
        req.timeoutInterval = 0.6
        URLSession.shared.dataTask(with: req) { [weak self] _, response, _ in
            guard let self = self else { return }
            if let http = response as? HTTPURLResponse, http.statusCode == 200 {
                DispatchQueue.main.async {
                    self.webView.load(URLRequest(url: self.bridgeURL))
                }
            } else {
                self.startBridgeProcess()
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.9) {
                    self.webView.load(URLRequest(url: self.bridgeURL))
                }
            }
        }.resume()
    }

    func startBridgeProcess() {
        let runtimeRoot = resolveRuntimeRoot()
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: resolvePythonBin())
        proc.currentDirectoryURL = URL(fileURLWithPath: runtimeRoot)
        var env = ProcessInfo.processInfo.environment
        env["PYTHONPATH"] = "\(runtimeRoot):\(runtimeRoot)/vendor"
        proc.environment = env
        proc.arguments = ["-m", "engine.bridge", "--serve", "--port", "8765"]
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        try? proc.run()
        bridgeProcess = proc
    }

    func setupMainMenu() {
        let mainMenu = NSMenu()

        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About CrateForge", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Reload Console", action: #selector(reloadConsole), keyEquivalent: "r")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Quit CrateForge", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu

        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu

        NSApp.mainMenu = mainMenu
    }

    @objc func reloadConsole() {
        webView.reload()
    }

    func webView(
        _ webView: WKWebView,
        runOpenPanelWith parameters: WKOpenPanelParameters,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping ([URL]?) -> Void
    ) {
        let openPanel = NSOpenPanel()
        openPanel.title = "Select Files for CrateForge"
        openPanel.prompt = "Select"
        openPanel.allowsMultipleSelection = parameters.allowsMultipleSelection
        openPanel.canChooseDirectories = parameters.allowsDirectories
        openPanel.canChooseFiles = true
        openPanel.allowedFileTypes = ["mp3", "aif", "aiff", "wav", "flac", "m4a", "aac", "cfbackup", "json"]
        openPanel.begin { response in
            if response == .OK {
                completionHandler(openPanel.urls)
            } else {
                completionHandler(nil)
            }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        if let proc = bridgeProcess, proc.isRunning {
            proc.terminate()
        }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
