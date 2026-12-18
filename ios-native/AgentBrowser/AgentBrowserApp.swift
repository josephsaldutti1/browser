import SwiftUI
import WebKit

@main
struct AgentBrowserApp: App {
    var body: some Scene {
        WindowGroup { Workspace() }
    }
}

private enum Panel: String, Identifiable {
    case settings, history
    var id: String { rawValue }
}

struct Workspace: View {
    @StateObject private var browser = Browser()
    @StateObject private var agent = Agent()
    @AppStorage("model") private var model = Router.models[0]
    @State private var panel: Panel?
    @State private var expanded = false
    @State private var confirm = false
    @FocusState private var typing: Bool
    @Environment(\.scenePhase) private var phase
    private let accent = Color(red:0.71, green:0.64, blue:1)

    var body: some View {
        VStack(spacing:0) {
            HStack(spacing:12) {
                Button { panel = .history } label: { Image(systemName:"clock.arrow.circlepath") }
                    .accessibilityLabel("History")
                HStack {
                    Image(systemName:"globe").foregroundStyle(.secondary)
                    TextField("Search or enter address", text:$browser.address)
                        .keyboardType(.webSearch).autocorrectionDisabled().textInputAutocapitalization(.never)
                        .submitLabel(.go).focused($typing)
                        .onSubmit { browser.open(browser.address) }
                    if typing {
                        Button { browser.address = "" } label: { Image(systemName:"xmark.circle.fill") }
                            .accessibilityLabel("Clear address")
                    } else if browser.hasPage {
                        Button { browser.web.reload() } label: { Image(systemName:"arrow.clockwise") }
                            .accessibilityLabel("Reload")
                    }
                }
                .padding(.horizontal,12).frame(height:44)
                .background(.white.opacity(0.09),in:RoundedRectangle(cornerRadius:15))
                Button { panel = .settings } label: { Image(systemName:"gearshape") }
                    .accessibilityLabel("Settings")
            }
            .padding(.horizontal,16).padding(.vertical,10).disabled(agent.running)
            ProgressView(value:browser.progress).opacity(browser.progress > 0 && browser.progress < 1 ? 1 : 0)
            if let error = browser.problem {
                Text(error).font(.footnote).foregroundStyle(.orange).padding(8)
            }
            ZStack {
                WebSurface(view:browser.web).opacity(browser.hasPage ? 1 : 0)
                    .allowsHitTesting(!agent.running)
                if !browser.hasPage { welcome }
            }.frame(maxWidth:.infinity,maxHeight:.infinity)
            if expanded { controls }
            HStack {
                Button { browser.web.goBack() } label: { Image(systemName:"chevron.left").frame(width:40,height:44) }
                    .disabled(!browser.back || agent.running).accessibilityLabel("Back")
                Spacer()
                Button {
                    typing = false
                    withAnimation { expanded.toggle() }
                } label: {
                    Label(expanded ? "Hide agent" : "Ask agent",systemImage:"sparkles")
                        .font(.headline).padding(.horizontal,18).frame(height:44)
                        .background(accent,in:Capsule()).foregroundStyle(.black)
                }.disabled(agent.running)
                Spacer()
                Button { browser.web.goForward() } label: { Image(systemName:"chevron.right").frame(width:40,height:44) }
                    .disabled(!browser.forward || agent.running).accessibilityLabel("Forward")
            }.padding(.horizontal,14).padding(.vertical,8)
        }
        .background(Color(red:0.065,green:0.065,blue:0.105).ignoresSafeArea())
        .tint(accent).preferredColorScheme(.dark)
        .sheet(item:$panel) { item in
            if item == .settings { SettingsView(browser:browser, agent:agent, model:$model) }
            else { HistoryView(agent:agent) }
        }
        .alert("Send page to Hugging Face?",isPresented:$confirm) {
            Button("Cancel",role:.cancel) {}
            Button("Run") { agent.start(browser,model:model) }
        } message: {
            Text("This task shares your request, visible text and control labels from \(browser.host) with Hugging Face and its inference provider. Avoid private pages. Model usage may incur charges.")
        }
        .overlay {
            if phase != .active { Color.black.ignoresSafeArea().overlay(Image(systemName:"lock.fill")) }
        }
        .onChange(of: phase) { _, newPhase in
            if newPhase == .background { agent.stop() }
        }
    }

    private var welcome: some View {
        VStack(spacing:16) {
            Image(systemName:"globe.americas.fill").font(.system(size:62)).foregroundStyle(accent)
            Text("AgentBrowser").font(.largeTitle.bold())
            Text("Open a site and sign in with AutoFill. Then ask the agent to help with this tab.")
                .foregroundStyle(.secondary).multilineTextAlignment(.center)
            Button("Open Amazon") { browser.open("https://www.amazon.com") }.buttonStyle(.bordered)
            Button("Set up Hugging Face") { panel = .settings }
        }.padding(32)
    }

