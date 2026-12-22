// gemini-app core: the pure logic of the driver (argument parsing, model policy, the visibility
// gate and write guard, prompt refs, sidebar labels, transcript parsing). Foundation only, no Accessibility calls, so it is unit
// tested on its own by tests/gemini_app_selftest.swift. main.swift holds the AX layer.
import Foundation

let EXIT_STOP: Int32 = 2, EXIT_BUSY: Int32 = 4, EXIT_EMPTY: Int32 = 5, EXIT_VISIBLE: Int32 = 6

func trim(_ t: String) -> String { t.trimmingCharacters(in: .whitespacesAndNewlines) }
func norm(_ t: String) -> String { trim(t).split(whereSeparator: { $0.isWhitespace }).joined(separator: " ") }
/// CRLF and lone CR become LF: the message box stores LF only, so files are compared after this.
func normalizeNewlines(_ t: String) -> String {
    t.replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n")
}
func firstLine(_ t: String) -> String { norm(String(trim(t).prefix(200))) }

// MARK: - Arguments

struct Invocation: Equatable {
    var cmd: String
    var chat: String?
    var allowCarbon = false
    var args: [String] = []
}
struct UsageError: Error, Equatable { let message: String }

let USAGE = "usage: gemini-app list | new|fill|send|ask|read --chat <name> <file> | status --chat <name> | models | set-model <name> [--allow-carbon] | set-effort <level> | dump [--chat <name>]"

/// Parse and validate the whole command line before anything touches the lock or the app.
func parseArgs(_ argv: [String]) throws -> Invocation {
    guard let cmd = argv.first else { throw UsageError(message: USAGE) }
    var inv = Invocation(cmd: cmd)
    var i = 1
    while i < argv.count {
        let a = argv[i]
        switch a {
        case "--chat":
            guard inv.chat == nil else { throw UsageError(message: "--chat given twice") }
            guard i + 1 < argv.count, !argv[i + 1].hasPrefix("--"), !trim(argv[i + 1]).isEmpty else {
                throw UsageError(message: "--chat needs a name")
            }
            inv.chat = argv[i + 1]; i += 2; continue
        case "--allow-carbon":
            inv.allowCarbon = true
        default:
            if a.hasPrefix("--") { throw UsageError(message: "unknown option \(a)") }
            inv.args.append(a)
        }
        i += 1
    }
    // (chat: required / optional / forbidden, positional count, positional name)
    let spec: [String: (chat: String, n: Int, what: String)] = [
        "list": ("no", 0, ""), "models": ("no", 0, ""),
        "new": ("yes", 1, "<file>"), "fill": ("yes", 1, "<file>"), "send": ("yes", 1, "<file>"),
        "ask": ("yes", 1, "<file>"), "read": ("yes", 1, "<outfile>"), "status": ("yes", 0, ""),
        "set-model": ("no", 1, "<model>"), "set-effort": ("no", 1, "<level>"), "dump": ("opt", 0, ""),
    ]
    guard let s = spec[cmd] else { throw UsageError(message: USAGE) }
    if s.chat == "yes" && inv.chat == nil { throw UsageError(message: "\(cmd) needs --chat <name>") }
    if s.chat == "no" && inv.chat != nil { throw UsageError(message: "\(cmd) takes no --chat") }
    if inv.args.count != s.n {
        throw UsageError(message: s.n == 0 ? "\(cmd) takes no arguments" : "\(cmd) needs exactly one \(s.what)")
    }
    if inv.allowCarbon && cmd != "set-model" { throw UsageError(message: "--allow-carbon only applies to set-model") }
    if cmd == "set-model", let why = carbonRefusal(inv.args[0], allow: inv.allowCarbon) { throw UsageError(message: why) }
    return inv
}

// MARK: - Tree walk

