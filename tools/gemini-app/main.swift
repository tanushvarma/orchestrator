// gemini-app: drive several chats in the Gemini Mac app (com.google.GeminiMacOS) through the
// macOS Accessibility API, so orchestrator jobs can run in parallel, each in its own chat.
//
//   gemini-app list                               sidebar chats (* = selected, [name] = recorded)
//   gemini-app new    --chat <name> <file>        new chat, fill + send the file, record it as <name>
//   gemini-app ask    --chat <name> <file>        fill + send under one lock (the way to send a follow-up)
//   gemini-app fill   --chat <name> <file>        only fill the empty message box (debugging; prefer ask)
//   gemini-app send   --chat <name> <file>        only press Send on a box filled by `fill` (prefer ask)
//   gemini-app read   --chat <name> <file>        write the last reply to <file>; 4 BUSY, 5 EMPTY
//   gemini-app status --chat <name>               BUSY (4) / DONE (0) / EMPTY (5), writes nothing
//   gemini-app models                             the model and thinking level shown in the open chat
//   gemini-app set-model | set-effort             always STOP: set the model by hand (see MODEL_BY_HAND)
//   gemini-app dump [--chat <name>]               structure of the open chat's last turn (debug)
//
// Any failed precondition prints "STOP: <reason>" and exits 2. Every command that touches the app
// takes the UI lock (flock on ~/.claude/ext-agents/gemini-app/ui.lock), so concurrent callers take
// turns on the UI while replies keep generating in parallel. Chats are recorded by their sidebar
// conversation id (stable across Gemini's renames) in chats.json next to the lock. Every prompt
// sent ends with a "[ref:<8 hex>]" line, recorded per chat, so read/status only ever return the
// reply to the prompt this driver sent last.
//
// Visibility rule: a job must have no visible effect on the Mac. Every command that talks to the
// app first requires the Gemini window minimised or the app hidden (and Gemini not frontmost);
// otherwise it prints "VISIBLE: ..." and exits 6 without touching anything, so callers wait and
// retry. Every AX write runs inside UIGuard (core.swift): the front app, Gemini's hidden flag, the
// window's AXMinimized and the window count are read before and after it, and any change stops
// the command (exit 2) with nothing further touched. The driver never activates, unhides,
// unminimises, raises, opens, closes or deletes anything, and never tries to undo a change.
// Pure logic lives in core.swift; bin/gemini-app compiles core.swift + main.swift.
import Cocoa
import Darwin

setvbuf(stdout, nil, _IOLBF, 0)

let BUNDLE = "com.google.GeminiMacOS"
let env = ProcessInfo.processInfo.environment
let STATE_DIR = env["GEMINI_APP_DIR"] ?? (NSHomeDirectory() + "/.claude/ext-agents/gemini-app")
let CHATS = STATE_DIR + "/chats.json"
let LOCK = STATE_DIR + "/ui.lock"
/// After a send, a turn that has not rendered yet reads as BUSY for this long instead of failing.
let SENT_GRACE = 120.0

func die(_ m: String) -> Never { print("STOP: \(m)"); exit(EXIT_STOP) }
func note(_ m: String) {
    let d = Data((m + "\n").utf8)
    _ = d.withUnsafeBytes { write(2, $0.baseAddress, d.count) }  // never throws, even on a closed stderr
}
/// Wait while letting the main run loop turn. NSWorkspace.frontmostApplication and
/// NSRunningApplication.isHidden are refreshed only on a run-loop turn; a CLI that just sleeps
/// keeps seeing the value from its first read (measured 2026-12-18: a plain sleep loop never saw
/// the front app change, a pumping loop saw it within 0.05 s).
func pump(_ seconds: Double) {
    let end = Date().addingTimeInterval(seconds)
    repeat {
        if !RunLoop.main.run(mode: .default, before: min(end, Date().addingTimeInterval(0.05))) {
            Thread.sleep(forTimeInterval: 0.02)  // no run-loop sources: the turn returned at once
        }
    } while Date() < end
}
func sleep(_ s: Double) { pump(s) }
func errText(_ e: Int32) -> String { String(cString: strerror(e)) }

var APP: NSRunningApplication!  // bound after the lock is taken
var AX: AXUIElement!
var WIN: AXUIElement?           // the main window, once found

// MARK: - Accessibility helpers

