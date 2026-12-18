import SwiftUI
import WebKit

struct WebSurface: UIViewRepresentable {
    let view: WKWebView
    func makeUIView(context: Context) -> WKWebView { view }
    func updateUIView(_ uiView: WKWebView, context: Context) {}
}

struct PageView: Codable {
    struct Control: Codable {
        let id: Int
        let kind: String
        let label: String
    }
    let title: String
    let text: String
    let controls: [Control]
}

@MainActor
final class Browser: NSObject, ObservableObject, WKNavigationDelegate, WKUIDelegate {
    let web: WKWebView
    private let world = WKContentWorld.world(name: "AgentBrowser")
    private var observations = [NSKeyValueObservation]()
    @Published var address = ""
    @Published var progress = 0.0
    @Published var problem: String?
    @Published var hasPage = false
    @Published var back = false
    @Published var forward = false
    @Published var host = ""
    private var readingTask = false
    private var version = 0
    private var snapshotVersion = -1

    override init() {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        web = WKWebView(frame: .zero, configuration: config)
        super.init()
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsBackForwardNavigationGestures = true
        observations.append(web.observe(\.estimatedProgress, options: [.new]) { [weak self] _, _ in
            Task { @MainActor in self?.refresh() }
        })
        observations.append(web.observe(\.url, options: [.new]) { [weak self] _, _ in
            Task { @MainActor in self?.refresh() }
        })
        if let site = UserDefaults.standard.string(forKey: "lastOrigin") {
            open(site)
        }
    }

    var origin: String? {
        guard let url = web.url, url.scheme == "https", let name = url.host,
              url.user == nil, url.password == nil, url.port == nil || url.port == 443 else { return nil }
        return "https://" + name.lowercased()
    }

    func open(_ string: String) {
        let value = string.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !value.isEmpty else { return }
        var target = value
        if !value.contains("://") {
            if value.contains(".") && !value.contains(" ") {
                target = "https://" + value
            } else {
                var components = URLComponents(string: "https://www.google.com/search")!
                components.queryItems = [URLQueryItem(name: "q", value: value)]
                target = components.url?.absoluteString ?? ""
            }
        }
        guard let url = URL(string: target), url.scheme == "https", url.host != nil,
              url.user == nil, url.password == nil else {
            problem = "Enter an HTTPS address or search term."
            return
        }
        problem = nil
        web.load(URLRequest(url: url))
    }

    private func refresh() {
        progress = web.estimatedProgress
        host = web.url?.host ?? ""
        hasPage = web.url?.scheme == "https"
        back = web.canGoBack
        forward = web.canGoForward
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = navigationAction.request.url
        let allowed = url?.scheme == "https" || url?.absoluteString == "about:blank"
        decisionHandler(allowed ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if !readingTask, navigationAction.targetFrame == nil,
           navigationAction.request.url?.scheme == "https" {
            webView.load(navigationAction.request)
        }
        return nil
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        version += 1
        problem = nil
        refresh()
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        refresh()
        address = hasPage ? (web.url?.absoluteString ?? "") : ""
        if let origin { UserDefaults.standard.set(origin, forKey: "lastOrigin") }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { problem = "Page unavailable. Check the address and connection." }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        version += 1
        problem = "Web content closed. Reload the page to continue."
    }

    func clearSites() async {
        web.stopLoading()
        version += 1
        let store = web.configuration.websiteDataStore
        await store.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast)
        UserDefaults.standard.removeObject(forKey: "lastOrigin")
        address = ""
        web.loadHTMLString("", baseURL: nil)
    }

    func setAgentActive(_ value: Bool) { readingTask = value }

    private func evaluate(site: String, action: Any) async throws -> String {
        try Task.checkCancellation()
        guard site == origin, !web.isLoading, web.hasOnlySecureContent,
              let url = Bundle.main.url(forResource: "Page", withExtension: "js") else {
            throw AppError("Wait for a secure page to finish loading and try again.")
        }
        let code = try String(contentsOf: url, encoding: .utf8)
        let value = try await web.callAsyncJavaScript(
            code + "\nreturn JSON.stringify(pageAction(site, action));",
            arguments: ["site": site, "action": action], in: nil, contentWorld: world)
        guard let json = value as? String else { throw AppError("No page response.") }
        if let result = try? JSONDecoder().decode([String:String].self, from: Data(json.utf8)),
           let error = result["error"] { throw AppError(error) }
        return json
    }

    func snapshot(site: String) async throws -> PageView {
        for _ in 0..<60 {
            if !web.isLoading { break }
            try await Task.sleep(for: .milliseconds(250))
        }
        let current = version
        let json = try await evaluate(site: site, action: NSNull())
        guard current == version, origin == site else { throw AppError("The page changed. Try again.") }
        snapshotVersion = current
        return try JSONDecoder().decode(PageView.self, from: Data(json.utf8))
    }

    func perform(site: String, id: Int, type: String, text: String) async throws {
        guard snapshotVersion == version else { throw AppError("The page changed before the action.") }
        let action: [String: Any] = ["type":type, "id":id, "text":text]
        _ = try await evaluate(site: site, action: action)
    }
}
