# -*- coding: utf-8 -*-
"""agent_logic 纯逻辑测试（不启动 dev server / 不依赖浏览器）。

运行：
    cd reflex_web
    python -m pytest tests/test_agent_logic.py -q

conftest.py 的 reflex_app 是显式 fixture（非 autouse），本文件不请求它，
pytest 不会起 Reflex dev server 或 Chrome；pytest.ini 的
``--browser-channel chrome`` 只影响 browser fixture 的启动参数。
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INNER = Path(__file__).resolve().parents[1] / "reflex_web"
for p in (ROOT, INNER):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from agent_core import DEFAULT_AGENT_CONFIG, AgentSession, AgentTool  # noqa: E402
import agent_logic as al  # noqa: E402  # 直接按路径导入，避免与 reflex_web.py 模块同名冲突


# ── mask_key ────────────────────────────────────────────────


def test_mask_key_never_returns_full_key():
    assert al.mask_key("") == ""
    assert al.mask_key(None) == ""
    assert al.mask_key("   ") == ""

    full = "sk-1234567890abcd"
    masked = al.mask_key(full)
    assert masked == "sk-…abcd"
    assert masked != full
    assert "1234567890" not in masked

    # 非 sk- 前缀
    other = "abcdefghijklmnop"
    m2 = al.mask_key(other)
    assert m2.startswith("ab") and m2.endswith("mnop") and m2 != other
    assert "efghijkl" not in m2

    # 极短 key 也不能原样返回（单字符打码后只剩尾部 1 字符）
    for short in ("a", "ab", "abc", "abcd", "abcde", "abcdefgh"):
        assert al.mask_key(short) != short
        assert "…" in al.mask_key(short)
        if len(short) >= 2:
            assert short not in al.mask_key(short)


# ── 事件 reducer ────────────────────────────────────────────

def _conv():
    return al.new_conversation()


def test_reducer_full_event_sequence():
    conv = al.start_turn(_conv(), "解析一下")
    assert conv["messages"][0] == {"role": "user", "content": "解析一下"}
    assert conv["messages"][1]["role"] == "assistant"
    assert conv["messages"][1]["done"] is False

    events = [
        {"type": "assistant_delta", "text": "先看"},
        {"type": "assistant_delta", "text": "报文"},
        {"type": "assistant_complete", "content": "先看报文"},
        {"type": "tool_call", "id": "c1", "name": "parse_frame", "arguments": {"hex": "68 0E"}},
        {
            "type": "tool_result",
            "id": "c1",
            "name": "parse_frame",
            "ok": True,
            "summary": "解析成功 " + "x" * 500,
            "result": {"ok": True},
        },
        {"type": "assistant_delta", "text": "结果"},
        {"type": "assistant_delta", "text": "是 68 0E"},
        {"type": "assistant_complete", "content": "结果是 68 0E"},
        {"type": "final", "content": "结果是 68 0E"},
    ]
    out = al.apply_events(conv, events)
    assistant = out["messages"][-1]
    assert assistant["content"] == "先看报文\n\n结果是 68 0E"
    assert assistant["current"] == ""
    assert assistant["done"] is True
    assert len(assistant["tools"]) == 1
    card = assistant["tools"][0]
    assert card["name"] == "parse_frame"
    assert card["status"] == "ok"
    assert card["ok"] is True
    assert "已截断" in card["summary"]
    assert len(card["summary"]) < 500
    assert card["args_preview"] and "68 0E" in card["args_preview"]


def test_reducer_tool_denied_and_error():
    conv = al.start_turn(_conv(), "写文件")
    conv = al.apply_event(
        conv, {"type": "tool_call", "id": "t1", "name": "write_file", "arguments": {"path": "a"}}
    )
    conv = al.apply_event(conv, {"type": "tool_denied", "id": "t1", "name": "write_file", "reason": "readonly"})
    card = conv["messages"][-1]["tools"][0]
    assert card["status"] == "denied"
    assert card["ok"] is False
    assert "只读" in card["summary"]

    err_conv = al.start_turn(_conv(), "你好")
    err_conv = al.apply_event(err_conv, {"type": "error", "message": "网络超时"})
    msg = err_conv["messages"][-1]
    assert msg["error"] == "网络超时"
    assert msg["done"] is True
    assert err_conv["error"] == "网络超时"
    assert "网络超时" in msg["content"]


def test_reducer_cancelled_and_finalize():
    conv = al.start_turn(_conv(), "长任务")
    conv = al.apply_event(conv, {"type": "assistant_delta", "text": "部分输出"})
    conv = al.apply_event(conv, {"type": "cancelled"})
    msg = conv["messages"][-1]
    assert msg["cancelled"] is True
    assert msg["done"] is True
    assert msg["content"] == "部分输出"
    assert conv["cancelled"] is True

    # finalize 对失败结果补错误（未发过 error/cancelled 时）
    conv2 = al.start_turn(_conv(), "x")
    conv2 = al.finalize_turn(conv2, {"ok": False, "error": "鉴权失败"})
    assert conv2["messages"][-1]["error"] == "鉴权失败"
    assert conv2["messages"][-1]["done"] is True

    # cancelled 结果不补 error
    conv3 = al.start_turn(_conv(), "x")
    conv3 = al.finalize_turn(conv3, {"ok": False, "error": "cancelled"})
    assert conv3["messages"][-1]["error"] == ""
    assert conv3["messages"][-1]["done"] is True


# ── 设置（临时路径）─────────────────────────────────────────


def test_settings_read_write_roundtrip(tmp_path):
    p = tmp_path / "agent_config.json"
    saved = al.save_settings(
        {
            "temperature": "0.85",
            "system_prompt_extra": "只答中文",
            "memory_enabled": False,
            "skills_enabled": False,
            "allow_writes": True,
        },
        path=p,
    )
    assert saved["temperature"] == pytest.approx(0.85)
    assert saved["system_prompt_extra"] == "只答中文"
    assert saved["memory_enabled"] is False
    assert saved["skills_enabled"] is False
    assert saved["allow_writes"] is True

    raw = json.loads(p.read_text(encoding="utf-8"))
    assert raw["permission_mode"] == "auto"
    assert raw["auto_approve_writes"] is True

    loaded = al.load_settings(p)
    assert loaded == saved

    # 关闭写权限
    off = al.save_settings({"allow_writes": False}, path=p)
    assert off["allow_writes"] is False
    raw2 = json.loads(p.read_text(encoding="utf-8"))
    assert raw2["permission_mode"] == "ask"
    assert raw2["auto_approve_writes"] is False

    with pytest.raises(ValueError):
        al.save_settings({"temperature": "abc"}, path=p)
    with pytest.raises(ValueError):
        al.save_settings({"temperature": 3.5}, path=p)


# ── Profile 辅助（临时路径，key 不回显）──────────────────────


def test_profile_helpers_and_key_masking(tmp_path, monkeypatch):
    monkeypatch.setattr(
        al,
        "provider_presets",
        lambda: {
            "自定义": {"protocol": "openai", "endpoint": "", "models": ""},
            "DeepSeek": {
                "protocol": "openai",
                "endpoint": "https://api.deepseek.com/v1",
                "models": "deepseek-chat,deepseek-coder",
            },
        },
    )
    cfg_path = tmp_path / "config.json"
    data = {"profiles": [], "active": ""}

    p1 = al.build_profile(
        {
            "name": "ds",
            "provider": "DeepSeek",
            "endpoint": "https://api.deepseek.com/v1",
            "api_key": "sk-1234567890abcd",
            "model": "deepseek-chat",
        }
    )
    assert p1["endpoint"] == "https://api.deepseek.com/v1"
    assert p1["protocol"] == "openai"
    assert p1["api_key"] == "sk-1234567890abcd"
    al.upsert_profile(data, p1)
    al.set_active_profile(data, "ds")
    al.save_profiles(data, path=cfg_path)

    loaded = al.load_profiles(path=cfg_path)
    view = al.masked_profiles_view(loaded)
    assert len(view) == 1
    assert view[0]["name"] == "ds"
    assert view[0]["active"] is True
    assert view[0]["api_key_masked"] == "sk-…abcd"
    assert "api_key" not in view[0]
    assert "sk-1234567890abcd" not in json.dumps(view, ensure_ascii=False)

    # 编辑留空 api_key 保留原 key
    al.upsert_profile(
        loaded,
        {"name": "ds", "provider": "DeepSeek", "endpoint": "https://api.deepseek.com/v1", "api_key": "", "model": "deepseek-coder"},
        editing_name="ds",
    )
    assert al.find_profile("ds", loaded)["api_key"] == "sk-1234567890abcd"
    assert al.find_profile("ds", loaded)["model"] == "deepseek-coder"

    # 编辑回显打码值也不覆盖原 key
    al.upsert_profile(
        loaded,
        {"name": "ds", "provider": "DeepSeek", "endpoint": "https://api.deepseek.com/v1", "api_key": "sk-…abcd", "model": "deepseek-coder"},
        editing_name="ds",
    )
    assert al.find_profile("ds", loaded)["api_key"] == "sk-1234567890abcd"

    # 新增重名报错
    with pytest.raises(ValueError):
        al.upsert_profile(loaded, {"name": "ds", "provider": "自定义", "api_key": "x"})

    # 删除后 active 回退
    al.upsert_profile(loaded, {"name": "second", "provider": "自定义", "api_key": "sk-abcdefghijkl"})
    assert al.active_profile_name(loaded) == "ds"
    assert al.delete_profile(loaded, "ds") is True
    assert al.active_profile_name(loaded) == "second"
    assert al.get_active_profile(path=cfg_path) is not None  # 未保存前不影响磁盘


# ── 记忆（临时路径）────────────────────────────────────────


def test_memory_helpers(tmp_path):
    mem_path = tmp_path / "agent_memory.json"
    added = al.add_memory("记住 68 帧头", "协议0,测试", path=mem_path)
    mid = added["id"]
    items = al.list_memories(path=mem_path)
    assert len(items) == 1
    assert items[0]["content"] == "记住 68 帧头"
    assert items[0]["id"] == mid
    assert al.delete_memory(mid, path=mem_path) is True
    assert al.list_memories(path=mem_path) == []
    with pytest.raises(ValueError):
        al.add_memory("   ", path=mem_path)


# ── 后台运行器 + 假 LLM 驱动 AgentSession ───────────────────


class FakeLLM:
    """最小 LLM 假对象：按脚本回复，记录调用。"""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, messages, tools=None, stream=True, on_delta=None, stop_event=None):
        self.calls.append({"messages": copy.deepcopy(messages), "tools": tools, "stream": stream})
        reply = self.replies.pop(0)
        if callable(reply):
            return reply(messages, on_delta)
        if on_delta and reply.get("content"):
            for piece in reply.pop("_stream_pieces", []):
                on_delta(piece)
        return reply


def _echo_tool():
    return AgentTool(
        name="echo",
        description="回显参数",
        parameters={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        func=lambda text="": {"ok": True, "summary": f"echo {text}"},
        writes=False,
        source="test",
    )


def _test_config():
    cfg = copy.deepcopy(DEFAULT_AGENT_CONFIG)
    cfg["memory_enabled"] = False
    cfg["skills_enabled"] = False
    cfg["agent_md"] = {"enabled": False, "auto_learn": False}
    cfg["permission_mode"] = "ask"
    cfg["auto_approve_writes"] = False
    return cfg


def test_background_runner_with_fake_llm():
    replies = [
        {
            "content": "",
            "tool_calls": [{"id": "call_1", "name": "echo", "arguments": {"text": "hi"}}],
            "finish_reason": "tool_calls",
        },
        {
            "content": "完成",
            "tool_calls": [],
            "finish_reason": "stop",
            "_stream_pieces": ["完", "成"],
        },
    ]
    fake = FakeLLM(replies)
    session = AgentSession(
        profile=None,
        config=_test_config(),
        llm=fake,
        tools=[_echo_tool()],
        memory=None,
        skills=None,
        history=[],
        confirm_write=lambda _n, _a: False,
    )

    runner = al.BackgroundRunner()
    runner.start(session, "你好", history=[])
    events, result = runner.collect(timeout=10)

    types = [e.get("type") for e in events]
    assert types == [
        "assistant_complete",
        "tool_call",
        "tool_result",
        "assistant_delta",
        "assistant_delta",
        "assistant_complete",
        "final",
    ]
    assert events[1]["name"] == "echo"
    assert events[1]["arguments"] == {"text": "hi"}
    assert events[2]["ok"] is True
    assert "echo hi" in events[2]["summary"]

    assert result["ok"] is True
    assert result["content"] == "完成"
    assert result["error"] is None
    assert result["tool_calls"] == [{"name": "echo", "arguments": {"text": "hi"}, "ok": True}]

    msgs = result["messages"]
    assert msgs[0] == {"role": "user", "content": "你好"}
    assert any(m.get("role") == "assistant" and m.get("tool_calls") for m in msgs)
    assert any(m.get("role") == "tool" and m.get("name") == "echo" for m in msgs)
    assert msgs[-1] == {"role": "assistant", "content": "完成"}

    # 事件流喂给 reducer，得到相同界面模型
    conv = al.apply_events(al.start_turn(al.new_conversation(), "你好"), events)
    conv = al.finalize_turn(conv, result)
    assistant = conv["messages"][-1]
    assert assistant["content"] == "完成"
    assert assistant["done"] is True
    assert assistant["tools"][0]["name"] == "echo"
    assert assistant["tools"][0]["status"] == "ok"
    assert conv["error"] == ""

    # 第二轮把第一轮 messages 作为 history 传回
    fake.replies.append({"content": "第二轮", "tool_calls": [], "finish_reason": "stop"})
    runner2 = al.BackgroundRunner()
    session2 = AgentSession(
        profile=None,
        config=_test_config(),
        llm=fake,
        tools=[_echo_tool()],
        memory=None,
        skills=None,
        history=msgs,
    )
    runner2.start(session2, "继续", history=msgs)
    events2, result2 = runner2.collect(timeout=10)
    assert result2["ok"] is True
    assert result2["content"] == "第二轮"
    assert len(result2["messages"]) >= len(msgs) + 2
    assert result2["messages"][-1] == {"role": "assistant", "content": "第二轮"}
    sent = fake.calls[-1]["messages"]
    assert sent[0]["role"] == "system"
    assert any(m.get("content") == "继续" for m in sent)


def test_background_runner_cancel_and_llm_error():
    fake = FakeLLM([{"content": "不应调用", "tool_calls": [], "finish_reason": "stop"}])
    session = AgentSession(
        profile=None,
        config=_test_config(),
        llm=fake,
        tools=[_echo_tool()],
        memory=None,
        skills=None,
        history=[],
    )
    runner = al.BackgroundRunner()
    runner.stop()
    runner.start(session, "停止前", history=[])
    events, result = runner.collect(timeout=10)
    assert [e.get("type") for e in events] == ["cancelled"]
    assert result["ok"] is False
    assert result["error"] == "cancelled"
    assert fake.calls == []

    conv = al.finalize_turn(
        al.apply_events(al.start_turn(al.new_conversation(), "停止前"), events), result
    )
    assert conv["messages"][-1]["cancelled"] is True
    assert conv["messages"][-1]["error"] == ""

    class BoomLLM:
        def chat(self, *args, **kwargs):
            raise RuntimeError("鉴权失败")

    session2 = AgentSession(
        profile=None,
        config=_test_config(),
        llm=BoomLLM(),
        tools=[],
        memory=None,
        skills=None,
        history=[],
    )
    runner2 = al.BackgroundRunner()
    runner2.start(session2, "你好", history=[])
    events2, result2 = runner2.collect(timeout=10)
    assert [e.get("type") for e in events2] == ["error"]
    assert events2[0]["message"] == "鉴权失败"
    assert result2["ok"] is False
    assert result2["error"] == "鉴权失败"
