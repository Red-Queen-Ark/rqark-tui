import pytest
from rqark_app.skills.types import LOCAL_SOURCE as SKILL_SOURCE
from rqark_app.skills.types import Skill
from rqark_app.sop.types import LOCAL_SOURCE, Sop

from rqark_tui.tui.commands import COMMANDS, NAME_WIDTH, SlashEntry, slash_entries


def test_commands_table_is_complete():
    assert [name for name, _ in COMMANDS] == ['/clear', '/close', '/compact', '/new', '/stop', '/models', '/agents', '/theme']


@pytest.mark.parametrize('name,description', COMMANDS)
def test_every_command_matches_its_own_prefix(name, description):
    entries = slash_entries(name)
    assert [entry.command for entry in entries] == [name]
    assert entries[0].kind == 'builtin'
    assert entries[0].source == ''
    assert entries[0].display.startswith(f'{name:<{NAME_WIDTH}}{description}')


def test_slash_alone_lists_every_command():
    entries = slash_entries('/')
    assert len(entries) == len(COMMANDS)
    assert [entry.command for entry in entries] == [name for name, _ in COMMANDS]


def test_labels_are_padded_for_alignment():
    entry = slash_entries('/c')[0]
    assert entry.display.startswith('/clear   Clear the current conversation')
    assert entry.display.startswith(f'{entry.command:<{NAME_WIDTH}}')


def test_prefix_filters_commands():
    assert [entry.command for entry in slash_entries('/m')] == ['/models']
    assert [entry.command for entry in slash_entries('/a')] == ['/agents']


def test_unknown_prefix_returns_nothing():
    assert slash_entries('/zzz') == []


def test_text_without_a_leading_slash_returns_nothing():
    assert slash_entries('clear') == []
    assert slash_entries('') == []


def test_match_is_case_sensitive():
    assert slash_entries('/C') == []


def sop(slug: str = 'trip-itinerary', title: str = 'Trip itinerary') -> Sop:
    return Sop(slug, title, '# Trip itinerary', LOCAL_SOURCE)


def skill(name: str = 'pdf-forms', description: str = 'fill and flatten AcroForm PDFs') -> Skill:
    return Skill(name, description, f'/home/u/.rqark/skills/{name}', SKILL_SOURCE)


def test_sops_are_listed_after_the_built_in_commands():
    entries = slash_entries('/', [sop()])
    assert [entry.command for entry in entries] == [name for name, _ in COMMANDS] + ['/trip-itinerary']


def test_a_sop_label_carries_its_title():
    entry = slash_entries('/trip', [sop()])[0]
    assert entry.command == '/trip-itinerary'
    assert entry.description == 'Trip itinerary'
    assert entry.kind == 'sop'
    assert entry.source == 'sop'


def test_a_sop_prefix_filters_its_entry():
    assert slash_entries('/trip', [sop()])[-1].command == '/trip-itinerary'
    assert slash_entries('/tripx', [sop()]) == []


def test_a_built_in_command_wins_a_name_clash():
    assert [entry.command for entry in slash_entries('/clear', [sop('clear', 'Clear')])] == ['/clear']


def test_a_skill_is_listed_with_its_description_and_source():
    entry = slash_entries('/pdf', [], [skill()])[0]
    assert entry.command == '/pdf-forms'
    assert entry.description == 'fill and flatten AcroForm PDFs'
    assert entry.kind == 'skill'
    assert entry.source == 'skill'


def test_a_skill_falls_back_to_when_to_use():
    entry = slash_entries('/pdf', [], [Skill('pdf-forms', '', '/s/pdf-forms', SKILL_SOURCE, 'when a PDF arrives')])[0]
    assert entry.description == 'when a PDF arrives'


def test_a_skill_wins_a_name_clash_with_a_sop():
    entries = slash_entries('/trip', [sop('trip', 'SOP trip')], [skill('trip', 'Skill trip')])
    assert [entry.command for entry in entries] == ['/trip']
    assert entries[0].kind == 'skill'


def test_a_built_in_still_wins_a_skill():
    entries = slash_entries('/clear', [], [skill('clear', 'Skill clear')])
    assert [entry.command for entry in entries] == ['/clear']
    assert entries[0].kind == 'builtin'


def test_a_long_description_is_clipped_to_keep_the_column():
    entry = SlashEntry('/x', 'd' * 200, 'skill')
    assert '…' in entry.display
    assert entry.display.split('…')[1] == 'skill'
    assert len(entry.display) == NAME_WIDTH + 40 + len('skill')
