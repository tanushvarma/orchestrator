#!/bin/bash
# Finishes the tmux -> Herder migration on this Mac (ADR 0008).
# Safe to re-run. Backs up anything it edits. Asks before killing tmux.
set -u
B="$HOME/Workspace/orchestrator/state/pre-t3-backup-20261210/mac"
mkdir -p "$B"
say() { printf '\n\033[1;36m== %s\033[0m\n' "$1"; }

say "1/7 tmux sessions"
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

say "2/7 Shell startup files (tmux / devmux auto-launch)"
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

say "3/7 Background daemons (command-deck, orch, moshi)"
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

say "4/7 Orchestrator folder as a git repo (so it can be a Herder project)"
O="$HOME/Workspace/orchestrator"
if [ -d "$O/.git" ]; then
  echo "Already a git repo."
else
  printf 'handoff/\nstate/logs/\nstate/handoffs/\n.DS_Store\n' > "$O/.gitignore"
  git -C "$O" init -q -b main && git -C "$O" add -A && git -C "$O" commit -q -m "Orchestrator hub: rules, ADRs 0001-0008, glossary, repos.json" && echo "Initialized and committed."
fi

say "5/7 Dotfiles (chezmoi): Herder-ready ~/.claude rules and hooks"
if command -v chezmoi >/dev/null; then
  chezmoi diff --no-pager | head -150
  printf '\nApply these to your home folder and commit/push the dotfiles repo? [y/N] '
  read -r ans
  if [ "$ans" = "y" ] || [ "$ans" = "Y" ]; then
    chezmoi apply && chezmoi git -- add -A && chezmoi git -- commit -q -m "Herder migration: worker edit exemption, drop tmux hooks/launchers" && chezmoi git -- push -q && echo "Applied and pushed."
  else
    echo "Skipped. Run 'chezmoi diff' / 'chezmoi apply' later."
  fi
fi

say "6/7 Herder: load ~/.config/herder/daemon.toml (accounts, 8 projects, limits)"
if command -v herder >/dev/null; then
  if herder service status >/dev/null 2>&1; then
    herder service restart && echo "Herder service restarted."
  else
    herder service install
  fi
  sleep 3
  herder doctor || echo "(doctor flagged something above — paste it to Claude)"
else
  echo "herder CLI not on PATH (~/.local/bin)."
fi

say "7/7 Check"
sleep 5
herder session list 2>/dev/null | head -5 || true
open -a herder 2>/dev/null || open -b sh.herder.Herder 2>/dev/null || true
command -v tmux >/dev/null && tmux ls >/dev/null 2>&1 && echo "tmux: still running" || echo "tmux: not running"
echo; echo "Backups of edited files: $B"