func attr(_ e: AXUIElement, _ k: String) -> AnyObject? {
    var v: CFTypeRef?
    return AXUIElementCopyAttributeValue(e, k as CFString, &v) == .success ? v : nil
}
func str(_ e: AXUIElement, _ k: String) -> String { (attr(e, k) as? String) ?? "" }
func flag(_ e: AXUIElement, _ k: String) -> Bool { (attr(e, k) as? Bool) ?? false }
/// For values a safety decision rests on: an AX error stops the command instead of reading as "".
func strictString(_ e: AXUIElement, _ k: String) -> String {
    var v: CFTypeRef?
    let rc = AXUIElementCopyAttributeValue(e, k as CFString, &v)
    if rc == .noValue { return "" }
    guard rc == .success else { die("cannot read \(k) (AX error \(rc.rawValue))") }
    return (v as? String) ?? ""
}
func kids(_ e: AXUIElement) -> [AXUIElement] { (attr(e, "AXChildren") as? [AXUIElement]) ?? [] }
func role(_ e: AXUIElement) -> String { str(e, "AXRole") }
func desc(_ e: AXUIElement) -> String { str(e, "AXDescription") }
func ident(_ e: AXUIElement) -> String { str(e, "AXIdentifier") }

/// An AXUIElement keyed by identity (CFEqual/CFHash), so a walk can tell an element it has seen.
struct AXKey: Hashable {
    let e: AXUIElement
    static func == (a: AXKey, b: AXKey) -> Bool { CFEqual(a.e, b.e) }
    func hash(into h: inout Hasher) { h.combine(CFHash(e)) }
}
/// Depth-first walk (core.swift `walkTree`); `skip` prunes a subtree (the element itself is still
/// visited). A cycle is walked once; hitting a walk cap stops the command.
func walk(_ root: AXUIElement, skip: (AXUIElement) -> Bool = { _ in false }) -> [AXUIElement] {
    do { return try walkTree(root, id: AXKey.init, children: kids, skip: skip) } catch { die(walkStop(error)) }
}
func walkStop(_ error: Error) -> String { (error as? WalkLimit)?.message ?? "accessibility walk failed: \(error)" }
func isSidebar(_ e: AXUIElement) -> Bool { role(e) == "AXOutline" && desc(e) == "Sidebar" }

/// The window's content (sidebar rows pruned) as flat nodes, one AX round trip per element.
struct Snap {
    let els: [AXUIElement]
    let nodes: [Node]
    func el(_ n: Node) -> AXUIElement { els[n.ref] }
}
func snapshot(_ w: AXUIElement) -> Snap {
    let keys = ["AXRole", "AXSubrole", "AXDescription", "AXValue", "AXIdentifier", "AXChildren"] as CFArray
    var els: [AXUIElement] = [], nodes: [Node] = []
    do {
        try depthFirst(w, id: AXKey.init) { e, depth in
            var vals: CFArray?
            guard AXUIElementCopyMultipleAttributeValues(e, keys, [], &vals) == .success,
                  let a = vals as? [AnyObject], a.count == 6 else { return [] }
            let n = Node(role: (a[0] as? String) ?? "", subrole: (a[1] as? String) ?? "", desc: (a[2] as? String) ?? "",
                         value: (a[3] as? String) ?? "", ident: (a[4] as? String) ?? "", depth: depth, ref: els.count)
            els.append(e); nodes.append(n)
            if n.role == "AXOutline" && n.desc == "Sidebar" { return [] }
            return (a[5] as? [AXUIElement]) ?? []
        }
    } catch { die(walkStop(error)) }
    return Snap(els: els, nodes: nodes)
}

// MARK: - Guarded writes

