"""System clipboard helpers.

Textual's ``App.copy_to_clipboard`` only stores a *local*, in-app clipboard
(used by ``Input``/``TextArea`` for Ctrl+V inside the app). For "normal"
copy-paste — i.e. pasting into other applications — the text must also be
pushed to the OS clipboard via the platform's CLI tool.
"""

import os
import shutil
import subprocess
import sys

#: Set to a truthy value to copy a drag selection the moment the mouse is released.
COPY_ON_RELEASE_ENV = 'RQARK_COPY_ON_RELEASE'

#: Terminals whose own copy key never reaches the application.
_COPY_KEY_TERMINALS = {'vscode', 'vscode-insiders', 'cursor'}

_TRUTHY = {'1', 'true', 'yes', 'on'}
_FALSY = {'0', 'false', 'no', 'off'}


def _terminal_swallows_copy_key() -> bool:
    """Whether the terminal takes the copy key for itself, leaving no way to copy by key."""
    return os.environ.get('TERM_PROGRAM', '').strip().lower() in _COPY_KEY_TERMINALS


def copy_on_release_enabled() -> bool:
    """Whether releasing a drag should copy the selection straight away.

    On by default inside terminals that bind the copy key to themselves (VS Code
    and its forks), where ``Cmd+C`` never reaches the application. Everywhere else
    it is off, so selecting text does not overwrite the clipboard. The environment
    variable overrides both defaults.
    """
    value = os.environ.get(COPY_ON_RELEASE_ENV, '').strip().lower()
    if value in _TRUTHY:
        return True
    if value in _FALSY:
        return False
    return _terminal_swallows_copy_key()


def write_system_clipboard(text: str) -> None:
    """Write ``text`` to the OS clipboard.

    Uses ``pbcopy`` on macOS, ``clip`` on Windows, and ``xclip``/``xsel`` on
    Linux. Failures are silently ignored (clipboard access is best-effort).
    """
    if sys.platform == 'darwin':
        command = ['pbcopy']
    elif sys.platform.startswith('win'):
        command = ['clip']
    else:
        command = None
        for candidate in (['xclip', '-selection', 'clipboard'], ['xsel', '--clipboard', '--input']):
            if shutil.which(candidate[0]):
                command = candidate
                break
    if command is None:
        return
    try:
        subprocess.run(command, input=text.encode('utf-8'), check=True)
    except OSError, subprocess.SubprocessError:
        pass