/// Limits for walking the AX tree. Gemini's tree has been seen to loop back on itself (a crash
/// at recursion depth 130,511 on 2026-12-20), so walks are iterative, skip elements already seen
/// and stop with a clear message at these caps instead of overflowing the stack.
let WALK_MAX_DEPTH = 80, WALK_MAX_NODES = 200_000
struct WalkLimit: Error, Equatable {
    let message: String
}
/// Iterative depth-first pre-order walk from `root` (depth 0). `visit` sees each node once, by
/// `id`, with its depth, and returns the children to descend into ([] prunes the subtree); a node
/// reached again (a cycle or a shared child) is not visited again. Throws WalkLimit when a node
/// lies deeper than `maxDepth` or more than `maxNodes` nodes would be visited.
func depthFirst<T, K: Hashable>(_ root: T, id: (T) -> K, maxDepth: Int = WALK_MAX_DEPTH, maxNodes: Int = WALK_MAX_NODES,
                                visit: (T, Int) -> [T]) throws {
    var stack: [(node: T, depth: Int)] = [(root, 0)]
    var seen = Set<K>()
    while let (n, d) = stack.popLast() {
        guard seen.insert(id(n)).inserted else { continue }
        if d > maxDepth {
            throw WalkLimit(message: "the Gemini accessibility tree is deeper than \(maxDepth) levels; touching nothing further")
        }
        if seen.count > maxNodes {
            throw WalkLimit(message: "the Gemini accessibility tree has over \(maxNodes) elements; touching nothing further")
        }
        for c in visit(n, d).reversed() { stack.append((c, d + 1)) }
    }
}
/// Every node under `root` in depth-first pre-order; `skip` prunes a subtree (the node itself is
/// still listed).
func walkTree<T, K: Hashable>(_ root: T, id: (T) -> K, children: (T) -> [T], skip: (T) -> Bool = { _ in false },
                              maxDepth: Int = WALK_MAX_DEPTH, maxNodes: Int = WALK_MAX_NODES) throws -> [T] {
    var out: [T] = []
    try depthFirst(root, id: id, maxDepth: maxDepth, maxNodes: maxNodes) { n, _ in
        out.append(n)
        return skip(n) ? [] : children(n)
    }
    return out
}

// MARK: - Model policy

/// Policy: Neon High for design/code jobs, Helium High for research; Carbon only with --allow-carbon.
let CARBON_POLICY = "Carbon is not used by policy (Neon High for design/code, Helium High for research); pass --allow-carbon to override"
func carbonRefusal(_ label: String, allow: Bool) -> String? {
    (!allow && label.lowercased().contains("carbon")) ? CARBON_POLICY : nil
}
/// The model menu is a popover: it does not open while the window is minimised or the app hidden
/// (measured 2026-12-18), and the driver never acts on a visible window, so models are set by hand.
let MODEL_BY_HAND = "the driver cannot change the model: the model menu only opens on a visible Gemini window, and the driver never acts on a visible window. Set the model and thinking level by hand in the Gemini app (policy: Neon High for design/code, Helium High for research), then minimise it"

// MARK: - Visibility gate and write guard

/// What the user could see of Gemini at one moment. nil = the value could not be read.
struct UIState: Equatable, CustomStringConvertible {
    var geminiFront: Bool   // Gemini is the frontmost / focused app
    var hidden: Bool        // the app is hidden (Cmd-H)
    var minimised: Bool?    // the main window's AXMinimized
    var windows: Int?       // number of Gemini windows
    var description: String {
        "front=\(geminiFront) hidden=\(hidden) minimised=\(minimised.map(String.init) ?? "unreadable") windows=\(windows.map(String.init) ?? "unreadable")"
    }
}
let VISIBLE_MSG = "VISIBLE: Gemini window is on screen; minimise or hide it"
/// The driver only acts when nothing of Gemini can be on screen: the window is minimised or the
/// app hidden, and Gemini is not the front app. An unreadable AXMinimized counts as visible.
func offScreen(_ s: UIState) -> Bool { !s.geminiFront && (s.hidden || s.minimised == true) }

enum GuardStop: Error, Equatable {
    case visible             // the gate failed: exit 6, nothing was touched
    case changed(String)     // the state moved around a write: exit 2, touch nothing further
}

/// Runs every UI write between two looks at the UI state. The state source and the wait are
/// injected, so the logic is unit tested with a fake source (tests/gemini_app_selftest.swift).
/// It never tries to undo a change (re-activating or re-minimising would itself be visible); it
/// only stops.
final class UIGuard {
    let observe: () -> UIState
    let wait: (Double) -> Void
    let settle: Double, step: Double
    private(set) var baseline: UIState?
    init(observe: @escaping () -> UIState, wait: @escaping (Double) -> Void, settle: Double = 0.5, step: Double = 0.05) {
        self.observe = observe; self.wait = wait; self.settle = settle; self.step = step
    }
    /// The visibility gate, once per command before the first write.
    func gate() throws {
        let s = observe()
        guard offScreen(s) else { throw GuardStop.visible }
        baseline = s
    }
    private func check(_ when: String, _ what: String) throws {
        guard let b = baseline else { throw GuardStop.changed("no visibility gate before '\(what)'") }
        let s = observe()
        if s != b || !offScreen(s) { throw GuardStop.changed("\(when) '\(what)': Gemini state \(b) -> \(s)") }
    }
    /// Check, write, then keep checking for `settle` seconds (activation can land late).
    func write<T>(_ what: String, _ body: () -> T) throws -> T {
        try check("before", what)
        let r = body()
        var t = 0.0
        repeat {
            try check("after", what)
            wait(step); t += step
        } while t < settle
        try check("after", what)
        return r
    }
}

