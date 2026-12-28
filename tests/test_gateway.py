import json
import socket
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from gateway.core import Gateway, GatewayError
from gateway.providers import EchoProvider, HTTPProvider
from gateway.server import BoundedHTTPServer, make_handler, validate

MESSAGES = [{"role": "user", "content": "hello"}]


class BlockingProvider:
    def __init__(self):
        self.started, self.release = threading.Event(), threading.Event()
    def complete(self, *_):
        self.started.set()
        self.release.wait(2)
        return "done"


class SchedulerTest(unittest.TestCase):
    def test_echo_and_metrics(self):
        g = Gateway(EchoProvider())
        try:
            self.assertEqual(g.infer(MESSAGES, "m", 100).text, "Offline fixture: hello")
            self.assertEqual(g.metrics()["completed"], 1)
            self.assertIsNotNone(g.metrics()["latency_p95_ms"])
        finally:
            g.close()
    def test_backpressure_and_timeout_holds_slot(self):
        p = BlockingProvider()
        g = Gateway(p, workers=1, queue_size=0, timeout=.05)
        try:
            with self.assertRaises(GatewayError) as cm:
                g.infer(MESSAGES, "m", 100)
            self.assertEqual(cm.exception.status, 504)
            self.assertTrue(p.started.is_set())
            with self.assertRaises(GatewayError) as cm:
                g.infer(MESSAGES, "m", 100)
            self.assertEqual(cm.exception.status, 429)
            self.assertEqual(g.metrics()["in_flight"], 1)
        finally:
            p.release.set()
            g.close()
        self.assertEqual(g.metrics()["in_flight"], 0)
    def test_queue_consumes_deadline(self):
        class Queued:
            def __init__(self):
                self.first_started = threading.Event()
                self.release = threading.Event()
                self.remaining = []
            def complete(self, messages, model, max_tokens, timeout):
                self.remaining.append(timeout)
                if len(self.remaining) == 1:
                    self.first_started.set()
                    self.release.wait(1)
                return "ok"
        p = Queued()
        g = Gateway(p, workers=1, queue_size=1, timeout=.5)
        first = threading.Thread(target=g.infer, args=(MESSAGES, "m", 1))
        second = threading.Thread(target=g.infer, args=(MESSAGES, "m", 1))
        try:
            first.start()
            self.assertTrue(p.first_started.wait(.5))
            second.start()
            deadline = time.monotonic() + .2
            while g.metrics()["accepted"] < 2 and time.monotonic() < deadline:
                time.sleep(.002)
            self.assertEqual(g.metrics()["accepted"], 2)
            time.sleep(.06)
            p.release.set()
            first.join(1); second.join(1)
            self.assertEqual(len(p.remaining), 2)
            self.assertLess(p.remaining[1], p.remaining[0] - .04)
            self.assertEqual(g.metrics()["completed"], 2)
        finally:
            p.release.set(); first.join(1); second.join(1); g.close()

    def test_provider_timeout_is_counted(self):
        class TimeoutProvider:
            def complete(self, *_):
                raise GatewayError(504, "provider_timeout")
        g = Gateway(TimeoutProvider())
        try:
            with self.assertRaises(GatewayError) as cm:
                g.infer(MESSAGES, "m", 1)
            self.assertEqual(cm.exception.status, 504)
            self.assertEqual(g.metrics()["timed_out"], 1)
            self.assertEqual(g.metrics()["failed"], 0)
        finally:
            g.close()

    def test_error_is_sanitized(self):
        class Broken:
            def complete(self, *_): raise RuntimeError("secret")
        g = Gateway(Broken())
        try:
            with self.assertRaises(GatewayError) as cm: g.infer(MESSAGES, "m", 1)
            self.assertEqual(str(cm.exception), "provider_error")
        finally: g.close()
    def test_invalid_config(self):
        with self.assertRaises(ValueError): Gateway(EchoProvider(), workers=0)
    def test_validate(self):
        self.assertEqual(validate({"messages": MESSAGES}, "m"), (MESSAGES, "m", 256))
        for bad in [{"messages": []}, {"messages": MESSAGES,"max_tokens": True}, {"messages": MESSAGES,"stream": True}, {"messages": MESSAGES,"model": "other"}]:
            with self.assertRaises(GatewayError): validate(bad, "m")


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.g = Gateway(EchoProvider())
        self.s = BoundedHTTPServer(("127.0.0.1", 0), make_handler(self.g, "m", "test"))
        self.t = threading.Thread(target=self.s.serve_forever, daemon=True); self.t.start()
        self.url = f"http://127.0.0.1:{self.s.server_port}"
    def tearDown(self):
        self.s.shutdown(); self.s.server_close(); self.t.join(); self.g.close()
    def call(self, path, data=None, token="test"):
        headers = {"Content-Type": "application/json"}
        if token: headers["Authorization"] = "Bearer " + token
        r = Request(self.url + path, data=json.dumps(data).encode() if data is not None else None, headers=headers)
        with urlopen(r, timeout=2) as resp: return json.load(resp)
    def test_health_and_response(self):
        self.assertEqual(self.call("/healthz",token="")["mode"], "offline")
        data = self.call("/v1/chat/completions", {"messages": MESSAGES})
        self.assertEqual(data["choices"][0]["message"]["content"], "Offline fixture: hello")
        self.assertEqual(self.call("/metrics")["completed"], 1)
    def test_auth_and_invalid_input(self):
        for data,token,code in [({"messages": MESSAGES},"",401), ({"messages": []},"test",400), ({"messages":[{"role":"user","content":"a"*70000}]},"test",413)]:
            with self.assertRaises(HTTPError) as cm: self.call("/v1/chat/completions",data,token)
            self.assertEqual(cm.exception.code,code)
    def test_http_adapter_against_loopback(self):
        p = HTTPProvider(self.url + "/v1/chat/completions", "test")
        self.assertEqual(p.complete(MESSAGES, "m", 100, 2), "Offline fixture: hello")
    def test_duplicate_content_length_rejected(self):
        raw = (b"POST /v1/chat/completions HTTP/1.1\r\nHost: localhost\r\n"
               b"Authorization: Bearer test\r\nContent-Type: application/json\r\n"
               b"Content-Length: 2\r\nContent-Length: 3\r\n\r\n{}")
        with socket.create_connection(("127.0.0.1", self.s.server_port), timeout=2) as s:
            s.sendall(raw)
            response = s.recv(4096)
        self.assertIn(b"400", response.split(b"\r\n", 1)[0])
        self.assertEqual(self.g.metrics()["accepted"], 0)

    def test_no_insecure_remote_key(self):
        with self.assertRaises(ValueError): HTTPProvider("http://example.invalid/v1/chat/completions","secret")


if __name__ == "__main__": unittest.main()
