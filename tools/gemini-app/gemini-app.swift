// gemini-app: drive several chats in the Gemini Mac app (com.google.GeminiMacOS) through the
// macOS Accessibility API, so orchestrator jobs can run in parallel, each in its own chat.
//
//   gemini-app list                               sidebar chats (* = selected, [name] = recorded)
//   gemini-app new    --chat <name> <file>        new chat, fill + send the file, record it as <name>
//   gemini-app fill   --chat <name> <file>        put the file's text in the empty message box
//   gemini-app send   --chat <name> <file>        press Send (the box must hold exactly the file)
//   gemini-app ask    --chat <name> <file>        fill + send under one lock (safe for parallel callers)
//   gemini-app read   --chat <name> <file>        write the last reply to <file>; 4 BUSY, 5 EMPTY
//   gemini-app status --chat <name>               BUSY (4) / DONE (0) / EMPTY (5), writes nothing
//   gemini-app models                             models and thinking levels the picker offers
//   gemini-app set-model <name>  [--chat <name>]  pick a model (Auto, Helium, Neon; Carbon needs --allow-carbon)
//   gemini-app set-effort <level> [--chat <name>] pick a thinking level (Low, Medium, High)
//   gemini-app dump [--chat <name>]               structure of the open chat's last turn (debug)
//
// Any failed precondition prints "STOP: <reason>" and exits 2. Every command takes the UI lock
// (flock on ~/.claude/ext-agents/gemini-app/ui.lock), so concurrent callers take turns on the
// UI while replies keep generating in parallel. Chats are recorded by their sidebar conversation
// id (stable across Gemini's renames) plus the latest title seen, in chats.json next to the lock.
import Cocoa
import Darwin

setvbuf(stdout, nil, _IOLBF, 0)

let BUNDLE = "com.google.GeminiMacOS"
let env = ProcessInfo.processInfo.environment
let STATE_DIR = env["GEMINI_APP_DIR"] ?? (NSHomeDirectory() + "/.claude/ext-agents/gemini-app")
let CHATS = STATE_DIR + "/chats.json"
let LOCK = STATE_DIR + "/ui.lock"
let LOCK_TIMEOUT = Double(env["GEMINI_APP_LOCK_TIMEOUT"] ?? "") ?? 300
let EXIT_STOP: Int32 = 2, EXIT_BUSY: Int32 = 4, EXIT_EMPTY: Int32 = 5
// Status words Gemini appends to a sidebar row's label ("<title>, Pinned").
let ROW_SUFFIXES = ["Pinned", "Ready", "In progress", "Working", "Generating", "Responding", "Thinking", "Unread", "New"]

func die(_ m: String) -> Never { print("STOP: \(m)"); exit(EXIT_STOP) }
func note(_ m: String) { FileHandle.standardError.write((m + "\n").data(using: .utf8)!) }
func trim(_ t: String) -> String { t.trimmingCharacters(in: .whitespacesAndNewlines) }
func norm(_ t: String) -> String { trim(t).split(whereSeparator: { $0.isWhitespace }).joined(separator: " ") }
func sleep(_ s: Double) { Thread.sleep(forTimeInterval: s) }

// MARK: - Accessibility helpers

