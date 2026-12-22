"""GET /outreach/stream: answers replies within seconds while a dashboard is open, and shows it happening.

A thread keeps the mailbox open and hands each new reply to the agent; the stream sends the conversations whenever they change.
It ends by itself before Vercel's 300-second limit and the dashboard connects again. Mail that arrives in between is found by the full
check each stream starts with. Two open dashboards are fine: a conversation's lock lets only one of them answer.
"""
import json
import logging
import threading
import time
from collections.abc import AsyncIterator, Callable
from concurrent.futures import Future, ThreadPoolExecutor

import anyio

from .agent.outreach import Desk
from .mail.mail import MailError

LISTEN = 200  # seconds; what's being answered then may still finish
LOOK_EVERY = 2
PUSH_EVERY = 1
HEARTBEAT = 15  # a quiet connection may be cut off on the way
RETRY = 20  # after the model or the mailbox failed
AT_ONCE = 3

log = logging.getLogger("uvicorn.error")


class Watcher:
    """Listens until `seconds` are over or it's told to stop, and answers what arrives."""

    def __init__(self, desk: Desk, seconds: float = LISTEN, look_every: float = LOOK_EVERY, retry: float = RETRY):
        self.desk, self.look_every, self.retry = desk, look_every, retry
        self.until = time.monotonic() + seconds
        self.stop = threading.Event()
        self.problem = ""
        self.arrived: dict[str, float] = {}  # a conversation with new mail, and when to look at it
        self.working: dict[str, Future] = {}
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _on(self) -> bool:
        return not self.stop.is_set() and time.monotonic() < self.until

    def _run(self) -> None:
        with ThreadPoolExecutor(AT_ONCE + 1) as pool:  # leaving this waits for the answers being written
            while self._on():
                try:
                    with self.desk.d.mail.listen() as new:
                        self.problem = ""
                        pool.submit(self._sweep)  # only once we listen, so nothing falls in between
                        while self._on():
                            self._answer(pool, new())
                            self.stop.wait(self.look_every)
                except MailError as e:
                    self.problem = f"{e}."
                    # A wrong password stays wrong; anything else may be over in a moment.
                    self.stop.wait(max(0, self.until - time.monotonic()) if e.setup else min(5, self.retry))
                except Exception:
                    log.exception("Listening for replies failed")
                    self.stop.wait(min(5, self.retry))

    def _sweep(self) -> None:
        try:
            errors = self.desk.check(budget=100)["errors"]
            self.problem = errors[0] if errors else self.problem
        except Exception:
            log.exception("Reply check failed")

    def _answer(self, pool: ThreadPoolExecutor, addresses: set[str]) -> None:
        now = time.monotonic()
        for lead_id, job in list(self.working.items()):
            if job.done():
                del self.working[lead_id]
                wait = job.result()
                if wait is not None:
                    self.arrived.setdefault(lead_id, now + wait)
        if addresses:
            for r in self.desk.d.store.outreach(["waiting", "booked"]):
                if r["replyTo"].lower() in addresses:
                    self.arrived[r["leadId"]] = now
        for lead_id, at in list(self.arrived.items()):
            if at <= now and lead_id not in self.working:
                del self.arrived[lead_id]
                self.working[lead_id] = pool.submit(self._one, lead_id)

    def _one(self, lead_id: str) -> float | None:
        """Seconds until it's worth looking again, or None when this conversation is dealt with."""
        try:
            done = self.desk.check(only={lead_id})
        except Exception:
            log.exception("Answering a reply failed")
            return self.retry
        if done["errors"]:
            self.problem = done["errors"][0]
            return self.retry
        self.problem = ""
        if done["checked"]:
            return None
        still_open = any(r["leadId"] == lead_id for r in self.desk.d.store.outreach(["waiting", "booked"]))
        return self.look_every if still_open else None  # someone else has it locked, maybe from before this mail


async def stream(watcher: Watcher, view: Callable[[], dict], push_every: float = PUSH_EVERY) -> AsyncIterator[str]:
    watcher.thread.start()
    shown, said, last = "", "", time.monotonic()
    try:
        while True:
            running = watcher.thread.is_alive()  # asked first, so the last look comes after its last change
            try:
                now = json.dumps(await anyio.to_thread.run_sync(view), ensure_ascii=False)
            except Exception:  # the next look may work
                log.exception("Reading the conversations failed")
                now = shown
            if now != shown:
                shown, last = now, time.monotonic()
                yield f"event: outreach\ndata: {now}\n\n"
            if watcher.problem != said:
                said, last = watcher.problem, time.monotonic()
                yield f"event: problem\ndata: {json.dumps(said, ensure_ascii=False)}\n\n"
            if time.monotonic() - last > HEARTBEAT:
                last = time.monotonic()
                yield ": still here\n\n"
            if not running:
                return
            await anyio.sleep(push_every)
    finally:
        # The page may be gone, but an answer being written should still go out.
        watcher.stop.set()
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(watcher.thread.join, 60)