/// The live UI state for the guard. Two sources for the front app: NSWorkspace (run loop pumped)
/// and the system-wide AXFocusedApplication; either one naming Gemini counts.
func observeUI() -> UIState {
    pump(0)
    var front = NSWorkspace.shared.frontmostApplication?.processIdentifier == APP.processIdentifier || APP.isActive
    var f: CFTypeRef?
    if AXUIElementCopyAttributeValue(AXUIElementCreateSystemWide(), "AXFocusedApplication" as CFString, &f) == .success,
       let fe = f, CFGetTypeID(fe) == AXUIElementGetTypeID() {
        var pid: pid_t = 0
        if AXUIElementGetPid(fe as! AXUIElement, &pid) == .success, pid == APP.processIdentifier { front = true }
    }
    var minimised: Bool?
    if let w = WIN {
        var v: CFTypeRef?
        if AXUIElementCopyAttributeValue(w, "AXMinimized" as CFString, &v) == .success { minimised = v as? Bool }
    }
    var ws: CFTypeRef?
    let windows = AXUIElementCopyAttributeValue(AX, "AXWindows" as CFString, &ws) == .success ? (ws as? [AXUIElement])?.count : nil
    return UIState(geminiFront: front, hidden: APP.isHidden, minimised: minimised, windows: windows)
}
let GUARD = UIGuard(observe: observeUI, wait: pump)
/// The visibility gate: exit 6 unless nothing of Gemini can be on screen.
func gate() {
    do { try GUARD.gate() } catch {
        note("gemini-app: \(observeUI())")
        print(VISIBLE_MSG); exit(EXIT_VISIBLE)
    }
}
func axName(_ e: AXUIElement) -> String {
    let d = desc(e), i = ident(e)
    return role(e) + (d.isEmpty ? "" : " '\(d.prefix(40))'") + (i.isEmpty ? "" : " #\(i)")
}
/// Every AX write goes through here (UIGuard: state checked before and after, any change stops).
func guarded<T>(_ what: String, _ write: () -> T) -> T {
    do { return try GUARD.write(what, write) } catch GuardStop.changed(let why) {
        die("\(why); stopping and touching nothing further")
    } catch { die("guard: \(error)") }
}
/// Perform an AX action. The return code is advisory only: with the window minimised, AXPress
/// reports kAXErrorFailure (-25200) yet the press takes effect, so callers verify by effect.
func act(_ e: AXUIElement, _ a: String = "AXPress") {
    let label = "\(a) on \(axName(e))"
    let rc = guarded(label) { AXUIElementPerformAction(e, a as CFString) }
    if rc != .success && env["GEMINI_APP_DEBUG"] != nil { note("\(label): AX error \(rc.rawValue)") }
}
func setValue(_ e: AXUIElement, _ k: String, _ v: CFTypeRef) -> Bool {
    guarded("set \(k) on \(axName(e))") { AXUIElementSetAttributeValue(e, k as CFString, v) } == .success
}
func poll(_ timeout: Double, every: Double = 0.25, _ cond: () -> Bool) -> Bool {
    let end = Date().addingTimeInterval(timeout)
    while true {
        if cond() { return true }
        if Date() > end { return false }
        sleep(every)
    }
}

// MARK: - Lock

func lockTimeout() -> Double {
    guard let s = env["GEMINI_APP_LOCK_TIMEOUT"] else { return 300 }
    guard let d = Double(s), d.isFinite, d >= 0 else { die("GEMINI_APP_LOCK_TIMEOUT must be a number of seconds >= 0, got '\(s)'") }
    return d
}
var lockFD: Int32 = -1
func takeLock(_ what: String, timeout: Double) {
    do { try FileManager.default.createDirectory(atPath: STATE_DIR, withIntermediateDirectories: true) }
    catch { die("cannot create \(STATE_DIR): \(error.localizedDescription)") }
    // flock is released by the kernel when the holder exits or dies, so a crashed caller never
    // leaves a stale lock; a live-but-stuck holder is reported after the timeout.
    let start = Date()
    var waited = false
    while true {
        let fd = open(LOCK, O_CREAT | O_RDWR | O_CLOEXEC, 0o600)
        guard fd >= 0 else { die("cannot open lock \(LOCK): \(errText(errno))") }
        if flock(fd, LOCK_EX | LOCK_NB) == 0 {
            // If someone removed or replaced ui.lock while we waited, our lock is on a dead inode.
            var a = stat(), b = stat()
            if fstat(fd, &a) == 0, stat(LOCK, &b) == 0, a.st_ino == b.st_ino, a.st_dev == b.st_dev {
                lockFD = fd
                break
            }
            close(fd)
            continue
        }
        let err = errno
        close(fd)
        guard err == EWOULDBLOCK else { die("cannot lock \(LOCK): \(errText(err))") }
        if !waited { note("waiting for UI lock (\(holder()))"); waited = true }
        if Date().timeIntervalSince(start) > timeout { die("UI lock held for over \(Int(timeout))s by \(holder())") }
        Thread.sleep(forTimeInterval: 0.2)
    }
    if waited { note(String(format: "got UI lock after %.1fs", Date().timeIntervalSince(start))) }
    ftruncate(lockFD, 0)
    let info = "pid \(getpid()) \(what) since \(ISO8601DateFormatter().string(from: Date()))\n"
    _ = info.withCString { pwrite(lockFD, $0, strlen($0), 0) }
}
/// Who holds the lock, as last written. Read without the lock, so it can name the previous
/// holder for a moment after a hand-over; it is only used in messages.
func holder() -> String {
    let t = (try? String(contentsOfFile: LOCK, encoding: .utf8)).map(trim) ?? ""
    return t.isEmpty ? "unknown holder" : t
}

