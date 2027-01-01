"""The two script templates in skills/vendor, run with /bin/bash (3.2 on macOS).

Each test swaps its own stages into the template and answers the prompts. A stub folder comes first on PATH,
so nothing here reaches GitHub or opens a browser.
"""
import os
import pty
import shlex
import stat
import subprocess
from pathlib import Path

import pytest

VENDOR = Path(__file__).resolve().parent.parent / "skills" / "vendor"
WIZARD = VENDOR / "wizard" / "template.sh"
LOOP = VENDOR / "diagnosing-bugs" / "scripts" / "hitl-loop.template.sh"
BASH = "/bin/bash"
STUBS = {
    "gh": 'case "$1" in auth) exit 0 ;; esac\n{ echo "$*"; [[ "$1" != secret ]] || cat; } >> "$GH_LOG"\n',
    "wslview": "exit 0\n",  # the first opener open_url tries
}


class Sandbox:
    def __init__(self, path: Path):
        self.project, self.elsewhere, self.bin = path / "project", path / "elsewhere", path / "bin"
        for folder in (self.project, self.elsewhere, self.bin):
            folder.mkdir()
        for name, body in STUBS.items():
            self.stub(name, body)
        self.env_file, self.gh_log, self.script = self.project / ".env", path / "gh.log", path / "script.sh"
        self.env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(path), "GH_LOG": str(self.gh_log),
                    "LC_ALL": "en_US.UTF-8", "TERM": "xterm-256color"}

    def stub(self, name: str, body: str):
        (self.bin / name).write_text(f"#!{BASH}\n{body}")
        (self.bin / name).chmod(0o755)

    def wizard(self, stages: str, answers: str = "", repo: str = "acme/shop", tty: bool = False):
        """Run the template with these stages, from a folder that is not the project."""
        library, found, _ = WIZARD.read_text().partition("run_wizard() {\n")
        assert found
        self.script.write_text(f"{library}{found}PROJECT_DIR={shlex.quote(str(self.project))}\nGITHUB_REPO={repo}\n"
                               f'{stages}\n}}\n\nrun_wizard "$@"; exit\n')
        return self.run(answers, tty)

    def run(self, answers: str = "", tty: bool = False):
        """(exit code, output). tty gives the script a real terminal."""
        if not tty:
            r = subprocess.run([BASH, self.script], input=answers.encode(), stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, cwd=self.elsewhere, env=self.env, timeout=30)
            return r.returncode, r.stdout.decode()
        ours, theirs = pty.openpty()
        p = subprocess.Popen([BASH, self.script], stdin=theirs, stdout=theirs, stderr=theirs, cwd=self.elsewhere,
                             env=self.env, start_new_session=True)
        os.close(theirs)
        os.write(ours, answers.encode())
        output = b""
        try:
            while chunk := os.read(ours, 4096):
                output += chunk
        except OSError:  # Linux: the other end is closed
            pass
        os.close(ours)
        return p.wait(timeout=30), output.decode().replace("\r\n", "\n")

    def sourced(self, key: str) -> str:
        """The value the shell sees when it loads the env file."""
        return subprocess.run([BASH, "-c", f'. "$1"; printf %s "${key}"', "-", self.env_file],
                              capture_output=True, check=True, text=True).stdout

    def files(self) -> list[str]:
        return sorted(p.name for p in self.project.iterdir())


@pytest.fixture
def box(tmp_path):
    return Sandbox(tmp_path)


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.parametrize("script", [WIZARD, LOOP], ids=["wizard", "hitl-loop"])
def test_template_is_valid_bash(script):
    subprocess.run([BASH, "-n", script], check=True)


def test_wizard_template_carries_its_notice():
    head = WIZARD.read_text().partition("set -euo pipefail")[0]
    assert "Copyright (c) 2026 Matt Pocock" in head and "MIT" in head


def test_the_example_runs_to_the_end(box):
    text = WIZARD.read_text().replace("/full/path/to/project", str(box.project))
    box.script.write_text(text)
    code, out = box.run("\npk_test_1\nsk_test_1\ny\n")
    assert code == 0, out
    assert f"Saves to: {box.env_file}" in out and "GitHub repo: owner/name" in out
    assert box.env_file.read_text() == "STRIPE_PUBLISHABLE_KEY='pk_test_1'\nSTRIPE_SECRET_KEY='sk_test_1'\n"
    assert box.gh_log.read_text() == "secret set STRIPE_SECRET_KEY --repo owner/name\nsk_test_1"


# --- saving to the env file ---

