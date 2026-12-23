"""Groq: one fixed-shape answer, or one step of the agent loop, within the free plan's limits."""
import json

import httpx
import pytest

from leaddesk.llm import Groq, LLMError

TOOLS = [{"name": "ask_human", "description": "Hands over.", "input_schema": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"], "additionalProperties": False}}]
CALL = {"id": "c1", "type": "function", "function": {"name": "ask_human", "arguments": '{"reason": "x"}'}}


def groq(*answers):
    left, sent, waits = list(answers), [], []

    def h(req):
        sent.append((dict(req.headers), json.loads(req.content)))
        a = left.pop(0)
        if isinstance(a, Exception):
            raise a
        return a if isinstance(a, httpx.Response) else httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"role": "assistant", **a}}]})

    return Groq("k", "openai/gpt-oss-120b", httpx.Client(transport=httpx.MockTransport(h)), sleep=waits.append), sent, waits


def test_fixed_shape_answers_use_strict_mode():
    g, sent, _ = groq({"content": '{"subject": "Hi"}'})
    schema = {"type": "object", "properties": {"subject": {"type": "string"}}, "required": ["subject"], "additionalProperties": False}
    assert g.json("system", "facts", schema) == {"subject": "Hi"}
    headers, body = sent[0]
    assert headers["authorization"] == "Bearer k" and body["model"] == "openai/gpt-oss-120b"
    assert body["messages"] == [{"role": "system", "content": "system"}, {"role": "user", "content": "facts"}]
    assert body["response_format"]["json_schema"]["strict"] is True and body["response_format"]["json_schema"]["schema"] == schema


def test_a_turn_offers_the_tools_and_returns_the_call():
    g, sent, _ = groq({"content": None, "reasoning": "hmm", "tool_calls": [CALL]})
    message = g.turn("system", TOOLS, [{"role": "user", "content": "hi"}])
    assert message == {"role": "assistant", "content": "", "tool_calls": [CALL]}  # ready to send back, without the reasoning
    assert sent[0][1]["tools"] == [{"type": "function", "function": {"name": "ask_human", "description": "Hands over.", "parameters": TOOLS[0]["input_schema"]}}]


def test_only_the_first_of_several_calls_is_kept():
    g, _, _ = groq({"content": "", "tool_calls": [CALL, {**CALL, "id": "c2"}]})
    assert [c["id"] for c in g.turn("s", TOOLS, [])["tool_calls"]] == ["c1"]


def test_a_turn_without_a_call():
    g, _, _ = groq({"content": "Let me think."})
    assert g.turn("s", TOOLS, []) == {"role": "assistant", "content": "Let me think."}


def test_the_per_minute_limit_is_waited_out():
    g, _, waits = groq(httpx.Response(429, headers={"retry-after": "7"}), httpx.Response(429, headers={"retry-after": "3"}), {"content": "ok"})
    assert g.turn("s", TOOLS, [])["content"] == "ok" and waits == [7, 3]


def test_the_daily_limit_is_not_waited_out():
    g, _, waits = groq(httpx.Response(429, headers={"retry-after": "5400"}))
    with pytest.raises(LLMError, match="daily limit"):
        g.turn("s", TOOLS, [])
    assert waits == []


@pytest.mark.parametrize("answer,says", [
    (httpx.Response(401, json={"error": {"message": "Invalid API Key"}}), "key was refused"), (httpx.Response(400, json={"error": {"message": "bad schema"}}), "bad schema")])
def test_lasting_errors_say_why(answer, says):
    g, _, _ = groq(answer)
    with pytest.raises(LLMError, match=says):
        g.turn("s", TOOLS, [])


def test_a_badly_formed_tool_call_or_a_timeout_is_tried_again():
    g, sent, _ = groq(httpx.Response(400, json={"error": {"message": "x", "code": "tool_use_failed"}}), httpx.ReadTimeout("slow"), {"content": "ok"})
    assert g.turn("s", TOOLS, [])["content"] == "ok" and len(sent) == 3


def test_an_answer_cut_short_or_malformed_is_an_error():
    g, _, _ = groq(httpx.Response(200, json={"choices": [{"finish_reason": "length", "message": {"content": '{"a'}}]}))
    with pytest.raises(LLMError, match="cut short"):
        g.json("s", "t", {})
    g, _, _ = groq({"content": "not json"})
    with pytest.raises(LLMError, match="valid JSON"):
        g.json("s", "t", {})


def test_one_try_never_waits():
    g, sent, waits = groq(httpx.Response(429, headers={"retry-after": "20"}, json={}))
    with pytest.raises(LLMError, match="per-minute"):
        g.json("s", "t", {}, tries=1)
    assert len(sent) == 1 and waits == []


def test_a_busy_model_is_not_waited_for_when_there_is_a_spare():
    g, sent, waits = groq(httpx.Response(429, headers={"retry-after": "14"}), {"content": "ok"})
    g.spare = "openai/gpt-oss-20b"
    assert g._ask("s", [])["content"] == "ok" and [b["model"] for _, b in sent] == ["openai/gpt-oss-120b", "openai/gpt-oss-20b"] and waits == []
    g, sent, waits = groq(httpx.Response(429, headers={"retry-after": "5400"}), {"content": "ok"})  # the daily limit too
    g.spare = "openai/gpt-oss-20b"
    assert g._ask("s", [])["content"] == "ok" and waits == []
    g, sent, waits = groq(httpx.Response(429, headers={"retry-after": "1"}), {"content": "ok"})
    g.spare = "openai/gpt-oss-20b"
    assert g._ask("s", []) and waits == [1] and sent[1][1]["model"] == "openai/gpt-oss-120b"  # a second isn't worth a weaker answer


def test_an_answer_in_the_wrong_shape_is_asked_for_again():
    g, sent, _ = groq(httpx.Response(400, json={"error": {"message": "Generated JSON does not match the expected schema."}}), {"content": '{"a": 1}'})
    assert g.json("s", "t", {}) == {"a": 1} and len(sent) == 2


def test_counts_the_tokens_of_each_model():
    usage = {"prompt_tokens": 1000, "completion_tokens": 200, "prompt_tokens_details": {"cached_tokens": 400}}
    said = {"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}
    g, _, _ = groq(httpx.Response(200, json={"choices": [said], "usage": usage}), httpx.Response(429, headers={"retry-after": "9"}),
                   httpx.Response(200, json={"choices": [said], "usage": usage}), {"content": "no usage given"})
    g.spare = "openai/gpt-oss-20b"
    for _ in range(3):
        g.turn("s", TOOLS, [])
    for model in ("openai/gpt-oss-120b", "openai/gpt-oss-20b"):
        assert [g.used[f"groq/{model}/{k}"] for k in ("in", "cached", "out")] == [1000, 400, 200]