// MARK: - Recorded chats

typealias Entry = [String: String]
func loadChats() -> [String: Entry] {
    let d: Data
    do { d = try Data(contentsOf: URL(fileURLWithPath: CHATS)) } catch {
        let e = error as NSError
        let missing = (e.domain == NSCocoaErrorDomain && e.code == NSFileReadNoSuchFileError)
            || (e.domain == NSPOSIXErrorDomain && e.code == Int(ENOENT))
        if missing { return [:] }
        die("cannot read \(CHATS): \(e.localizedDescription)")
    }
    guard let o = try? JSONSerialization.jsonObject(with: d) as? [String: Entry] else { die("cannot parse \(CHATS)") }
    return o
}
func saveChats(_ c: [String: Entry]) {
    do {
        try FileManager.default.createDirectory(atPath: STATE_DIR, withIntermediateDirectories: true)
        let d = try JSONSerialization.data(withJSONObject: c, options: [.prettyPrinted, .sortedKeys])
        try d.write(to: URL(fileURLWithPath: CHATS), options: .atomic)
    } catch { die("cannot write \(CHATS): \(error.localizedDescription)") }
}
func updateChat(_ name: String, _ f: (inout Entry) -> Void) {
    var all = loadChats()
    var e = all[name] ?? [:]
    f(&e)
    all[name] = e
    saveChats(all)
}
func now() -> String { ISO8601DateFormatter().string(from: Date()) }
func age(_ stamp: String?) -> Double {
    guard let s = stamp, let d = ISO8601DateFormatter().date(from: s) else { return .infinity }
    return Date().timeIntervalSince(d)
}

// MARK: - Window, sidebar, composer

/// AX messaging timeout for the app outside window lookup (AXUIElementSetMessagingTimeout).
let AX_TIMEOUT: Float = 10
/// Reads an attribute, keeping the AX error: no value reads as nil, any other error fails.
func readAttr(_ e: AXUIElement, _ k: String, _ what: String) -> Result<AnyObject?, AXFail> {
    var v: CFTypeRef?
    let rc = AXUIElementCopyAttributeValue(e, k as CFString, &v)
    if rc == .success { return .success(v) }
    if rc == .noValue { return .success(nil) }
    return .failure(AXFail(code: rc.rawValue, what: what))
}
/// AXWindows with each entry's role, title and identity, or the first AX error.
func readWindows() -> Result<[WindowEntry<AXUIElement>], AXFail> {
    Result {
        guard let raw = try readAttr(AX, "AXWindows", "AXWindows").get() else { return [] }
        guard let listed = raw as? [AXUIElement] else { throw AXFail(code: -25200, what: "AXWindows is not a list of elements") }
        return try listed.enumerated().map { i, w in
            WindowEntry(el: w, role: (try readAttr(w, "AXRole", "AXRole of AXWindows[\(i)]").get() as? String) ?? "",
                        title: (try readAttr(w, "AXTitle", "AXTitle of AXWindows[\(i)]").get() as? String) ?? "",
                        sameAsApp: CFEqual(w, AX))
        }
    }.mapError { $0 as! AXFail }
}

