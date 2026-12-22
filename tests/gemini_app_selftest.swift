// Unit tests for tools/gemini-app/core.swift (no Accessibility, no Gemini app needed).
// Built by tests/test_gemini_app.py: swiftc core.swift gemini_app_selftest.swift -o t && ./t
import Foundation

var failures = 0
func check(_ ok: Bool, _ what: String, line: Int = #line) {
    if !ok { failures += 1; print("FAIL line \(line): \(what)") }
}
func usage(_ a: [String]) -> String? {
    do { _ = try parseArgs(a); return nil } catch { return (error as! UsageError).message }
}

// Arguments
check((try? parseArgs(["read", "--chat", "a", "out.md"])) == Invocation(cmd: "read", chat: "a", args: ["out.md"]), "read parses")
check((try? parseArgs(["set-model", "--allow-carbon", "Carbon"]))?.allowCarbon == true, "--allow-carbon before the name")
check(usage(["set-model", "--chat", "c", "Neon"]) != nil, "set-model takes no --chat")
check(usage(["read", "--chat", "a"]) != nil, "read needs a file")
check(usage(["read", "out.md"]) != nil, "read needs --chat")
check(usage(["list", "--chat", "a"]) != nil, "list takes no --chat")
check(usage(["list", "extra"]) != nil, "list takes no args")
check(usage(["read", "--chat", "--bogus", "f"]) != nil, "--chat needs a name")
check(usage(["read", "--chat", "a", "--verbose", "f"]) != nil, "unknown option rejected")
check(usage(["read", "--chat", "a", "--chat", "b", "f"]) != nil, "--chat twice rejected")
check(usage(["set-model", "Carbon"]) == CARBON_POLICY, "Carbon refused by policy")
check(usage(["set-model", "neon-carbon-x"]) == CARBON_POLICY, "Carbon substring refused")
check(usage(["set-model", "Carbon", "--allow-carbon"]) == nil, "Carbon allowed with flag")
check(usage(["read", "--chat", "a", "f", "--allow-carbon"]) != nil, "--allow-carbon only for set-model")
check(usage([]) == USAGE && usage(["frob"]) == USAGE, "unknown command")

// Model policy
check(carbonRefusal("Carbon, Most capable", allow: false) != nil, "matched button with Carbon refused")

// Visibility gate and write guard, against a fake state source (no app, no screen).
let hiddenS = UIState(geminiFront: false, hidden: true, minimised: false, windows: 1)
let minS = UIState(geminiFront: false, hidden: false, minimised: true, windows: 1)
check(offScreen(minS) && offScreen(hiddenS), "minimised or hidden is off screen")
check(!offScreen(UIState(geminiFront: false, hidden: false, minimised: false, windows: 1)), "visible window (front or behind) is on screen")
check(!offScreen(UIState(geminiFront: false, hidden: false, minimised: nil, windows: 1)), "unreadable AXMinimized fails closed")
check(!offScreen(UIState(geminiFront: true, hidden: false, minimised: true, windows: 1)), "Gemini frontmost is on screen")
check(offScreen(UIState(geminiFront: false, hidden: true, minimised: nil, windows: 1)), "hidden app needs no AXMinimized")

