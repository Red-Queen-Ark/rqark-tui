from rqark_tui.tui import AgentTUI
from rqark_tui.tui.components import main as main_module
from rqark_tui.tui.components.footer import ChatInput
from rqark_tui.tui.components.main import MessagePane
from rqark_tui.tui.components.session import SessionTabs


async def test_ctrl_c_copies_the_pane_selection_while_the_input_has_focus(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    tui = AgentTUI()
    tui.open_sessions([('u1', 'title', [], '')])
    async with tui.run_test(size=(30, 80)) as pilot:
        await pilot.pause()
        pane = tui.query_one(MessagePane)
        pane.append_message('abcdefghij')
        await pilot.pause()
        pane._selection_start = (1, 0)
        pane._selection_end = (1, 4)
        tui.query_one(ChatInput).focus()
        await pilot.pause()
        await pilot.press('ctrl+c')
        await pilot.pause()
        assert copied == ['abcd']


async def test_ctrl_c_copies_the_pane_selection_while_the_tabs_have_focus(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    tui = AgentTUI()
    tui.open_sessions([('u1', 'title', [], '')])
    async with tui.run_test(size=(30, 80)) as pilot:
        await pilot.pause()
        pane = tui.query_one(MessagePane)
        pane.append_message('abcdefghij')
        await pilot.pause()
        pane._selection_start = (1, 0)
        pane._selection_end = (1, 4)
        tui.query_one(SessionTabs).focus()
        await pilot.pause()
        await pilot.press('ctrl+c')
        await pilot.pause()
        assert copied == ['abcd']


async def test_ctrl_c_leaves_the_input_text_alone_when_it_has_its_own_selection(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    tui = AgentTUI()
    tui.open_sessions([('u1', 'title', [], '')])
    async with tui.run_test(size=(30, 80)) as pilot:
        await pilot.pause()
        pane = tui.query_one(MessagePane)
        pane.append_message('abcdefghij')
        await pilot.pause()
        pane._selection_start = (1, 0)
        pane._selection_end = (1, 4)
        chat = tui.query_one(ChatInput)
        chat.text = 'in the box'
        chat.focus()
        await pilot.pause()
        chat.select_all()
        await pilot.pause()
        await pilot.press('ctrl+c')
        await pilot.pause()
        assert copied == [], 'the input owns the key while it has a selection'
        assert tui.clipboard == 'in the box'


async def test_ctrl_c_with_no_selection_anywhere_copies_nothing(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    tui = AgentTUI()
    tui.open_sessions([('u1', 'title', [], '')])
    async with tui.run_test(size=(30, 80)) as pilot:
        await pilot.pause()
        tui.query_one(ChatInput).focus()
        await pilot.pause()
        await pilot.press('ctrl+c')
        await pilot.pause()
        assert copied == []


async def test_cmd_c_copies_the_pane_selection_while_the_tabs_have_focus(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    tui = AgentTUI()
    tui.open_sessions([('u1', 'title', [], '')])
    async with tui.run_test(size=(30, 80)) as pilot:
        await pilot.pause()
        pane = tui.query_one(MessagePane)
        pane.append_message('abcdefghij')
        await pilot.pause()
        pane._selection_start = (1, 0)
        pane._selection_end = (1, 4)
        tui.query_one(SessionTabs).focus()
        await pilot.pause()
        await pilot.press('super+c')
        await pilot.pause()
        assert copied == ['abcd']


async def test_cmd_c_leaves_the_input_text_alone_when_it_has_its_own_selection(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(main_module, 'write_system_clipboard', copied.append)
    tui = AgentTUI()
    tui.open_sessions([('u1', 'title', [], '')])
    async with tui.run_test(size=(30, 80)) as pilot:
        await pilot.pause()
        chat = tui.query_one(ChatInput)
        chat.text = 'in the box'
        chat.focus()
        await pilot.pause()
        chat.select_all()
        await pilot.pause()
        await pilot.press('super+c')
        await pilot.pause()
        assert copied == []
        assert tui.clipboard == 'in the box'