func attr(_ e: AXUIElement, _ k: String) -> AnyObject? {
    var v: CFTypeRef?
    return AXUIElementCopyAttributeValue(e, k as CFString, &v) == .success ? v : nil
}
func str(_ e: AXUIElement, _ k: String) -> String { (attr(e, k) as? String) ?? "" }
func flag(_ e: AXUIElement, _ k: String) -> Bool { (attr(e, k) as? Bool) ?? false }
func kids(_ e: AXUIElement) -> [AXUIElement] { (attr(e, "AXChildren") as? [AXUIElement]) ?? [] }
func role(_ e: AXUIElement) -> String { str(e, "AXRole") }
func desc(_ e: AXUIElement) -> String { str(e, "AXDescription") }
func ident(_ e: AXUIElement) -> String { str(e, "AXIdentifier") }
func value(_ e: AXUIElement) -> String { str(e, "AXValue") }
// MARK: - Focus guard
// The driver must never bring Gemini to the front. Every AX write goes through act()/setValue(),
// which check the frontmost app afterwards; if Gemini took the front, the previous app is
// re-activated (one visible flicker) and the command stops, naming the action that did it.
let FRONT_AT_START = NSWorkspace.shared.frontmostApplication
let GEMINI_WAS_FRONT = FRONT_AT_START?.bundleIdentifier == BUNDLE
func geminiFront() -> Bool { NSWorkspace.shared.frontmostApplication?.bundleIdentifier == BUNDLE }
func guardFocus(_ what: String) {
    if GEMINI_WAS_FRONT { return }  // the user is in Gemini already; nothing to steal
    // Activation is asynchronous; watch briefly after each write.
    let end = Date().addingTimeInterval(0.6)
    while Date() < end {
        if geminiFront() {
            FRONT_AT_START?.activate()
            die("'\(what)' brought Gemini to the front (gave focus back to \(FRONT_AT_START?.localizedName ?? "the previous app")); refusing to continue")
        }
        Thread.sleep(forTimeInterval: 0.05)
    }
}
func axName(_ e: AXUIElement) -> String {
    let d = desc(e), i = ident(e)
    return role(e) + (d.isEmpty ? "" : " '\(d.prefix(40))'") + (i.isEmpty ? "" : " #\(i)")
}
/// Perform an AX action. The return code is advisory only: with the window minimised, AXPress
/// reports kAXErrorFailure (-25200) yet the press takes effect, so callers verify by effect.
func act(_ e: AXUIElement, _ a: String = "AXPress") {
    let label = "\(a) on \(axName(e))"
    let rc = AXUIElementPerformAction(e, a as CFString)
    if rc != .success && env["GEMINI_APP_DEBUG"] != nil { note("\(label): AX error \(rc.rawValue)") }
    guardFocus(label)
}
func setValue(_ e: AXUIElement, _ k: String, _ v: CFTypeRef) -> Bool {
    let ok = AXUIElementSetAttributeValue(e, k as CFString, v) == .success
    guardFocus("set \(k) on \(axName(e))")
    return ok
}
func poll(_ timeout: Double, every: Double = 0.25, _ cond: () -> Bool) -> Bool {
    let end = Date().addingTimeInterval(timeout)
    while true {
        if cond() { return true }
        if Date() > end { return false }
        sleep(every)
    }
}

guard AXIsProcessTrusted() else { die("this terminal is not trusted for Accessibility (System Settings > Privacy & Security > Accessibility)") }
guard let APP = NSRunningApplication.runningApplications(withBundleIdentifier: BUNDLE).first else { die("Gemini is not running") }
let AX = AXUIElementCreateApplication(APP.processIdentifier)
AXUIElementSetMessagingTimeout(AX, 10)

/// Depth-first walk; `skip` prunes a subtree (the element itself is still visited).
func walk(_ root: AXUIElement, skip: (AXUIElement) -> Bool = { _ in false }) -> [AXUIElement] {
    var out: [AXUIElement] = []
    func go(_ e: AXUIElement) {
        out.append(e)
        if skip(e) { return }
        for c in kids(e) { go(c) }
    }
    go(root)
    return out
}
func isSidebar(_ e: AXUIElement) -> Bool { role(e) == "AXOutline" && desc(e) == "Sidebar" }

// MARK: - Lock

var lockFD: Int32 = -1
func takeLock(_ what: String) {
    try? FileManager.default.createDirectory(atPath: STATE_DIR, withIntermediateDirectories: true)
    lockFD = open(LOCK, O_CREAT | O_RDWR, 0o644)
    guard lockFD >= 0 else { die("cannot open lock \(LOCK)") }
    // flock is released by the kernel when the holder exits or dies, so a crashed caller never
    // leaves a stale lock; a live-but-stuck holder is reported after the timeout.
    let start = Date()
    var waited = false
    while flock(lockFD, LOCK_EX | LOCK_NB) != 0 {
        if !waited { note("waiting for UI lock (\(holder()))"); waited = true }
        if Date().timeIntervalSince(start) > LOCK_TIMEOUT {
            die("UI lock held for over \(Int(LOCK_TIMEOUT))s by \(holder())")
        }
        sleep(0.2)
    }
    if waited { note(String(format: "got UI lock after %.1fs", Date().timeIntervalSince(start))) }
    ftruncate(lockFD, 0)
    let info = "pid \(getpid()) \(what) since \(ISO8601DateFormatter().string(from: Date()))\n"
    _ = info.withCString { pwrite(lockFD, $0, strlen($0), 0) }
}
func holder() -> String {
    let t = (try? String(contentsOfFile: LOCK, encoding: .utf8)).map(trim) ?? ""
    return t.isEmpty ? "unknown holder" : t
}

