import asyncio

from rich.markup import escape
from rqark_app.agent.manager import AgentManager
from rqark_app.app import AgentApp
from rqark_app.compact import compact_messages
from rqark_app.config.manager import ConfigManager
from rqark_app.sop.expand import expand, parse
from rqark_app.tools.context import AGENT_KEY, CLIENT_KEY, COMPACT_KEY, SESSION_KEY, SOURCE_KEY
from rqark_app.types.agent import BaseAgent
from rqark_app.types.session import Session
from rqark_core.types.chat import Chunk, Message
from rqark_core.types.event import AgentPayload

from rqark_tui.tui import AgentTUI


class EventHandler:
    """Bridges AgentApp events with TUI actions for one session tab.

    Every tab owns its own handler, so two sessions can stream at the same time
    without sharing buffers; the stream listeners below only collect the events of
    the session this handler was built for.
    """

    def __init__(self, app: AgentApp, tui: AgentTUI, agent_mgr: AgentManager, config_mgr: ConfigManager, session_id: str | None, key: str = '') -> None:
        self.app = app
        self.tui = tui
        self.agent_mgr = agent_mgr
        self.config_mgr = config_mgr
        self.session_id = session_id
        self.key = key
        self._title_tasks: set[asyncio.Task] = set()
        self._memory_tasks: set[asyncio.Task] = set()
        self._stream_active = False
        self._stop_requested = False
        self._last_chat_text = ''
        self._last_chat_images: list[str] = []
        self._stream_content = ''
        self._stream_reasoning = ''
        self._register_stream_tracking()
        if self.agent_mgr.agents:
            self._remember_agent(self._current_agent())

    def _register_stream_tracking(self) -> None:
        @self.app.on_think()
        async def track_think(ev: AgentPayload[Chunk]) -> None:
            if self._owns(ev) and self._stream_active:
                self._stream_reasoning += str(ev.payload.content)

        @self.app.on_content()
        async def track_content(ev: AgentPayload[Chunk]) -> None:
            if self._owns(ev) and self._stream_active:
                self._stream_content += str(ev.payload.content)

    def _owns(self, ev: AgentPayload[Chunk]) -> bool:
        """True when an event is the main agent of this handler's session (never a subagent)."""
        if ev.path:
            return False
        return self.key == '' or self.tui.session_key(ev.agent_id, ev.path) == self.key

    def _current_agent(self) -> BaseAgent:
        """The agent this tab talks to, falling back to the app's selected one.

        A tab remembers by id first and by name second: the cloud hands every agent
        an id, while an agent read from ``~/.rqark/agents`` carries none.
        """
        agent_id, agent_name = self.tui.session_agent(self.key)
        by_id = self.agent_mgr.by_id(agent_id)
        if by_id is not None:
            return by_id
        for agent in self.agent_mgr.agents:
            if agent_name and agent.name == agent_name:
                return agent
        return self.agent_mgr.agent

    def _remember_agent(self, agent: BaseAgent) -> None:
        self.tui.set_session_agent(self.key, agent.id, agent.name)

    def _current_provider_name(self) -> str:
        """The provider label this tab talks with, falling back to the app's selected one."""
        return self.tui.session_provider(self.key) or self.app.provider_mgr.provider.name

    def _apply_provider(self, name: str) -> None:
        """Point the shared provider manager at ``name`` when the tab remembers one."""
        manager = self.app.provider_mgr
        index = next((i for i, provider in enumerate(manager.providers) if provider.name == name), None)
        if index is not None:
            manager.switch_to(index)

    async def _remember_provider(self, session: Session) -> None:
        """Record the provider this turn ran on, on the tab and on the stored session."""
        name = self.app.provider_mgr.provider.name
        self.tui.set_session_provider(self.key, name)
        if session.provider_name != name:
            session.provider_name = name
            await self.app.session_mgr.save(session.uuid)

    def _extras(self, agent: BaseAgent) -> dict[str, object] | None:
        """The cloud connection the tools and prompts of this turn read."""
        client = self.config_mgr.cloud_client
        if client is None or not agent.id:
            return None
        return {CLIENT_KEY: client, AGENT_KEY: agent.id, SOURCE_KEY: self.config_mgr.source}

    def _compact_extras(self, session: Session) -> dict[str, object] | None:
        """A compaction call's tags: the turn's own connection, marked as a compaction."""
        extras = self._extras(self._current_agent())
        if extras is None:
            return None
        return {**extras, SESSION_KEY: session.uuid, COMPACT_KEY: True}

    async def gen_title(self, session_uuid: str, first_message: str) -> None:
        titled = await self.app.chat_helper.gen_title(session_uuid, first_message)
        if titled is not None and titled.title:
            self.tui.set_session_title(self.key, titled.title)

    async def chat(self, text: str, images: list[str] | None = None) -> None:
        self._last_chat_text = text
        self._last_chat_images = list(images) if images else []
        self._stream_content = ''
        self._stream_reasoning = ''
        self._stream_active = True
        self._stop_requested = False
        partial: list[Message] = []
        try:
            if self.session_id is None:
                session = await self.app.session_mgr.create()
                self.session_id = session.uuid
                self.tui.bind_session(self.key, session.uuid)
            agent = self._current_agent()
            self._apply_provider(self._current_provider_name())
            extras = self._extras(agent)
            session = await self.app.chat(text, agent, session_id=self.session_id, images=images, extras=extras, partial=partial)
            self._remember_agent(agent)
            await self._remember_provider(session)
            self.session_id = session.uuid
            self.config_mgr.dir_cache.set_session_id(self.config_mgr.cwd_hash, self.session_id)
            if not session.title and text:
                task = asyncio.create_task(self.gen_title(session.uuid, text))
                self._title_tasks.add(task)
                task.add_done_callback(self._title_tasks.discard)
            self._record_turn(session, extras)
        except asyncio.CancelledError:
            if self._stop_requested:
                await self._save_partial(partial)
                return
            raise
        finally:
            self._stream_active = False

    def _record_turn(self, session: Session, extras: dict[str, object] | None) -> None:
        """Record the finished turn in the background, in the same source as its tools.

        The task is held on the handler so it cannot be collected mid-flight, and
        the app tracks it too: quitting drains what is still running instead of
        dropping the last answer's memory with the event loop.
        """
        task = asyncio.create_task(self.app.write_turn_memory(session_id=session.uuid, source=self.config_mgr.source, session=session, extras=extras))
        self._memory_tasks.add(task)
        task.add_done_callback(self._memory_tasks.discard)

    async def _save_partial(self, turn: list[Message]) -> None:
        """Store a stopped turn as far as it got.

        `turn` is the turn's own history as the cancelled chat left it: the user
        message, every tool iteration it finished and the tool calls it never got
        answers for. The streamed buffers only held the answer text, so a stop used
        to drop the whole tool record of the turn and rebuild a user message with
        an id the pane had never shown.
        """
        if not turn or self.session_id is None:
            return
        session = await self.app.session_mgr.get(self.session_id)
        if session is None:
            return
        session.update_history_to_last_chunk(turn)
        await self.app.session_mgr.save(session.uuid)
        self.config_mgr.dir_cache.set_session_id(self.config_mgr.cwd_hash, self.session_id)

    def forget_session(self) -> None:
        """Stop resuming this session in the directory: its stored transcript is gone."""
        session_id, self.session_id = self.session_id, None
        if session_id is not None:
            self.config_mgr.dir_cache.remove_session_id(self.config_mgr.cwd_hash, session_id)

    async def close(self) -> None:
        """Delete this session's stored transcript; the tab it belonged to is gone."""
        if self.session_id is None:
            return
        await self.app.session_mgr.delete(self.session_id)
        self.forget_session()

    async def revert(self, message_id: str) -> Session | None:
        """Trim the session back to the user message ``message_id`` (None when impossible)."""
        if self.session_id is None:
            return None
        return await self.app.session_mgr.revert(self.session_id, message_id)

    async def command(self, command: str) -> str | None:
        name, _, arg = command.partition(' ')
        arg = arg.strip()
        match name:
            case '/clear':
                self.tui.cancel_chat(self.key)
                if self.session_id is not None:
                    await self.app.session_mgr.delete(self.session_id)
                    self.forget_session()
                self._stream_content = ''
                self._stream_reasoning = ''
                self.tui.clear_session(self.key)
                return None
            case '/stop':
                self._stop_requested = True
                self.tui.cancel_chat(self.key)
                return 'Stopped'
            case '/compact':
                if self.session_id is None:
                    return 'Nothing to compact'
                session = await self.app.session_mgr.get(self.session_id)
                if session is None:
                    return 'Nothing to compact'
                messages = session.get_last_chunk_for_chat()
                if not compact_messages(messages):
                    return 'Nothing to compact'
                self.tui.show_status(self.key, 'Compacting…')
                try:
                    summary = await self.app.compactor.get_summary(messages, self.config_mgr.cloud_client, self._compact_extras(session))
                finally:
                    self.tui.hide_status(self.key)
                if summary is None:
                    return 'Compaction failed, the conversation is unchanged'
                session.history.append(summary)
                await self.app.session_mgr.save(session.uuid)
                self.tui.replay_session(self.key, session.get_last_chunk())
                return 'Conversation compacted'
            case '/models':
                providers = self.app.provider_mgr.providers
                if not providers:
                    return 'No models available'
                entries = [(f'[b]{escape(p.name)}[/b] {escape(p.api_base)}', str(i)) for i, p in enumerate(providers)]
                entry = await self.tui.pick(entries, title='Models', index=self.app.provider_mgr.cur_index)
                if entry is None:
                    return None
                return await self._switch_model(int(entry[1]))
            case '/agents':
                agents = self.agent_mgr.agents
                if not agents:
                    return 'No agents available'
                current = self._current_agent()
                index = agents.index(current) if current in agents else self.agent_mgr.cur_index
                entries = [(f'[b]{escape(agent.name)}[/b]', str(i)) for i, agent in enumerate(agents)]
                entry = await self.tui.pick(entries, title='Agents', index=index)
                if entry is None:
                    return None
                return await self._switch_agent(int(entry[1]))
            case _:
                pointer = await self._expand_skill(command)
                expanded = pointer if pointer is not None else await self._expand_sop(command)
                if expanded is None:
                    return f'Unknown command: {name}'
                self.tui.append_message(command, key=self.key)
                await self.chat(expanded)
                return None

    async def _expand_skill(self, command: str) -> str | None:
        loader = getattr(self.app, 'skills', None)
        if loader is None:
            return None
        parsed = parse(command)
        if parsed is None:
            return None
        name, args = parsed
        skill = loader.get(name)
        if skill is None:
            return None
        head = f'#skill {skill.name} {args}'.rstrip()
        lines = [head, skill.description or skill.when_to_use, f'Directory: {skill.dir}']
        return '\n\n'.join(line for line in lines if line)

    async def _expand_sop(self, command: str) -> str | None:
        """Rewrite a '/slug args' message with the SOP body, or None when no SOP carries it."""
        manager = getattr(self.config_mgr, 'sop_manager', None)
        if manager is None:
            return None
        expanded = expand(command, await manager.list())
        return expanded[0] if expanded is not None else None

    async def _switch_model(self, index: int) -> str:
        manager = self.app.provider_mgr
        old = manager.provider.name
        manager.switch_to(index)
        new = manager.provider.name
        self.tui.set_session_provider(self.key, new)
        if self.session_id is not None:
            session = await self.app.session_mgr.get(self.session_id)
            if session is not None and session.provider_name != new:
                session.provider_name = new
                await self.app.session_mgr.save(session.uuid)
        return f'Model: {old} -> {new}'

    async def _switch_agent(self, index: int) -> str:
        agents = self.agent_mgr.agents
        if index < 0 or index >= len(agents):
            return f'Agent: {self._current_agent().name}'
        old = self._current_agent().name
        agent = agents[index]
        self.agent_mgr.switch_to(index)
        self._remember_agent(agent)
        if self.session_id is not None:
            session = await self.app.session_mgr.get(self.session_id)
            if session is not None and session.agent_id != agent.id:
                session.agent_id = agent.id
                await self.app.session_mgr.save(session.uuid)
        return f'Agent: {old} -> {agent.name}'