/// Plays back a scripted sequence of states; the last one repeats.
final class Fake {
    var states: [UIState]; var reads = 0
    init(_ s: [UIState]) { states = s }
    func observe() -> UIState { reads += 1; return states.count > 1 ? states.removeFirst() : states[0] }
}
func guardFor(_ f: Fake) -> UIGuard { UIGuard(observe: f.observe, wait: { _ in }, settle: 0.2, step: 0.05) }
func stop(_ f: () throws -> Void) -> GuardStop? {
    do { try f(); return nil } catch { return error as? GuardStop }
}
var g = guardFor(Fake([UIState(geminiFront: false, hidden: false, minimised: false, windows: 1)]))
check(stop { try g.gate() } == .visible, "gate refuses a visible window")
check(stop { try g.gate() } == .visible && g.baseline == nil, "no baseline after a failed gate")
var fake = Fake([minS]); g = guardFor(fake); var calls = 0
check(stop { try g.write("x") { calls += 1 } } != nil && calls == 0, "write without a gate refused, body not run")
check(stop { try g.gate() } == nil, "gate passes when minimised")
check(stop { let r = try g.write("press") { calls += 1; return 7 }; check(r == 7, "value returned") } == nil && calls == 1, "stable write passes")
check(fake.reads >= 6, "state is sampled repeatedly while settling (\(fake.reads))")
// Unminimised by someone before our write: stop without writing.
fake = Fake([minS, UIState(geminiFront: false, hidden: false, minimised: false, windows: 1)]); g = guardFor(fake); calls = 0
try? g.gate()
if case .changed(let why)? = stop({ try g.write("press") { calls += 1 } }) { check(why.hasPrefix("before") && calls == 0, "pre-write change stops before writing: \(why)") } else { check(false, "pre-write change not caught") }
// Each kind of change after the write, including one that lands late in the settle window.
for (label, after) in [("Gemini to the front", UIState(geminiFront: true, hidden: false, minimised: true, windows: 1)),
                       ("unminimised", UIState(geminiFront: false, hidden: false, minimised: false, windows: 1)),
                       ("AXMinimized unreadable", UIState(geminiFront: false, hidden: false, minimised: nil, windows: 1)),
                       ("unhidden", UIState(geminiFront: false, hidden: true, minimised: true, windows: 1)),
                       ("new window", UIState(geminiFront: false, hidden: false, minimised: true, windows: 2))] {
    for late in [0, 3] {
        fake = Fake([minS, minS] + Array(repeating: minS, count: late) + [after]); g = guardFor(fake); calls = 0
        try? g.gate()
        if case .changed(let why)? = stop({ try g.write("press") { calls += 1 } }) {
            check(why.hasPrefix("after") && calls == 1, "\(label) (late \(late)): \(why)")
        } else { check(false, "\(label) (late \(late)) not caught") }
    }
}
// Hidden baseline: unhiding is a change even though the window stays minimised.
fake = Fake([UIState(geminiFront: false, hidden: true, minimised: true, windows: 1), minS]); g = guardFor(fake)
check(stop { try g.gate() } == nil, "gate passes when hidden")
check(stop { try g.write("press") {} } != nil, "unhide caught")

// Refs and text
let n = "0a1b2c3d"
check(tagged("hi\r\nthere\r\n", n) == "hi\nthere\n\n[ref:0a1b2c3d]", "tagged normalises CRLF and appends the ref")
check(headingHasRef("Same long prefix ... item 2\n\n[ref:0a1b2c3d]", n), "ref found")
check(!headingHasRef("Same long prefix ... item 2\n\n[ref:ffffffff]", n), "other ref rejected")
check(!headingHasRef("Same long prefix ... item 2", n), "no ref rejected")
check(sameText("a\r\nb\n", "a\nb"), "sameText ignores CRLF and trailing space")
check(makeNonce().count == 8, "nonce is 8 hex")

// Sidebar labels
check(parseLabel("Tea, brewing, Pinned").title == "Tea, brewing" && parseLabel("Tea, brewing, Pinned").tags == ["Pinned"], "suffix stripped, comma title kept")
check(parseLabel("Rainbow Physics, In progress").tags == ["In progress"], "busy tag")
check(parseLabel("Ready").title == "Ready", "lone suffix word is a title")

// Buttons
check(isStopButton(role: "AXButton", ident: "stop_button", desc: ""), "stop by id")
check(!isStopButton(role: "AXButton", ident: "", desc: "Stop audio"), "Stop audio is not stop")
check(!isSendButton(role: "AXButton", ident: "send_button", desc: "Submit", enabled: false), "disabled send rejected")
check(!isSendButton(role: "AXButton", ident: "", desc: "Submit feedback", enabled: true), "inexact send rejected")