// MARK: - Recorded chats

typealias Entry = [String: String]
func loadChats() -> [String: Entry] {
    guard let d = FileManager.default.contents(atPath: CHATS) else { return [:] }
    guard let o = try? JSONSerialization.jsonObject(with: d) as? [String: Entry] else { die("cannot parse \(CHATS)") }
    return o
}
func saveChats(_ c: [String: Entry]) {
    try? FileManager.default.createDirectory(atPath: STATE_DIR, withIntermediateDirectories: true)
    let d = try! JSONSerialization.data(withJSONObject: c, options: [.prettyPrinted, .sortedKeys])
    try! d.write(to: URL(fileURLWithPath: CHATS), options: .atomic)
}
func updateChat(_ name: String, _ f: (inout Entry) -> Void) {
    var all = loadChats()
    var e = all[name] ?? [:]
    f(&e)
    all[name] = e
    saveChats(all)
}
func now() -> String { ISO8601DateFormatter().string(from: Date()) }

// MARK: - Window, sidebar, composer

func mainWindow() -> AXUIElement {
    func find() -> AXUIElement? {
        for w in (attr(AX, "AXWindows") as? [AXUIElement]) ?? [] where str(w, "AXTitle").hasPrefix("Gemini") {
            if walk(w).contains(where: { desc($0) == "Ask Gemini" || ident($0) == "sidebar_toggle" }) { return w }
        }
        return nil
    }
    if let w = find() { return w }
    // Reopening a closed window (File > Open App, or `open -g`) makes Gemini activate itself and
    // take the front, so the driver never does it. A minimised or hidden window is fine.
    die("the Gemini window is closed (or showing login/onboarding); opening it would bring Gemini to the front. Open it once yourself and minimise it (Cmd-M) instead of closing it; see tools/gemini-app/TEST.md")
}

struct Conv {
    let el: AXUIElement
    let id: String      // e.g. c_846417b23ae0b61d
    let label: String   // full AXDescription, e.g. "Title, Pinned"
    let title: String   // label without status suffixes
    let tags: [String]  // stripped suffixes
    let selected: Bool
}
func sidebar(_ w: AXUIElement) -> AXUIElement {
    var o = walk(w).first(where: isSidebar)
    if o == nil, let t = walk(w).first(where: { ident($0) == "sidebar_toggle" }) {
        note("sidebar hidden; showing it")
        act(t)
        _ = poll(5) { o = walk(w).first(where: isSidebar); return o != nil }
    }
    guard let out = o else { die("sidebar not found") }
    return out
}
func parseLabel(_ label: String) -> (String, [String]) {
    var parts = label.components(separatedBy: ", ")
    var tags: [String] = []
    while parts.count > 1, ROW_SUFFIXES.contains(parts.last!) { tags.insert(parts.removeLast(), at: 0) }
    return (parts.joined(separator: ", "), tags)
}
func conversations(_ w: AXUIElement) -> [Conv] {
    let prefix = "sidebar.conversation."
    return walk(sidebar(w)).filter { role($0) == "AXButton" && ident($0).hasPrefix(prefix) }.map {
        let label = desc($0)
        let (t, tags) = parseLabel(label)
        return Conv(el: $0, id: String(ident($0).dropFirst(prefix.count)), label: label, title: t, tags: tags,
                    selected: flag($0, "AXSelected"))
    }
}
/// Everything in the window except the sidebar's rows.
func content(_ w: AXUIElement) -> [AXUIElement] { walk(w, skip: isSidebar).filter { !isSidebar($0) } }
func composer(_ items: [AXUIElement]) -> AXUIElement {
    let box = items.filter { role($0) == "AXTextArea" && desc($0) == "Ask Gemini" }
    guard box.count == 1 else { die("found \(box.count) message boxes (login, usage-limit or another screen may be showing)") }
    return box[0]
}
func boxText(_ box: AXUIElement) -> String {
    let v = value(box)
    return (v == "Ask Gemini" || trim(v).isEmpty) ? "" : v
}
func isStop(_ e: AXUIElement) -> Bool {
    role(e) == "AXButton" && (ident(e) == "stop_button" || desc(e).lowercased().hasPrefix("stop"))
}
func busy(_ items: [AXUIElement]) -> Bool { items.contains(where: isStop) }
func sendButtons(_ items: [AXUIElement]) -> [AXUIElement] {
    items.filter { role($0) == "AXButton" && (desc($0).lowercased().hasPrefix("send") || ident($0).lowercased().contains("send")) }
}
/// Prompt headings of the open chat, in order.
func headings(_ items: [AXUIElement]) -> [Int] { items.indices.filter { role(items[$0]) == "AXHeading" } }