// MARK: - Main window lookup

/// An AX error reading Gemini's windows. `code` is the AXError raw value.
struct AXFail: Error, Equatable {
    let code: Int32
    let what: String
    var message: String { "\(what): AX error \(code)" }
}
/// AX errors that a retry cannot fix: the element is gone (Gemini quit), Accessibility is off, or
/// the attribute does not exist. Anything else (-25204 cannot complete = timeout or busy app,
/// -25200 failure) may be transient and is retried.
let AX_FATAL: Set<Int32> = [-25201 /* illegal argument */, -25202 /* invalid element */, -25205 /* attribute unsupported */,
                            -25208 /* not implemented */, -25211 /* API disabled */]
/// One AXWindows entry as read through AX. `sameAsApp`: CFEqual to the application element.
struct WindowEntry<W> {
    let el: W
    let role: String
    let title: String
    let sameAsApp: Bool
    var isApp: Bool { sameAsApp || role == "AXApplication" }
}
/// What AXWindows held on one look, when no usable Gemini window was found in it.
enum WindowsShape: Equatable {
    case empty                  // AXWindows empty (or no value)
    case appOnly                // only the application element (CFEqual or role AXApplication)
    case nonWindow([String])    // entries that are neither windows nor the app element: their roles
    case noMatch([String])      // real windows, none the Gemini main window: their titles
    case unreadable(String)     // a retryable AX error reading AXWindows or an entry
}
/// One read-only look at AXWindows.
enum WindowLook<W> {
    case found(W)
    case missing(WindowsShape)  // retried until the deadline
    case fatal(String)          // stops at once
}
/// Classifies one look. `hasMainUI` (a read-only walk) is only asked about AXWindow entries
/// titled "Gemini…"; the application element never counts as a window.
func classifyWindows<W>(terminated: Bool, listed: Result<[WindowEntry<W>], AXFail>, hasMainUI: (W) -> Bool) -> WindowLook<W> {
    if terminated { return .fatal("Gemini is no longer running") }
    let entries: [WindowEntry<W>]
    switch listed {
    case .failure(let f): return AX_FATAL.contains(f.code) ? .fatal(f.message) : .missing(.unreadable(f.message))
    case .success(let e): entries = e
    }
    if entries.isEmpty { return .missing(.empty) }
    let windows = entries.filter { $0.role == "AXWindow" && !$0.isApp }
    for w in windows where w.title.hasPrefix("Gemini") && hasMainUI(w.el) { return .found(w.el) }
    if !windows.isEmpty { return .missing(.noMatch(windows.map { $0.title })) }
    let others = entries.filter { !$0.isApp }
    return .missing(others.isEmpty ? .appOnly : .nonWindow(others.map { $0.role.isEmpty ? "(no role)" : $0.role }))
}

struct WindowMiss: Error, Equatable {
    let shape: WindowsShape?  // what the last look saw; nil after a fatal look
    let fatal: String?
    let looks: Int
    let seconds: Double
}
/// While Gemini generates with its window minimised, AXWindows can transiently hold only the
/// application element (seen 2026-12-20, mid-generation). So a miss is looked at again, every
/// `interval` seconds, until `budget` seconds have passed on the (monotonic) clock; a wait never
/// runs past the deadline, and each look is told how long it may take (its AX messaging timeout),
/// at least `minLook`. A fatal look stops at once. `look` must be read-only. Look, wait and clock
/// are injected so this is unit tested without Accessibility.
func findWindow<W>(budget: Double = 10, interval: Double = 1.75, minLook: Double = 0.25,
                   look: (_ timeout: Double) -> WindowLook<W>, wait: (Double) -> Void,
                   clock: () -> Double) -> Result<W, WindowMiss> {
    let start = clock(), deadline = start + budget
    var looks = 0
    while true {
        looks += 1
        switch look(max(deadline - clock(), minLook)) {
        case .found(let w): return .success(w)
        case .fatal(let why):
            return .failure(WindowMiss(shape: nil, fatal: why, looks: looks, seconds: clock() - start))
        case .missing(let shape):
            let left = deadline - clock()
            if left <= 0 { return .failure(WindowMiss(shape: shape, fatal: nil, looks: looks, seconds: clock() - start)) }
            wait(min(interval, left))
        }
    }
}