// Transcript: rows at depth 2, hosting view at 3, its children at 4.
func row(_ children: [(Node, [Node])]) -> [Node] {
    var out = [Node(role: "AXRow", depth: 2), Node(role: "AXGroup", subrole: "AXHostingView", depth: 3)]
    for (c, sub) in children {
        var c = c; c.depth = 4; out.append(c)
        for var s in sub { s.depth = 5; out.append(s) }
    }
    return out
}
let heading = { (t: String) in (Node(role: "AXHeading", desc: t), [Node]()) }
var nodes: [Node] = [Node(role: "AXWindow", depth: 0), Node(role: "AXTable", depth: 1)]
nodes += row([heading("First prompt\n\n[ref:11111111]")])
nodes += row([(Node(role: "AXButton", desc: "Show thinking"), []),
              (Node(role: "AXGroup", desc: "## Brewing\n\nUse hot water.\n\n## Steeping\n\n```py\nx=1\n```"), []),
              (Node(role: "AXGroup"), [Node(role: "AXButton", desc: "Copy response", ident: "copy-button")])])
nodes += row([heading("Second prompt\n\n[ref:22222222]")])
nodes += row([(Node(role: "AXStaticText", value: "Short answer."), []),
              (Node(role: "AXStaticText", value: FOOTER), [])])
let turns = parseTranscript(nodes)
check(turns.count == 2, "two turns (got \(turns.count))")
check(turns.first?.reply.contains("## Steeping") == true && turns.first?.reply.contains("```py") == true, "markdown headings and code stay in the reply")
check(turns.first?.finished == true, "action bar marks finished")
check(turns.first.map { !$0.reply.contains("Show thinking") } == true, "thinking button filtered")
check(turns.last?.reply == "Short answer." && turns.last?.finished == false, "short reply, footer dropped, unfinished")
check(headingHasRef(turns.last!.prompt, "22222222"), "prompt heading keeps the ref")
// Container without a label: join text descendants, drop U+FFFC and chrome.
var n2: [Node] = [Node(role: "AXWindow", depth: 0)]
n2 += row([heading("P\n\n[ref:33333333]")])
n2 += row([(Node(role: "AXGroup"), [Node(role: "AXStaticText", value: "Part one \u{FFFC}"), Node(role: "AXTextArea", value: "Part two")]),
           (Node(role: "AXStaticText", value: "Sources"), [])])
check(parseTranscript(n2).first?.reply == "Part one \n\nPart two", "joined descendants, U+FFFC and Sources dropped: \(parseTranscript(n2).first?.reply.debugDescription ?? "nil")")

// Error replies
check(errorReply("Something went wrong. Try again later."), "error reply detected")
check(!errorReply(String(repeating: "Prime numbers are interesting. ", count: 30) + "try again later"), "long replies are not errors")
// Each phrase has one isolated positive that matches exactly that phrase.
let isolated: [String: String] = [
    "something went wrong": "Something went wrong.",
    "you've reached your": "You've reached your daily cap.",
    "you have reached your": "You have reached your cap for today.",
    "usage limit": "Usage limit hit.",
    "limit reached": "Limit reached.",
    "try again later": "Please try again later.",
    "i'm having a hard time fulfilling": "I'm having a hard time fulfilling your request. Can I help you with something else instead?",
    "unable to process": "Unable to process.",
    "i encountered an error": "I encountered an error doing what you asked. Could you try again?",
    "i seem to be encountering an error": "I seem to be encountering an error. Can I try something else for you?",
    "i encountered an unexpected error": "I encountered an unexpected error.",
]
check(Set(isolated.keys) == Set(ERROR_REPLIES + ERROR_OPENINGS), "every error phrase has an isolated fixture")
for (phrase, text) in isolated {
    check(errorPhrases(text) == [phrase], "'\(text)' matches exactly '\(phrase)', got \(errorPhrases(text))")
    check(errorReply(text), "isolated error reply detected: \(text)")
}
// Real replies seen 2026-12-20, straight and curly apostrophes.
let realReplies = ["I seem to be encountering an error. Can I try something else for you?",
                   "I encountered an error doing what you asked. Could you try again?",
                   "I'm having a hard time fulfilling your request. Can I help you with something else instead?"]
