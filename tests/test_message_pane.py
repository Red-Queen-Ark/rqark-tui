import asyncio
import time
from datetime import UTC, datetime

import pytest
from rich.color import Color
from rich.control import Control
from rich.segment import Segment
from rich.style import Style
from textual import events
from textual.app import App, ComposeResult
from textual.geometry import Offset
from textual.strip import Strip

from rqark_tui.tui.components import main as main_module
from rqark_tui.tui.components.main import MessagePane, _apply_selection_style, _crop_plain
from rqark_tui.tui.theme import active_theme, load_theme, use_theme

SELECTION_COLOR = Color.parse(active_theme().color('selection'))


class PaneApp(App[None]):
    def compose(self) -> ComposeResult:
        yield MessagePane()


def rendered_text(pane: MessagePane) -> str:
    return '\n'.join(line.text for line in pane.lines)


def rendered_colours(pane: MessagePane) -> set[Color]:
    return {segment.style.color for line in pane.lines for segment in line if segment.style is not None and segment.style.color is not None}


def track_renders(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []
    original = MessagePane._rewrite_tail

    def counting(self: MessagePane, index: int) -> None:
        calls.append(index)
        original(self, index)

    monkeypatch.setattr(MessagePane, '_rewrite_tail', counting)
    return calls


async def test_streaming_deltas_are_batched_into_a_single_render(monkeypatch):
    calls = track_renders(monkeypatch)
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        for _ in range(60):
            pane.append_agent_delta('token ')
        assert calls == []
        assert pane._dirty_index == 0
        await pilot.pause(0.4)
        assert calls == [0]
        assert pane._dirty_index is None


async def test_render_count_stays_far_below_delta_count(monkeypatch):
    calls = track_renders(monkeypatch)
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        calls.clear()
        for _ in range(60):
            pane.append_agent_delta('x')
            await asyncio.sleep(0.005)
        pane._flush_now()
        assert 0 < len(calls) <= 5


async def test_streamed_text_is_fully_rendered_after_close():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        for _ in range(40):
            pane.append_agent_delta('word ')
        pane.append_think_delta('because ')
        pane.close_agent_message()
        block = pane._blocks[0]
        body = next(section for section in block.sections if section.mode == 'body')
        assert body.text == 'word ' * 40
        assert 'word word word' in rendered_text(pane)
        assert pane._dirty_index is None


async def test_think_delta_accumulates_into_the_first_section():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('answer')
        pane.append_think_delta('first ')
        pane.append_think_delta('second ')
        sections = pane._blocks[0].sections
        assert [section.mode for section in sections] == ['think', 'body']
        assert sections[0].text == 'first second '
        assert sections[0].collapsed is True
        assert sections[1].text == 'answer'


async def test_tool_call_flushes_the_pending_stream(monkeypatch):
    calls = track_renders(monkeypatch)
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        calls.clear()
        pane.append_agent_delta('partial ')
        assert calls == []
        pane.append_tool_call('read_file', '{"path": "a.py"}')
        assert calls == [0, 1]
        assert pane._dirty_index is None
        assert 'partial' in rendered_text(pane)


async def test_pending_stream_is_rendered_before_a_new_user_message(monkeypatch):
    calls = track_renders(monkeypatch)
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        calls.clear()
        pane.append_agent_delta('streamed')
        pane.append_message('next question')
        assert calls == [0, 1]
        assert [block.kind for block in pane._blocks] == ['agent', 'user']


async def test_pending_stream_is_rendered_before_system_and_error_blocks(monkeypatch):
    calls = track_renders(monkeypatch)
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        calls.clear()
        pane.append_agent_delta('streamed')
        pane.append_error('boom')
        pane.append_system('note')
        assert calls == [0, 1, 2]
        assert [block.kind for block in pane._blocks] == ['agent', 'system', 'system']


async def test_close_agent_message_flushes_pending_stream(monkeypatch):
    calls = track_renders(monkeypatch)
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        calls.clear()
        pane.append_agent_delta('streamed')
        assert calls == []
        pane.close_agent_message()
        assert calls == [0]


async def test_tool_result_flushes_pending_stream():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('streamed')
        pane.append_tool_result('bash', 'output')
        assert pane._dirty_index is None
        assert 'streamed' in rendered_text(pane)


async def test_tool_call_burst_appends_without_rewriting_the_block(monkeypatch):
    calls = track_renders(monkeypatch)
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        calls.clear()
        for i in range(20):
            pane.append_tool_call('bash', f'{{"cmd": "ls {i}"}}')
        assert calls == [0]
        text = rendered_text(pane)
        assert text.count('use tool bash') == 20
        assert 'ls 19' in text
        assert pane._message_spans[-1] == (pane._blocks[-1].start, len(pane.lines))


async def test_tool_result_burst_appends_without_rewriting_the_block(monkeypatch):
    calls = track_renders(monkeypatch)
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_call('bash', '{"cmd": "ls"}')
        calls.clear()
        for i in range(20):
            pane.append_tool_result('bash', f'output {i}')
        assert calls == []
        assert rendered_text(pane).count('tool result: bash') == 20
        assert 'output 19' in pane._copy_text(pane._blocks[0])
        assert pane._message_spans[-1] == (pane._blocks[-1].start, len(pane.lines))
        start, end = pane._message_spans[0]
        pane._selection_start = (start, 0)
        pane._selection_end = (end - 1, main_module._END_OF_LINE)
        assert pane._selection_text() == pane._copy_text(pane._blocks[0])


async def test_mark_dirty_keeps_the_earliest_pending_index():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        for text in ('one', 'two', 'three'):
            pane.append_message(text)
        pane._mark_dirty(1)
        pane._mark_dirty(2)
        assert pane._dirty_index == 1
        pane._mark_dirty(0)
        assert pane._dirty_index == 0
        pane._flush_now()
        assert pane._dirty_index is None


async def test_flush_now_without_dirty_state_is_a_noop(monkeypatch):
    calls = track_renders(monkeypatch)
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        calls.clear()
        pane._flush_now()
        pane._flush_now()
        assert calls == []


async def test_show_status_renders_one_line_that_updates_in_place():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('question')
        pane.show_status('Compacting…')
        assert pane._blocks[-1].kind == 'status'
        assert 'Compacting…' in rendered_text(pane)
        pane.show_status('Still compacting…')
        assert [block.kind for block in pane._blocks].count('status') == 1
        text = rendered_text(pane)
        assert 'Still compacting…' in text
        assert 'Compacting…' not in text


async def test_hide_status_takes_the_line_off_the_transcript():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('question')
        pane.show_status('Compacting…')
        pane.hide_status()
        assert pane._status is None
        assert [block.kind for block in pane._blocks] == ['user']
        assert 'Compacting…' not in rendered_text(pane)
        assert 'question' in rendered_text(pane)


async def test_hide_status_keeps_blocks_appended_after_it():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('question')
        pane.show_status('Compacting…')
        pane.append_message('during')
        pane.hide_status()
        assert [block.kind for block in pane._blocks] == ['user', 'user']
        text = rendered_text(pane)
        assert 'during' in text
        assert 'Compacting…' not in text
        assert pane._message_spans[-1] == (pane._blocks[-1].start, len(pane.lines))


async def test_hide_status_is_safe_without_a_status_or_after_a_clear():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.hide_status()
        assert pane._blocks == []
        pane.show_status('Compacting…')
        pane.clear()
        assert pane._status is None
        pane.hide_status()
        assert pane._blocks == []
        assert pane.lines == []


async def test_clear_drops_the_pending_stream():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('stale ')
        assert pane._dirty_index == 0
        assert pane.clear() is pane
        assert pane._dirty_index is None
        assert pane._blocks == []
        assert pane.lines == []
        assert pane._message_spans == []
        await pilot.pause(0.3)
        assert 'stale' not in rendered_text(pane)


async def test_text_streamed_after_clear_renders_without_the_stale_prefix():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('stale ')
        pane.clear()
        pane.append_agent_delta('fresh ')
        pane.close_agent_message()
        text = rendered_text(pane)
        assert 'fresh' in text
        assert 'stale' not in text


async def test_rebuild_resets_dirty_state_and_recomputes_spans():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('one')
        pane.append_agent_delta('two')
        pane._mark_dirty(0)
        pane._rebuild()
        assert pane._dirty_index is None
        assert len(pane._message_spans) == len(pane._blocks)
        assert 'two' in rendered_text(pane)


async def test_repaint_recolours_cached_code_blocks():
    original = active_theme()
    eva = load_theme('eva')
    try:
        async with PaneApp().run_test(size=(40, 100)) as pilot:
            pane = pilot.app.query_one(MessagePane)
            await pilot.pause()
            pane.append_agent_delta('intro paragraph\n\n```python\ndef f(x):\n    return x + 1\n```\n\n')
            pane.close_agent_message()
            await pilot.pause()
            assert Color.parse(original.color('code_keyword')) in rendered_colours(pane)
            use_theme(eva)
            pane.repaint()
            await pilot.pause(0.3)
            assert pane._rewind_queue is None
            colours = rendered_colours(pane)
            assert Color.parse(eva.color('code_keyword')) in colours
            assert Color.parse(original.color('code_keyword')) not in colours
    finally:
        use_theme(original)


async def test_submitted_message_starts_a_user_block():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('hello there')
        assert [block.kind for block in pane._blocks] == ['user']
        assert 'hello there' in rendered_text(pane)


async def test_agent_delta_after_a_tool_section_starts_a_new_agent_block():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('before')
        pane.append_tool_call('bash', '{}')
        pane.append_agent_delta('after')
        assert [block.kind for block in pane._blocks] == ['agent', 'tools', 'agent']
        assert pane._blocks[0].open is False
        assert pane._blocks[2].sections[-1].text == 'after'


async def test_tool_result_reuses_an_open_tools_block():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_call('bash', '{"cmd": "ls"}')
        pane.append_tool_result('bash', '  result body  ')
        assert [block.kind for block in pane._blocks] == ['tools']
        assert pane._blocks[0].open is True
        modes = [section.mode for section in pane._blocks[0].sections]
        assert modes == ['tool', 'result']
        result = pane._blocks[0].sections[1]
        assert result.text == 'result body'
        assert result.collapsed is True


async def test_tool_result_without_a_tool_call_starts_a_tools_block():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_result('', 'output')
        assert [block.kind for block in pane._blocks] == ['tools']
        assert pane._blocks[0].sections[0].name == 'tool'


async def test_error_block_uses_the_system_kind():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_error('something broke')
        assert [block.kind for block in pane._blocks] == ['system']
        assert pane._blocks[0].sections[0].mode == 'error'
        assert 'something broke' in rendered_text(pane)


async def test_copy_text_includes_tool_arguments_and_results():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('question')
        pane.append_tool_call('bash', '{"cmd": "ls -la"}')
        pane.append_tool_result('bash', 'file list')
        pane.set_tool_keys({'bash': 'cmd'})
        assert pane._copy_text(pane._blocks[0]) == 'User\nquestion'
        assert pane._copy_text(pane._blocks[1]) == 'Agent\nuse tool bash ls -la\nfile list'


MAIN_AGENT = 'angel-holiday:session-uuid'
SUB_AGENT = '0f8a1c2d-3e4f-5a6b-7c8d-9e0f1a2b3c4d'


async def test_agent_header_labels_the_main_agent_by_name_and_subagents_by_id():
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('main answer', agent_id=MAIN_AGENT)
        pane.close_agent_message(MAIN_AGENT)
        pane.append_agent_delta('sub answer', agent_id=SUB_AGENT, path=(MAIN_AGENT,))
        pane.close_agent_message(SUB_AGENT, (MAIN_AGENT,))
        headers = [line.text for line in pane.lines if line.text.startswith('Agent')]
        assert headers[0].startswith('Agent - angel-holiday ')
        assert headers[1].startswith('Agent - 0f8a1c2d ')
        assert pane._copy_text(pane._blocks[1]).startswith('Agent - 0f8a1c2d')


async def test_subagent_stream_does_not_merge_into_the_main_agent_block():
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('main ', agent_id=MAIN_AGENT)
        pane.append_tool_call('subagent', '{}', agent_id=MAIN_AGENT)
        pane.append_agent_delta('sub ', agent_id=SUB_AGENT, path=(MAIN_AGENT,))
        pane.append_tool_result('subagent', 'done', agent_id=MAIN_AGENT)
        pane.append_agent_delta('resumed', agent_id=MAIN_AGENT)
        assert [(block.kind, block.agent) for block in pane._blocks] == [('agent', 'angel-holiday'), ('tools', 'angel-holiday'), ('agent', '0f8a1c2d'), ('tools', 'angel-holiday'), ('agent', 'angel-holiday')]
        assert pane._blocks[0].sections[-1].text == 'main '
        assert pane._blocks[2].sections[-1].text == 'sub '
        assert pane._blocks[4].sections[-1].text == 'resumed'


async def test_interleaved_subagent_streams_keep_one_block_each():
    other_sub = '1a2b3c4d-3e4f-5a6b-7c8d-9e0f1a2b3c4d'
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('main ', agent_id=MAIN_AGENT)
        pane.append_tool_call('subagent', '{}', agent_id=MAIN_AGENT)
        for index in range(4):
            pane.append_agent_delta(f'a{index} ', agent_id=SUB_AGENT, path=(MAIN_AGENT,))
            pane.append_agent_delta(f'b{index} ', agent_id=other_sub, path=(MAIN_AGENT,))
        pane.append_tool_call('web_search', '{}', agent_id=SUB_AGENT, path=(MAIN_AGENT,))
        pane.append_agent_delta('c', agent_id=SUB_AGENT, path=(MAIN_AGENT,))
        pane.append_agent_delta('d', agent_id=other_sub, path=(MAIN_AGENT,))
        pane.close_agent_message(SUB_AGENT, (MAIN_AGENT,))
        pane.close_agent_message(other_sub, (MAIN_AGENT,))
        assert [(block.kind, block.agent) for block in pane._blocks] == [('agent', 'angel-holiday'), ('tools', 'angel-holiday'), ('agent', '0f8a1c2d'), ('agent', '1a2b3c4d'), ('tools', '0f8a1c2d'), ('agent', '0f8a1c2d')]
        assert pane._blocks[2].sections[-1].text == 'a0 a1 a2 a3 '
        assert pane._blocks[3].sections[-1].text == 'b0 b1 b2 b3 d'
        assert pane._blocks[5].sections[-1].text == 'c'
        assert len(pane._message_spans) == len(pane._blocks)
        headers = [line.text for line in pane.lines if line.text.startswith('Agent')]
        assert [header.split()[2] for header in headers] == ['angel-holiday', 'angel-holiday', '0f8a1c2d', '1a2b3c4d', '0f8a1c2d', '0f8a1c2d']


async def test_tool_display_falls_back_to_raw_arguments_on_bad_json():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.set_tool_keys({'bash': 'cmd'})
        pane.append_tool_call('bash', 'not json at all')
        assert 'not json at all' in pane._copy_text(pane._blocks[0])


async def test_tool_display_is_truncated_without_a_display_key():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_call('bash', 'x' * 100)
        section = pane._blocks[0].sections[0]
        assert pane._tool_display(section) == 'x' * 40


async def test_action_copy_message_copies_whole_block_and_clears_selection(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('question')
        pane._selection_start = (0, 0)
        pane._selection_end = (0, 1)
        pane.action_copy_message(0)
        await pilot.app.workers.wait_for_complete()
        assert copied == ['User\nquestion']
        assert pilot.app.clipboard == 'User\nquestion'
        assert pane._has_selection is False


async def test_action_copy_message_ignores_out_of_range_indices(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('question')
        pane.action_copy_message(-1)
        pane.action_copy_message(5)
        assert copied == []


async def test_copy_message_uses_live_text_before_the_next_flush(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('unflushed tail')
        pane.action_copy_message(0)
        await pilot.app.workers.wait_for_complete()
        assert copied == ['Agent\nunflushed tail']


async def test_action_toggle_section_rewrites_the_last_block():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('body')
        pane.append_think_delta('reasoning text')
        pane.action_toggle_section(0, 0)
        assert pane._blocks[0].sections[0].collapsed is False
        assert 'reasoning text' in rendered_text(pane)
        pane.action_toggle_section(0, 0)
        assert pane._blocks[0].sections[0].collapsed is True
        assert 'reasoning text' not in rendered_text(pane)


async def test_action_toggle_section_rewrites_an_earlier_block():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('body')
        pane.append_think_delta('reasoning text')
        pane.append_message('later message')
        pane.action_toggle_section(0, 0)
        assert pane._blocks[0].sections[0].collapsed is False
        assert 'reasoning text' in rendered_text(pane)
        assert 'later message' in rendered_text(pane)


async def test_action_toggle_section_never_rebuilds_the_whole_log(monkeypatch):
    monkeypatch.setattr(MessagePane, '_rebuild', lambda self: pytest.fail('full rebuild'))
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('body')
        pane.append_think_delta('reasoning text')
        pane.append_message('later message')
        pane.action_toggle_section(0, 0)
        assert 'reasoning text' in rendered_text(pane)


async def test_tool_arguments_are_parsed_once_per_section(monkeypatch):
    parses: list[str] = []
    original = main_module.json.loads

    def counting_loads(text: str):
        if text.startswith('{"cmd"'):
            parses.append(text)
        return original(text)

    monkeypatch.setattr(main_module.json, 'loads', counting_loads)
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.set_tool_keys({'bash': 'cmd'})
        for i in range(5):
            pane.append_tool_call('bash', f'{{"cmd": "ls {i}"}}')
        pane.action_toggle_section(0, 0)
        pane._rebuild()
        assert len(parses) == 5


async def test_action_toggle_section_ignores_out_of_range_indices():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('body')
        pane.action_toggle_section(3, 0)
        pane.action_toggle_section(0, 9)
        assert pane._blocks[0].sections[-1].text == 'body'


async def test_format_time_localises_aware_timestamps():
    aware = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert MessagePane._format_time(aware) == aware.astimezone().strftime('%Y-%m-%d %H:%M:%S')
    naive = datetime(2026, 1, 2, 3, 4, 5)
    assert MessagePane._format_time(naive) == '2026-01-02 03:04:05'


@pytest.mark.parametrize(
    ('text', 'start', 'end', 'expected'),
    [('abcdef', 0, 6, 'abcdef'), ('abcdef', 2, 4, 'cd'), ('abcdef', 4, 2, ''), ('abcdef', 0, 99, 'abcdef'), ('abcdef', 99, 100, ''), ('你好世界', 0, 4, '你好'), ('你好世界', 2, 6, '好世'), ('你好世界', 0, 3, '你')],
)
def test_crop_plain_slices_by_cell_width(text, start, end, expected):
    assert _crop_plain(text, start, end) == expected


def test_apply_selection_style_highlights_only_the_selected_cells():
    strip = Strip([Segment('abcdef')], 6)
    styled = _apply_selection_style(strip, 2, 4)
    assert styled.text == 'abcdef'
    assert styled.cell_length == 6
    highlighted = ''.join(segment.text for segment in styled._segments if segment.style and segment.style.bgcolor == SELECTION_COLOR)
    assert highlighted == 'cd'


def test_apply_selection_style_keeps_control_segments_untouched():
    control = Control.move_to(0, 0)
    strip = Strip([Segment('', Style(), control), Segment('abc')], 3)
    styled = _apply_selection_style(strip, 0, 3)
    assert styled._segments[0].control is control
    assert ''.join(segment.text for segment in styled._segments) == 'abc'
    assert all(segment.style is not None and segment.style.bgcolor == SELECTION_COLOR for segment in styled._segments[1:])


def test_apply_selection_style_is_a_noop_for_an_empty_range():
    strip = Strip([Segment('abc')], 3)
    styled = _apply_selection_style(strip, 1, 1)
    assert all(segment.style is None or segment.style.bgcolor is None for segment in styled._segments)


async def test_whole_message_selection_returns_unwrapped_text():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        text = 'alpha beta gamma delta epsilon zeta eta theta iota kappa lambda'
        pane.append_message(text)
        start, end = pane._message_spans[0]
        assert end - start > 1
        pane._selection_start = (start, 0)
        pane._selection_end = (end - 1, main_module._END_OF_LINE)
        assert pane._selection_text() == pane._copy_text(pane._blocks[0])


async def test_select_all_returns_unwrapped_text_for_every_message():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('alpha beta gamma delta epsilon zeta eta theta iota')
        pane.append_agent_delta('kappa lambda mu nu xi omicron pi rho sigma tau')
        pane.close_agent_message()
        assert all(end - start > 1 for start, end in pane._message_spans)
        pane._selection_start = (0, 0)
        pane._selection_end = (len(pane.lines) - 1, main_module._END_OF_LINE)
        assert pane._selection_text() == '\n'.join(pane._copy_text(block) for block in pane._blocks)


async def test_selection_ending_inside_a_message_crops_its_last_row():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('abcdefghij')
        start, end = pane._message_spans[0]
        pane._selection_start = (start, 0)
        pane._selection_end = (end - 1, 4)
        rows = pane._selection_text().split('\n')
        assert rows[0].startswith('User')
        assert rows[1] == 'abcd'


async def test_partial_selection_crops_rows_to_the_dragged_columns():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('abcdefghij')
        pane._selection_start = (1, 0)
        pane._selection_end = (1, 4)
        assert pane._selection_text() == 'abcd'


async def test_selection_spanning_rows_keeps_the_middle_rows_whole():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('abcdefghij')
        pane.append_message('klmnopqrst')
        pane.append_message('uvwxyz')
        pane._selection_start = (1, 2)
        pane._selection_end = (5, 3)
        rows = pane._selection_text().split('\n')
        assert rows[0] == 'cdefghij'
        assert rows[1] == 'User'
        assert rows[2] == 'klmnopqrst'
        assert rows[3].startswith('User')
        assert rows[4] == 'uvw'


async def test_selection_text_is_empty_without_a_selection():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('text')
        assert pane._selection_text() == ''
        assert pane.copy_selection() is False


async def test_column_range_clips_the_first_and_last_rows():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        assert pane._column_range(0, (0, 3), (0, 7)) == (3, 7)
        assert pane._column_range(3, (3, 2), (5, 4)) == (2, main_module._END_OF_LINE)
        assert pane._column_range(4, (3, 2), (5, 4)) == (0, main_module._END_OF_LINE)
        assert pane._column_range(5, (3, 2), (5, 4)) == (0, 4)


async def test_span_for_row_maps_rows_to_message_indices():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('first')
        pane.append_message('second')
        first, second = pane._message_spans
        assert pane._span_for_row(first[0]) == 0
        assert pane._span_for_row(second[0]) == 1
        assert pane._span_for_row(second[1] + 5) is None


async def test_virtual_offset_clamps_to_the_available_lines():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('only line')
        row, column = pane._virtual_offset(Offset(0, 999))
        assert row == len(pane.lines) - 1
        assert column >= 0


async def test_copy_selection_returns_true_when_text_is_selected(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('abcdefghij')
        pane._selection_start = (1, 0)
        pane._selection_end = (1, 4)
        assert pane.copy_selection() is True
        await pilot.app.workers.wait_for_complete()
        assert copied == ['abcd']
        pane._clear_selection()
        assert pane.copy_selection() is False


async def test_copy_to_clipboards_sets_both_clipboards_and_notifies(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane._copy_to_clipboards('payload')
        await pilot.app.workers.wait_for_complete()
        assert copied == ['payload']
        assert pilot.app.clipboard == 'payload'


async def test_a_failed_clipboard_write_is_reported_instead_of_copied(monkeypatch):
    monkeypatch.setattr(main_module, 'write_system_clipboard', lambda _text: 'pbcopy not found')
    notices: list[tuple[str, str | None]] = []

    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.notify = lambda message, severity=None, **kwargs: notices.append((message, severity))
        pane._copy_to_clipboards('payload')
        await pilot.app.workers.wait_for_complete()
        assert notices == [('Copied inside the app only — pbcopy not found', 'warning')]
        assert pilot.app.clipboard == 'payload', 'the in-app clipboard still gets the text'


async def test_a_slow_clipboard_write_does_not_freeze_the_app(monkeypatch):
    def slow_write(_text: str) -> None:
        time.sleep(0.4)
        return None

    monkeypatch.setattr(main_module, 'write_system_clipboard', slow_write)
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        started = time.monotonic()
        pane._copy_to_clipboards('payload')
        elapsed = time.monotonic() - started
        assert elapsed < 0.1, 'the event loop must keep running while the clipboard program runs'
        await pilot.app.workers.wait_for_complete()


async def test_a_working_clipboard_write_says_copied(monkeypatch):
    monkeypatch.setattr(main_module, 'write_system_clipboard', lambda _text: None)
    notices: list[tuple[str, str | None]] = []

    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.notify = lambda message, severity=None, **kwargs: notices.append((message, severity))
        pane._copy_to_clipboards('payload')
        await pilot.app.workers.wait_for_complete()
        assert notices == [('Copied', None)]


async def test_super_c_copies_the_selection(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        pane.focus()
        await pilot.pause()
        pane.append_message('abcdefghij')
        pane._selection_start = (1, 0)
        pane._selection_end = (1, 4)
        await pilot.press('super+c')
        assert copied == ['abcd']


async def test_ctrl_a_selects_every_row_and_ctrl_c_copies(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        pane.focus()
        await pilot.pause()
        pane.append_message('abcdefghij')
        await pilot.press('ctrl+a')
        assert pane._selection_start == (0, 0)
        assert pane._selection_end[0] == len(pane.lines) - 1
        await pilot.press('ctrl+c')
        assert copied == [pane._copy_text(pane._blocks[0])]


def content_offset(pane: MessagePane, x: int, y: int) -> tuple[int, int]:
    base = pane.content_region.offset - pane.region.offset
    return (base.x + x, base.y + y)


async def test_mouse_drag_selects_the_dragged_rows():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('abcdefghij')
        pane.append_message('klmnopqrst')
        await pilot.mouse_down(MessagePane, offset=content_offset(pane, 2, 1))
        assert pane._selection_anchor is not None
        await pilot._post_mouse_events([events.MouseMove], MessagePane, offset=content_offset(pane, 4, 3), button=1)
        assert pane._has_selection is True
        await pilot.mouse_up(MessagePane, offset=content_offset(pane, 4, 3))
        assert pane._has_selection is True
        assert pane._selection_anchor is None
        assert pane._selection_start[0] == 1
        assert pane._selection_end[0] == 3


async def test_releasing_a_drag_leaves_the_clipboard_alone(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    monkeypatch.delenv('RQARK_COPY_ON_RELEASE', raising=False)
    monkeypatch.setenv('TERM_PROGRAM', 'vscode')
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('abcdefghij')
        pane.append_message('klmnopqrst')
        await pilot.mouse_down(MessagePane, offset=content_offset(pane, 2, 1))
        await pilot._post_mouse_events([events.MouseMove], MessagePane, offset=content_offset(pane, 4, 3), button=1)
        await pilot.mouse_up(MessagePane, offset=content_offset(pane, 4, 3))
        assert copied == []
        assert pane._has_selection is True
        await pilot.press('ctrl+c')
        assert copied
        assert copied[-1].split('\n')[0].startswith('cdefghij')


async def test_releasing_a_drag_copies_when_the_option_is_on(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    monkeypatch.setenv('RQARK_COPY_ON_RELEASE', '1')
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('abcdefghij')
        pane.append_message('klmnopqrst')
        await pilot.mouse_down(MessagePane, offset=content_offset(pane, 2, 1))
        await pilot._post_mouse_events([events.MouseMove], MessagePane, offset=content_offset(pane, 4, 3), button=1)
        await pilot.mouse_up(MessagePane, offset=content_offset(pane, 4, 3))
        assert copied
        assert pilot.app.clipboard == copied[-1]


async def test_a_click_without_a_drag_copies_nothing(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('abcdefghij')
        await pilot.mouse_down(MessagePane, offset=content_offset(pane, 2, 1))
        await pilot.mouse_up(MessagePane, offset=content_offset(pane, 2, 1))
        assert copied == []
        assert pane._has_selection is False


async def test_single_click_without_drag_clears_the_selection():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('abcdefghij')
        pane._selection_start = (0, 0)
        pane._selection_end = (0, 4)
        await pilot.mouse_down(MessagePane, offset=content_offset(pane, 2, 1))
        assert pane._selection_anchor is not None
        await pilot.mouse_up(MessagePane, offset=content_offset(pane, 2, 1))
        assert pane._has_selection is False
        assert pane._selection_anchor is None


def border_offset(pane: MessagePane, x: int = 3, y: int = 0) -> tuple[int, int]:
    """An offset inside the pane's top border row."""
    return (x, y)


async def test_a_click_inside_the_text_does_not_hold_the_mouse_capture():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('abcdefghij')
        await pilot.mouse_down(MessagePane, offset=content_offset(pane, 2, 1))
        assert pilot.app.mouse_captured is pane
        await pilot.mouse_up(MessagePane, offset=content_offset(pane, 2, 1))
        assert pilot.app.mouse_captured is None


async def test_a_click_on_the_border_never_captures_the_mouse():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('abcdefghij')
        await pilot.click(MessagePane, offset=border_offset(pane))
        assert pilot.app.mouse_captured is None
        assert pane._selection_anchor is None


async def test_a_re_render_mid_drag_still_releases_the_mouse_capture():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('abcdefghij')
        pane.append_message('klmnopqrst')
        await pilot.mouse_down(MessagePane, offset=content_offset(pane, 2, 1))
        # A streaming agent re-writes its block between the press and the release.
        pane.append_agent_delta('more text arrives', agent_id='Angel Holiday:uuid')
        pane._flush_now()
        await pilot.mouse_up(MessagePane, offset=content_offset(pane, 4, 3))
        assert pilot.app.mouse_captured is None
        assert pane._selection_anchor is None


async def test_a_drag_that_spans_a_re_render_keeps_its_selection():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('abcdefghij')
        pane.append_message('klmnopqrst')
        await pilot.mouse_down(MessagePane, offset=content_offset(pane, 2, 1))
        pane.append_agent_delta('more text arrives', agent_id='Angel Holiday:uuid')
        pane._flush_now()
        await pilot._post_mouse_events([events.MouseMove], MessagePane, offset=content_offset(pane, 4, 3), button=1)
        assert pane._has_selection is True
        await pilot.mouse_up(MessagePane, offset=content_offset(pane, 4, 3))
        assert pane._has_selection is True
        assert pane._selection_start[0] == 1
        assert pane._selection_end[0] == 3


async def test_removing_the_pane_while_dragging_releases_the_mouse_capture():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('abcdefghij')
        await pilot.mouse_down(MessagePane, offset=content_offset(pane, 2, 1))
        assert pilot.app.mouse_captured is pane
        await pane.remove()
        await pilot.pause()
        assert pilot.app.mouse_captured is None


@pytest.mark.parametrize(
    ('value', 'expected'),
    [
        ('plain text', 'plain text'),
        ([{'type': 'text', 'text': 'one'}, {'type': 'text', 'text': 'two'}], 'one\ntwo'),
        ([], ''),
        (None, ''),
        ({'type': 'image_url', 'image_url': {'url': 'https://example.com/a.png'}}, ''),
        ({'type': 'text', 'text': 'wrapped'}, 'wrapped'),
        (42, '42'),
    ],
)
def test_content_text_normalises_provider_content_parts(value, expected):
    assert main_module._content_text(value) == expected


async def test_user_message_with_content_parts_renders_its_text():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message([{'type': 'text', 'text': '@src/rqark_tui/tui/ 點解佢成日會整死我 vscode'}])
        assert '@src/rqark_tui/tui/ 點解佢成日會整死我 vscode' in rendered_text(pane).replace('\n', '')
        assert pane._blocks[0].sections[0].text == '@src/rqark_tui/tui/ 點解佢成日會整死我 vscode'
        assert pane._copy_text(pane._blocks[0]).endswith('@src/rqark_tui/tui/ 點解佢成日會整死我 vscode')


async def test_streaming_delta_accepts_content_parts():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('start ')
        pane.append_agent_delta([{'type': 'text', 'text': 'end'}])
        pane.close_agent_message()
        assert 'start end' in rendered_text(pane)


async def test_think_delta_accepts_content_parts():
    async with PaneApp().run_test(size=(20, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_think_delta([{'type': 'text', 'text': 'binary search'}])
        assert pane._blocks[0].sections[0].text == 'binary search'


async def test_user_message_with_images_renders_placeholders():
    async with PaneApp().run_test(size=(20, 60)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('look at this', images=['data:image/png;base64,AAAA', 'data:image/png;base64,BBBB'])
        text = rendered_text(pane)
        assert '[image 1]' in text
        assert '[image 2]' in text
        assert pane._blocks[0].sections[0].text == 'look at this'
        assert pane._copy_text(pane._blocks[0]).endswith('[image 2]')


async def test_image_only_message_renders_without_a_body():
    async with PaneApp().run_test(size=(20, 60)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('', images=['data:image/png;base64,AAAA'])
        assert [section.mode for section in pane._blocks[0].sections] == ['image']
        assert '[image 1]' in rendered_text(pane)


class RevertPaneApp(App[None]):
    def __init__(self) -> None:
        super().__init__()
        self.reverts: list[str] = []

    def compose(self) -> ComposeResult:
        yield MessagePane()

    def on_message_pane_revert_requested(self, event: MessagePane.RevertRequested) -> None:
        self.reverts.append(event.message_id)


async def test_revert_button_sits_left_of_copy_in_orange_on_a_user_message():
    async with PaneApp().run_test(size=(80, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('first', message_id='m1')
        pane.append_message('second', message_id='m2')
        head = pane._header_row(pane._blocks[0], 0)
        assert head.plain.index('[revert]') < head.plain.index('[copy]')
        revert_span = next(span for span in head.spans if 'revert' in head.plain[span.start : span.end])
        assert revert_span.style.color == Color.parse(active_theme().color('warning'))
        assert revert_span.style.meta['@click'] == 'revert_message(0)'


async def test_revert_button_is_absent_for_a_lone_user_message():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('only', message_id='m1')
        head = pane._header_row(pane._blocks[0], 0)
        assert '[copy]' in head.plain
        assert '[revert]' not in head.plain


async def test_revert_button_is_absent_without_a_message_id():
    async with PaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('first')
        pane.append_message('second')
        head = pane._header_row(pane._blocks[0], 0)
        assert '[copy]' in head.plain
        assert '[revert]' not in head.plain


async def test_revert_button_is_absent_on_agent_blocks():
    async with PaneApp().run_test(size=(80, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('answer', agent_id=MAIN_AGENT)
        pane.close_agent_message(MAIN_AGENT)
        head = pane._header_row(pane._blocks[0], 0)
        assert '[copy]' in head.plain
        assert '[revert]' not in head.plain


async def test_action_revert_message_posts_the_user_message_id():
    async with RevertPaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('first', message_id='m1')
        pane.append_message('second', message_id='m2')
        pane.action_revert_message(1)
        await pilot.pause()
        assert pilot.app.reverts == ['m2']


async def test_action_revert_message_ignores_non_revertible_blocks():
    async with RevertPaneApp().run_test(size=(40, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('only', message_id='m1')
        pane.action_revert_message(0)
        pane.action_revert_message(9)
        await pilot.pause()
        assert pilot.app.reverts == []


async def test_set_last_user_message_id_attaches_the_id_and_renders_the_button():
    async with PaneApp().run_test(size=(80, 100)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_message('first')
        pane.append_message('second')
        assert '[revert]' not in rendered_text(pane)
        pane.set_last_user_message_id('m2')
        assert pane._blocks[1].message_id == 'm2'
        assert pane._blocks[0].message_id == ''
        assert '[revert]' in rendered_text(pane)


def fill_pane(pane: MessagePane, count: int = 40) -> None:
    for index in range(count):
        pane.append_system(f'line {index}')


async def test_appends_follow_the_tail_while_the_view_sits_at_the_bottom():
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_pane(pane)
        await pilot.pause()
        assert pane.max_scroll_y > 0
        assert pane.scroll_offset.y == pane.max_scroll_y


async def test_appends_do_not_pull_a_scrolled_up_view_to_the_tail():
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_pane(pane)
        await pilot.pause()
        pane.scroll_y = 0
        await pilot.pause()
        pane.append_system('newest')
        await pilot.pause()
        assert pane.scroll_offset.y == 0


async def test_appends_follow_again_once_the_view_is_back_at_the_tail():
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_pane(pane)
        await pilot.pause()
        pane.scroll_y = 0
        await pilot.pause()
        pane.append_system('while scrolled up')
        await pilot.pause()
        pane.scroll_y = pane.max_scroll_y
        await pilot.pause()
        pane.append_system('newest')
        await pilot.pause()
        assert pane.scroll_offset.y == pane.max_scroll_y


async def test_streaming_deltas_do_not_pull_a_scrolled_up_view_to_the_tail():
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_pane(pane)
        await pilot.pause()
        pane.scroll_y = 0
        await pilot.pause()
        for _ in range(3):
            pane.append_agent_delta('token ')
            await pilot.pause(0.3)
        assert pane.scroll_offset.y == 0


async def test_rebuild_from_a_resize_does_not_pull_a_scrolled_up_view_to_the_tail():
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_pane(pane)
        await pilot.pause()
        pane.scroll_y = 0
        await pilot.pause()
        await pilot.resize_terminal(30, 20)
        await pilot.pause()
        assert pane.scroll_offset.y == 0


@pytest.fixture
def small_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(MessagePane, 'TRANSCRIPT_MAX_ROWS', 20)
    monkeypatch.setattr(MessagePane, 'TRANSCRIPT_BACKFILL_ROWS', 10)


def fill_long_pane(pane: MessagePane, count: int = 40) -> None:
    for index in range(count):
        pane.append_system(f'line {index}')


async def test_a_long_transcript_mounts_only_the_newest_rows(small_window):
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_long_pane(pane)
        await pilot.pause()
        assert pane._mount_start > 0
        assert len(pane.lines) <= MessagePane.TRANSCRIPT_MAX_ROWS
        assert pane._blocks[0].start == -1
        assert pane._message_spans[0] is None
        assert 'line 0 ' not in rendered_text(pane)
        assert 'line 39' in rendered_text(pane)


async def test_scrolling_to_the_top_backfills_earlier_rows_without_moving_the_view(small_window):
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_long_pane(pane)
        await pilot.pause()
        mounted = pane._mount_start
        top_before = pane.lines[0].text
        pane.scroll_to(y=0, animate=False)
        await pilot.pause()
        assert pane._mount_start < mounted
        assert pane.scroll_offset.y > 0
        assert pane.lines[pane.scroll_offset.y].text == top_before


async def test_a_backfilled_block_is_mounted_at_its_old_row_range(small_window):
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_long_pane(pane)
        await pilot.pause()
        mounted = pane._mount_start
        pane.scroll_to(y=0, animate=False)
        await pilot.pause()
        assert pane._mount_start < mounted
        assert pane._blocks[pane._mount_start].start == 0
        assert 'line ' in rendered_text(pane)
        start, end = pane._message_spans[pane._mount_start]
        assert pane.lines[start].text.startswith('System')
        assert start < end


async def test_an_animated_scroll_to_the_top_backfills_without_crashing(small_window):
    async with PaneApp().run_test(size=(40, 8)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_long_pane(pane)
        await pilot.pause()
        mounted = pane._mount_start
        top_before = pane.lines[int(pane.scroll_offset.y)].text
        pane.scroll_to(y=0, animate=True, duration=0.1)
        await pilot.wait_for_animation()
        await pilot.pause()
        assert pane._mount_start < mounted
        assert pane.lines[int(pane.scroll_offset.y)].text == top_before


async def test_a_second_animated_scroll_to_the_top_backfills_again(small_window):
    async with PaneApp().run_test(size=(40, 8)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_long_pane(pane)
        await pilot.pause()
        pane.scroll_to(y=0, animate=True, duration=0.1)
        await pilot.wait_for_animation()
        await pilot.pause()
        first = pane._mount_start
        pane.scroll_to(y=0, animate=True, duration=0.1)
        await pilot.wait_for_animation()
        await pilot.pause()
        assert pane._mount_start < first


async def test_trimming_above_a_scrolled_up_view_keeps_the_visible_rows_still(small_window):
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_long_pane(pane)
        await pilot.pause()
        pane.scroll_to(y=5, animate=False)
        await pilot.pause()
        top_before = pane.lines[pane.scroll_offset.y].text
        pane.append_system('appended')
        await pilot.pause()
        assert pane.lines[pane.scroll_offset.y].text == top_before


async def test_appends_still_follow_the_tail_when_the_window_is_trimmed(small_window):
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_long_pane(pane)
        await pilot.pause()
        assert pane.scroll_offset.y == pane.max_scroll_y
        pane.append_system('newest')
        await pilot.pause()
        assert pane.scroll_offset.y == pane.max_scroll_y
        assert 'newest' in rendered_text(pane)


async def test_a_resize_rerenders_only_the_mounted_window(small_window):
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_long_pane(pane)
        await pilot.pause()
        mounted = pane._mount_start
        emitted: list[int] = []
        original = pane._emit_block
        pane._emit_block = lambda idx: emitted.append(idx) or original(idx)
        await pilot.resize_terminal(30, 20)
        await pilot.pause(0.5)
        assert emitted
        assert min(emitted) == mounted


async def test_selection_still_copies_the_visible_rows_of_a_trimmed_transcript(small_window):
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_long_pane(pane)
        await pilot.pause()
        pane._selection_start = (0, 0)
        pane._selection_end = (len(pane.lines) - 1, main_module._END_OF_LINE)
        text = pane._selection_text()
        assert 'line 39' in text
        assert 'line 0 ' not in text


async def test_a_thousand_block_transcript_stays_within_the_row_budget():
    async with PaneApp().run_test(size=(80, 40)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        for index in range(1000):
            pane.append_system(f'line {index}')
        await pilot.pause()
        assert len(pane.lines) <= MessagePane.TRANSCRIPT_MAX_ROWS
        assert 'line 999' in rendered_text(pane)
        assert pane._mount_start > 800


DIFF_RESULT = """--- a/src/app.py
+++ b/src/app.py
@@ -1,2 +1,3 @@
 keep
-drop
+added one
+added two
"""


def line_colours(pane: MessagePane, prefix: str) -> set[str]:
    for line in pane.lines:
        if line.text.startswith(prefix):
            return {segment.style.color.get_truecolor().hex for segment in line._segments if segment.style is not None and segment.style.color is not None}
    return set()


async def test_diff_tool_result_renders_coloured_rows_when_expanded():
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_call('apply_patch', '{}')
        pane.append_tool_result('apply_patch', DIFF_RESULT)
        assert pane._blocks[0].sections[1].diff is True
        assert 'added one' not in rendered_text(pane)
        pane.action_toggle_section(0, 1)
        assert 'added one' in rendered_text(pane)
        add = Color.parse(active_theme().color('diff_add')).get_truecolor().hex
        delete = Color.parse(active_theme().color('diff_del')).get_truecolor().hex
        assert add in line_colours(pane, '+added one')
        assert delete in line_colours(pane, '-drop')


async def test_plain_tool_result_is_not_flagged_as_a_diff():
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_result('bash', 'total 8\n-rw-r--r-- 1 user user 0 f')
        assert pane._blocks[0].sections[0].diff is False


async def test_copy_text_returns_the_raw_patch_not_the_render():
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_call('apply_patch', '{}')
        pane.append_tool_result('apply_patch', DIFF_RESULT)
        pane.action_toggle_section(0, 1)
        copied = pane._copy_text(pane._blocks[0])
        assert DIFF_RESULT.strip() in copied
        assert '@@ -1,2 +1,3 @@' in copied


EDIT_CALL = '{"path": "src/app.py", "old_string": "keep\\ndrop", "new_string": "keep\\nadded one"}'

WRITE_CALL = '{"path": "src/new.py", "content": "first line\\nsecond line"}'


async def test_edit_result_is_rendered_as_a_diff_rebuilt_from_the_arguments():
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_call('edit_file', EDIT_CALL)
        pane.append_tool_result('edit_file', 'Successfully edited src/app.py')
        section = pane._blocks[0].sections[1]
        assert section.diff is True
        assert section.text == 'Successfully edited src/app.py'
        pane.action_toggle_section(0, 1)
        assert '-drop' in rendered_text(pane)
        add = Color.parse(active_theme().color('diff_add')).get_truecolor().hex
        assert add in line_colours(pane, '+added one')


async def test_write_result_is_rendered_as_additions():
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_call('write_file', WRITE_CALL)
        pane.append_tool_result('write_file', 'Wrote 2 lines to src/new.py')
        assert pane._blocks[0].sections[1].diff is True
        pane.action_toggle_section(0, 1)
        assert '+first line' in rendered_text(pane)
        assert '+second line' in rendered_text(pane)


async def test_result_without_arguments_stays_plain():
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_call('read_file', '{"path": "src/app.py"}')
        pane.append_tool_result('read_file', 'line one\nline two')
        assert pane._blocks[0].sections[1].diff is False


async def test_accordion_header_counts_the_change():
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_call('edit_file', EDIT_CALL)
        pane.append_tool_result('edit_file', 'Successfully edited src/app.py')
        assert any('tool result: ' in line.text and '+1 -1' in line.text for line in pane.lines)


async def test_failed_edit_does_not_show_a_rebuilt_diff():
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_call('edit_file', EDIT_CALL)
        pane.append_tool_result('edit_file', 'Error: File not found: src/app.py')
        assert pane._blocks[0].sections[1].diff is False


async def test_a_result_still_finds_its_call_after_the_agent_spoke():
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_call('edit_file', EDIT_CALL)
        pane.append_agent_delta('done')
        pane.append_tool_result('edit_file', 'Successfully edited src/app.py')
        result = pane._blocks[-1].sections[-1]
        assert result.mode == 'result'
        assert result.diff is True


async def test_each_call_answers_at_most_one_result():
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_call('edit_file', EDIT_CALL)
        pane.append_tool_result('edit_file', 'Successfully edited src/app.py')
        pane.append_tool_result('edit_file', 'Successfully edited src/app.py')
        second = pane._blocks[-1].sections[-1]
        assert second.diff is False


SECOND_EDIT_CALL = '{"path": "src/b.py", "old_string": "old b", "new_string": "new b"}'


async def test_two_edits_of_the_same_tool_pair_in_call_order():
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_call('edit_file', EDIT_CALL)
        pane.append_tool_call('edit_file', SECOND_EDIT_CALL)
        pane.append_tool_result('edit_file', 'Successfully edited src/app.py')
        pane.append_tool_result('edit_file', 'Successfully edited src/b.py')
        first, second = pane._blocks[0].sections[-2:]
        assert 'src/app.py' in first.patch and 'new b' not in first.patch
        assert 'src/b.py' in second.patch and 'added one' not in second.patch


async def test_results_that_land_out_of_order_pair_by_call_id():
    """Concurrent tools finish in any order, so the name alone cannot pair a result."""
    async with PaneApp().run_test(size=(40, 120)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_tool_call('edit_file', EDIT_CALL, call_id='c1')
        pane.append_tool_call('edit_file', SECOND_EDIT_CALL, call_id='c2')
        pane.append_tool_result('edit_file', 'Successfully edited src/b.py', call_id='c2')
        pane.append_tool_result('edit_file', 'Successfully edited src/app.py', call_id='c1')
        first, second = pane._blocks[0].sections[-2:]
        assert 'src/b.py' in first.patch and 'added one' not in first.patch
        assert 'src/app.py' in second.patch and 'new b' not in second.patch


async def test_narrow_resize_keeps_a_sane_render_width(small_window):
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_long_pane(pane)
        await pilot.pause()
        await pilot.resize_terminal(6, 20)
        await pilot.pause(0.5)
        assert pane._render_width >= MessagePane.MIN_RENDER_WIDTH


async def test_resize_rebuild_yields_between_slices(monkeypatch):
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        fill_long_pane(pane)
        await pilot.pause()
        monkeypatch.setattr(MessagePane, 'REWIND_STRIP_BUDGET', 1)
        slices: list[int] = []
        original = MessagePane._rewind_step

        def counting(self: MessagePane) -> None:
            slices.append(1)
            original(self)

        monkeypatch.setattr(MessagePane, '_rewind_step', counting)
        await pilot.resize_terminal(30, 20)
        await pilot.pause(0.8)
        assert pane._rewind_queue is None
        assert len(slices) > 1


async def test_flush_is_deferred_while_a_rebuild_is_in_flight():
    async with PaneApp().run_test(size=(40, 20)) as pilot:
        pane = pilot.app.query_one(MessagePane)
        await pilot.pause()
        pane.append_agent_delta('token ')
        pane._rewind_queue = main_module.deque([0])
        pane._flush_now()
        assert pane._dirty_index is not None
        pane._rewind_queue = None
        pane._flush_now()
        assert pane._dirty_index is None
