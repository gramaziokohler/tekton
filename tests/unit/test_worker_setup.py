"""Setting up the worker of an installed Tekton (tekton_gh.worker_setup).

Nothing is downloaded here: the commands run through an injected runner that
only builds the folder layout a real `uv venv` would leave behind. The real
chain (uv, PyPI or a wheel folder, smoke import) is checked by hand - see
docs/RELEASE.md.
"""

import json
import os
import threading

import pytest

from tekton_gh import worker_setup
from tekton_gh.worker import _venv_python


def fake_runner(fail_at=None):
    """Acts like the setup commands: `uv venv` creates an interpreter file."""
    calls = []

    def run(command, log):
        calls.append(command)
        if fail_at is not None and len(calls) - 1 == fail_at:
            log.write("boom\n")
            return 1
        if command[1:2] == ["venv"]:
            python = worker_setup.venv_python_path(command[-1])
            os.makedirs(os.path.dirname(python))
            open(python, "w").close()
        return 0

    run.calls = calls
    return run


@pytest.fixture
def home(tmp_path):
    return {
        "worker_dir": str(tmp_path / "worker"),
        "state_file": str(tmp_path / "worker-setup.json"),
        "log_file": str(tmp_path / "worker-setup.log"),
    }


def test_commands_pin_the_components_version():
    commands = worker_setup.setup_commands("uv", "1.2.3", "/w.new")

    assert commands[0] == ["uv", "venv", "--relocatable", "--python", "3.12", "/w.new"]
    assert "tekton-app==1.2.3" in commands[1] and "tekton-opensees==1.2.3" in commands[1]
    assert commands[1][:5] == ["uv", "pip", "install", "--python", worker_setup.venv_python_path("/w.new")]
    assert commands[2][0] == worker_setup.venv_python_path("/w.new")


def test_a_wheel_folder_can_stand_in_for_pypi():
    commands = worker_setup.setup_commands("uv", "1.2.3", "/w.new", find_links="/dist")

    assert commands[1][-2:] == ["--find-links", "/dist"]


def test_setup_builds_the_worker_and_marks_its_version(home):
    runner = fake_runner()

    worker_setup.run_setup("1.2.3", "uv", home["worker_dir"], home["log_file"], runner=runner)

    assert len(runner.calls) == 3
    assert worker_setup.installed_version(home["worker_dir"]) == "1.2.3"
    assert _venv_python(home["worker_dir"])  # where find_worker_python looks
    assert worker_setup.status("1.2.3", home["worker_dir"], home["state_file"])["state"] == "ready"
    assert not os.path.exists(home["worker_dir"] + ".new")


def test_a_failed_update_leaves_the_old_worker_in_place(home):
    worker_setup.run_setup("1.0.0", "uv", home["worker_dir"], home["log_file"], runner=fake_runner())

    with pytest.raises(RuntimeError):
        worker_setup.run_setup("2.0.0", "uv", home["worker_dir"], home["log_file"], runner=fake_runner(fail_at=1))

    assert worker_setup.installed_version(home["worker_dir"]) == "1.0.0"
    assert not os.path.exists(home["worker_dir"] + ".new")
    assert "boom" in open(home["log_file"]).read()


def test_an_update_replaces_the_worker(home):
    worker_setup.run_setup("1.0.0", "uv", home["worker_dir"], home["log_file"], runner=fake_runner())
    worker_setup.run_setup("2.0.0", "uv", home["worker_dir"], home["log_file"], runner=fake_runner())

    assert worker_setup.installed_version(home["worker_dir"]) == "2.0.0"
    assert not os.path.exists(home["worker_dir"] + ".old")


@pytest.mark.parametrize(
    "installed, expected",
    [(None, "missing"), ("1.0.0", "outdated"), ("2.0.0", "ready")],
)
def test_status_compares_the_worker_with_the_components(home, installed, expected):
    if installed:
        worker_setup.run_setup(installed, "uv", home["worker_dir"], home["log_file"], runner=fake_runner())

    assert worker_setup.status("2.0.0", home["worker_dir"], home["state_file"])["state"] == expected