let REOPEN_HINT = "the driver never reopens it. Open it yourself, then minimise it (Cmd-M) instead of closing it; see tools/gemini-app/TEST.md"
func windowMissMessage(_ m: WindowMiss) -> String {
    if let why = m.fatal { return "cannot look for the Gemini window (\(why)); not retrying" }
    let after = "after \(m.looks) looks over \(String(format: "%.0f", m.seconds))s"
    switch m.shape ?? .empty {
    case .empty:
        return "the Gemini window is closed (AXWindows empty \(after)); \(REOPEN_HINT)"
    case .appOnly:
        return "no Gemini window found \(after) (AXWindows lists only the application element): the window is closed, or Accessibility is still not reporting it mid-generation; if the window is minimised, re-run in a moment. Otherwise \(REOPEN_HINT)"
    case .nonWindow(let roles):
        return "no Gemini window found \(after) (AXWindows lists no window, only: \(roles.joined(separator: ", "))); if the window is minimised, re-run in a moment. Otherwise \(REOPEN_HINT)"
    case .noMatch(let titles):
        return "no Gemini main window found \(after) (windows listed: \(titles.map { "'\($0)'" }.joined(separator: ", ")); none is a Gemini window with a message box or sidebar: login/onboarding?); \(REOPEN_HINT)"
    case .unreadable(let why):
        return "cannot read Gemini's windows \(after) (\(why)); Gemini may be hung or busy; re-run in a moment"
    }
}

// MARK: - Prompt refs

/// Every prompt the driver sends ends with a ref line, so `read`/`status` can tell this turn's
/// reply from an earlier one even when prompts share a long prefix.
func makeNonce() -> String { String(format: "%08x", UInt32.random(in: 0...UInt32.max)) }
func refLine(_ nonce: String) -> String { "[ref:\(nonce)]" }
func tagged(_ text: String, _ nonce: String) -> String {
    trim(normalizeNewlines(text)) + "\n\n" + refLine(nonce)
}
func headingHasRef(_ heading: String, _ nonce: String) -> Bool {
    trim(heading).hasSuffix(refLine(nonce))
}
/// Same message-box text, ignoring line-ending style and surrounding whitespace.
func sameText(_ a: String, _ b: String) -> Bool { trim(normalizeNewlines(a)) == trim(normalizeNewlines(b)) }

// MARK: - Sidebar labels

/// Status words Gemini appends to a sidebar row's label ("<title>, Pinned").
let ROW_SUFFIXES = ["Pinned", "Ready", "In progress", "Working", "Generating", "Responding", "Thinking", "Unread", "New"]
let BUSY_TAGS: Set<String> = ["In progress", "Working", "Generating", "Responding", "Thinking"]
func parseLabel(_ label: String) -> (title: String, tags: [String]) {
    var parts = label.components(separatedBy: ", ")
    var tags: [String] = []
    while parts.count > 1, ROW_SUFFIXES.contains(parts.last!) { tags.insert(parts.removeLast(), at: 0) }
    return (parts.joined(separator: ", "), tags)
}

// MARK: - Buttons

func isStopButton(role: String, ident: String, desc: String) -> Bool {
    role == "AXButton" && (ident == "stop_button" || desc == "Stop response")
}
func isSendButton(role: String, ident: String, desc: String, enabled: Bool) -> Bool {
    role == "AXButton" && enabled && (ident == "send_button" || desc == "Submit")
}

// MARK: - Transcript

/// One accessibility element, flattened depth-first (`depth` from the window). `ref` indexes the
/// caller's element array so AX code can act on a node found here.
struct Node {
    var role = "", subrole = "", desc = "", value = "", ident = ""
    var depth = 0
    var ref = 0
}
struct Turn: Equatable {
    var prompt: String     // the prompt heading's text (full prompt, ref line included)
    var reply: String      // Markdown of the reply rows, "" while nothing has rendered
    var finished: Bool     // the reply's action bar (Copy response) is shown
}

