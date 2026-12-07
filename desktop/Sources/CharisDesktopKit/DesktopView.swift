import SwiftUI

private let accent = Color(red: 0.15, green: 0.39, blue: 0.34)

public struct DesktopView: View {
    @ObservedObject var store: ChatStore
    public init(store: ChatStore) { self.store = store }
    public var body: some View {
        NavigationSplitView {
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 10) {
                    Image(systemName: "circle.hexagongrid.fill").font(.system(size: 28)).foregroundStyle(accent)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Charis").font(.system(size: 23, weight: .semibold, design: .rounded))
                        Text("Your local workspace").font(.caption).foregroundStyle(.secondary)
                    }
                }.padding(22)
                HStack {
                    Button { store.newChat() } label: { Label("New chat", systemImage: "plus") }
                        .buttonStyle(.borderedProminent).tint(accent)
                    Menu {
                        Button("Storage comparison") { Task { await store.createDemo("storage") } }
                        Button("Review checklist") { Task { await store.createDemo("review") } }
                    } label: { Image(systemName: "ellipsis") }
                    .help("New demo chat")
                }.padding(.horizontal, 20).padding(.bottom, 24)
                Text("CHATS").font(.system(size: 10, weight: .semibold)).tracking(1.5)
                    .foregroundStyle(.secondary).padding(.horizontal, 24)
                ScrollView {
                    LazyVStack(spacing: 4) {
                    ForEach(store.chats) { chat in
                        Button { store.selectedId = chat.id } label: {
                        HStack(alignment: .top, spacing: 10) {
                            Image(systemName: chat.mode == "synthetic" ? "flask" : "bubble.left")
                                .foregroundStyle(accent).padding(.top, 2)
                            VStack(alignment: .leading, spacing: 5) {
                                Text(verbatim: chat.title).font(.system(size: 13, weight: .medium)).lineLimit(2)
                                HStack(spacing: 5) {
                                    Circle().fill(statusColor(chat.state)).frame(width: 5, height: 5)
                                    Text(statusLabel(chat.state)).font(.caption2).foregroundStyle(.secondary)
                                    if chat.queuedCount > 0 { Text("· \(chat.queuedCount) queued").font(.caption2).foregroundStyle(.secondary) }
                                }
                            }
                            Spacer(minLength: 0)
                        }.padding(12).frame(maxWidth: .infinity, alignment: .leading)
                            .background(store.selectedId == chat.id ? accent.opacity(0.10) : .clear, in: RoundedRectangle(cornerRadius: 10))
                        }.buttonStyle(.plain)
                            .accessibilityLabel("\(chat.title), \(statusLabel(chat.state))")
                    }
                    }
                    .padding(10)
                }
                Spacer(minLength: 0)
                Divider().padding(.horizontal, 20)
                HStack {
                    Circle().fill(store.connected ? accent : .orange).frame(width: 7, height: 7)
                    Text(store.connected ? "Core connected" : "Core disconnected").font(.caption)
                    Spacer()
                    Button { store.connectionDraft = store.stateDirectory; store.settingsPresented = true } label: { Image(systemName: "slider.horizontal.3") }.buttonStyle(.plain)
                        .help("Connection settings")
                }.foregroundStyle(.secondary).padding(20)
            }.navigationSplitViewColumnWidth(min: 235, ideal: 260, max: 320)
        } detail: {
            VStack(spacing: 0) {
                header
                Divider()
                if let error = store.error {
                    HStack(alignment: .top) {
                        Image(systemName: "exclamationmark.circle")
                        Text(verbatim: error).font(.callout).textSelection(.enabled)
                        Spacer()
                        Button { store.error = nil } label: { Image(systemName: "xmark") }.buttonStyle(.plain)
                    }.padding(12).background(Color.orange.opacity(0.09))
                }
                if store.selected == nil { welcome } else { transcript }
                composer
            }.background(Color(nsColor: .textBackgroundColor))
        }
        .tint(accent)
        .sheet(isPresented: $store.settingsPresented) {
            VStack(alignment: .leading, spacing: 18) {
                Text("Connect to Core").font(.title2.weight(.semibold))
                Text("Choose the state folder used by your running Core. Closing this window never stops your chats.")
                    .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                TextField("State folder", text: $store.connectionDraft).textFieldStyle(.roundedBorder)
                HStack { Spacer(); Button("Cancel") { store.settingsPresented = false }; Button("Reconnect") {
                    store.stateDirectory = store.connectionDraft
                    UserDefaults.standard.set(store.stateDirectory, forKey: "stateDirectory")
                    store.reconnect(); store.settingsPresented = false; Task { await store.refresh() }
                }.buttonStyle(.borderedProminent).disabled(store.busy) }
            }.padding(28).frame(width: 500)
        }
    }
    private var header: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                VStack(alignment: .leading, spacing: 5) {
                    Text(verbatim: store.selected?.title ?? "A little room to think")
                        .font(.system(size: 20, weight: .semibold)).lineLimit(1)
                    Text(store.selected.map { statusLabel($0.state) } ?? "Choose a model. Start a conversation.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                if let chat = store.selected {
                    if chat.canResume || chat.lifecycleState == "ready" && chat.queuedCount == 0 {
                        Button(chat.canResume ? (chat.exhausted ? "Start new turn" : "Retry") : "Run") { Task { await store.runOrResume() } }
                            .buttonStyle(.borderedProminent).disabled(store.busy || !store.connected)
                    }
                    if chat.lifecycleState != "cancelled" {
                        Button { Task { await store.cancel() } } label: { Label("Cancel", systemImage: "stop.circle") }
                            .disabled(store.busy || !store.connected)
                    }
                }
            }
            HStack(spacing: 18) {
                Label("Main model", systemImage: "sparkles").font(.caption).foregroundStyle(.secondary)
                Picker("Main model", selection: Binding(get: { store.selected?.provider ?? store.newProvider }, set: { provider in
                    if store.selectedId == nil { store.newProvider = provider } else { Task { await store.configure(provider) } }
                })) {
                    ForEach(store.placementOptions) { provider in
                        Text("\(provider.label) · \(provider.model)\(provider.ready ? "" : " · unavailable")")
                            .tag(provider.provider)
                            .disabled(provider.syntheticOnly && store.selected?.mode != "synthetic")
                    }
                }.labelsHidden().frame(maxWidth: 280)
                    .disabled(store.busy || store.selected?.lifecycleState == "running" || (store.selected?.queuedCount ?? 0) > 0 || store.selected?.state == "cancelled")
                Picker("Device", selection: Binding(get: { store.selectedDevice }, set: { device in
                    Task { await store.configureDevice(device) }
                })) {
                    ForEach(store.deviceOptions) { provider in
                        Text(provider.deviceLabel).tag(provider.device)
                            .disabled(provider.syntheticOnly && store.selected?.mode != "synthetic")
                    }
                }.frame(width: 180)
                    .disabled(store.busy || store.selected?.lifecycleState == "running" || (store.selected?.queuedCount ?? 0) > 0 || store.selected?.state == "cancelled")
                Spacer(minLength: 0)
            }
            if let selected = store.selected, let provider = store.providers.first(where: { $0.provider == selected.provider }), provider.syntheticOnly {
                Text("Demo only · Loaded: \(provider.loaded.map { $0 ? "yes" : "no" } ?? "unknown") · Cancellation closes this request; server computation may continue.")
                    .font(.caption2).foregroundStyle(.secondary)
            }
        }.padding(.horizontal, 28).padding(.vertical, 22)
    }
    private var welcome: some View {
        VStack(alignment: .leading, spacing: 18) {
            Spacer()
            Image(systemName: "leaf").font(.system(size: 36, weight: .light)).foregroundStyle(accent)
            Text("Space for more\nthan one thought.").font(.system(size: 37, weight: .medium, design: .rounded))
            Text("Keep research and development in separate chats.\nEach conversation has its own model, history, and pace.")
                .font(.system(size: 14)).foregroundStyle(.secondary).lineSpacing(5)
            HStack(spacing: 12) {
                welcomeCard("Independent chats", "Your conversations stay separate.", "rectangle.split.2x1")
                welcomeCard("Work that stays", "Close the window. Come back later.", "clock.arrow.circlepath")
            }.padding(.top, 18)
            Spacer()
        }.frame(maxWidth: 650, alignment: .leading).padding(40).frame(maxWidth: .infinity)
    }
    private func welcomeCard(_ title: String, _ subtitle: String, _ icon: String) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            Image(systemName: icon).foregroundStyle(accent)
            Text(title).font(.system(size: 13, weight: .semibold))
            Text(subtitle).font(.caption).foregroundStyle(.secondary)
        }.frame(maxWidth: .infinity, alignment: .leading).padding(18)
            .background(accent.opacity(0.045), in: RoundedRectangle(cornerRadius: 12))
    }
    private var transcript: some View {
        ScrollViewReader { reader in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 28) {
                    if store.lines.isEmpty, let id = store.selectedId, let objective = store.details[id]?["task"]["objective"].string {
                        message(.init(id: "objective", role: "You", text: objective, attribution: "", provisional: false))
                    }
                    ForEach(store.lines) { line in message(line).id(line.id) }
                    if store.selected?.lifecycleState == "running" && !store.lines.contains(where: \.provisional) {
                        HStack(spacing: 8) { ProgressView().controlSize(.small); Text("Working…").foregroundStyle(.secondary).font(.callout) }
                    }
                    ForEach(Array(store.pending.enumerated()), id: \.offset) { _, item in
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                Label(item["state"].string == "pending" ? "Queued" : (item["state"].string == "failed" ? "Could not start" : "Interrupted before dispatch"), systemImage: "clock")
                                    .font(.caption).foregroundStyle(.secondary)
                                Spacer()
                                if item["state"].string != "pending", let id = item["id"].integer, store.selected?.state != "cancelled" {
                                    Button("Retry queued work") { Task { await store.retryQueue(id) } }.disabled(store.busy)
                                }
                            }
                            Text(verbatim: item["question"].string ?? "Start this chat's turn").font(.callout).lineLimit(4)
                        }.padding(14).background(Color.secondary.opacity(0.055), in: RoundedRectangle(cornerRadius: 10))
                    }
                    Color.clear.frame(height: 1).id("bottom")
                }.padding(30).frame(maxWidth: 850).frame(maxWidth: .infinity)
            }.onChange(of: store.lines.last?.text) { _, _ in reader.scrollTo("bottom", anchor: .bottom) }
                .onChange(of: store.selectedId) { _, _ in reader.scrollTo("bottom", anchor: .bottom) }
        }
    }
    private func message(_ line: TranscriptLine) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Image(systemName: line.role == "You" ? "person.crop.circle" : "circle.hexagongrid.fill").foregroundStyle(accent)
                Text(line.role).font(.system(size: 12, weight: .semibold))
                if !line.attribution.isEmpty { Text(verbatim: line.attribution).font(.caption2).foregroundStyle(.secondary) }
                if line.provisional { Text("In progress").font(.caption2).foregroundStyle(accent) }
            }
            Text(verbatim: line.text).font(.system(size: 14)).lineSpacing(5).textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
        }.padding(line.role == "You" ? 18 : 4)
            .background(line.role == "You" ? Color.secondary.opacity(0.055) : .clear, in: RoundedRectangle(cornerRadius: 12))
    }
    private var composer: some View {
        VStack(alignment: .leading, spacing: 10) {
            if store.selected?.mode == "synthetic" {
                HStack {
                    Label("Bundled demo conversation", systemImage: "flask").font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Button("Sample follow-up") { Task { await store.demoFollowup(0) } }
                        .disabled(!store.connected || store.busy || !["running", "waiting"].contains(store.selected?.lifecycleState ?? ""))
                }.padding(16).background(accent.opacity(0.055), in: RoundedRectangle(cornerRadius: 12))
            } else {
                VStack(spacing: 4) {
                    TextEditor(text: Binding(get: { store.draft }, set: { store.draft = $0 }))
                        .font(.system(size: 14)).scrollContentBackground(.hidden).frame(minHeight: 65, maxHeight: 100).padding(10)
                        .accessibilityLabel("Message")
                    HStack {
                        Text(store.selected?.lifecycleState == "running" ? "Your next message will wait for this turn." : "⌘ Return to send")
                            .font(.caption2).foregroundStyle(.secondary)
                        Spacer()
                        Button { Task { await store.send() } } label: {
                            Label(store.selected?.lifecycleState == "running" || store.selected?.state == "queued" ? "Queue message" : "Send", systemImage: "arrow.up")
                        }.keyboardShortcut(.return, modifiers: .command).buttonStyle(.borderedProminent).tint(accent)
                            .disabled(!store.connected || store.busy || store.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || ["paused", "cancelled", "ready"].contains(store.selected?.lifecycleState ?? ""))
                    }.padding(.horizontal, 14).padding(.bottom, 12)
                }.background(Color.secondary.opacity(0.035), in: RoundedRectangle(cornerRadius: 14))
                    .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(Color.secondary.opacity(0.18)))
            }
            Text("Closing Desktop leaves accepted work running in Core.").font(.system(size: 10)).foregroundStyle(.tertiary)
        }.padding(.horizontal, 28).padding(.bottom, 22).padding(.top, 12)
    }
    private func statusLabel(_ state: String) -> String {
        ["ready": "Ready to start", "queued": "Queued", "running": "Working", "waiting": "Ready for a reply", "paused": "Paused", "cancelled": "Cancelled"][state] ?? state
    }
    private func statusColor(_ state: String) -> Color {
        if state == "running" { return accent }; if state == "queued" || state == "paused" { return .orange }; return .secondary
    }
}