    private var controls: some View {
        VStack(alignment:.leading,spacing:10) {
            HStack {
                Text(browser.host.isEmpty ? "Open a site first" : browser.host)
                    .font(.caption.bold()).lineLimit(1)
                Spacer()
                if agent.running { Button("Stop", role:.destructive) { agent.stop() } }
            }
            if !agent.running {
                HStack {
                    TextField("What should I do?",text:$agent.taskText,axis:.vertical)
                        .lineLimit(1...3).textFieldStyle(.roundedBorder)
                    Button("Run") { confirm = true }.buttonStyle(.borderedProminent)
                        .foregroundStyle(.black)
                        .disabled(browser.origin == nil || agent.taskText.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty)
                }
            }
            if let question = agent.proposal {
                Text(question).font(.subheadline.bold()).lineLimit(5)
                HStack {
                    Button("Cancel",role:.cancel) { agent.answer(false) }
                    Spacer()
                    Button("Approve") { agent.answer(true) }.buttonStyle(.borderedProminent).foregroundStyle(.black)
                }
            } else if !agent.status.isEmpty {
                ScrollView {
                    VStack(alignment:.leading,spacing:5) {
                        if let last = agent.events.last { Text(last).foregroundStyle(.secondary) }
                        Text(agent.status).textSelection(.enabled)
                    }.frame(maxWidth:.infinity,alignment:.leading)
                }.font(.subheadline).frame(maxHeight:130)
            }
        }.padding(16).background(.white.opacity(0.055))
    }
}

struct SettingsView: View {
    @ObservedObject var browser: Browser
    @ObservedObject var agent: Agent
    @Binding var model: String
    @State private var token = ""
    @State private var saved = false
    @State private var message = ""
    @State private var resetting = false
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                Section("Hugging Face") {
                    Picker("Model",selection:$model) {
                        ForEach(Router.models,id:\.self) { name in
                            Text(String(name.split(separator:"/").last ?? "")).tag(name)
                        }
                    }.pickerStyle(.navigationLink)
                    Label(saved ? "Saved in iPhone Keychain" : "No token saved",systemImage:saved ? "lock.fill" : "key")
                    SecureField(saved ? "Replacement token" : "HF access token",text:$token)
                        .textContentType(.password).textInputAutocapitalization(.never).autocorrectionDisabled()
                    Button("Save token") {
                        do {
                            try Vault.save(token)
                            token = ""
                            saved = true
                            message = "Saved on this iPhone."
                        } catch { message = error.localizedDescription }
                    }.disabled(token.isEmpty)
                    if saved {
                        Button("Forget token",role:.destructive) {
                            do {
                                try Vault.remove()
                                token = ""
                                saved = false
                                message = "Removed from this iPhone."
                            } catch { message = error.localizedDescription }
                        }
                    }
                    if !message.isEmpty { Text(message).font(.footnote) }
                }
                Section("1Password") {
                    Text("Enable 1Password under Settings → General → AutoFill & Passwords. In the token field, choose AutoFill → Passwords for a compatible Login item, or paste your dedicated inference token from 1Password.")
                    Text("The app saves a copy in Keychain. If you rotate the token, replace it here. Website sign-in stays in the browser.")
                }.font(.footnote)
                Section("Privacy") {
                    Button("Clear browsing data and history",role:.destructive) { resetting = true }
                }
            }
            .navigationTitle("Settings")
            .toolbar { Button("Done") { dismiss() } }
            .onAppear { saved = (try? Vault.load()) != nil }
            .confirmationDialog("Sign out of sites and clear local history?",isPresented:$resetting,titleVisibility:.visible) {
                Button("Clear data",role:.destructive) {
                    Task { await browser.clearSites(); agent.clear(); dismiss() }
                }
            }
        }
    }
}

struct HistoryView: View {
    @ObservedObject var agent: Agent
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        NavigationStack {
            List(agent.history) { item in
                VStack(alignment:.leading,spacing:6) {
                    Text(item.host).font(.headline)
                    Text("\(item.outcome) · \(item.steps) actions · \(item.date.formatted())")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .overlay { if agent.history.isEmpty { ContentUnavailableView("No tasks yet",systemImage:"clock") } }
            .navigationTitle("Recent tasks")
            .toolbar {
                ToolbarItem(placement:.cancellationAction) {
                    Button("Clear",role:.destructive) { agent.clear() }.disabled(agent.history.isEmpty)
                }
                ToolbarItem(placement:.confirmationAction) { Button("Done") { dismiss() } }
            }
        }
    }
}