// MARK: - Chat selection

func entry(_ name: String) -> Entry {
    guard let e = loadChats()[name] else { die("no chat recorded as '\(name)' (create it with: gemini-app new --chat \(name) <file>)") }
    guard e["id"] != nil else { die("chat '\(name)' has no conversation id in \(CHATS)") }
    return e
}

/// Select the recorded chat in the sidebar, wait until its content is shown, and return the window.
@discardableResult func select(_ name: String) -> AXUIElement {
    let e = entry(name)
    let id = e["id"]!
    let w = mainWindow()
    var conv = conversations(w).first { $0.id == id }
    guard let c = conv else {
        die("chat '\(name)' (\(id), last title '\(e["title"] ?? "")') is not in the sidebar (deleted, or scrolled out of the loaded list)")
    }
    if c.title != e["title"] { updateChat(name) { $0["title"] = c.title } }
    if !c.selected {
        act(c.el, "AXScrollToVisible")
        act(c.el)
        guard poll(10, { conv = conversations(w).first { $0.id == id }; return conv?.selected ?? false }) else {
            die("chat '\(name)' did not become selected")
        }
    }
    // The transcript loads asynchronously after a switch; wait for its first prompt heading.
    _ = poll(10) { !headings(content(w)).isEmpty }
    guard conversations(w).first(where: { $0.selected })?.id == id else { die("a different chat is open") }
    return w
}

// MARK: - Commands

func readText(_ path: String) -> String {
    guard let t = try? String(contentsOfFile: path, encoding: .utf8) else { die("cannot read \(path)") }
    guard !trim(t).isEmpty else { die("\(path) is empty") }
    return t
}

func fill(_ w: AXUIElement, _ text: String) {
    let box = composer(content(w))
    let cur = boxText(box)
    guard cur.isEmpty else { die("message box already has text (\(cur.count) chars)") }
    guard setValue(box, "AXValue", text as CFTypeRef) else {
        die("could not set the message box text")
    }
    var now = ""
    let ok = poll(3) { now = boxText(composer(content(w))); return trim(now) == trim(text) }
    guard ok else { die("message box does not match the file after filling (box \(now.count) chars, file \(text.count))") }
    print("FILLED \(text.count) chars")
}

func send(_ w: AXUIElement, _ text: String) {
    let items = content(w)
    guard trim(boxText(composer(items))) == trim(text) else { die("message box does not match the file") }
    guard !busy(items) else { die("chat is still generating a reply") }
    let b = sendButtons(items)
    guard b.count == 1 else { die("found \(b.count) send buttons") }
    act(b[0])
    // Sent once the box clears (a reply then starts streaming).
    guard poll(10, { boxText(composer(content(w))).isEmpty }) else { die("message box did not clear after Send") }
    print("SENT")
}

func firstLine(_ t: String) -> String { norm(String(trim(t).prefix(200))) }