@pytest.mark.parametrize("value", ["a'b", "'", "''quoted''", "  spaces  ", r"back\slash \' end\\", '$HOME "x" `y` #z &', "é"])
def test_value_survives_repeated_runs(box, value):
    assert box.wizard('ask_secret TOKEN "Token:"; write_env TOKEN "$TOKEN"', value + "\n")[0] == 0
    for helper in ("ask", "ask_secret", "ask"):  # Enter keeps the saved value
        assert box.wizard(f'{helper} TOKEN "Token:"; write_env TOKEN "$TOKEN"', "\n")[0] == 0
        assert box.sourced("TOKEN") == value
    assert box.env_file.read_text().count("TOKEN=") == 1


def test_write_keeps_the_other_lines_byte_for_byte(box):
    box.env_file.write_bytes(b"# caf\xe9\nA=1\nTOKEN=old\nexport B='2'\nTOKENS=3")
    box.env_file.chmod(0o600)
    assert box.wizard("write_env TOKEN new")[0] == 0
    assert box.env_file.read_bytes() == b"# caf\xe9\nA=1\nexport B='2'\nTOKENS=3\nTOKEN='new'\n"
    assert box.files() == [".env"]


def test_failed_read_leaves_the_old_file_whole(box):
    box.env_file.write_text("A=1\nB=2\n")
    box.env_file.chmod(0o200)
    code, out = box.wizard("write_env TOKEN new\nsay unreachable")
    box.env_file.chmod(0o600)
    assert code == 1 and "couldn't read" in out and "unreachable" not in out
    assert box.env_file.read_text() == "A=1\nB=2\n"
    assert box.files() == [".env"]


def test_interrupted_write_leaves_the_old_file_whole(box):
    box.env_file.write_text("A=1\n")
    box.env_file.chmod(0o600)
    box.stub("mv", "kill -TERM $PPID; sleep 1; exit 1\n")
    code, _ = box.wizard("write_env TOKEN new")
    assert code != 0
    assert box.env_file.read_text() == "A=1\n"
    assert box.files() == [".env"]


@pytest.mark.parametrize("answer, written", [("y", True), ("n", False)])
def test_file_others_can_read_is_made_private_or_left_alone(box, answer, written):
    box.env_file.write_text("A=1\n")
    box.env_file.chmod(0o644)
    code, out = box.wizard("write_env TOKEN s3cret\nfinish", answer + "\n")
    assert code == 0 and "Make it private" in out
    assert mode(box.env_file) == (0o600 if written else 0o644)
    assert box.env_file.read_text() == ("A=1\nTOKEN='s3cret'\n" if written else "A=1\n")
    assert ("still to do by hand" in out) is not written


def test_new_file_is_private_and_a_link_stays_a_link(box):
    real = box.elsewhere / "real.env"
    box.env_file.symlink_to("../elsewhere/real.env")
    assert box.wizard("write_env A 1; write_env B 2")[0] == 0
    assert box.env_file.is_symlink() and real.read_text() == "A='1'\nB='2'\n"
    assert mode(real) == 0o600


@pytest.mark.parametrize("saved", ['"pa\\$\\$word"', "abc # note"])
def test_saved_value_it_cannot_decode_is_asked_again(box, saved):
    box.env_file.write_text(f"TOKEN={saved}\n")
    box.env_file.chmod(0o600)
    code, out = box.wizard('ask_secret TOKEN "Token:"; write_env TOKEN "$TOKEN"', "\nnew\n")
    assert code == 0 and "enter it again" in out
    assert box.sourced("TOKEN") == "new"


def test_multiline_values_are_never_written_or_half_replaced(box):
    saved = 'KEY="-----BEGIN\nabc=\n-----END"\n'
    box.env_file.write_text(saved)
    box.env_file.chmod(0o600)
    code, out = box.wizard("write_env KEY new; write_env OTHER $'a\\nb'\nfinish")
    assert code == 0 and "KEY in" in out and "OTHER in" in out
    assert box.env_file.read_text() == saved


# --- prompts ---

@pytest.mark.parametrize("prompt", ['pause', 'if confirm "Sure?"; then say accepted; fi', 'ask TOKEN "Token:"',
                                    'ask_secret TOKEN "Token:"', 'ask_file TOKEN "Key:"'])
@pytest.mark.parametrize("answers", ["", "y"], ids=["nothing", "unfinished line"])
def test_end_of_input_stops_the_wizard(box, prompt, answers):
    code, out = box.wizard(f"{prompt}\nsay reached", answers)
    assert code == 1 and "no more input" in out
    assert "accepted" not in out and "reached" not in out