let FOOTER = "Gemini is AI and can make mistakes."
/// Labels of UI pieces that can sit inside a reply row but are never reply text.
let CHROME = ["Show thinking", "Hide thinking", "Sources", "Copy code", "Copy", "Good response", "Bad response",
              "Regenerate", "Copy response", "More actions", FOOTER]

/// The chat transcript is a table: one AXRow per prompt, reply or footer. A prompt row's hosting
/// view has an AXHeading as a direct child; reply rows follow it until the next prompt row. Reply
/// text is each direct child's description (Gemini puts the reply's Markdown there, code fences
/// included), or its value, skipping buttons (thinking bubble, Sources) and the action bar.
/// Markdown headings inside a reply are part of that description, never separate AXHeadings.
func parseTranscript(_ nodes: [Node]) -> [Turn] {
    var turns: [Turn] = []
    var i = 0
    while i < nodes.count {
        guard nodes[i].role == "AXRow" else { i += 1; continue }
        let d = nodes[i].depth
        var end = i + 1
        while end < nodes.count, nodes[end].depth > d { end += 1 }
        let row = Array(nodes[(i + 1)..<end])
        i = end
        // Direct children of the row's content view: the shallowest depth under the hosting view.
        guard let host = row.first(where: { $0.subrole == "AXHostingView" }) ?? row.first else { continue }
        var top: [(Node, [Node])] = []   // child and its subtree
        var j = 0
        while j < row.count {
            if row[j].depth == host.depth + 1 {
                var k = j + 1
                while k < row.count, row[k].depth > row[j].depth { k += 1 }
                top.append((row[j], Array(row[(j + 1)..<k])))
                j = k
            } else { j += 1 }
        }
        if let h = top.first(where: { $0.0.role == "AXHeading" }) {
            turns.append(Turn(prompt: h.0.desc.isEmpty ? h.0.value : h.0.desc, reply: "", finished: false))
            continue
        }
        guard !turns.isEmpty else { continue }
        for (n, sub) in top {
            if n.desc == FOOTER || n.value == FOOTER { continue }
            if n.role == "AXButton" { continue }
            if sub.contains(where: { $0.ident == "copy-button" }) || n.ident == "copy-button" {
                turns[turns.count - 1].finished = true
                continue
            }
            var text = n.desc.isEmpty ? n.value : n.desc
            if text.isEmpty {
                // No label on the container: join its text-bearing descendants.
                text = sub.filter { ["AXStaticText", "AXTextArea"].contains($0.role) }
                    .map { $0.value.isEmpty ? $0.desc : $0.value }.filter { !trim($0).isEmpty }
                    .joined(separator: "\n\n")
            }
            text = trim(text.replacingOccurrences(of: "\u{FFFC}", with: ""))
            if text.isEmpty || CHROME.contains(text) { continue }
            let r = turns[turns.count - 1].reply
            turns[turns.count - 1].reply = r.isEmpty ? text : r + "\n\n" + text
        }
    }
    return turns
}

/// Short replies that are Gemini's own error or limit messages, not an answer.
/// ERROR_REPLIES match anywhere in the reply; ERROR_OPENINGS are Gemini's first-person failure
/// templates and match only at the start, so an answer that merely mentions an error is not one.
let ERROR_REPLIES = ["something went wrong", "you've reached your", "you have reached your", "usage limit",
                     "limit reached", "try again later", "i'm having a hard time fulfilling", "unable to process"]
let ERROR_OPENINGS = ["i encountered an error", "i seem to be encountering an error", "i encountered an unexpected error"]
/// Lowercased, trimmed, curly apostrophes (U+2019) folded to '.
func normalisedReply(_ reply: String) -> String {
    reply.lowercased().replacingOccurrences(of: "\u{2019}", with: "'").trimmingCharacters(in: .whitespacesAndNewlines)
}
/// Every error phrase the reply matches (length guard not applied).
func errorPhrases(_ reply: String) -> [String] {
    let r = normalisedReply(reply)
    return ERROR_REPLIES.filter { r.contains($0) } + ERROR_OPENINGS.filter { r.hasPrefix($0) }
}
func errorReply(_ reply: String) -> Bool {
    reply.count < 400 && !errorPhrases(reply).isEmpty
}
