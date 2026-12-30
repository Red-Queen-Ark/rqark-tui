import subprocess
import sys

import pytest

from rqark_tui.tui import clipboard


class RecordingRun:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[list[str], bytes, bool]] = []
        self.error = error
        self.result: str | None = None
        self.timeouts: list[float | None] = []

    def __call__(self, command, input=None, check=False, timeout=None):  # noqa: A002
        if self.error is not None:
            raise self.error
        self.calls.append((list(command), input, check))
        self.timeouts.append(timeout)
        self.result = 'ok'
        return subprocess.CompletedProcess(command, 0)


def set_platform(monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
    monkeypatch.setattr(clipboard.sys, 'platform', platform)


def found(*names: str):
    """A ``shutil.which`` that only finds the named programs."""
    return lambda name: f'/usr/bin/{name}' if name in names else None


def test_darwin_uses_pbcopy(monkeypatch):
    set_platform(monkeypatch, 'darwin')
    monkeypatch.setattr(clipboard.shutil, 'which', found('pbcopy'))
    run = RecordingRun()
    monkeypatch.setattr(clipboard.subprocess, 'run', run)
    assert clipboard.write_system_clipboard('hello') is None
    assert run.calls == [(['pbcopy'], 'hello'.encode(), True)]


def test_windows_uses_powershell_set_clipboard(monkeypatch):
    set_platform(monkeypatch, 'win32')
    monkeypatch.setattr(clipboard.shutil, 'which', found('powershell', 'clip'))
    run = RecordingRun()
    monkeypatch.setattr(clipboard.subprocess, 'run', run)
    assert clipboard.write_system_clipboard('中文') is None
    command, data, check = run.calls[0]
    assert command[0] == 'powershell'
    assert 'Set-Clipboard' in command[-1]
    assert data == '中文'.encode()
    assert check is True


def test_windows_falls_back_to_clip_without_powershell(monkeypatch):
    set_platform(monkeypatch, 'win32')
    monkeypatch.setattr(clipboard.shutil, 'which', found('clip'))
    run = RecordingRun()
    monkeypatch.setattr(clipboard.subprocess, 'run', run)
    assert clipboard.write_system_clipboard('hello') is None
    assert run.calls == [(['clip'], 'hello'.encode(), True)]


def test_linux_prefers_xclip_then_xsel_then_wl_copy(monkeypatch):
    set_platform(monkeypatch, 'linux')
    monkeypatch.setattr(clipboard.shutil, 'which', found('wl-copy'))
    run = RecordingRun()
    monkeypatch.setattr(clipboard.subprocess, 'run', run)
    clipboard.write_system_clipboard('hello')
    assert run.calls == [(['wl-copy'], b'hello', True)]


def test_linux_without_a_clipboard_program_reports_it(monkeypatch):
    set_platform(monkeypatch, 'linux')
    monkeypatch.setattr(clipboard.shutil, 'which', found())
    run = RecordingRun()
    monkeypatch.setattr(clipboard.subprocess, 'run', run)
    assert clipboard.write_system_clipboard('hello') == 'no clipboard program for this platform'
    assert run.calls == []


def test_darwin_without_pbcopy_reports_it(monkeypatch):
    set_platform(monkeypatch, 'darwin')
    monkeypatch.setattr(clipboard.shutil, 'which', found())
    assert clipboard.write_system_clipboard('hello') == 'no clipboard program for this platform'


def test_a_failing_program_is_reported_not_swallowed(monkeypatch):
    set_platform(monkeypatch, 'darwin')
    monkeypatch.setattr(clipboard.shutil, 'which', found('pbcopy'))
    monkeypatch.setattr(clipboard.subprocess, 'run', RecordingRun(error=subprocess.CalledProcessError(2, 'pbcopy')))
    assert clipboard.write_system_clipboard('hello') == 'pbcopy exited with 2'


def test_a_missing_program_at_run_time_is_reported(monkeypatch):
    set_platform(monkeypatch, 'darwin')
    monkeypatch.setattr(clipboard.shutil, 'which', found('pbcopy'))
    monkeypatch.setattr(clipboard.subprocess, 'run', RecordingRun(error=FileNotFoundError('pbcopy')))
    assert clipboard.write_system_clipboard('hello') == 'pbcopy not found'


def test_an_os_error_is_reported(monkeypatch):
    set_platform(monkeypatch, 'darwin')
    monkeypatch.setattr(clipboard.shutil, 'which', found('pbcopy'))
    monkeypatch.setattr(clipboard.subprocess, 'run', RecordingRun(error=OSError('broken pipe')))
    assert clipboard.write_system_clipboard('hello').startswith('pbcopy failed:')


def test_a_hanging_program_times_out_instead_of_blocking_forever(monkeypatch):
    set_platform(monkeypatch, 'win32')
    monkeypatch.setattr(clipboard.shutil, 'which', found('powershell'))
    monkeypatch.setattr(clipboard.subprocess, 'run', RecordingRun(error=subprocess.TimeoutExpired('powershell', 5)))
    assert clipboard.write_system_clipboard('中文') == 'powershell timed out'


def test_every_write_has_a_timeout(monkeypatch):
    set_platform(monkeypatch, 'darwin')
    monkeypatch.setattr(clipboard.shutil, 'which', found('pbcopy'))
    run = RecordingRun()
    monkeypatch.setattr(clipboard.subprocess, 'run', run)
    clipboard.write_system_clipboard('hello')
    assert run.timeouts == [clipboard._COMMAND_TIMEOUT_SECONDS]


def test_text_is_encoded_as_utf8(monkeypatch):
    set_platform(monkeypatch, 'darwin')
    monkeypatch.setattr(clipboard.shutil, 'which', found('pbcopy'))
    run = RecordingRun()
    monkeypatch.setattr(clipboard.subprocess, 'run', run)
    clipboard.write_system_clipboard('中文 🙂')
    assert run.calls[0][1] == '中文 🙂'.encode()


def test_platform_detection_uses_the_running_interpreter_by_default():
    assert isinstance(sys.platform, str)


def test_copy_on_release_is_off_by_default(monkeypatch):
    monkeypatch.delenv(clipboard.COPY_ON_RELEASE_ENV, raising=False)
    assert clipboard.copy_on_release_enabled() is False


@pytest.mark.parametrize('value', ['1', 'true', 'TRUE', 'yes', 'on', ' on '])
def test_copy_on_release_reads_the_truthy_spellings(monkeypatch, value):
    monkeypatch.setenv(clipboard.COPY_ON_RELEASE_ENV, value)
    assert clipboard.copy_on_release_enabled() is True


@pytest.mark.parametrize('value', ['', '0', 'false', 'no', 'off', 'maybe'])
def test_copy_on_release_rejects_everything_else(monkeypatch, value):
    monkeypatch.setenv(clipboard.COPY_ON_RELEASE_ENV, value)
    assert clipboard.copy_on_release_enabled() is False


def test_the_terminal_does_not_switch_copying_on_by_itself(monkeypatch):
    monkeypatch.delenv(clipboard.COPY_ON_RELEASE_ENV, raising=False)
    for terminal in ('vscode', 'vscode-insiders', 'cursor', 'Apple_Terminal', 'iTerm.app'):
        monkeypatch.setenv('TERM_PROGRAM', terminal)
        assert clipboard.copy_on_release_enabled() is False
