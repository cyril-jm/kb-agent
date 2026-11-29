"""问答链路的集成测试：图的三条路径、多轮检查点、SSE 端到端。"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import DatabaseSettings, Settings
from app.core.container import Services, attach_graph, build_services
from app.db.models import ChatTurn
from tests.fakes import NoopReranker, ScriptedFakeLLM
from tests.integration.helpers import build_corpus

pytestmark = pytest.mark.integration


@pytest.fixture
def chat_factory(
    make_client, pg_url: str, engine, db, demo: dict, tmp_path: Path, settings: Settings
):  # type: ignore[no-untyped-def]
    @asynccontextmanager
    async def factory(
        llm: ScriptedFakeLLM, settings_overrides: dict[str, Any] | None = None
    ) -> AsyncIterator[tuple[AsyncClient, ScriptedFakeLLM]]:
        embedder = await build_corpus(engine, db, demo, tmp_path, settings)
        overrides = settings_overrides or {}
        client_settings = Settings(database=DatabaseSettings(url=pg_url), **overrides)
        async with make_client(client_settings) as client:
            # 用假实现替换 lifespan 装配的服务（复用真实的引擎与检查点）
            app: FastAPI = client._transport.app  # type: ignore[attr-defined]
            fake = build_services(
                client_settings,
                engine=app.state.engine,
                embedder=embedder,
                reranker=NoopReranker(),
                llm=llm,
            )
            attach_graph(fake, app.state.services.checkpointer)
            app.state.services = fake
            yield client, llm

    return factory


async def _login(client: AsyncClient) -> str:
    resp = await client.post(
        "/api/v1/auth/login", data={"username": "admin", "password": "kb-agent-demo"}
    )
    return str(resp.json()["access_token"])


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _create_session(client: AsyncClient, token: str, space_id: uuid.UUID) -> uuid.UUID:
    resp = await client.post(
        "/api/v1/chat/sessions",
        headers=_auth(token),
        json={"space_ids": [str(space_id)]},
    )
    assert resp.status_code == 201, resp.text
    return uuid.UUID(resp.json()["id"])


async def _send_and_collect(
    client: AsyncClient, token: str, session_id: uuid.UUID, content: str
) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    async with client.stream(
        "POST",
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=_auth(token),
        json={"content": content},
    ) as response:
        assert response.status_code == 200, await response.aread()
        event_name: str | None = None
        async for line in response.aiter_lines():
            if line.startswith("event: "):
                event_name = line[len("event: ") :].strip()
            elif line.startswith("data: ") and event_name is not None:
                data = line[len("data: ") :]
                try:
                    events.append((event_name, json.loads(data)))
                except json.JSONDecodeError:
                    events.append((event_name, {"raw": data}))
    return events


async def test_kb_qa_path_with_citations(chat_factory, demo: dict) -> None:
    async with chat_factory(ScriptedFakeLLM()) as (client, llm):
        token = await _login(client)
        session_id = await _create_session(client, token, demo["space:company-policy"])
        events = await _send_and_collect(client, token, session_id, "迟到会怎么样")

        names = [name for name, _ in events]
        assert names[0] == "meta"
        assert "status" in names and "analysis" in names
        assert "retrieval" in names and "grade" in names
        assert "token" in names
        assert names[-1] == "done"

        done = dict(events)["done"]
        assert done["finish_reason"] == "stop"
        assert done["answer"] == "".join(ScriptedFakeLLM().answer_chunks)
        assert len(done["citations"]) == 1
        assert done["citations"][0]["title"] is not None
        assert llm.grade_calls >= 1

        # 轮次落库
        turn_id = done["turn_id"]
        resp = await client.get(f"/api/v1/chat/sessions/{session_id}/turns", headers=_auth(token))
        turns = resp.json()
        assert turns[-1]["id"] == turn_id
        assert turns[-1]["finish_reason"] == "stop"
        assert turns[-1]["assistant_message"] == done["answer"]


async def test_no_context_path(chat_factory, demo: dict) -> None:
    async with chat_factory(ScriptedFakeLLM(sufficient=False)) as (client, llm):
        token = await _login(client)
        session_id = await _create_session(client, token, demo["space:company-policy"])
        events = await _send_and_collect(client, token, session_id, "宇宙的尽头是什么")

        done = dict(events)["done"]
        assert done["finish_reason"] == "no_context"
        assert done["citations"] == []
        assert "知识库中没有找到" in done["answer"]
        _ = llm


async def test_chitchat_path(chat_factory, demo: dict) -> None:
    async with chat_factory(ScriptedFakeLLM(intent="chitchat")) as (client, llm):
        token = await _login(client)
        session_id = await _create_session(client, token, demo["space:company-policy"])
        events = await _send_and_collect(client, token, session_id, "你好呀")

        done = dict(events)["done"]
        assert done["finish_reason"] == "stop"
        assert done["citations"] == []
        # 闲聊不进入检索链路
        assert "retrieval" not in [name for name, _ in events]
        _ = llm


async def test_multi_turn_history_via_checkpoint(
    chat_factory, demo: dict, db: AsyncSession
) -> None:
    llm = ScriptedFakeLLM()
    async with chat_factory(llm) as (client, _fake):
        token = await _login(client)
        session_id = await _create_session(client, token, demo["space:company-policy"])
        await _send_and_collect(client, token, session_id, "第一个问题")
        await _send_and_collect(client, token, session_id, "第二个问题")

    # 第二轮的意图识别应看到第一轮的完整历史（human + ai）
    assert llm.received_history_lengths[0] == 0
    assert llm.received_history_lengths[1] >= 2

    turns = (await db.execute(select(ChatTurn).order_by(ChatTurn.created_at))).scalars().all()
    assert len(turns) == 2


async def test_concurrent_turn_conflict(chat_factory, demo: dict) -> None:
    async with chat_factory(ScriptedFakeLLM(delay=0.3)) as (client, _llm):
        token = await _login(client)
        session_id = await _create_session(client, token, demo["space:company-policy"])

        first = asyncio.create_task(_send_and_collect(client, token, session_id, "第一个问题"))
        await asyncio.sleep(0.1)  # 等第一轮进入 running
        second = await client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            headers=_auth(token),
            json={"content": "第二个问题"},
        )
        assert second.status_code == 409
        await first


async def test_client_disconnect_marks_cancelled(
    chat_factory, demo: dict, db: AsyncSession, pg_url: str
) -> None:
    """客户端断开：这一轮记为 cancelled，已生成的部分回答保留。

    ASGI 传输会把整个响应缓冲完才返回，无法在传输层模拟断开，
    所以在服务层直接驱动流式适配器并模拟断开（aclose = GeneratorExit）。
    """
    import time as time_module
    from datetime import UTC, datetime

    from langchain_core.messages import HumanMessage

    from app.api.v1.chat import _finalize_turn
    from app.db.models import User
    from app.db.models.enums import FinishReason
    from app.graph.state import TurnContext
    from app.graph.streaming import stream_turn

    llm = ScriptedFakeLLM(delay=0.4, answer_chunks=["一", "二", "三", "四"])
    async with chat_factory(llm) as (client, _fake):
        token = await _login(client)
        session_id = await _create_session(client, token, demo["space:company-policy"])

        # 复用应用装配好的服务与检查点
        app: FastAPI = client._transport.app  # type: ignore[attr-defined]
        services: Services = app.state.services
        from app.services.acl import load_access_scope

        user = (await db.execute(select(User).where(User.username == "admin"))).scalar_one()
        scope = await load_access_scope(db, user)

        turn = ChatTurn(
            session_id=session_id,
            trace_id=uuid.uuid4().hex,
            user_message="长问题",
            assistant_message="",
            intent="",
            finish_reason=FinishReason.RUNNING,
            retrieval_rounds=0,
            search_queries=[],
            retrieved_chunk_ids=[],
            citations=[],
            degraded=[],
            created_at=datetime.now(UTC),
        )
        db.add(turn)
        await db.commit()

        outcome: dict[str, Any] = {}
        ctx: TurnContext = {
            "services": services,
            "scope": scope,
            "session_id": str(session_id),
            "turn_id": str(turn.id),
            "trace_id": turn.trace_id,
            "space_ids": [str(demo["space:company-policy"])],
        }
        config = {"configurable": {"thread_id": str(session_id)}}
        gen = stream_turn(
            services.graph,
            {
                "question": "长问题",
                "messages": [HumanMessage(content="长问题")],
                "retrieval_round": 0,
            },
            ctx,
            config,
            outcome,
        )
        parts: list[str] = []
        async for event in gen:
            if event.event == "token" and isinstance(event.data, dict):
                parts.append(str(event.data.get("text", "")))
                break
        await gen.aclose()  # 断开 = GeneratorExit

        from app.services import chat as chat_service

        chat_row = await chat_service.get_session_or_404(db, user.id, session_id)
        _finalize_turn(
            db, turn, outcome, parts, "cancelled", time_module.perf_counter(), 5, chat_row
        )
        await db.commit()

        resp = await client.get(f"/api/v1/chat/sessions/{session_id}/turns", headers=_auth(token))
        turns = resp.json()
        assert turns[-1]["finish_reason"] == "cancelled"
        assert "".join(parts) in turns[-1]["assistant_message"]


async def test_session_access_control_and_feedback(chat_factory, demo: dict) -> None:
    async with chat_factory(ScriptedFakeLLM()) as (client, _llm):
        token = await _login(client)
        resp = await client.post(
            "/api/v1/chat/sessions",
            headers=_auth(token),
            json={"space_ids": [str(demo["space:finance-internal"])]},
        )
        # admin 是超管，有权限；改用普通用户的 403 场景
        assert resp.status_code == 201

        bob_token = await _login_bob(client)
        resp = await client.post(
            "/api/v1/chat/sessions",
            headers=_auth(bob_token),
            json={"space_ids": [str(demo["space:finance-internal"])]},
        )
        assert resp.status_code == 403

        # 反馈接口
        session_id = await _create_session(client, token, demo["space:company-policy"])
        events = await _send_and_collect(client, token, session_id, "迟到会怎么样")
        turn_id = dict(events)["done"]["turn_id"]
        resp = await client.post(
            f"/api/v1/chat/turns/{turn_id}/feedback",
            headers=_auth(token),
            json={"score": "up", "comment": "有帮助"},
        )
        assert resp.status_code == 200
        assert resp.json()["feedback"] == "up"


async def _login_bob(client: AsyncClient) -> str:
    resp = await client.post(
        "/api/v1/auth/login", data={"username": "bob", "password": "kb-agent-demo"}
    )
    return str(resp.json()["access_token"])


class _KeepFirstLLM(ScriptedFakeLLM):
    """切题评估只保留第一条候选，用于验证裁剪开关。"""

    async def grade(self, question: str, candidates: list) -> "tuple[GradeOutcome, bool]":  # noqa: F821
        from app.graph.state import GradeOutcome

        self.grade_calls += 1
        outcome: GradeOutcome = {
            "sufficient": True,
            "relevant_indexes": [1],
            "reason": "只有第一条切题",
        }
        return outcome, False


async def _last_turn_chunk_ids(db: AsyncSession, session_id: uuid.UUID) -> list[str]:
    rows = await db.execute(
        select(ChatTurn).where(ChatTurn.session_id == session_id).order_by(ChatTurn.created_at)
    )
    turns = rows.scalars().all()
    return list(turns[-1].retrieved_chunk_ids or [])


async def test_grade_pruning_keeps_relevant_only(
    chat_factory, demo: dict, db: AsyncSession
) -> None:
    llm = _KeepFirstLLM()
    async with chat_factory(llm) as (client, _fake):
        token = await _login(client)
        session_id = await _create_session(client, token, demo["space:company-policy"])
        await _send_and_collect(client, token, session_id, "迟到会怎么样")
        ids = await _last_turn_chunk_ids(db, session_id)
        # 只有切题的第一条进入生成
        assert len(ids) == 1


async def test_grade_pruning_disabled(chat_factory, demo: dict, db: AsyncSession) -> None:
    from app.core.config import AgentSettings

    llm = _KeepFirstLLM()
    overrides = {"agent": AgentSettings(grade_pruning_enabled=False)}
    async with chat_factory(llm, overrides) as (client, _fake):
        token = await _login(client)
        session_id = await _create_session(client, token, demo["space:company-policy"])
        await _send_and_collect(client, token, session_id, "迟到会怎么样")
        ids = await _last_turn_chunk_ids(db, session_id)
        # 消融实验 B：关闭裁剪后候选原样进入生成（不少于两条才与开启时有对比意义）
        assert len(ids) >= 2


async def test_rename_session(chat_factory, demo: dict) -> None:
    """会话重命名：属主可改，返回更新后的标题。"""
    async with chat_factory(ScriptedFakeLLM()) as (client, _llm):
        token = await _login(client)
        session_id = await _create_session(client, token, demo["space:company-policy"])

        renamed = await client.patch(
            f"/api/v1/chat/sessions/{session_id}",
            headers=_auth(token),
            json={"title": "考勤问题整理"},
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["title"] == "考勤问题整理"

        # 别的用户的会话不可见（404 语义），也就不可改
        other = await client.post(
            "/api/v1/auth/login", data={"username": "bob", "password": "kb-agent-demo"}
        )
        other_token = str(other.json()["access_token"])
        forbidden = await client.patch(
            f"/api/v1/chat/sessions/{session_id}",
            headers=_auth(other_token),
            json={"title": "改别人的"},
        )
        assert forbidden.status_code == 404