for text in realReplies {
    check(errorReply(text), "real error reply detected: \(text)")
    let curly = text.replacingOccurrences(of: "'", with: "\u{2019}")
    check(errorReply(curly), "curly-apostrophe error reply detected: \(curly)")
    check(errorReply("  \n" + text), "leading whitespace does not hide an error opening")
}
check(errorReply("You\u{2019}ve reached your limit."), "curly apostrophe in a substring phrase")
// Short legitimate answers that mention errors are not errors.
for text in ["The importer encountered an error on line 7 because the CSV header is missing.",
             "If that fails, could you try again with --verbose?",
             "Can I try something else for you? Here are three more examples.",
             "When I encountered an error like this, clearing the cache fixed it.",
             "The build is encountering an error in the linker step."] {
    check(text.count < 400 && !errorReply(text), "short legitimate answer is not an error: \(text)")
}
// Length boundary: under 400 chars is checked, 400 or more is an answer.
let opening = "I encountered an error doing what you asked."
let at399 = opening + String(repeating: " x", count: (399 - opening.count) / 2) + (((399 - opening.count) % 2 == 1) ? "." : "")
let at400 = at399 + "."
check(at399.count == 399 && errorReply(at399), "399-char error reply detected")
check(at400.count == 400 && !errorReply(at400), "400-char reply is not an error")
let longAnswer = String(repeating: "A rounding error can creep into floating point sums. ", count: 8)
    + "If the totals disagree, could you try again with exact arithmetic? I encountered an error like this before."
check(longAnswer.count >= 400 && !errorReply(longAnswer), "long answer mentioning error and try again is not an error")

// Tree walk: iterative, cycle-safe, capped. Fake trees are Int nodes with a children function.
func walked(_ tree: [Int: [Int]], skip: (Int) -> Bool = { _ in false }, maxDepth: Int = WALK_MAX_DEPTH,
            maxNodes: Int = WALK_MAX_NODES) -> Result<[Int], WalkLimit> {
    Result { try walkTree(0, id: { $0 }, children: { tree[$0] ?? [] }, skip: skip, maxDepth: maxDepth, maxNodes: maxNodes) }
        .mapError { $0 as! WalkLimit }
}
let plain: [Int: [Int]] = [0: [1, 4], 1: [2, 3], 4: [5]]
check(try! walked(plain).get() == [0, 1, 2, 3, 4, 5], "walk is depth-first pre-order")
check(try! walked(plain, skip: { $0 == 1 }).get() == [0, 1, 4, 5], "skip prunes the subtree but keeps the node")
var depths: [Int: Int] = [:]
try! depthFirst(0, id: { $0 }) { n, d in depths[n] = d; return plain[n] ?? [] }
check(depths == [0: 0, 1: 1, 2: 2, 3: 2, 4: 1, 5: 2], "depths are counted from the root")
// A cycle back to the root and to an ancestor, plus a shared child: each node once.
let cyclic: [Int: [Int]] = [0: [1, 3], 1: [2], 2: [0, 1, 3], 3: [0]]
check(try! walked(cyclic).get() == [0, 1, 2, 3], "a cycle is walked once")
check(try! walked([0: [0]]).get() == [0], "a self-loop is walked once")
// A very deep chain: no stack overflow without caps, a clear stop with them.
let chainLength = 1_000_000
let deep = Result { try walkTree(0, id: { $0 }, children: { $0 < chainLength ? [$0 + 1] : [] }, maxDepth: .max, maxNodes: .max) }
check((try? deep.get())?.count == chainLength + 1, "a million-deep chain is walked without recursion")
let chain = Dictionary(uniqueKeysWithValues: (0..<200).map { ($0, [$0 + 1]) })
check(try! walked(chain, maxDepth: 200).get().count == 201, "depth exactly at the cap is allowed")
if case .failure(let e) = walked(chain) {
    check(e.message.contains("deeper than \(WALK_MAX_DEPTH) levels"), "depth cap message: \(e.message)")
} else { check(false, "a chain deeper than the cap stops") }
let wide: [Int: [Int]] = [0: Array(1...10)]
check(try! walked(wide, maxNodes: 11).get().count == 11, "node count exactly at the cap is allowed")
if case .failure(let e) = walked(wide, maxNodes: 10) {
    check(e.message.contains("over 10 elements"), "node cap message: \(e.message)")
} else { check(false, "a tree over the node cap stops") }

