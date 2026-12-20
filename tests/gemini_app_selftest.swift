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
// Generic failure replies seen 2026-12-20.
check(errorReply("I seem to be encountering an error. Can I try something else for you?"), "encountering-an-error reply detected")
check(errorReply("I encountered an error doing what you asked. Could you try again?"), "encountered-an-error reply detected")
check(errorReply("I'm having a hard time fulfilling your request. Can I help you with something else instead?"), "hard-time reply detected")
let longAnswer = String(repeating: "A rounding error can creep into floating point sums. ", count: 8)
    + "If the totals disagree, could you try again with exact arithmetic? I encountered an error like this before."
check(longAnswer.count >= 400 && !errorReply(longAnswer), "long answer mentioning error and try again is not an error")

if failures == 0 { print("OK") } else { print("\(failures) failures"); exit(1) }
