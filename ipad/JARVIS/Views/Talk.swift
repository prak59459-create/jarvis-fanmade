import GameController
import SwiftUI

/// The conversation, and where to type.
struct Talk: View {
    @Environment(Jarvis.self) private var jarvis
    @State private var showsOptions = false

    var body: some View {
        let board = jarvis.board
        VStack(spacing: 12) {
            HStack {
                Text("会話").font(.headline)
                Spacer()
                Button("設定", systemImage: "gearshape") { showsOptions = true }
                    .labelStyle(.iconOnly)
                    .font(.title3)
                    .frame(minWidth: 44, minHeight: 44)
            }
            if board.entries.isEmpty {
                ContentUnavailableView(
                    "まだ何も話していません", systemImage: "bubble.left.and.bubble.right",
                    description: Text("ここには、パソコンの JARVIS との会話が出ます。"))
            } else {
                Conversation(entries: board.entries)
            }
            if jarvis.contact == .there {
                if board.state.asks { YesOrNo() }
                Typing()
            }
        }
        .padding(16)
        .background(.panel.opacity(0.5), in: .rect(cornerRadius: 18))
        .overlay { RoundedRectangle(cornerRadius: 18).strokeBorder(.edge) }
        .animation(.default, value: board.state.asks)
        .sheet(isPresented: $showsOptions) { Options() }
    }
}

private struct Conversation: View {
    let entries: [Entry]

    @State private var place = ScrollPosition(edge: .bottom)
    /// Whoever has scrolled up wants to read there.
    @State private var follows = true

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 12) {
                ForEach(entries) { Bubble(entry: $0).equatable() }
            }
        }
        .scrollPosition($place)
        .defaultScrollAnchor(.bottom, for: .initialOffset)
        // The questions of JARVIS and the keyboard take away room. The end stays where it can be read.
        .defaultScrollAnchor(.bottom, for: .sizeChanges)
        .defaultScrollAnchor(.top, for: .alignment)
        .scrollDismissesKeyboard(.interactively)
        .onScrollGeometryChange(for: Bool.self) { scroll in
            scroll.visibleRect.maxY >= scroll.contentSize.height - 60
        } action: { _, atEnd in
            follows = atEnd
        }
        .onChange(of: entries) {
            if follows { withAnimation { place.scrollTo(edge: .bottom) } }
        }
        .overlay(alignment: .bottomTrailing) {
            if !follows {
                Button("最後まで進む", systemImage: "arrow.down") { withAnimation { place.scrollTo(edge: .bottom) } }
                    .labelStyle(.iconOnly)
                    .buttonStyle(.borderedProminent)
                    .buttonBorderShape(.circle)
                    .foregroundStyle(.ink)
            }
        }
    }
}

/// One thing that was said.
private struct Bubble: View, Equatable {
    let entry: Entry

    var body: some View {
        content
            .padding(.horizontal, entry.kind == .aside ? 4 : 14)
            .padding(.vertical, entry.kind == .aside ? 0 : 10)
            .background(ground, in: .rect(cornerRadius: 14))
            .overlay { RoundedRectangle(cornerRadius: 14).strokeBorder(border) }
            .contextMenu {
                Button("コピー", systemImage: "doc.on.doc") {
                    UIPasteboard.general.string = entry.parts.map(\.text).joined(separator: "\n")
                }
            }
            .frame(maxWidth: .infinity, alignment: entry.kind == .user ? .trailing : .leading)
            .padding(entry.kind == .user ? .leading : .trailing, 28)
    }

    private var content: some View {
        VStack(alignment: .leading, spacing: 8) {
            if !entry.name.isEmpty {
                Text(entry.name).font(.caption.weight(.semibold)).foregroundStyle(.glow)
            }
            ForEach(entry.parts.indices, id: \.self) { number in
                let part = entry.parts[number]
                if part.code {
                    Program(text: part.text)
                } else {
                    Words(text: part.text)
                }
            }
            ForEach(entry.pages.indices, id: \.self) { number in
                let page = entry.pages[number]
                if let url = URL(string: page.address), Web.isPage(url) {
                    Link(destination: url) {
                        Label(page.title, systemImage: "globe").lineLimit(1)
                    }
                    .font(.footnote)
                }
            }
        }
        .foregroundStyle(entry.kind == .aside ? .dim : .bright)
        .font(entry.kind == .aside ? .footnote : .body)
        .environment(\.openURL, OpenURLAction { Web.isPage($0) ? .systemAction : .discarded })
    }