// Main window lookup: classification of one look (no AX).
func entry(_ role: String, _ title: String = "", app: Bool = false) -> WindowEntry<String> {
    WindowEntry(el: role + ":" + title, role: role, title: title, sameAsApp: app)
}
func classify(_ listed: Result<[WindowEntry<String>], AXFail>, terminated: Bool = false,
              ui: Set<String> = ["AXWindow:Gemini"]) -> String {
    switch classifyWindows(terminated: terminated, listed: listed, hasMainUI: { ui.contains($0) }) {
    case .found(let w): return "found \(w)"
    case .missing(let s): return "missing \(s)"
    case .fatal(let why): return "fatal \(why)"
    }
}
check(classify(.success([])) == "missing empty", "empty AXWindows")
check(classify(.success([entry("AXApplication", "Gemini", app: true)])) == "missing appOnly", "app element (CFEqual) only")
check(classify(.success([entry("AXApplication", "Gemini")])) == "missing appOnly", "app element (role AXApplication) only")
check(classify(.success([entry("AXGroup", "Gemini", app: true), entry("AXApplication")])) == "missing appOnly",
      "app element by CFEqual counts as the app whatever its role")
check(classify(.success([entry("AXSheet"), entry("", "x")])) == "missing nonWindow([\"AXSheet\", \"(no role)\"])",
      "non-window entries report their roles")
check(classify(.success([entry("AXApplication", app: true), entry("AXSheet")])) == "missing nonWindow([\"AXSheet\"])",
      "app element plus a non-window reports the non-window")
check(classify(.success([entry("AXWindow", "Settings")])) == "missing noMatch([\"Settings\"])", "wrong title")
check(classify(.success([entry("AXWindow", "Gemini")]), ui: []) == "missing noMatch([\"Gemini\"])",
      "Gemini window without message box or sidebar")
check(classify(.success([entry("AXApplication", "Gemini", app: true), entry("AXWindow", "Gemini")])) == "found AXWindow:Gemini",
      "app element plus the real window finds the window")
check(classify(.success([entry("AXWindow", "Gemini", app: true)])) == "missing appOnly",
      "the app element never counts as a window, even with role AXWindow")
check(classify(.success([entry("AXWindow", "Settings"), entry("AXWindow", "Gemini")])) == "found AXWindow:Gemini", "second window matches")
check(classify(.failure(AXFail(code: -25204, what: "AXWindows"))) == "missing unreadable(\"AXWindows: AX error -25204\")",
      "timeout is unreadable, retried")
check(classify(.failure(AXFail(code: -25200, what: "AXRole of AXWindows[0]"))) == "missing unreadable(\"AXRole of AXWindows[0]: AX error -25200\")",
      "generic failure is unreadable, retried")
for code: Int32 in [-25201, -25202, -25205, -25208, -25211] {
    check(classify(.failure(AXFail(code: code, what: "AXWindows"))) == "fatal AXWindows: AX error \(code)", "AX error \(code) is fatal")
}
check(classify(.success([entry("AXWindow", "Gemini")]), terminated: true) == "fatal Gemini is no longer running", "terminated app is fatal")

// Main window lookup: retries against a fake look and a monotonic fake clock, with the real defaults.
final class FakeWindows {
    var looks: [WindowLook<String>]; var t = 1000.0; var waits: [Double] = []; var timeouts: [Double] = []
    let lookCost: Double
    init(_ looks: [WindowLook<String>], lookCost: Double = 0) { self.looks = looks; self.lookCost = lookCost }
    var calls: Int { timeouts.count }
    func run() -> Result<String, WindowMiss> {
        findWindow(look: { timeouts.append($0); t += lookCost; return looks.count > 1 ? looks.removeFirst() : looks[0] },
                   wait: { waits.append($0); t += $0 }, clock: { t })
    }
}
func miss(_ r: Result<String, WindowMiss>) -> WindowMiss? { if case .failure(let m) = r { return m }; return nil }

