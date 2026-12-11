#!/bin/bash
# Finishes the tmux -> T3 Code migration on this Mac (ADR 0007).
# Safe to re-run. Backs up anything it edits. Asks before killing tmux.
set -u
B="$HOME/Workspace/orchestrator/state/pre-t3-backup-20261210/mac"
mkdir -p "$B"
say() { printf '\n\033[1;36m== %s\033[0m\n' "$1"; }

say "1/5 tmux sessions"
if command -v tmux >/dev/null && tmux ls >/dev/null 2>&1; then
  tmux list-panes -a -F '#{session_name}:#{window_name}  ->  #{pane_current_command}  (#{pane_current_path})'
  printf '\nKill the tmux server and everything above? [y/N] '
  read -r ans
  if [ "$ans" = "y" ] || [ "$ans" = "Y" ]; then
    tmux kill-server && echo "tmux stopped."
  else
    echo "Left tmux running. Run 'tmux kill-server' when ready."
  fi
else
  echo "No tmux server running."
fi

say "2/5 Shell startup files (tmux / devmux auto-launch)"
PAT='^[[:space:]]*[^#].*((^|[^-])tmux[[:space:]]+(new|new-session|attach|attach-session|a)([[:space:]]|$)|exec[[:space:]]+tmux|devmux)'
for f in "$HOME/.zshrc" "$HOME/.zprofile" "$HOME/.zlogin" "$HOME/.bashrc" "$HOME/.bash_profile"; do
  [ -f "$f" ] || continue
  if grep -Eq "$PAT" "$f"; then
    cp -p "$f" "$B/$(basename "$f")"
    echo "$f — commenting out:"; grep -En "$PAT" "$f"
    sed -E -i '' "/$PAT/s/^/# [t3-migration] /" "$f" 2>/dev/null || \
      perl -i -pe 's/^/# [t3-migration] / if /'"${PAT//\//\\/}"'/' "$f"
  else
    echo "$f — nothing to change."
  fi
done
grep -n "TMUX\|tmux" "$HOME/.zshrc" 2>/dev/null | grep -v "t3-migration" | sed 's/^/  (left as-is, review if needed) /'

say "3/5 Background daemons (command-deck, orch, moshi)"
DECK="$HOME/Workspace/8-command-deck/scripts/uninstall-launchd.sh"
if [ -f "$HOME/Library/LaunchAgents/com.command-deck.daemon.plist" ]; then
  bash "$DECK" && echo "command-deck daemon uninstalled."
else
  echo "command-deck daemon not installed."
fi
for p in "$HOME"/Library/LaunchAgents/*.plist; do
  [ -f "$p" ] || continue
  if grep -Eqi "orch|tmux|moshi|command-deck" "$p"; then echo "Still present (review): $p"; fi
done
if command -v tailscale >/dev/null; then echo "tailscale serve status:"; tailscale serve status 2>/dev/null | sed 's/^/  /'; echo "  (if this still shows port 4321 for command-deck, run: tailscale serve reset — note it clears ALL serve entries)"; fi

say "4/5 T3 Code into /Applications"
DEST="/Applications/T3 Code (Beta).app"
if [ -d "$DEST" ]; then
  echo "Already in /Applications."
else
  SRC=$(ls -d "$HOME"/Downloads/T3\ Code*.app /Volumes/T3*/T3\ Code*.app 2>/dev/null | head -1)
  if [ -n "$SRC" ]; then
    osascript -e 'quit app "T3 Code (Beta)"' 2>/dev/null; sleep 3
    cp -R "$SRC" "/Applications/" && xattr -dr com.apple.quarantine "$DEST" 2>/dev/null
    echo "Copied $SRC -> /Applications"
  else
    echo "Couldn't find the T3 Code app in ~/Downloads or a mounted disk image."
    echo "Drag 'T3 Code (Beta).app' into Applications in Finder, then re-run this script."
  fi
fi
[ -d "$DEST" ] && open "$DEST"

say "5/5 Check"
sleep 5
grep -q "AppTranslocation" "$HOME/.t3/bin/t3" && echo "~/.t3/bin/t3 still points at the temporary path — it updates after T3 launches from /Applications; re-run later to confirm." || echo "~/.t3/bin/t3 OK."
command -v tmux >/dev/null && tmux ls >/dev/null 2>&1 && echo "tmux: still running" || echo "tmux: not running"
echo; echo "Backups of edited files: $B"
