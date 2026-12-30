"""System clipboard helpers.

Textual's ``App.copy_to_clipboard`` only stores a *local*, in-app clipboard
(used by ``Input``/``TextArea`` for Ctrl+V inside the app) and asks the terminal
for its clipboard with OSC 52, which some terminals ignore without saying so.
For copy-paste into other applications the text has to be pushed to the OS
clipboard through the platform's own program, and whether that worked has to be
known: a toast that claims "Copied" over a write that failed is worse than an
error, because it hides the failure.
"""

import os
import shutil
import subprocess
import sys

#: Set to a truthy value to copy a drag selection the moment the mouse is released.
COPY_ON_RELEASE_ENV = 'RQARK_COPY_ON_RELEASE'

_TRUTHY = {'1', 'true', 'yes', 'on'}


def copy_on_release_enabled() -> bool:
    """Whether releasing a drag should copy the selection straight away.

    Off by default: a drag selects text, and copying stays an explicit action
    (``Ctrl+C``, ``Ctrl+Shift+C`` or a ``[copy]`` button), so reading a message
    or extending a selection never overwrites the clipboard. Setting
    :data:`COPY_ON_RELEASE_ENV` to a truthy value turns it on.
    """
    return os.environ.get(COPY_ON_RELEASE_ENV, '').strip().lower() in _TRUTHY


_WINDOWS_CLIPBOARD_SCRIPT = '$r = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), [System.Text.Encoding]::UTF8); Set-Clipboard -Value $r.ReadToEnd()'


def clipboard_command() -> list[str] | None:
    if sys.platform == 'darwin':
        return ['pbcopy'] if shutil.which('pbcopy') else None
    if sys.platform.startswith('win'):
        for shell in ('powershell', 'pwsh'):
            if shutil.which(shell):
                return [shell, '-NoProfile', '-NonInteractive', '-Sta', '-Command', _WINDOWS_CLIPBOARD_SCRIPT]
        return ['clip'] if shutil.which('clip') else None
    for candidate in (['xclip', '-selection', 'clipboard'], ['xsel', '--clipboard', '--input'], ['wl-copy']):
        if shutil.which(candidate[0]):
            return candidate
    return None


def write_system_clipboard(text: str) -> str | None:
    """Write ``text`` to the OS clipboard.

    Returns ``None`` when the write worked, or a short reason when it did not, so
    the caller can say what happened instead of claiming success.
    """
    command = clipboard_command()
    if command is None:
        return 'no clipboard program for this platform'
    try:
        subprocess.run(command, input=text.encode('utf-8'), check=True)
    except FileNotFoundError:
        return f'{command[0]} not found'
    except subprocess.CalledProcessError as error:
        return f'{command[0]} exited with {error.returncode}'
    except OSError as error:
        return f'{command[0]} failed: {error}'
    return None
