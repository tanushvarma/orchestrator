# gemini-app

`bin/gemini-app` drives several chats in the Gemini Mac app through the macOS Accessibility API, so jobs run in parallel, one chat each.

## Commands

| Command | What it does |
| --- | --- |
| `list` | Lists the chats in the sidebar. |
| `new --chat <name> <file>` | Starts a chat, sends the file's text and records the chat as `<name>`. |
| `ask --chat <name> <file>` | Sends a follow-up. |
| `fill` / `send --chat <name> <file>` | The two halves of `ask`, for debugging. |
| `read --chat <name> <file>` | Writes the last reply to the file. |
| `status --chat <name>` | Says whether the reply is busy, done or empty. |
| `models` | Shows the current model and thinking level. |

Set the model and thinking level by hand: `set-model` and `set-effort` always stop.

## Requirements

- macOS and the Gemini app
- `swiftc` (Xcode command line tools)
- Accessibility permission for the terminal that calls it

## Visibility rule

A job has no visible effect on the Mac.

- Every command needs the Gemini window minimised or the app hidden. Otherwise it prints `VISIBLE: Gemini window is on screen; minimise or hide it` and exits 6. Wait and try again.
- The command stops (exit 2) if, around a write, Gemini comes to the front or its hidden state, minimised state or window count changes.
- It never opens, activates, unhides, unminimises, closes or deletes anything. Keep the window open and minimised.

## Exit codes

| Code | Meaning |
| --- | --- |
| 2 | STOP |
| 4 | BUSY |
| 5 | EMPTY |
| 6 | VISIBLE |

## Files

- Chats are recorded by sidebar id in `~/.claude/ext-agents/gemini-app/chats.json`.
- A file lock (`ui.lock`, in the same folder) makes callers take turns on the UI.
- The source is [`core.swift`](../tools/gemini-app/core.swift) and [`main.swift`](../tools/gemini-app/main.swift). It is compiled to `~/.cache/gemini-app` on first use.
- Measurements are in [`TEST.md`](../tools/gemini-app/TEST.md).
