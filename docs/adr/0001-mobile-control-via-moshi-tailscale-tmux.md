# ADR 0001: Mobile Control and Push Alerts via Moshi + Tailscale + tmux

- **Status:** Superseded by ADR 0007 (2026-12-10)
- **Date:** 2026-12-03

## Context

The primary development and orchestration workflow runs on macOS inside WezTerm + tmux + Neovim, with the `agy` orchestrator coordinating Claude Code workers in isolated git worktrees. We need a reliable way to monitor the `agy` orchestrator, approve decisions, and send instructions from a phone when away from the desk—along with timely mobile push notifications—without abandoning or duplicating the existing WezTerm + tmux + Neovim stack.

## Decision

1. **Transport & Mobile Client:** Use **Moshi** (`getmoshi.app`) over **Tailscale** + **Mosh** (over SSH) to attach to the Mac from mobile. Mosh provides resilient UDP-based sessions across Wi-Fi/cellular handoffs and sleep/wake cycles, while Tailscale provides private zero-config networking without exposing SSH publicly.
2. **Dedicated Single-Pane Orchestrator Session:** Run `agy` in a dedicated single-pane `orch` tmux session rather than sharing the multi-pane `agents` window. This keeps the mobile viewport clean and avoids interfering with Neovim or the 50/50 split layout used on desktop.
3. **Viewport Protection (`~/.tmux.conf`):** Set `set -g window-size latest` so attaching from a narrow mobile client does not shrink desktop WezTerm viewports.
4. **Push Notifications (`~/.local/bin/agent-notify`):**
   - Query macOS `ioreg -c IOHIDSystem` (`HIDIdleTime`) to compute desktop idle duration.
   - Read the Moshi webhook token from `~/.config/moshi/token` and POST JSON (`{"token", "title", "message"}`) to `https://api.getmoshi.app/api/webhook` with a 5-second timeout, silently ignoring missing tokens or network failures so hooks never block.
   - Send a Moshi push when the user is not in WezTerm **or** when macOS has been idle for `>= 60s` (even if the pane is active in WezTerm, while still suppressing redundant desktop popups/banners).
   - Skip `tmux display-popup` when the active tmux client width is `< 80` columns so narrow mobile screens are not obscured by fixed-width (`74x16`) desktop popups.

## Alternatives Considered

- **Orca Desktop + Orca Mobile:** Rejected because it requires keeping an extra desktop IDE running and duplicates the existing terminal, worktree, and orchestration stack.
- **Removing the 50/50 split lock on the `agents` tmux window:** Rejected because a dedicated `orch` session is cleaner, isolates Neovim from mobile control, and preserves the desktop `agents` split behavior.

## Consequences

### Positive
- Zero duplication of the desktop workflow; mobile attaches directly to the live `orch` tmux session.
- Push notifications reach mobile automatically when away from the desk (`HIDIdleTime >= 60s`) or focused on another app, with no local noise when actively watching WezTerm.
- Narrow mobile clients never trigger oversized popups or shrink desktop windows.

### Human Setup Steps Required
1. **macOS Remote Login:** Enable *System Settings → General → Sharing → Remote Login* (SSH) for the local user.
2. **Prevent Sleep on Power:** Enable *System Settings → Battery → Options → Prevent automatic sleeping on power adapter when the display is off*.
3. **Tailscale:** Install and sign in to Tailscale on both the Mac and mobile device.
4. **Moshi Token:** Save the Moshi webhook token to `~/.config/moshi/token` and lock down permissions:
   ```bash
   mkdir -p ~/.config/moshi
   printf '%s\n' '<YOUR_MOSHI_TOKEN>' > ~/.config/moshi/token
   chmod 600 ~/.config/moshi/token
   ```
