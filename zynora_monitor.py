from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import urllib.error
import urllib.request
from typing import Any, AsyncIterator, Callable


class EventHub:
    """In-memory Server-Sent Events broadcaster safe across threads and asyncio."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = []

    def subscribe(self) -> tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        with self._lock:
            self._subscribers.append((loop, q))
        return loop, q

    def unsubscribe(self, entry: tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]) -> None:
        with self._lock:
            if entry in self._subscribers:
                self._subscribers.remove(entry)

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        msg = {"type": event_type, "data": payload, "ts": time.time()}
        with self._lock:
            subs = list(self._subscribers)
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(self._put_nowait, q, msg)
            except RuntimeError:
                continue

    @staticmethod
    def _put_nowait(q: asyncio.Queue[dict[str, Any]], msg: dict[str, Any]) -> None:
        if q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            q.put_nowait(msg)
        except asyncio.QueueFull:
            pass

    async def stream(self, initial_payload: dict[str, Any] | None = None) -> AsyncIterator[str]:
        entry = self.subscribe()
        _, q = entry
        try:
            if initial_payload is not None:
                yield f"event: snapshot\ndata: {json.dumps(initial_payload)}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"event: {msg['type']}\ndata: {json.dumps(msg['data'])}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            self.unsubscribe(entry)


def dispatch_webhook(event_type: str, message: str, payload: dict[str, Any] | None = None) -> bool:
    """Optional webhook notification when ZYNORA_ALERT_WEBHOOK_URL is configured."""
    url = os.getenv("ZYNORA_ALERT_WEBHOOK_URL", "").strip()
    if not url:
        return False
    body = json.dumps({
        "text": f"[ZYNORA FRIDAY · {event_type}] {message}",
        "event_type": event_type,
        "payload": payload or {},
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=4):
            return True
    except (urllib.error.URLError, TimeoutError, ValueError):
        return False


class RealTimeMonitor:
    """Continuous real-time telemetry sampler, predictive alerter, and safe auto-healer."""

    def __init__(
        self,
        snapshot_fn: Callable[[], dict[str, dict[str, Any]]],
        record_telemetry_fn: Callable[[dict[str, dict[str, Any]]], None],
        predict_fn: Callable[[dict[str, dict[str, Any]], bool], list[dict[str, Any]]],
        auto_heal_fn: Callable[[str], dict[str, Any] | None],
        hub: EventHub,
    ) -> None:
        self._snapshot_fn = snapshot_fn
        self._record_telemetry_fn = record_telemetry_fn
        self._predict_fn = predict_fn
        self._auto_heal_fn = auto_heal_fn
        self._hub = hub
        self._lock = threading.RLock()
        self._task: asyncio.Task[None] | None = None
        self._stop_event: asyncio.Event | None = None

        self.auto_heal_enabled: bool = True
        self.interval_seconds: float = 4.0
        self.tick_count: int = 0
        self.auto_heals_triggered: int = 0
        self.last_tick_ts: float | None = None
        self._notified_gates: dict[str, str] = {}

    def clear_gate_flag(self, target: str) -> None:
        with self._lock:
            self._notified_gates.pop(target, None)

    def configure(self, auto_heal_enabled: bool | None = None, interval_seconds: float | None = None) -> dict[str, Any]:
        with self._lock:
            if auto_heal_enabled is not None:
                self.auto_heal_enabled = bool(auto_heal_enabled)
            if interval_seconds is not None:
                self.interval_seconds = max(1.0, min(60.0, float(interval_seconds)))
            return self.status()

    def status(self) -> dict[str, Any]:
        with self._lock:
            running = bool(self._task and not self._task.done())
            return {
                "running": running,
                "auto_heal_enabled": self.auto_heal_enabled,
                "interval_seconds": self.interval_seconds,
                "tick_count": self.tick_count,
                "auto_heals_triggered": self.auto_heals_triggered,
                "last_tick_ts": self.last_tick_ts,
                "webhook_configured": bool(os.getenv("ZYNORA_ALERT_WEBHOOK_URL", "").strip()),
                "active_approval_gates": dict(self._notified_gates),
            }

    def run_tick(self, allow_auto_heal: bool | None = None) -> dict[str, Any]:
        snap = self._snapshot_fn()
        self._record_telemetry_fn(snap)
        predictions = self._predict_fn(snap, True)

        heal_results: list[dict[str, Any]] = []
        should_heal = self.auto_heal_enabled if allow_auto_heal is None else bool(allow_auto_heal)

        if should_heal:
            for target, st in snap.items():
                fault = str(st.get("fault_mode", "none"))
                pending = int(st.get("pending_messages", 0) or 0)
                if fault == "none" and pending == 0:
                    self.clear_gate_flag(target)
                    continue
                gate_key = f"{target}:{fault}"
                with self._lock:
                    if self._notified_gates.get(target) == gate_key:
                        continue
                report = self._auto_heal_fn(target)
                if report:
                    heal_results.append(report)
                    if report.get("lifecycle_state") == "PENDING_APPROVAL":
                        with self._lock:
                            self._notified_gates[target] = gate_key
                    elif report.get("lifecycle_state") == "RESOLVED":
                        self.clear_gate_flag(target)
                        with self._lock:
                            self.auto_heals_triggered += 1

        # Refresh snapshot if any auto-heal modified state
        if heal_results:
            snap = self._snapshot_fn()

        with self._lock:
            self.tick_count += 1
            self.last_tick_ts = time.time()

        tick_payload = {
            "tick": self.tick_count,
            "clouds": snap,
            "predictions": predictions,
            "auto_heals": heal_results,
            "monitor": self.status(),
        }
        self._hub.publish("tick", tick_payload)
        return tick_payload

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._loop(), name="zynora-realtime-monitor")

    async def stop(self) -> None:
        if self._stop_event:
            self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        assert self._stop_event is not None
        # Initial telemetry sample right after startup
        try:
            await asyncio.to_thread(self.run_tick, False)
        except Exception:
            pass
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.interval_seconds)
                break
            except asyncio.TimeoutError:
                try:
                    await asyncio.to_thread(self.run_tick)
                except Exception:
                    continue
