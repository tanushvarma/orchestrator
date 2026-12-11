# Focus loop is a stateless tick driven by the tmux status bar

The Focus Loop has no daemon. Phase lives as timestamps in one JSON state file;
tmux's status-right runs `focus tick` every 5 s, which derives the phase from the
clock, fires any due transition exactly once under a file lock, and prints the
status. Chosen over a hidden-window daemon (dies with tmux, must be supervised)
and a launchd agent (macOS plumbing, reaches tmux from outside) because there is
nothing to crash or go stale: after sleep or detach the next tick catches up.

## Consequences
Transitions only fire while a tmux client is attached; detached time is still
accounted correctly from timestamps, but popups and music changes wait for the
next tick (up to 5 s late).
