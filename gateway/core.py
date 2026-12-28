"""Bounded, provider-agnostic inference scheduler and metrics."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass
import math
import threading
import time


class GatewayError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


@dataclass(frozen=True)
class Result:
    text: str
    model: str
    latency_ms: float


class Gateway:
    def __init__(self, provider, *, workers=4, queue_size=8, timeout=10.0, history=512):
        if workers < 1 or queue_size < 0 or not math.isfinite(timeout) or timeout <= 0 or history < 1:
            raise ValueError("invalid scheduler configuration")
        self.provider, self.timeout = provider, timeout
        self._pool = ThreadPoolExecutor(max_workers=workers)
        self._slots = threading.BoundedSemaphore(workers + queue_size)
        self._lock = threading.Lock()
        self._counts = {"accepted": 0, "completed": 0, "failed": 0, "overloaded": 0, "timed_out": 0, "in_flight": 0}
        self._latencies = deque(maxlen=history)
        self._closed = False

    def _inc(self, name, delta=1):
        with self._lock:
            self._counts[name] += delta

    def infer(self, messages, model, max_tokens):
        if self._closed:
            raise GatewayError(503, "gateway_closed")
        if not self._slots.acquire(blocking=False):
            self._inc("overloaded")
            raise GatewayError(429, "gateway_overloaded")
        self._inc("accepted")
        self._inc("in_flight")
        start = time.monotonic()
        deadline = start + self.timeout

        def invoke():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise GatewayError(504, "provider_timeout")
            return self.provider.complete(messages, model, max_tokens, remaining)
        def release(_):
            self._inc("in_flight", -1)
            self._slots.release()
        try:
            future = self._pool.submit(invoke)
        except RuntimeError:
            release(None)
            self._inc("failed")
            raise GatewayError(503, "gateway_closed") from None
        future.add_done_callback(release)
        try:
            text = future.result(timeout=max(0, deadline - time.monotonic()))
        except FutureTimeout:
            future.cancel()
            self._inc("timed_out")
            raise GatewayError(504, "provider_timeout") from None
        except GatewayError as error:
            self._inc("timed_out" if error.status == 504 else "failed")
            raise
        except Exception:
            self._inc("failed")
            raise GatewayError(502, "provider_error") from None
        elapsed = (time.monotonic() - start) * 1000
        with self._lock:
            self._counts["completed"] += 1
            self._latencies.append(elapsed)
        return Result(text, model, elapsed)

    def metrics(self):
        with self._lock:
            counts = dict(self._counts)
            values = sorted(self._latencies)
        def pct(p):
            return round(values[math.ceil(p * len(values)) - 1], 3) if values else None
        return {**counts, "latency_samples": len(values), "latency_p50_ms": pct(.5), "latency_p95_ms": pct(.95)}

    def close(self):
        self._closed = True
        self._pool.shutdown(wait=True, cancel_futures=True)
