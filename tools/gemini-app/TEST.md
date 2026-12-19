# gemini-app: live measurements and test transcript

Measured on 2026-12-18 against Gemini for Mac 1.156.8 (`com.google.GeminiMacOS`), with the
terminal or Chrome frontmost. Test prompts are harmless public text only.

## Visibility rule (no visible effect on the Mac)

A Gemini app job must have no visible effect on the Mac, wherever the Gemini window is.

- **Gate (exit 6).** Every command that talks to the app first needs the Gemini window
  minimised (`AXMinimized` true) or the app hidden, and Gemini not frontmost. Otherwise it prints
  `VISIBLE: Gemini window is on screen; minimise or hide it` and exits 6 without touching
  anything; callers wait and retry. A window that is merely behind other windows, or on another
  display or Space, counts as visible. If `AXMinimized` cannot be read, the window counts as
  visible (fail closed).
- **Guard on every write (exit 2).** Each AX write (press, scroll-to-visible, set the message
  box) runs inside `UIGuard` (`core.swift`): Gemini front (NSWorkspace with the run loop pumped,
  plus the system-wide `AXFocusedApplication`), Gemini hidden, the window's `AXMinimized`, and
  the window count are read before the write and for 0.5 s after it. Any change from the gate's
  reading stops the command at once (`STOP: … touching nothing further`, exit 2). The driver never
  tries to undo a change: re-activating the previous app or re-minimising would itself be visible.
  A switch between two other apps (the user changing apps) is not counted as a change.
- **Never:** `open`, activate, unhide, unminimise, raise, AXShowMenu, popovers (model menu),
  the sidebar toggle, closing, reopening or deleting. A closed window stops the command.
- **Model and thinking level are set by hand.** The model menu is a popover that only opens on a
  visible window, so `set-model`/`set-effort` always stop; `models` only reads the selector's
  label.
- **Tests never touch the screen.** The gate and the guard are unit tested with a fake state
  source (`tests/gemini_app_selftest.swift`); no test activates, opens or shows any app. Live
  tests run only with Gemini already minimised, and the VISIBLE branch is never live tested (that
  would need the window on screen).

## Unknowns from the brief

1. **A reply keeps generating while its chat is not selected.** A 600-word prompt was sent, a
   second chat was created (which selected it), and the first chat's sidebar row showed
   `…, In progress` until it finished in the background (~1 min), then lost the tag and got
   its title. A later `read` returned the full 4208-char reply. So parallel generation is real,
   not round-robin.
2. **One window only.** There is no New Window item; `File > Open App` reuses the single main
   window. The driver switches chats in the sidebar.
3. **Sidebar titles are not stable.** A new chat first shows its prompt text (truncated with
   `…`) and is renamed after the first reply (e.g. to "History of Printing"). Sidebar rows have
   stable ids (`sidebar.conversation.c_<hex>`), so `chats.json` keys chats by id and refreshes
   the title it last saw.

## Activation measurements (action × window state → does Gemini come to the front?)

Historical: these were measured before the visibility rule. The driver now only does the
"Minimised" and "Hidden" column actions marked "no" below, and never the model menu or row menu.

"Hidden" means the app was hidden through AX (`AXHidden = true` on the application element,
the Cmd-H equivalent) while its window stayed minimised; un-minimising was not allowed.

| Action | Minimised | Hidden (+ minimised) | Closed |
| --- | --- | --- | --- |
| reopen window (`File > Open App`, `open -g -b …`) | n/a | n/a | **YES**: Gemini activates itself |
| hide app (`AXHidden = true`) | no | – | not measured |
| `list` (read sidebar) | no | no | STOP (no window) |
| sidebar select (AXPress row) | no; works, AXPress returns -25200 | no | STOP |
| `read` (select + read reply) | no; works | no; works | STOP |
| `status` | no | no | STOP |
| `fill` (set AXValue) | no; fills (read back byte for byte) | no; fills | STOP |
| `send` | no; sends (box empties, reply arrives) | no; sends | STOP |
| model menu (`models`, `set-model`, `set-effort`) | no, but **the popover does not open** | no, but **the popover does not open** | STOP |
| sidebar row context menu (AXShowMenu) | not measured | no; opens (Share, Pin, Rename, …, Delete), AXCancel closes it | – |
| context menu → Delete | not measured | no activation, but **the app unhid itself and the main window left the AX tree** (closed state) | – |
| un-minimise (set AXMinimized false) | no activation, but the window appears on screen | – | – |

Notes:
- With the window minimised, AXPress returns `kAXErrorFailure` (-25200) but the press takes
  effect; the driver verifies every press by its effect instead of the return code.
- The model picker is an NSPopover. It opens neither minimised nor hidden-and-minimised, so
  `models`/`set-model`/`set-effort` stop up front with a message to set the model by hand.
  The model state in the app was not changed by these tests.
- Deleting a chat from the sidebar menu ends in the closed-window state (most likely a
  confirmation alert that needs the window). The driver has no delete command; delete test chats
  by hand.
