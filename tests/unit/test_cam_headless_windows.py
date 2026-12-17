"""The headless runner on Windows: no `resource` module, no preexec_fn or process groups."""

import importlib
import os
import subprocess  # nosec B404
import sys
from unittest import mock

from freecad_mcp.cam import headless


def test_imports_without_the_unix_resource_module(monkeypatch):
    monkeypatch.setitem(sys.modules, "resource", None)  # what Windows has
    try:
        reloaded = importlib.reload(headless)
        assert reloaded.resource is None
    finally:
        monkeypatch.undo()
        importlib.reload(headless)


def test_windows_starts_a_low_priority_group_and_kills_the_tree(monkeypatch, tmp_path):
    proc = mock.MagicMock(pid=4242, returncode=0)
    proc.communicate.return_value = ("out", "")
    proc.poll.return_value = None
    popen = mock.MagicMock(return_value=proc)
    run = mock.MagicMock()
    monkeypatch.setattr(headless.subprocess, "Popen", popen)
    monkeypatch.setattr(headless.subprocess, "run", run)
    monkeypatch.setattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
    monkeypatch.setattr(
        subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x4000, raising=False
    )
    monkeypatch.setattr(headless.os, "name", "nt")
    result = headless.run_process(["x"], cwd=tmp_path, env={}, timeout_s=5, memory_gb=4)
    monkeypatch.setattr(headless.os, "name", os.name)
    kwargs = popen.call_args.kwargs
    assert "preexec_fn" not in kwargs and "start_new_session" not in kwargs
    assert kwargs["creationflags"] == 0x200 | 0x4000
    assert run.call_args.args[0][:4] == ["taskkill", "/F", "/T", "/PID"]
    assert result["stdout"] == "out"
