"""The language model: Groq's free plan, over its OpenAI-style API. One class, so tests can pass a stand-in.

gpt-oss-120b has the same free limits as gpt-oss-20b (10 requests a minute and 100 a day, Dec 2026) and is the
stronger of the two, so it's the default.
"""
import json
import threading
import time
from collections import Counter

import httpx

API = "https://api.groq.com/openai/v1/chat/completions"
TRIES = 4
LONGEST_WAIT = 30  # seconds; a longer wait means the daily limit
PATIENCE = 2  # seconds to wait for the usual model before asking the spare one, when there is one: a prospect is waiting for an answer


class LLMError(Exception):
    pass


class Groq:
    def __init__(self, key: str, model: str, client: httpx.Client | None = None, sleep=time.sleep, spare: str = "", effort: str = "medium", room: int = 3000):
        """`spare` answers instead when `model` is at its limit: Groq counts each model's requests and tokens on their own."""
        self.key, self.model, self.sleep, self.spare, self.effort, self.room = key, model, sleep, spare, effort, room
        self.client = client or httpx.Client(timeout=45)
        self.used: Counter = Counter()  # tokens so far, as `groq/<model>/in`, `/cached` (the part of `in` read from the cache) and `/out`
        self.lock = threading.Lock()

    def _count(self, model: str, usage: dict | None) -> None:
        usage = usage or {}
        with self.lock:  # a run asks for several companies at a time
            self.used[f"groq/{model}/in"] += usage.get("prompt_tokens") or 0
            self.used[f"groq/{model}/cached"] += (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
            self.used[f"groq/{model}/out"] += usage.get("completion_tokens") or 0

    def _ask(self, system: str, messages: list[dict], tries: int = TRIES, **more) -> dict:
        body = {"model": self.model, "messages": [{"role": "system", "content": system}, *messages],
                "reasoning_effort": self.effort, "max_completion_tokens": self.room, **more}
        for n in range(1, tries + 1):
            last = n == tries
            try:
                r = self.client.post(API, json=body, headers={"Authorization": f"Bearer {self.key}"})
            except httpx.TransportError as e:
                if last:
                    raise LLMError(f"Groq didn't answer ({type(e).__name__})") from e
                continue
            if r.status_code == 200:
                answer = r.json()
                self._count(body["model"], answer.get("usage"))  # an answer that was cut short is paid for too
                choice = answer["choices"][0]
                if choice.get("finish_reason") == "length":
                    raise LLMError("Groq's answer was cut short")
                return choice["message"]
            try:
                error = r.json()["error"]
            except (ValueError, KeyError, TypeError):
                error = {}
            if r.status_code == 429:
                wait = float(r.headers.get("retry-after") or 5)
                if wait > PATIENCE and self.spare and body["model"] != self.spare and not last:
                    body["model"] = self.spare
                    continue
                if wait > LONGEST_WAIT:
                    raise LLMError("Groq's free daily limit is used up")
                if not last:
                    self.sleep(wait)
                    continue
                raise LLMError("Groq's per-minute limit was hit")
            if r.status_code == 401:
                raise LLMError("the Groq key was refused")
            # The model's own slips, which another try mostly fixes: a tool call or an answer that doesn't fit its shape.
            slip = error.get("code") in ("tool_use_failed", "json_validate_failed") or "does not match the expected schema" in str(error.get("message", ""))
            if (r.status_code >= 500 or slip) and not last:
                continue
            raise LLMError(f"Groq answered {r.status_code}: {error.get('message', 'no reason given')}"[:300])
        raise AssertionError("unreachable")

    def json(self, system: str, text: str, schema: dict, tries: int = TRIES) -> dict:
        """One answer in a fixed shape. `tries=1` when someone is waiting and there's a fallback."""
        shape = {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}
        message = self._ask(system, [{"role": "user", "content": text}], tries, response_format=shape)
        try:
            return json.loads(message.get("content") or "")
        except ValueError as e:
            raise LLMError("Groq's answer wasn't valid JSON") from e

    def turn(self, system: str, tools: list[dict], messages: list[dict]) -> dict:
        """One step of the agent loop: the model's message, with at most one tool call, ready to send back."""
        offered = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}} for t in tools]
        message = self._ask(system, messages, tools=offered, tool_choice="auto")
        out = {"role": "assistant", "content": message.get("content") or ""}
        if message.get("tool_calls"):
            out["tool_calls"] = message["tool_calls"][:1]
        return out
