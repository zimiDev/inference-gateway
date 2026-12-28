"""Minimal local inference gateway HTTP API. Not an internet-facing server."""
import argparse
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import BoundedSemaphore
import time
import uuid
from .core import Gateway, GatewayError
from .providers import EchoProvider, HTTPProvider

MAX_BODY = 64 * 1024


def validate(data, allowed_model):
    if not isinstance(data, dict):
        raise GatewayError(400, "invalid_body")
    model = data.get("model", allowed_model)
    if model != allowed_model or data.get("stream", False) is not False:
        raise GatewayError(400, "unsupported_model_or_stream")
    messages, max_tokens = data.get("messages"), data.get("max_tokens", 256)
    if not isinstance(messages, list) or not 1 <= len(messages) <= 32:
        raise GatewayError(400, "invalid_messages")
    for m in messages:
        if not isinstance(m, dict) or m.get("role") not in ("system", "user", "assistant") or not isinstance(m.get("content"), str) or not m["content"].strip():
            raise GatewayError(400, "invalid_message")
    if type(max_tokens) is not int or not 1 <= max_tokens <= 1024:
        raise GatewayError(400, "invalid_max_tokens")
    return [{"role": m["role"], "content": m["content"]} for m in messages], model, max_tokens


class BoundedHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64
    def __init__(self, address, handler, *, limit=32):
        self._connections = BoundedSemaphore(limit)
        super().__init__(address, handler)
    def process_request(self, request, address):
        if not self._connections.acquire(blocking=False):
            request.close()
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self._connections.release()
            raise
    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self._connections.release()


def make_handler(gateway, model, token="", mode="offline"):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(15)
        def log_message(self, *args):
            pass  # request bodies, credentials and prompts are never logged
        def respond(self, status, payload, request_id):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Request-ID", request_id)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def authorize(self):
            return not token or hmac.compare_digest(self.headers.get("Authorization", "").encode(), ("Bearer " + token).encode())
        def do_GET(self):
            rid = str(uuid.uuid4())
            if self.path == "/healthz":
                self.respond(200, {"status": "ok", "mode": mode}, rid)
            elif self.path == "/metrics" and self.authorize():
                self.respond(200, gateway.metrics(), rid)
            else:
                self.respond(401 if self.path == "/metrics" else 404, {"error": "unauthorized" if self.path == "/metrics" else "not_found"}, rid)
        def do_POST(self):
            rid = str(uuid.uuid4())
            try:
                if self.path != "/v1/chat/completions":
                    raise GatewayError(404, "not_found")
                if not self.authorize():
                    raise GatewayError(401, "unauthorized")
                if self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != "application/json":
                    raise GatewayError(400, "invalid_content_type_or_framing")
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit():
                    raise GatewayError(400, "invalid_length")
                try:
                    size = int(lengths[0])
                except ValueError:
                    raise GatewayError(400, "invalid_length") from None
                if size < 1 or size > MAX_BODY:
                    raise GatewayError(413 if size > MAX_BODY else 400, "invalid_length")
                try:
                    raw = self.rfile.read(size)
                    if len(raw) != size:
                        raise GatewayError(400, "incomplete_body")
                    data = json.loads(raw)
                except TimeoutError:
                    raise GatewayError(408, "request_timeout") from None
                except (ValueError, UnicodeDecodeError):
                    raise GatewayError(400, "invalid_json") from None
                result = gateway.infer(*validate(data, model))
                self.respond(200, {"id": rid, "object": "chat.completion", "created": int(time.time()), "model": result.model,
                             "choices": [{"index": 0, "message": {"role": "assistant", "content": result.text}, "finish_reason": "stop"}]}, rid)
            except GatewayError as error:
                try:
                    self.respond(error.status, {"error": {"code": error.code}}, rid)
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    pass
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--queue", type=int, default=8)
    parser.add_argument("--timeout", type=float, default=10)
    args = parser.parse_args()
    endpoint = os.getenv("PROVIDER_ENDPOINT")
    model = os.getenv("PROVIDER_MODEL", "offline-echo")
    provider = HTTPProvider(endpoint, os.getenv("PROVIDER_API_KEY", "")) if endpoint else EchoProvider()
    gateway = Gateway(provider, workers=args.workers, queue_size=args.queue, timeout=args.timeout)
    server = BoundedHTTPServer(("127.0.0.1", args.port), make_handler(gateway, model, os.getenv("GATEWAY_TOKEN", ""), "http" if endpoint else "offline"))
    print(f"Inference gateway on http://127.0.0.1:{server.server_port} ({'HTTP adapter' if endpoint else 'offline fixture'})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        gateway.close()


if __name__ == "__main__":
    main()
