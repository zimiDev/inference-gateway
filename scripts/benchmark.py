"""Run a bounded local HTTP benchmark using an explicitly synthetic provider."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from gateway.core import Gateway
from gateway.providers import EchoProvider
from gateway.server import BoundedHTTPServer, make_handler


class DelayedEcho(EchoProvider):
    def __init__(self, delay):
        self.delay = delay

    def complete(self, *args):
        time.sleep(self.delay)
        return super().complete(*args)


def run(requests, clients, workers, queue, delay_ms):
    if not 1 <= requests <= 20000 or not 1 <= clients <= 64:
        raise ValueError("requests must be 1–20000, clients 1–64")
    if not 1 <= workers <= 32 or not 0 <= queue <= 128 or not 0 <= delay_ms <= 1000:
        raise ValueError("invalid worker, queue or delay settings")
    gateway = Gateway(DelayedEcho(delay_ms / 1000), workers=workers, queue_size=queue, timeout=5)
    server = BoundedHTTPServer(("127.0.0.1", 0), make_handler(gateway, "offline-echo"), limit=max(32, clients * 2))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
    payload = json.dumps({"messages": [{"role": "user", "content": "benchmark fixture"}]}).encode()

    def call(_):
        begin = time.perf_counter()
        req = Request(url, data=payload, headers={"Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=10) as response:
                status = response.status
                response.read()
        except HTTPError as error:
            status = error.code
            error.close()
        except (URLError, OSError):
            status = 0
        return status, (time.perf_counter() - begin) * 1000

    try:
        start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=clients) as pool:
            results = list(pool.map(call, range(requests)))
        elapsed = time.perf_counter() - start
        latencies = sorted(ms for status, ms in results if status == 200)
        counts = {}
        for status, _ in results:
            counts[str(status)] = counts.get(str(status), 0) + 1
        def percentile(p):
            import math
            return round(latencies[math.ceil(p * len(latencies)) - 1], 3) if latencies else None
        return {"mode": "synthetic-local-http", "requests": requests, "clients": clients,
                "workers": workers, "queue": queue, "fixture_delay_ms": delay_ms,
                "status_counts": counts, "elapsed_s": round(elapsed, 3),
                "requests_per_second": round(requests / elapsed, 2),
                "successful_requests_per_second": round(len(latencies) / elapsed, 2),
                "successful_client_p50_ms": percentile(.5), "successful_client_p95_ms": percentile(.95),
                "gateway_metrics": gateway.metrics()}
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
        gateway.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=300)
    parser.add_argument("--clients", type=int, default=4)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--queue", type=int, default=8)
    parser.add_argument("--delay-ms", type=int, default=10)
    args = parser.parse_args()
    print(json.dumps(run(args.requests, args.clients, args.workers, args.queue, args.delay_ms), indent=2))


if __name__ == "__main__":
    main()