/// Finds the main window once per command (reads only: no writes, no focus changes) and records
/// it in WIN for the guard. The driver never reopens a window (reopening activates Gemini,
/// measured 2026-12-18).
func mainWindow() -> AXUIElement {
    // With no window open, Gemini lists the application element itself under AXWindows, and that
    // element is its own child (seen 2026-12-20); only real windows count. The same happens
    // transiently mid-generation with the window minimised, hence findWindow's retries. Each look
    // runs under an AX messaging timeout of the time left, so slow reads cannot outlast the budget.
    let systemWide = AXUIElementCreateSystemWide()
    defer {
        AXUIElementSetMessagingTimeout(AX, AX_TIMEOUT)
        AXUIElementSetMessagingTimeout(systemWide, 0)  // 0 restores the system default
    }
    func look(_ timeout: Double) -> WindowLook<AXUIElement> {
        AXUIElementSetMessagingTimeout(AX, Float(timeout))
        AXUIElementSetMessagingTimeout(systemWide, Float(timeout))  // elements below the app element
        pump(0)  // NSRunningApplication.isTerminated is refreshed on a run-loop turn
        return classifyWindows(terminated: APP.isTerminated, listed: readWindows()) { w in
            walk(w).contains(where: { desc($0) == "Ask Gemini" || ident($0) == "sidebar_toggle" })
        }
    }
    switch findWindow(look: look, wait: sleep, clock: { ProcessInfo.processInfo.systemUptime }) {
    case .success(let w): WIN = w; return w
    case .failure(let miss): die(windowMissMessage(miss))
    }
}