/// The last reply as Markdown: the description of the reply's container group when present,
/// otherwise its AXTextAreas (code areas fenced with their language) and AXStaticText. The reply ends at its
/// action bar (Copy response) or the "Gemini is AI…" footer, which are never part of it.
let FOOTER = "Gemini is AI and can make mistakes."
func lastReply(_ items: [AXUIElement], _ h: Int) -> String {
    var out = ""
    var biggest = ""
    for e in items[(h + 1)...] {
        let r = role(e), d = desc(e)
        if r == "AXHeading" || ident(e) == "copy-button" || d == FOOTER || value(e) == FOOTER { break }
        if r == "AXGroup", d.count > biggest.count { biggest = d }
        if r == "AXTextArea" && d != "Ask Gemini" {
            let v = value(e)
            if trim(v).isEmpty { continue }
            out += d.isEmpty ? v + "\n\n" : "```" + d.lowercased() + "\n" + v + "\n```\n\n"
        } else if r == "AXStaticText" {
            let v = value(e).isEmpty ? d : value(e)
            if !trim(v).isEmpty { out += v + "\n\n" }
        }
    }
    // The reply's container group describes the whole reply as Markdown (code fences included);
    // the text areas show embedded blocks only as U+FFFC placeholders. Prefer the group.
    let joined = trim(out.replacingOccurrences(of: "\u{FFFC}", with: ""))
    let md = trim(biggest)
    return md.count >= joined.count ? md : joined
}

/// Index of the heading for the recorded prompt (the last heading), verified against the record.
func promptHeading(_ name: String, _ items: [AXUIElement]) -> Int? {
    guard let h = headings(items).last else { return nil }
    if let want = entry(name)["last_prompt"], !want.isEmpty {
        let got = norm(desc(items[h]))
        let n = min(40, want.count, got.count)
        guard n > 0, got.prefix(n) == want.prefix(n) else {
            die("last prompt in '\(name)' is not the one recorded ('\(got.prefix(40))' vs '\(want.prefix(40))')")
        }
    }
    return h
}

enum State { case busy, empty, done(String) }
func state(_ name: String, _ w: AXUIElement) -> State {
    let items = content(w)
    if busy(items) { return .busy }
    guard let h = promptHeading(name, items) else { return .empty }
    let r = lastReply(items, h)
    return r.isEmpty ? .empty : .done(r)
}

func listCmd() {
    let w = mainWindow()
    let byID = Dictionary(loadChats().compactMap { k, v in v["id"].map { ($0, k) } }, uniquingKeysWith: { a, _ in a })
    for c in conversations(w) {
        var line = (c.selected ? "* " : "  ") + c.title
        if !c.tags.isEmpty { line += "  (" + c.tags.joined(separator: ", ") + ")" }
        if let n = byID[c.id] { line += "  [\(n)]" }
        print(line)
    }
}

func newCmd(_ name: String, _ file: String) {
    let text = readText(file)
    if loadChats()[name] != nil { die("a chat is already recorded as '\(name)'") }
    let w = mainWindow()
    let before = Set(conversations(w).map { $0.id })
    guard let nb = content(w).first(where: { role($0) == "AXButton" && desc($0) == "New chat" }) else { die("New chat button not found") }
    act(nb)
    guard poll(10, { !conversations(w).contains(where: { $0.selected }) && headings(content(w)).isEmpty }) else {
        die("New chat did not open an empty chat")
    }
    fill(w, text)
    send(w, text)
    var conv: Conv?
    guard poll(60, every: 0.5, { conv = conversations(w).first { $0.selected && !before.contains($0.id) }; return conv != nil }) else {
        die("sent, but the new chat did not appear in the sidebar within 60s; it is NOT recorded as '\(name)'")
    }
    let c = conv!
    updateChat(name) {
        $0["id"] = c.id; $0["title"] = c.title; $0["created"] = now()
        $0["last_prompt"] = firstLine(text); $0["sent"] = now()
    }
    print("NEW '\(name)' -> \(c.id) '\(c.title)'")
}

