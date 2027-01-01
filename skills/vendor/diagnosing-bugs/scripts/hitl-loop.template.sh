#!/usr/bin/env bash
# Human-in-the-loop reproduction loop.
# Copy this file, edit the steps below, and run it.
# The agent runs the script; the user follows prompts in their terminal.
#
# Usage:
#   bash hitl-loop.template.sh
#
# Two helpers:
#   step "<instruction>"          → show instruction, wait for Enter
#   capture VAR "<question>"      → show question, read response into VAR
#
# At the end, captured values are printed as KEY=VALUE for the agent to parse.
#
# `capture` prints its value back to the terminal, where the agent reads it,
# so capture observations, and leave signing in to the user as a `step`.
#
# VAR must start with a letter: names starting with _ are for the helpers.

set -euo pipefail

[[ -t 0 ]] || { echo "This needs an interactive terminal: run it in yours." >&2; exit 1; }

_CAPTURED=()

step() {
  printf '\n>>> %s\n' "$1"
  read -r -p "    [Enter when done] " _
}

capture() {
  [[ "$1" =~ ^[A-Za-z][A-Za-z0-9_]*$ ]] || { echo "capture: bad name: $1" >&2; exit 1; }
  local _answer
  printf '\n>>> %s\n' "$2"
  read -r -p "    (remove any secrets first) > " _answer
  printf -v "$1" '%s' "$_answer"
  _CAPTURED+=("$1=$_answer")
}

# --- edit below ---------------------------------------------------------

step "Open the app at http://localhost:3000 and sign in."

capture ERRORED "Click the 'Export' button. Did it throw an error? (y/n)"

capture ERROR_MSG "Paste the error message (or 'none'):"

# --- edit above ---------------------------------------------------------

printf '\n--- Captured ---\n'
(( ! ${#_CAPTURED[@]} )) || printf '%s\n' "${_CAPTURED[@]}"