struct Conv {
    let el: AXUIElement
    let id: String      // e.g. c_846417b23ae0b61d
    let label: String   // full AXDescription, e.g. "Title, Pinned"
    let title: String   // label without status suffixes
    let tags: [String]  // stripped suffixes
    let selected: Bool
    var busy: Bool { !BUSY_TAGS.isDisjoint(with: tags) }
}
func sidebar(_ w: AXUIElement) -> AXUIElement {
    guard let o = walk(w).first(where: isSidebar) else {
        // Toggle Sidebar was never measured for activation, so the driver does not press it.
        die("the sidebar is collapsed; show it once by hand (Toggle Sidebar) and re-run")
    }
    return o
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
func selectedID(_ w: AXUIElement) -> String? { conversations(w).first(where: { $0.selected })?.id }
func requireSelected(_ w: AXUIElement, _ id: String, _ what: String) {
    guard selectedID(w) == id else { die("a different chat is open; not going to \(what)") }
}
func composer(_ s: Snap) -> AXUIElement {
    let box = s.nodes.filter { $0.role == "AXTextArea" && $0.desc == "Ask Gemini" }
    guard box.count == 1 else { die("found \(box.count) message boxes (login, usage-limit or another screen may be showing)") }
    return s.el(box[0])
}
func boxText(_ box: AXUIElement) -> String { strictString(box, "AXValue") }
func busy(_ s: Snap) -> Bool { s.nodes.contains { isStopButton(role: $0.role, ident: $0.ident, desc: $0.desc) } }
func sendButtons(_ s: Snap) -> [AXUIElement] {
    s.nodes.filter { $0.role == "AXButton" && ($0.ident == "send_button" || $0.desc == "Submit") }.map(s.el)
        .filter { isSendButton(role: "AXButton", ident: ident($0), desc: desc($0), enabled: flag($0, "AXEnabled")) }
}
func transcript(_ w: AXUIElement) -> [Turn] { parseTranscript(snapshot(w).nodes) }

// MARK: - Chat selection

func entry(_ name: String) -> Entry {
    guard let e = loadChats()[name] else { die("no chat recorded as '\(name)' (create it with: gemini-app new --chat \(name) <file>)") }
    guard let id = e["id"], !id.isEmpty else {
        die("chat '\(name)' has no conversation id in \(CHATS) (an earlier `new` was interrupted); find the chat in the sidebar and remove or fix the entry")
    }
    return e
}

/// Select the recorded chat in the sidebar, wait until its own transcript is shown, return the window.
@discardableResult func select(_ name: String, _ w: AXUIElement) -> AXUIElement {
    let e = entry(name)
    let id = e["id"]!
    func row() -> Conv? { conversations(w).first { $0.id == id } }
    guard let c = row() else {
        die("chat '\(name)' (\(id), last title '\(e["title"] ?? "")') is not in the sidebar (deleted, or scrolled out of the loaded list)")
    }
    if c.title != e["title"] { updateChat(name) { $0["title"] = c.title } }
    if !c.selected {
        // The transcript swaps in asynchronously after the row is selected: remember what is shown
        // now and wait until it has changed, so the previous chat's turns are never mistaken for ours.
        let before = transcript(w)
        act(c.el, "AXScrollToVisible")
        // Rows are recycled and reordered as replies finish: fetch it again by id before pressing.
        guard let c2 = row() else { die("chat '\(name)' left the sidebar while scrolling to it") }
        act(c2.el)
        guard poll(10, { row()?.selected ?? false }) else { die("chat '\(name)' did not become selected") }
        guard poll(10, { let t = transcript(w); return !t.isEmpty && t != before }) else {
            die("chat '\(name)' is selected but its transcript did not load")
        }
    } else {
        guard poll(10, { !transcript(w).isEmpty }) else { die("chat '\(name)' shows no prompts") }
    }
    requireSelected(w, id, "use it")
    return w
}

// MARK: - Commands

func readText(_ path: String) -> String {
    guard let t = try? String(contentsOfFile: path, encoding: .utf8) else { die("cannot read \(path)") }
    let n = normalizeNewlines(t)
    guard !trim(n).isEmpty else { die("\(path) is empty") }
    return n
}

/// Fill the empty box with the text plus a fresh ref line; returns the ref (also recorded as fill_nonce).
func fill(_ w: AXUIElement, _ name: String, _ id: String?, _ text: String) -> String {
    let box = composer(snapshot(w))
    let cur = boxText(box)
    guard trim(cur).isEmpty else { die("message box already has text (\(cur.count) chars)") }
    let nonce = makeNonce()
    let full = tagged(text, nonce)
    if let id = id { requireSelected(w, id, "fill") }
    updateChat(name) { $0["fill_nonce"] = nonce }
    guard setValue(box, "AXValue", full as CFTypeRef) else { die("could not set the message box text") }
    var now = ""
    guard poll(3, { now = boxText(composer(snapshot(w))); return sameText(now, full) }) else {
        die("message box does not match the file after filling (box \(now.count) chars, expected \(full.count))")
    }
    print("FILLED \(full.count) chars (ref \(nonce))")
    return nonce
}

/// Press Send on a box holding exactly text + ref. The prompt is recorded as pending before the
/// press and promoted once the box clears, so an interrupted send is still recognised later.
func send(_ w: AXUIElement, _ name: String, _ id: String?, _ text: String, _ nonce: String) {
    let s = snapshot(w)
    guard sameText(boxText(composer(s)), tagged(text, nonce)) else { die("message box does not match the file plus its ref (\(refLine(nonce)))") }
    guard !busy(s) else { die("chat is still generating a reply") }
    let b = sendButtons(s)
    guard b.count == 1 else { die("found \(b.count) enabled Send buttons") }
    if let id = id { requireSelected(w, id, "send") }
    updateChat(name) {
        $0["pending_nonce"] = nonce; $0["pending_prompt"] = firstLine(text); $0["pending_since"] = now()
    }
    act(b[0])
    guard poll(10, { boxText(composer(snapshot(w))).isEmpty }) else { die("message box did not clear after Send") }
    updateChat(name) { promote(&$0) }
    // Wait (briefly) for the new turn to mount, so an immediate read sees it.
    var turns = 0
    _ = poll(15) {
        let s = snapshot(w)
        let t = parseTranscript(s.nodes)
        turns = t.count
        return (t.last.map { headingHasRef($0.prompt, nonce) } ?? false) || busy(s)
    }
    updateChat(name) { $0["turns"] = String(turns) }
    print("SENT (ref \(nonce))")
}
/// Move a pending prompt to the record of the last prompt sent.
func promote(_ e: inout Entry) {
    guard let p = e["pending_nonce"] else { return }
    e["nonce"] = p
    e["last_prompt"] = e["pending_prompt"] ?? ""
    e["sent"] = e["pending_since"] ?? now()
    e["pending_nonce"] = nil; e["pending_prompt"] = nil; e["pending_since"] = nil
    if e["fill_nonce"] == p { e["fill_nonce"] = nil }
}

enum State { case busy, empty, done(String) }
func state(_ name: String, _ w: AXUIElement) -> State {
    var e = entry(name)
    let s = snapshot(w)
    let rowBusy = conversations(w).first { $0.id == e["id"] }?.busy ?? false
    let busyUI = busy(s) || rowBusy
    let turns = parseTranscript(s.nodes)
    let recent = min(age(e["sent"]), age(e["pending_since"])) < SENT_GRACE
    guard let last = turns.last else { return busyUI || recent ? .busy : .empty }
    if let p = e["pending_nonce"], headingHasRef(last.prompt, p) {
        updateChat(name) { promote(&$0) }  // the send went through but was interrupted before it was recorded
        e = entry(name)
    }
    if let n = e["nonce"] {
        guard headingHasRef(last.prompt, n) else {
            // Right after a send the new turn may not have rendered yet.
            if busyUI || recent { return .busy }
            die("the last prompt in '\(name)' is not the one this driver sent (expected \(refLine(n)), found '\(firstLine(last.prompt).prefix(60))')")
        }
    } else if let want = e["last_prompt"], !want.isEmpty {
        // Chats recorded before refs existed: the whole recorded first line must match.
        guard firstLine(last.prompt).hasPrefix(want) else {
            if busyUI || recent { return .busy }
            die("the last prompt in '\(name)' is not the one recorded ('\(firstLine(last.prompt).prefix(40))' vs '\(want.prefix(40))')")
        }
    }
    if busyUI { return .busy }
    if !last.finished && recent { return .busy }
    if last.reply.isEmpty { return .empty }
    if errorReply(last.reply) { die("Gemini answered with an error or limit message: '\(firstLine(last.reply))'; tell the user") }
    return .done(last.reply)
}

func listCmd(_ w: AXUIElement) {
    let byID = Dictionary(loadChats().compactMap { k, v in v["id"].map { ($0, k) } }, uniquingKeysWith: { a, _ in a })
    for c in conversations(w) {
        var line = (c.selected ? "* " : "  ") + c.title
        if !c.tags.isEmpty { line += "  (" + c.tags.joined(separator: ", ") + ")" }
        if let n = byID[c.id] { line += "  [\(n)]" }
        print(line)
    }
}

func newCmd(_ name: String, _ text: String, _ w: AXUIElement) {
    if let old = loadChats()[name] {
        if (old["id"] ?? "").isEmpty { die("'\(name)' is recorded without a conversation id (an earlier `new` was interrupted); check the sidebar for that chat and remove the entry from \(CHATS)") }
        die("a chat is already recorded as '\(name)'")
    }
    // Text in the box belongs to someone (a fill whose send has not run yet); New chat would lose or move it.
    guard trim(boxText(composer(snapshot(w)))).isEmpty else { die("the message box is not empty; not starting a new chat over it") }
    let before = Set(conversations(w).map { $0.id })
    guard let nb = walk(w, skip: isSidebar).first(where: { role($0) == "AXButton" && desc($0) == "New chat" }) else { die("New chat button not found") }
    act(nb)
    guard poll(10, { selectedID(w) == nil && transcript(w).isEmpty }) else { die("New chat did not open an empty chat") }
    updateChat(name) { $0["created"] = now(); $0["id"] = "" }
    let nonce = fill(w, name, nil, text)
    send(w, name, nil, text, nonce)
    // The new chat's row appears once Gemini has created the conversation: it must be selected,
    // new, and the first row below any pinned ones (an older chat scrolling into view is not new).
    var conv: Conv?
    guard poll(60, every: 0.5, {
        let cs = conversations(w)
        guard let c = cs.first(where: { $0.selected }), !before.contains(c.id),
              cs.first(where: { !$0.tags.contains("Pinned") })?.id == c.id else { return false }
        conv = c
        return true
    }) else {
        die("sent, but the new chat did not appear at the top of the sidebar within 60s; '\(name)' is recorded without an id")
    }
    let c = conv!
    updateChat(name) { $0["id"] = c.id; $0["title"] = c.title }
    print("NEW '\(name)' -> \(c.id) '\(c.title)'")
}

func selectorLabel(_ w: AXUIElement) -> String {
    let d = walk(w, skip: isSidebar).first(where: { ident($0) == "tab_stop_model_selector" }).map(desc) ?? ""
    return d.replacingOccurrences(of: ", Choose model", with: "")
}
/// Read-only: the model selector's label (e.g. "Neon, High"); the menu itself is never opened.
func modelsCmd(_ w: AXUIElement) {
    let l = selectorLabel(w)
    guard !l.isEmpty else { die("model selector not found") }
    print("current: \(l)")
    print("(the driver cannot open the model menu; set the model by hand)")
}

func dumpCmd(_ w: AXUIElement) {
    let s = snapshot(w)
    let boxes = s.nodes.filter { $0.role == "AXTextArea" && $0.desc == "Ask Gemini" }
    print("window: \(str(w, "AXTitle"))  busy: \(busy(s))  message boxes: \(boxes.count)" + (boxes.count == 1 ? " (\(value: boxText(s.el(boxes[0])).count) chars)" : ""))
    for c in conversations(w) where c.selected { print("selected: \(c.id) label='\(c.label)'") }
    let turns = parseTranscript(s.nodes)
    print("turns: \(turns.count)")
    if let t = turns.last { print("last prompt: '\(firstLine(t.prompt).prefix(80))'  reply: \(t.reply.count) chars  finished: \(t.finished)") }
    let from = s.nodes.lastIndex(where: { $0.role == "AXHeading" }) ?? 0
    func cut(_ x: String) -> String { String(x.prefix(70)).replacingOccurrences(of: "\n", with: " ") }
    for n in s.nodes[from...] where !(n.desc + n.value + n.ident).isEmpty {
        print(String(repeating: " ", count: n.depth) + "\(n.role) | d:\(cut(n.desc)) (\(n.desc.count)) | v:\(cut(n.value)) (\(n.value.count)) | id:\(n.ident)")
    }
}
extension String.StringInterpolation {
    mutating func appendInterpolation(value: Int) { appendLiteral(String(value)) }
}

// MARK: - Main

// Everything that can be checked without the app is checked before the lock: arguments, the
// Carbon policy, the lock timeout and the prompt file.
let inv: Invocation
do { inv = try parseArgs(Array(CommandLine.arguments.dropFirst())) } catch {
    die((error as? UsageError)?.message ?? USAGE)
}
if ["set-model", "set-effort"].contains(inv.cmd) { die(MODEL_BY_HAND) }
let timeout = lockTimeout()
let promptText = ["new", "fill", "send", "ask"].contains(inv.cmd) ? readText(inv.args[0]) : ""

takeLock(([inv.cmd] + CommandLine.arguments.dropFirst(2)).joined(separator: " "), timeout: timeout)
guard AXIsProcessTrusted() else { die("this terminal is not trusted for Accessibility (System Settings > Privacy & Security > Accessibility)") }
guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: BUNDLE).first(where: { !$0.isTerminated }) else {
    die("Gemini is not running")
}
APP = app
AX = AXUIElementCreateApplication(app.processIdentifier)
AXUIElementSetMessagingTimeout(AX, AX_TIMEOUT)
// Find the window once (reads only), then the visibility gate on that window, before anything is
// written; every command works on this same window.
let WINDOW = mainWindow()
gate()