/// Popover helpers for the model picker.
func popovers(_ w: AXUIElement) -> [AXUIElement] { walk(w, skip: isSidebar).filter { role($0) == "AXPopover" } }
func closePopovers(_ w: AXUIElement) {
    for _ in 0..<4 {
        let open = popovers(w)
        guard let p = open.last else { return }
        act(p, "AXCancel")
        _ = poll(2) { popovers(w).count < open.count }
    }
}
func pickerButtons(_ p: AXUIElement) -> [AXUIElement] {
    kids(p).flatMap { kids($0) }.filter { role($0) == "AXButton" }
}
let MODEL_BY_HAND = "the model menu is a popover and cannot open while the Gemini window is minimised (hiding the app does not help: measured 2026-12-18). Set the model and thinking level by hand in the Gemini app (policy: Neon High for design/code, Helium High for research)"
func openModelPicker(_ w: AXUIElement) -> AXUIElement {
    // Checked before touching anything: a press on the selector would do nothing but leave state behind.
    if flag(w, "AXMinimized") { die(MODEL_BY_HAND) }
    closePopovers(w)
    guard let sel = content(w).first(where: { ident($0) == "tab_stop_model_selector" }) else { die("model selector not found") }
    act(sel)
    var p: AXUIElement?
    guard poll(5, { p = popovers(w).first; return p != nil }) else {
        die("model menu did not open")
    }
    return p!
}
func openEffort(_ w: AXUIElement, _ menu: AXUIElement) -> AXUIElement {
    guard let t = pickerButtons(menu).first(where: { desc($0) == "Thinking level" }) else {
        closePopovers(w); die("this model offers no thinking level")
    }
    act(t)
    var p: AXUIElement?
    guard poll(5, { p = popovers(w).first(where: { pickerButtons($0).allSatisfy { desc($0) != "Thinking level" } && !pickerButtons($0).isEmpty }); return p != nil }) else {
        closePopovers(w); die("thinking level menu did not open")
    }
    return p!
}
func selectorLabel(_ w: AXUIElement) -> String {
    let d = content(w).first(where: { ident($0) == "tab_stop_model_selector" }).map(desc) ?? ""
    return d.replacingOccurrences(of: ", Choose model", with: "")
}
func modelsCmd() {
    let w = mainWindow()
    let m = openModelPicker(w)
    print("current: \(selectorLabel(w))")
    for b in pickerButtons(m) where desc(b) != "Thinking level" {
        print((flag(b, "AXSelected") ? "* " : "  ") + "model: " + desc(b))
    }
    if pickerButtons(m).contains(where: { desc($0) == "Thinking level" }) {
        let e = openEffort(w, m)
        for b in pickerButtons(e) { print((flag(b, "AXSelected") ? "* " : "  ") + "effort: " + desc(b)) }
    } else {
        print("  (no thinking level for this model)")
    }
    closePopovers(w)
}
/// One button whose label has a comma-separated part equal to `want` (case-insensitive).
func matchOne(_ bs: [AXUIElement], _ want: String, _ what: String, _ w: AXUIElement) -> AXUIElement {
    let hits = bs.filter { desc($0).components(separatedBy: ", ").contains { $0.lowercased() == want.lowercased() } }
    guard hits.count == 1 else {
        closePopovers(w)
        die("\(hits.count) \(what) entries match '\(want)'; offered: " + bs.map(desc).joined(separator: " | "))
    }
    return hits[0]
}
func setModelCmd(_ want: String, _ chat: String?) {
    // Policy: Neon High for design/code jobs, Helium High for research; Carbon only on request.
    if want.lowercased() == "carbon" && !allowCarbon { die("Carbon is not used by policy (Neon High for design/code, Helium High for research); pass --allow-carbon to override") }
    let w = chat.map { select($0) } ?? mainWindow()
    let m = openModelPicker(w)
    let b = matchOne(pickerButtons(m).filter { desc($0) != "Thinking level" }, want, "model", w)
    act(b)
    _ = poll(3) { popovers(w).isEmpty }
    closePopovers(w)
    let now = selectorLabel(w)
    guard now.lowercased().contains(want.lowercased()) else { die("model selector shows '\(now)' after choosing '\(want)'") }
    print("MODEL \(now)")
}
func setEffortCmd(_ want: String, _ chat: String?) {
    let w = chat.map { select($0) } ?? mainWindow()
    let m = openModelPicker(w)
    let e = openEffort(w, m)
    act(matchOne(pickerButtons(e), want, "thinking level", w))
    _ = poll(3) { popovers(w).isEmpty }
    closePopovers(w)
    let now = selectorLabel(w)
    guard now.lowercased().contains(want.lowercased()) else { die("model selector shows '\(now)' after choosing '\(want)'") }
    print("EFFORT \(now)")
}

