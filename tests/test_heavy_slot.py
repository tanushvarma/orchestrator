"""bin/heavy-slot: never more than N jobs at once, also next to the older shell version."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

SLOT = Path(__file__).resolve().parent.parent / "bin" / "heavy-slot"

# The locking code of the older version, which may run side by side with this one. Only the wait is shorter.
OLD = r'''#!/usr/bin/env bash
set -uo pipefail
slots=2
dir=${TMPDIR:-/tmp}/heavy-slots; mkdir -p "$dir"
while :; do
  for i in $(seq 1 "$slots"); do
    lock=$dir/$i
    if mkdir "$lock" 2>/dev/null; then
      echo $$ >"$lock/pid"
      trap 'rm -rf "$lock"' EXIT; trap 'exit 130' INT TERM
      nice -n 10 "$@"; exit $?
    fi
    pid=$(cat "$lock/pid" 2>/dev/null || true)
    [[ -n $pid ]] && ! kill -0 "$pid" 2>/dev/null && rm -rf "$lock"   # stale
  done
  sleep 0.5
done
'''

# Each job counts the jobs running right now, itself included.
JOB = r'''
import fcntl, os, sys, time
def add(n):
    with open("running", "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        now = int(f.read() or 0) + n
        f.truncate(0)
        f.write(str(now))
    return now
seen = add(1)
time.sleep(float(sys.argv[1]))
with open("seen", "a") as f:
    f.write(f"{seen}\n")
add(-1)
'''


class Box:
    def __init__(self, tmp):
        self.tmp = tmp / "with space"
        self.slots = self.tmp / "heavy-slots"
        self.slots.mkdir(parents=True)
        self.env = {**os.environ, "TMPDIR": str(self.tmp)}
        self.old = self.tmp / "old-version"
        self.old.write_text(OLD)
        self.old.chmod(0o755)
        (self.tmp / "job.py").write_text(JOB)

    def start(self, *args, exe=SLOT, env=None, **kw):
        kw = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True, "start_new_session": True, **kw}
        return subprocess.Popen([str(exe), *map(str, args)], cwd=self.tmp, env={**self.env, **(env or {})}, **kw)

    def run(self, *args, **kw):
        proc = self.start(*args, **kw)
        out, err = proc.communicate(timeout=60)
        return subprocess.CompletedProcess(args, proc.returncode, out, err)

    def jobs(self, count, exe=SLOT, seconds=0.3):
        cmd = [sys.executable, "-I", "job.py", seconds]
        return [self.start(*([] if exe == self.old else ["--"]), *cmd, exe=exe) for _ in range(count)]

    def finish(self, procs):
        """Wait for all; the highest number of jobs that ran at once."""
        for proc in procs:
            _, err = proc.communicate(timeout=100)
            assert proc.returncode == 0, err
        seen = [int(n) for n in (self.tmp / "seen").read_text().split()]
        assert len(seen) == len(procs)
        return max(seen)

    def hold(self, number, pid=None):
        (self.slots / str(number)).mkdir()
        if pid is not None:
            (self.slots / str(number) / "pid").write_text(f"{pid}\n")

    @property
    def taken(self):
        return sorted(p.name for p in self.slots.iterdir() if p.name != ".lock")


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def dead_pid():
    proc = subprocess.Popen(["true"])
    proc.wait()
    return proc.pid


def wait_for(check, seconds=20):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "timed out waiting"
        time.sleep(0.02)


def gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


# ------------------------------------------------------------------ the limit
# Runs heavy-slot with a random pause between "this slot is dead" and taking it: longer than the settle time.
SLOW_LOOK = r"""
import importlib.machinery, importlib.util, random, sys, time
loader = importlib.machinery.SourceFileLoader("slot", sys.argv[1])
slot = importlib.util.module_from_spec(importlib.util.spec_from_loader("slot", loader))
loader.exec_module(slot)
look = slot.Slots._abandoned
def slow_look(folder):
    dead = look(folder)
    time.sleep(random.uniform(0, 1.2) if dead else 0)
    return dead