switch inv.cmd {
case "list":
    listCmd(WINDOW)
case "new":
    newCmd(inv.chat!, promptText, WINDOW)
case "fill":
    let name = inv.chat!
    let w = select(name, WINDOW)
    _ = fill(w, name, entry(name)["id"], promptText)
case "send":
    let name = inv.chat!
    guard let nonce = entry(name)["fill_nonce"] else { die("nothing filled for '\(name)'; use `ask` (fill + send in one step)") }
    send(select(name, WINDOW), name, entry(name)["id"], promptText, nonce)
case "ask":
    let name = inv.chat!
    let w = select(name, WINDOW)
    guard !busy(snapshot(w)) else { die("chat is still generating a reply") }
    let id = entry(name)["id"]
    send(w, name, id, promptText, fill(w, name, id, promptText))
case "read":
    let name = inv.chat!, out = inv.args[0]
    switch state(name, select(name, WINDOW)) {
    case .busy: print("BUSY"); exit(EXIT_BUSY)
    case .empty: print("EMPTY"); exit(EXIT_EMPTY)
    case .done(let r):
        do { try (r + "\n").write(toFile: out, atomically: true, encoding: .utf8) } catch { die("cannot write \(out)") }
        print("SAVED \(r.count) chars to \(out)")
    }
case "status":
    let name = inv.chat!
    switch state(name, select(name, WINDOW)) {
    case .busy: print("BUSY"); exit(EXIT_BUSY)
    case .empty: print("EMPTY"); exit(EXIT_EMPTY)
    case .done: print("DONE")
    }
case "models":
    modelsCmd(WINDOW)
case "dump":
    dumpCmd(inv.chat.map { select($0, WINDOW) } ?? WINDOW)
default:
    die(USAGE)
}