def test_a_worker_made_by_hand_is_accepted_but_unknown(home):
    python = worker_setup.venv_python_path(home["worker_dir"])
    os.makedirs(os.path.dirname(python))
    open(python, "w").close()

    assert worker_setup.status("2.0.0", home["worker_dir"], home["state_file"])["state"] == "unknown"


def test_a_setup_cut_off_by_closing_rhino_reads_as_interrupted(home):
    with open(home["state_file"], "w") as handle:
        json.dump({"state": "running", "pid": -1}, handle)

    assert worker_setup.status("2.0.0", home["worker_dir"], home["state_file"])["state"] == "interrupted"


def test_a_failure_is_reported_with_the_log(home):
    with pytest.raises(RuntimeError):
        worker_setup.run_setup("2.0.0", "uv", home["worker_dir"], home["log_file"], runner=fake_runner(fail_at=1))
    with open(home["state_file"], "w") as handle:
        json.dump({"state": "failed", "error": "pip install exited with code 1"}, handle)

    lines = worker_setup.report_lines("2.0.0", home["worker_dir"], home["state_file"], home["log_file"])

    assert "SETUP FAILED" in lines[0]
    assert any("boom" in line for line in lines)


def test_start_does_nothing_for_a_worker_that_is_ready(home, monkeypatch):
    worker_setup.run_setup("2.0.0", "uv", home["worker_dir"], home["log_file"], runner=fake_runner())
    monkeypatch.setattr(threading.Thread, "start", lambda self: pytest.fail("must not start a setup"))

    message = worker_setup.start("2.0.0", home["worker_dir"], home["state_file"], home["log_file"])

    assert "already set up" in message


def test_start_without_uv_says_how_to_get_it(home, monkeypatch):
    monkeypatch.setattr(worker_setup, "find_uv", lambda: None)

    message = worker_setup.start("2.0.0", home["worker_dir"], home["state_file"], home["log_file"])

    assert "uv not found" in message
    assert not os.path.exists(home["state_file"])


def test_start_runs_the_setup_in_the_background(home, monkeypatch):
    monkeypatch.setattr(worker_setup, "find_uv", lambda: "uv")
    runner = fake_runner()
    real_run_setup = worker_setup.run_setup
    monkeypatch.setattr(
        worker_setup, "run_setup", lambda v, uv, w, log, links: real_run_setup(v, uv, w, log, links, runner=runner)
    )

    worker_setup.start("2.0.0", home["worker_dir"], home["state_file"], home["log_file"])
    for thread in threading.enumerate():
        if thread.name == worker_setup.THREAD_NAME:
            thread.join(10)

    assert worker_setup.status("2.0.0", home["worker_dir"], home["state_file"])["state"] == "ready"
    assert json.load(open(home["state_file"]))["state"] == "done"


def test_an_explicit_uv_wins(monkeypatch, tmp_path):
    uv = tmp_path / "uv"
    uv.write_text("")
    monkeypatch.setenv(worker_setup.UV_ENV_VAR, str(uv))

    assert worker_setup.find_uv() == str(uv)


def test_an_explicit_uv_that_does_not_exist_is_not_replaced(monkeypatch, tmp_path):
    monkeypatch.setenv(worker_setup.UV_ENV_VAR, str(tmp_path / "nope"))

    assert worker_setup.find_uv() is None


def test_rhinos_python_settings_do_not_reach_the_worker(monkeypatch):
    monkeypatch.setenv("PYTHONHOME", "/Applications/Rhino 8.app/python")
    monkeypatch.setenv("PYTHONPATH", "/somewhere")

    env = worker_setup.subprocess_env()

    assert "PYTHONHOME" not in env and "PYTHONPATH" not in env