slot.Slots._abandoned = staticmethod(slow_look)
sys.exit(slot.main(sys.argv[2:]))
"""


@pytest.mark.parametrize("attempt", range(3))
@pytest.mark.parametrize("pause", ["in rm", "after the look"])
def test_never_more_than_two_when_many_find_dead_slots(box, pause, attempt):
    """The race is a few milliseconds wide, so a pause makes it wide enough to hit."""
    dead = dead_pid()
    box.hold(1, dead)
    box.hold(2, dead)
    job = ["--", sys.executable, "-I", "job.py", 2]
    if pause == "in rm":  # the shell version deletes a dead slot with rm
        rm = box.tmp / "slow" / "rm"
        rm.parent.mkdir()
        rm.write_text('#!/bin/bash\nsleep "0.$((RANDOM % 9))"\nexec /bin/rm "$@"\n')
        rm.chmod(0o755)
        procs = [box.start(*job, env={"PATH": f"{rm.parent}:{os.environ['PATH']}"}) for _ in range(6)]
    else:
        procs = [box.start("-I", "-c", SLOW_LOOK, SLOT, *job, exe=sys.executable) for _ in range(6)]
    assert box.finish(procs) <= 2
    assert box.taken == []


def test_two_jobs_do_run_at_once(box):
    assert box.finish(box.jobs(6, seconds=1)) == 2


def test_old_and_new_copies_share_the_limit(box):
    procs = [p for _ in range(4) for p in (*box.jobs(1), *box.jobs(1, exe=box.old))]
    assert box.finish(procs) == 2
    assert box.taken == []


@pytest.mark.parametrize("attempt", range(3))
def test_an_old_copy_and_new_ones_find_dead_slots(box, attempt):
    dead = dead_pid()
    box.hold(1, dead)
    box.hold(2, dead)
    assert box.finish(box.jobs(6) + box.jobs(1, exe=box.old)) <= 2


def test_each_copy_waits_for_the_other(box):
    for first, second in ((SLOT, box.old), (box.old, SLOT)):
        holders = [box.start("sleep", 300, exe=first) for _ in range(2)]
        wait_for(lambda: all((box.slots / n / "pid").exists() for n in "12"))
        time.sleep(1)
        waiter = box.start("touch", "ran", exe=second)
        time.sleep(2.5)
        assert waiter.poll() is None and not (box.tmp / "ran").exists()
        for proc in holders:
            os.killpg(proc.pid, signal.SIGTERM)
        assert waiter.wait(timeout=30) == 0
        (box.tmp / "ran").unlink()
        for proc in holders:
            proc.wait(timeout=30)


def test_a_slot_deleted_by_an_old_copy_right_after_it_was_taken_is_not_used(box):
    box.hold(1, dead_pid())
    proc = box.start("-n", 1, "--", "touch", "ran")
    pid = box.slots / "1" / "pid"
    wait_for(lambda: pid.exists() and pid.read_text().strip() == str(proc.pid))
    pid.write_text(f"{os.getpid()}\n")  # an old copy removed it and made its own
    time.sleep(2)
    assert proc.poll() is None and not (box.tmp / "ran").exists()
    pid.write_text(f"{dead_pid()}\n")
    assert proc.wait(timeout=30) == 0 and (box.tmp / "ran").exists()


def test_a_slot_without_a_pid_is_freed_after_a_while_but_not_at_once(box):
    box.hold(1)
    proc = box.start("-n", 1, "--", "true")
    time.sleep(2)
    assert proc.poll() is None  # its owner may be about to write it
    os.utime(box.slots / "1", (time.time() - 60,) * 2)
    assert proc.wait(timeout=30) == 0
    assert box.taken == []


@pytest.mark.parametrize("content", ["", "junk", "0", "-1", "99999999999999999999"])
def test_a_slot_with_a_damaged_pid_is_freed(box, content):
    box.hold(1, content)
    os.utime(box.slots / "1", (time.time() - 60,) * 2)
    assert box.run("-n", 1, "--", "true").returncode == 0


def test_a_free_slot_is_used_while_another_is_held(box):
    box.hold(1, os.getpid())
    assert box.run("--", "true").returncode == 0
    assert box.taken == ["1"]


# ------------------------------------------------------------------ command line and exit codes
def test_arguments_stdin_and_priority_are_passed_on(box):
    script = "import os, sys; print(sys.argv[1:], sys.stdin.read(), os.getpriority(os.PRIO_PROCESS, 0))"
    proc = box.start("--", sys.executable, "-c", script, "a b", "", "*", "--", "-n", stdin=subprocess.PIPE)
    out, _ = proc.communicate("input", timeout=30)
    assert out == f"{['a b', '', '*', '--', '-n']} input {min(os.getpriority(os.PRIO_PROCESS, 0) + 10, 20)}\n"


@pytest.mark.parametrize("script, code", [("exit 0", 0), ("exit 7", 7), ("kill -9 $$", 137), ("kill -15 $$", 143)])
def test_exit_code_of_the_command(box, script, code):
    assert box.run("sh", "-c", script).returncode == code
    assert box.taken == []


def test_command_that_does_not_exist(box):
    res = box.run("--", "no-such-command")
    assert res.returncode == 127 and "no-such-command" in res.stderr
    assert box.taken == []


def test_slot_count_from_the_option_then_the_environment(box):
    for number in (1, 2):
        box.hold(number, os.getpid())
    assert box.run("-n", 3, "--", "true").returncode == 0
    assert box.run("--", "true", env={"HEAVY_SLOTS": "3"}).returncode == 0
    proc = box.start("-n", 2, "--", "true", env={"HEAVY_SLOTS": "3"})
    time.sleep(1.5)
    assert proc.poll() is None
    proc.terminate()
    _, err = proc.communicate(timeout=30)
    assert proc.returncode == 143 and err == "heavy-slot: all 2 slots busy, waiting...\n"


@pytest.mark.parametrize("args, env", [([], {}), (["--"], {}), (["-n"], {}), (["-n", "0", "true"], {}),
                                       (["-n", "x", "true"], {}), (["true"], {"HEAVY_SLOTS": "0"})])
def test_usage_errors(box, args, env):
    res = box.run(*args, env=env)
    assert res.returncode == 2 and "usage: heavy-slot [-n N] -- cmd..." in res.stderr
    assert box.taken == []


# ------------------------------------------------------------------ signals
# A shell with a child of its own: both must go.
TREE = "sleep 300 & echo $! > child; echo $$ > main; wait"


def _running(box, script=TREE, **kw):
    proc = box.start("--", "sh", "-c", script, **kw)
    wait_for(lambda: (box.tmp / "main").exists() and (box.tmp / "main").read_text())
    return proc


def _pids(box):
    return [int((box.tmp / name).read_text()) for name in ("main", "child")]


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_signal_stops_the_command_and_its_children_and_frees_the_slot(box, signum):
    # sh makes its background child ignore INT, so that one goes only after the grace time.
    proc = _running(box, env={"HEAVY_SLOT_GRACE": "1"})
    proc.send_signal(signum)
    assert proc.wait(timeout=30) == 128 + signum
    assert all(gone(pid) for pid in _pids(box))
    assert box.taken == []


def test_command_that_ignores_signals_is_killed(box):
    proc = _running(box, f"trap '' INT TERM; {TREE}", env={"HEAVY_SLOT_GRACE": "1"})
    proc.terminate()
    assert proc.wait(timeout=30) == 143
    assert all(gone(pid) for pid in _pids(box))
    assert box.taken == []


def test_command_gets_time_to_clean_up(box):
    proc = _running(box, "trap 'sleep 1; touch cleaned; exit 0' TERM; echo $$ > main; sleep 300 & wait")
    proc.terminate()
    assert proc.wait(timeout=30) == 143 and (box.tmp / "cleaned").exists()


def test_real_ctrl_c_reaches_the_command_once(box):
    script = ("import signal, time\nn = []\nsignal.signal(signal.SIGINT, lambda *a: n.append(1))\n"
              "open('main', 'w').write('x')\nwhile not n: time.sleep(0.05)\ntime.sleep(1)\nopen('count', 'w').write(str(len(n)))")
    # Make the terminal on stdin the controlling one, as in a normal shell, then become heavy-slot.
    launch = "import fcntl, os, sys, termios; fcntl.ioctl(0, termios.TIOCSCTTY, 0); os.execv(sys.argv[1], sys.argv[1:])"
    keyboard, terminal = os.openpty()
    proc = box.start("-c", launch, SLOT, "--", sys.executable, "-c", script, exe=sys.executable, stdin=terminal)
    os.close(terminal)
    try:
        wait_for(lambda: (box.tmp / "main").exists())
        os.write(keyboard, b"\x03")
        os.read(keyboard, 100)  # the echo: on macOS a process can't exit while it is unread
        assert proc.wait(timeout=30) == 130
    finally:
        proc.kill()
        os.close(keyboard)
    assert (box.tmp / "count").read_text() == "1"
    assert box.taken == []


def test_signal_while_waiting_leaves_other_slots_alone(box):
    box.hold(1, os.getpid())
    proc = box.start("-n", 1, "--", "true")
    time.sleep(1)
    proc.send_signal(signal.SIGINT)
    assert proc.wait(timeout=30) == 130
    assert box.taken == ["1"]


def test_after_kill_9_the_slot_stays_taken_until_the_command_ends(box):
    holder = _running(box)
    wait_for(lambda: (box.slots / "1" / "cmd").exists())
    holder.kill()
    holder.wait()
    main, child = _pids(box)
    waiter = box.start("-n", 1, "--", "true")
    time.sleep(2)
    assert waiter.poll() is None and not gone(main)
    assert (box.slots / "1" / "pid").read_text().strip() == str(main)  # now an old copy respects it too
    os.kill(child, signal.SIGKILL)  # ends the command
    assert waiter.wait(timeout=30) == 0
    assert box.taken == []
