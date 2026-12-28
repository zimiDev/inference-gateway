"""Offline contract-test provider and a configured OpenAI-compatible HTTP adapter."""
import json
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from .core import GatewayError


class EchoProvider:
    """Deterministic development fixture; does not run an AI model."""
    def complete(self, messages, model, max_tokens, timeout):
        return "Offline fixture: " + messages[-1]["content"][:max_tokens * 4]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HTTPProvider:
    def __init__(self, endpoint, api_key=""):
        url = urlsplit(endpoint)
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password or url.fragment:
            raise ValueError("provider URL must be a configured HTTP(S) endpoint")
        if api_key and url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("remote API keys require HTTPS")
        self.endpoint, self._key = endpoint, api_key
        self._opener = build_opener(NoRedirect())

    def complete(self, messages, model, max_tokens, timeout):
        req = Request(self.endpoint, data=json.dumps({"model": model, "messages": messages,
                      "max_tokens": max_tokens, "stream": False}).encode(),
                      headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + self._key} if self._key else {})},
                      method="POST")
        try:
            with self._opener.open(req, timeout=timeout) as response:
                raw = response.read(1_048_577)
            if len(raw) > 1_048_576:
                raise GatewayError(502, "provider_response_too_large")
            value = json.loads(raw)["choices"][0]["message"]["content"]
            if not isinstance(value, str):
                raise ValueError("non-text response")
            return value
        except GatewayError:
            raise
        except TimeoutError:
            raise GatewayError(504, "provider_timeout") from None
        except URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise GatewayError(504, "provider_timeout") from None
            raise GatewayError(502, "provider_error") from None
        except (ValueError, KeyError, IndexError, TypeError):
            raise GatewayError(502, "provider_error") from None
