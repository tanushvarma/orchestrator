# gemini-app: live measurements and test transcript

Measured on 2026-12-18 against Gemini for Mac 1.156.8 (`com.google.GeminiMacOS`), with the
terminal or Chrome frontmost. Every command ran under a monitor that samples the frontmost app
every 0.1 s (`gemini-activated` = Gemini was frontmost at any sample). Test prompts are harmless
public text only.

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

## End-to-end tests (window minimised, front-app monitor on every command)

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