func dumpCmd(_ w: AXUIElement) {
    let items = content(w)
    print("window: \(str(w, "AXTitle"))  busy: \(busy(items))  box: \(boxText(composer(items)).count) chars")
    for c in conversations(w) where c.selected { print("selected: \(c.id) label='\(c.label)'") }
    let hs = headings(items)
    print("headings: \(hs.count)")
    let from = hs.last ?? 0
    for e in items[from...] {
        let d = desc(e), v = value(e), t = str(e, "AXTitle")
        if (d + v + t + ident(e)).isEmpty { continue }
        func cut(_ s: String) -> String { String(s.prefix(70)).replacingOccurrences(of: "\n", with: " ") }
        print("\(role(e)) | t:\(cut(t)) | d:\(cut(d)) (\(d.count)) | v:\(cut(v)) (\(v.count)) | id:\(ident(e))")
    }
}

// MARK: - Main

var args = Array(CommandLine.arguments.dropFirst())
let usage = "usage: gemini-app list | new|fill|send|ask|read --chat <name> <file> | status --chat <name> | models | set-model <name> [--chat <name>] | set-effort <level> [--chat <name>] | dump [--chat <name>]"
guard let cmd = args.first else { die(usage) }
args.removeFirst()
var chat: String?
let allowCarbon = args.contains("--allow-carbon")
args.removeAll { $0 == "--allow-carbon" }
if let i = args.firstIndex(of: "--chat") {
    guard i + 1 < args.count else { die("--chat needs a name") }
    chat = args[i + 1]
    args.removeSubrange(i...(i + 1))
}
func needChat() -> String { guard let c = chat, !c.isEmpty else { die("\(cmd) needs --chat <name>") }; return c }
func needArg(_ what: String) -> String { guard args.count == 1 else { die("\(cmd) needs exactly one \(what)") }; return args[0] }

takeLock(([cmd] + CommandLine.arguments.dropFirst(2)).joined(separator: " "))
switch cmd {
case "list":
    listCmd()
case "new":
    newCmd(needChat(), needArg("<file>"))
case "fill":
    let name = needChat(), text = readText(needArg("<file>"))
    fill(select(name), text)
case "send", "ask":
    let name = needChat(), text = readText(needArg("<file>"))
    let w = select(name)
    if cmd == "ask" {
        guard !busy(content(w)) else { die("chat is still generating a reply") }
        fill(w, text)
    }
    send(w, text)
    updateChat(name) { $0["last_prompt"] = firstLine(text); $0["sent"] = now() }
case "read":
    let name = needChat(), out = needArg("<outfile>")
    switch state(name, select(name)) {
    case .busy: print("BUSY"); exit(EXIT_BUSY)
    case .empty: print("EMPTY"); exit(EXIT_EMPTY)
    case .done(let r):
        do { try (r + "\n").write(toFile: out, atomically: true, encoding: .utf8) } catch { die("cannot write \(out)") }
        print("SAVED \(r.count) chars to \(out)")
    }
case "status":
    let name = needChat()
    guard args.isEmpty else { die("status takes no file") }
    switch state(name, select(name)) {
    case .busy: print("BUSY"); exit(EXIT_BUSY)
    case .empty: print("EMPTY"); exit(EXIT_EMPTY)
    case .done: print("DONE")
    }
case "models":
    modelsCmd()
case "set-model":
    setModelCmd(needArg("<model>"), chat)
case "set-effort":
    setEffortCmd(needArg("<level>"), chat)
case "dump":
    dumpCmd(chat.map { select($0) } ?? mainWindow())
default:
    die(usage)
}