- Replies: the reply's container group carries the whole reply as Markdown (code fences
  included); its text areas show embedded blocks only as U+FFFC placeholders, and short replies
  are `AXStaticText`. `read` prefers the group and stops at the reply's action bar / footer.

## End-to-end tests, visibility-rule build (2026-12-18, window minimised throughout)

Before the run a read-only probe showed `hidden=false active=false front=wezterm`, one window,
`AXMinimized=true`. A read-only monitor sampled the front app, Gemini active/hidden, window count
and `AXMinimized` every 0.1 s for the whole run (1259 samples): Gemini was never active, the
window stayed minimised, one window throughout. The only change (terminal → Chrome) was the user
switching apps while no driver command was running.

- `list` → sidebar rows, exit 0. `models` → `current: Helium High` (read from the selector
  label; menu not opened).
- **3 chats in parallel, shared-prefix prompts (refs):** three `new` at once, prompts sharing a
  ~230-char prefix and differing only in the last word (France / Japan / Kenya). They queued on
  the lock (`got UI lock after 4.5s` / `8.8s`), each `FILLED` + `SENT (ref <hex>)`; Gemini titled
  all three with the same truncated prefix, the driver kept them apart by sidebar id. `status`
  → `DONE` ×3; `read` → "The capital of France is Paris …", "… Japan is Tokyo …",
  "… Kenya is Nairobi …", each matching its own prompt.
- **Lock contention + busy read:** two `ask`s at once (v-1, v-2 follow-ups that share the
  first turn's prefix): one sent at once, the other `waiting for UI lock` → `got UI lock after
  5.7s` → `SENT`. `read` on both right after → `BUSY`, exit 4. A minute later `read` → 1515 and
  1638 chars, a history of Paris and of Tokyo; the earlier two-sentence turns were not returned.
- **Markdown headings in a reply:** `ask --chat v-3` "a short guide about brewing green tea with
  two `## ` sections" → `read` 1037 chars with both `## Preparing Water and Leaves` and
  `## Steeping and Serving` inside the reply (reply headings are not AXHeadings; the reply was
  not cut at them).
- **VISIBLE gate:** verified by reading state only (the window was not moved to test it). Every
  command above passed the gate on `minimised=true`; the visible, unreadable and
  Gemini-frontmost cases are covered by the unit tests.
- `set-model Neon` → `STOP: the driver cannot change the model …`, exit 2, before the lock.

Test chats left in the app (delete by hand): the three geography-quiz chats (v-1, v-2, v-3).

## End-to-end tests, earlier build (window minimised, front-app monitor on every command)

Every line below ran under the monitor; all reported `gemini-activated=no`, front app
`com.github.wez.wezterm` before and after, `windows=1 minimized=[true]`.

- **fill refuses a non-empty box:** `fill --chat probe-b` on a box holding `me` (typed earlier,
  not by the driver) → `STOP: message box already has text (2 chars)`, exit 2; the box was left alone.
- **fill really fills:** `fill --chat t3-primes f.txt` → `FILLED 41 chars`; the box read back
  byte-for-byte equal to the file. `send` → `SENT`, box empty afterwards; `read` 15 s later →
  "A prime number is an integer greater than 1 whose only positive divisors are 1 and itself."
- **read on a busy chat:** `read --chat probe-long` right after `send` → `BUSY`, exit 4; after
  it finished, `read` → the two-sentence leap-year answer.
- **three chats in parallel:** three `new` commands launched together (rainbow + Python snippet,
  5 primes above 1000 + primality test, photosynthesis + houseplants). They queued on the lock
  (`got UI lock after 3.3s` / `6.5s`), all three generated at once (two showed `In progress`
  in the background), and `read` on each while busy returned 4. Once done, each reply matched
  its own prompt; the rainbow reply kept its ```` ```python ```` fence and had no U+FFFC.
  Gemini renamed them "Rainbow Physics and Code", "Prime Numbers and Testing",
  "Photosynthesis and Houseplants"; the driver kept finding them by sidebar id.
- **lock contention:** two `send`s at once (t3-primes, t3-photo follow-ups): one sent at once,
  the other printed `waiting for UI lock` / `got UI lock after 3.5s` then `SENT`. Both replies
  matched ("2003 …", "The parlor palm …").
- **hidden:** with the app hidden, `list`, `status`, `read`, `fill`, `send`, `read` all worked
  ("A rainbow is a multicolored optical phenomenon …"). `models` → `STOP` (popover).
- `set-model Carbon` → `STOP: Carbon is not used by policy …`, exit 2.
- With the window closed, every command stops with exit 2 and Gemini stays in the background.

Not done: `set-model Neon` + `set-effort High` (the popover cannot open without un-minimising).
Test chats left in the app (delete by hand): History of Printing, Solar System Planets,
Rainbow Physics and Code, Prime Numbers and Testing, Photosynthesis and Houseplants
(its Delete may still be pending in a confirmation alert).
