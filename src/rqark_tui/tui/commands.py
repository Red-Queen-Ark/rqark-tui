from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from rqark_app.skills.types import Skill
from rqark_app.sop.types import Sop

COMMANDS: tuple[tuple[str, str], ...] = (
    ('/clear', 'Clear the current conversation'),
    ('/close', 'Close this session'),
    ('/compact', 'Compact the current conversation'),
    ('/new', 'Start a new session'),
    ('/stop', 'Stop the current response'),
    ('/models', 'Switch model'),
    ('/agents', 'Switch agent'),
    ('/theme', 'Switch colour theme'),
)

NAME_WIDTH = 9
DESCRIPTION_WIDTH = 40

Kind = Literal['builtin', 'sop', 'skill']


@dataclass(frozen=True)
class SlashEntry:
    """One row of the slash panel: the command, what it does, and where it comes from."""

    command: str
    description: str
    kind: Kind

    @property
    def source(self) -> str:
        """The third column: blank for a built-in, the kind for everything loaded."""
        return '' if self.kind == 'builtin' else self.kind

    @property
    def display(self) -> str:
        description = self.description
        if len(description) >= DESCRIPTION_WIDTH:
            description = description[: DESCRIPTION_WIDTH - 1] + '…'
        return f'{self.command:<{NAME_WIDTH}}{description:<{DESCRIPTION_WIDTH}}{self.source}'.rstrip()


def slash_entries(prefix: str, sops: Sequence[Sop] = (), skills: Sequence[Skill] = ()) -> list[SlashEntry]:
    """Return the entries matching a '/'-prefixed input line.

    A built-in wins a name clash, and a skill wins over a SOP: the skill is the
    one with a body on disk to reach for. The collision is logged by the loader.
    """
    if not prefix.startswith('/'):
        return []
    entries = [SlashEntry(name, description, 'builtin') for name, description in COMMANDS if name.startswith(prefix)]
    taken = {name for name, _ in COMMANDS}
    for skill in skills:
        command = f'/{skill.name}'
        if command in taken or not command.startswith(prefix):
            continue
        taken.add(command)
        entries.append(SlashEntry(command, skill.description or skill.when_to_use, 'skill'))
    for sop in sops:
        command = f'/{sop.slug}'
        if command in taken or not command.startswith(prefix):
            continue
        taken.add(command)
        entries.append(SlashEntry(command, sop.title, 'sop'))
    return entries