    private var ground: Color {
        switch entry.kind {
        case .user: .ownWords
        case .jarvis: .panel
        case .problem: Color(rgb: 0x2A2213)
        case .opinion, .aside: .clear
        }
    }

    private var border: Color {
        switch entry.kind {
        case .jarvis, .opinion: .line
        case .problem: Color(rgb: 0x7A5A22)
        case .user, .aside: .clear
        }
    }
}

private enum Web {
    /// Anybody may have written the text. Nothing in it opens anything but a page.
    static func isPage(_ url: URL) -> Bool {
        ["http", "https"].contains(url.scheme?.lowercased())
    }
}

/// What an AI has written, with the marks it likes to use.
private struct Words: View {
    let text: String

    var body: some View {
        let blocks = Block.blocks(in: text)
        VStack(alignment: .leading, spacing: 6) {
            ForEach(blocks.indices, id: \.self) { show(blocks[$0]) }
        }
    }

    @ViewBuilder private func show(_ block: Block) -> some View {
        switch block {
        case .words(let words):
            Text(words)
        case .heading(let words):
            Text(words).font(.headline)
        case .item(let mark, let words):
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(mark).foregroundStyle(.glow)
                Text(words)
            }
        case .table(let rows):
            ScrollView(.horizontal) {
                Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 6) {
                    ForEach(rows.indices, id: \.self) { row in
                        GridRow {
                            ForEach(rows[row].indices, id: \.self) { Text(rows[row][$0]) }
                        }
                        Divider()
                    }
                }
            }
        case .rule:
            Divider()
        }
    }
}

/// A program, with a button that copies it.
private struct Program: View {
    let text: String

    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("プログラム").foregroundStyle(.dim)
                Spacer()
                Button(copied ? "コピーしました" : "コピー", systemImage: copied ? "checkmark" : "doc.on.doc") {
                    UIPasteboard.general.string = text
                    copied = true
                }
                .buttonStyle(.borderless)
            }
            .font(.caption)
            ScrollView(.horizontal) {
                Text(text).font(.callout.monospaced()).fixedSize()
            }
        }
        .padding(10)
        .background(Color(rgb: 0x060A12), in: .rect(cornerRadius: 8))
        .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(.line) }
        .task(id: copied) {
            guard copied else { return }
            try? await Task.sleep(for: .seconds(2))
            copied = false
        }
    }
}

/// JARVIS waits for an answer. It can also be said or typed.
private struct YesOrNo: View {
    @Environment(Jarvis.self) private var jarvis

    var body: some View {
        HStack(spacing: 12) {
            Button {
                jarvis.say("はい")
            } label: {
                Text("はい").frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .foregroundStyle(.ink)
            Button {
                jarvis.say("いいえ")
            } label: {
                Text("いいえ").frame(maxWidth: .infinity)
            }
            .buttonStyle(.bordered)
        }
        .controlSize(.large)
        .transition(.opacity)
    }
}

private struct Typing: View {
    @Environment(Jarvis.self) private var jarvis
    @State private var text = ""
    @FocusState private var typing: Bool

    var body: some View {
        HStack(spacing: 10) {
            TextField("JARVIS に話しかける", text: $text)
                .focused($typing)
                .submitLabel(.send)
                .onSubmit(send)
                .padding(.horizontal, 14)
                .frame(minHeight: 46)
                .background(.ground, in: .capsule)
                .overlay { Capsule().strokeBorder(typing ? .glow : .line) }
            Button("送信", systemImage: "arrow.up.circle.fill", action: send)
                .labelStyle(.iconOnly)
                .font(.largeTitle)
                .frame(minWidth: 44, minHeight: 44)
                .disabled(isEmpty)
        }
    }

    private var isEmpty: Bool { text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

    private func send() {
        guard !isEmpty else { return }
        jarvis.say(text)
        text = ""
        // The keyboard on the screen would cover what JARVIS shows now.
        typing = GCKeyboard.coalesced != nil
    }
}