let firstTry = FakeWindows([.found("w")])
check((try? firstTry.run().get()) == "w" && firstTry.timeouts == [10] && firstTry.waits.isEmpty, "found at once: one look with the full budget, no wait")
let transient = FakeWindows([.missing(.appOnly), .missing(.appOnly), .missing(.appOnly), .found("w")])
check((try? transient.run().get()) == "w" && transient.waits == [1.75, 1.75, 1.75] && transient.timeouts == [10, 8.25, 6.5, 4.75],
      "transient app-element-only miss is retried; each look gets the time left")
let fromEmpty = FakeWindows([.missing(.empty), .found("w")])
check((try? fromEmpty.run().get()) == "w" && fromEmpty.waits == [1.75], "recovers from an empty AXWindows")
let fromNoMatch = FakeWindows([.missing(.noMatch(["Gemini"])), .missing(.unreadable("x")), .found("w")])
check((try? fromNoMatch.run().get()) == "w" && fromNoMatch.waits == [1.75, 1.75], "recovers from noMatch and unreadable")

let gone = FakeWindows([.missing(.appOnly)])
let goneMiss = miss(gone.run())
check(goneMiss == WindowMiss(shape: .appOnly, fatal: nil, looks: 7, seconds: 10), "persistent miss: 7 looks over 10s")
check(gone.waits == [1.75, 1.75, 1.75, 1.75, 1.75, 1.25], "the last wait stops at the deadline")
check(gone.timeouts == [10, 8.25, 6.5, 4.75, 3, 1.25, 0.25], "the look at the deadline gets the minimum timeout")
check(goneMiss.map(windowMissMessage) == "no Gemini window found after 7 looks over 10s (AXWindows lists only the application element): the window is closed, or Accessibility is still not reporting it mid-generation; if the window is minimised, re-run in a moment. Otherwise " + REOPEN_HINT,
      "app-only message")

let slow = FakeWindows([.missing(.unreadable("AXWindows: AX error -25204"))], lookCost: 4)
let slowMiss = miss(slow.run())
check(slowMiss == WindowMiss(shape: .unreadable("AXWindows: AX error -25204"), fatal: nil, looks: 3, seconds: 14)
      && slow.waits == [1.75, 0.25] && slow.timeouts == [10, 4.25, 0.25], "slow looks are bounded by the deadline")
check(slowMiss.map(windowMissMessage) == "cannot read Gemini's windows after 3 looks over 14s (AXWindows: AX error -25204); Gemini may be hung or busy; re-run in a moment",
      "unreadable message")

let flip = FakeWindows([.missing(.appOnly), .missing(.appOnly), .missing(.empty)])
check(miss(flip.run())?.shape == .empty, "the last look's shape is reported")
let dead = FakeWindows([.missing(.appOnly), .fatal("Gemini is no longer running")])
let deadMiss = miss(dead.run())
check(deadMiss == WindowMiss(shape: nil, fatal: "Gemini is no longer running", looks: 2, seconds: 1.75) && dead.waits == [1.75],
      "a fatal look stops at once")
check(deadMiss.map(windowMissMessage) == "cannot look for the Gemini window (Gemini is no longer running); not retrying", "fatal message")

check(windowMissMessage(WindowMiss(shape: .empty, fatal: nil, looks: 7, seconds: 10))
      == "the Gemini window is closed (AXWindows empty after 7 looks over 10s); " + REOPEN_HINT, "empty message")
check(windowMissMessage(WindowMiss(shape: .nonWindow(["AXSheet"]), fatal: nil, looks: 7, seconds: 10))
      == "no Gemini window found after 7 looks over 10s (AXWindows lists no window, only: AXSheet); if the window is minimised, re-run in a moment. Otherwise " + REOPEN_HINT, "nonWindow message")
check(windowMissMessage(WindowMiss(shape: .noMatch(["Gemini", "Settings"]), fatal: nil, looks: 7, seconds: 10))
      == "no Gemini main window found after 7 looks over 10s (windows listed: 'Gemini', 'Settings'; none is a Gemini window with a message box or sidebar: login/onboarding?); " + REOPEN_HINT, "noMatch message")
check(REOPEN_HINT.contains("never reopens"), "never-reopen rule stated")

if failures == 0 { print("OK") } else { print("\(failures) failures"); exit(1) }