def test_ask_file_takes_a_multiline_value_whole(box):
    key = "-----BEGIN KEY-----\nabc\n-----END KEY-----\n\n"
    (box.elsewhere / "my key.pem").write_text(key)
    code, out = box.wizard('ask_file KEY "Key:"; set_secret KEY "$KEY"', f"missing.pem\n{box.elsewhere}/my key.pem\ny\n")
    assert code == 0 and "couldn't read missing.pem" in out
    assert box.gh_log.read_text() == "secret set KEY --repo acme/shop\n" + key


@pytest.mark.parametrize("key", ["key", "prompt", "value", "input", "current", "line", "rc", "s", "e", "p", "sq", "tmp"])
def test_keys_named_like_upstream_helper_variables_keep_their_value(box, key):
    assert box.wizard(f'ask {key} "?"; write_env {key} "${key}"', "kept\n")[0] == 0
    assert box.sourced(key) == "kept"


@pytest.mark.parametrize("key", ["_input", "SKIPPED", "ENV_FILE", "A.B", "1A"])
@pytest.mark.parametrize("helper", ["ask", "ask_secret", "ask_file", "write_env"])
def test_reserved_or_invalid_keys_are_refused(box, helper, key):
    code, out = box.wizard(f"{helper} {key} x\nsay reached", "v\n")
    assert code == 1 and "can't be used as a key" in out and "reached" not in out


# --- the right project and repo ---

def test_writes_go_to_the_project_and_repo_it_names(box):
    (box.elsewhere / ".env").write_text("WRONG=1\n")
    code, _ = box.wizard("write_env A 1; set_secret A 1; set_var B 2", "y\ny\n")
    assert code == 0
    assert box.env_file.read_text() == "A='1'\n" and (box.elsewhere / ".env").read_text() == "WRONG=1\n"
    assert box.gh_log.read_text() == "secret set A --repo acme/shop\n1variable set B --repo acme/shop --body 2\n"


def test_wizard_needs_the_project_path(box):
    box.project.rmdir()
    code, out = box.wizard('banner "Setup"', "\n")
    assert code == 1 and "PROJECT_DIR" in out


@pytest.mark.parametrize("repo, answers", [("acme/shop", "n\nn\n"), ("''", "")], ids=["said no", "no repo set"])
def test_nothing_is_sent_to_github_without_a_yes(box, repo, answers):
    code, out = box.wizard("set_secret A s3cret; set_var B 2\nfinish", answers, repo=repo)
    assert code == 0 and not box.gh_log.exists()
    assert "GitHub secret A" in out and "GitHub variable B" in out and "s3cret" not in out


# --- terminals ---

def test_terminal_without_dim_does_not_stop_the_wizard(box):
    box.stub("tput", 'case "$1" in colors) echo 8 ;; dim) exit 1 ;; esac\n')
    code, out = box.wizard('note "still here"', tty=True)
    assert code == 0 and "still here" in out


def loop_with(box: Sandbox, steps: str):
    head, rest = LOOP.read_text().split("# --- edit below", 1)
    box.script.write_text(f"{head}{steps}\n# --- edit above{rest.partition('# --- edit above')[2]}")


def test_loop_prints_whatever_the_edited_steps_capture(box):
    loop_with(box, 'step "Open it."; capture answer "What happened?"; capture STATUS "Code?"; [[ "$answer" == it* ]]')
    code, out = box.run("\nit broke\n500\n", tty=True)
    assert code == 0
    assert out.partition("--- Captured ---\n")[2] == "answer=it broke\nSTATUS=500\n"


def test_loop_with_no_captures_still_finishes(box):
    loop_with(box, 'step "Open it."')
    assert box.run("\n", tty=True)[0] == 0


def test_loop_needs_a_terminal_and_asks_for_secrets_to_be_removed(box):
    box.script.write_text(LOOP.read_text())
    code, out = box.run("\ny\nnone\n")
    assert code == 1 and "interactive terminal" in out and ">>>" not in out
    code, out = box.run("\ny\nnone\n", tty=True)
    assert code == 0 and "remove any secrets" in out


@pytest.mark.parametrize("name", ["_answer", "_CAPTURED", "A-B"])
def test_loop_refuses_reserved_or_invalid_names(box, name):
    loop_with(box, f'capture {name} "?"')
    code, out = box.run("x\n", tty=True)
    assert code == 1 and "bad name" in out
