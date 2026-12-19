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

| Action | Minimised | Hidden (Cmd-H) | Visible, in background | Closed |
| --- | --- | --- | --- | --- |
| reopen window (`File > Open App`, `open -g -b …`) | n/a | not measured | n/a | **YES**: Gemini activates itself |
| `list` (read sidebar) | no | not measured | not measured | STOP (no window) |
| sidebar select (AXPress row) | no; works, but AXPress returns -25200 | not measured | not measured | STOP |
| `read` (select + read reply) | no; works (4208 chars) | not measured | not measured | STOP |
| `status` (select + check) | no | not measured | not measured | STOP |
| `fill` (set AXValue) | no; not yet confirmed to fill (run hit the old press-code check) | not measured | not measured | STOP |
| `send` | no; not yet confirmed (box was empty) | not measured | not measured | STOP |
| model menu (`models`, `set-model`, `set-effort`) | no, but **the popover does not open** while minimised | not measured | not measured | STOP |
| un-minimise (set AXMinimized false) | no activation, but the window appears on screen | – | – | – |

Notes:
- With the window minimised, AXPress returns `kAXErrorFailure` (-25200) but the press takes
  effect; the driver now verifies every press by its effect instead of the return code.
- The model picker is an NSPopover; it does not open in a minimised window. The driver now
  stops with that reason instead of a generic failure.
- After the un-minimise measurement the window was closed (it still exists off-screen per
  CGWindowList but is gone from the AX tree), so the hidden and visible-background columns,
  and the end-to-end tests below, are pending a reopened window.

## End-to-end tests

Pending (blocked: Gemini window closed; reopening it activates Gemini):
- three chats via `new`, all in flight, `read` each and check the reply matches its prompt
- lock contention: two `send`s at once
- `fill` refusing a non-empty box
- `read` on a busy chat returning 4
- `set-model Neon` + `set-effort High`, confirmed by `models`

Done:
- `set-model Carbon` → `STOP: Carbon is not used by policy …`, exit 2 (no UI touched beyond the lock).
- With the window closed, every command stops with exit 2 and Gemini stays in the background.
