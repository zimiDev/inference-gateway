# Inference Gateway

A small, inspectable Python inference infrastructure project: bounded concurrency, per-request deadlines, provider abstraction, request validation and latency metrics, using only the standard library.

**Scope:** local development and engineering demonstration. The default offline echo provider is a deterministic test fixture, not an AI model. The OpenAI-compatible HTTP adapter is tested against a local HTTP fixture; live providers and production load have not been validated. The gateway is bound to loopback, not intended to be exposed directly to the internet.

## Run

```bash
python -m gateway.server --port 8080
curl -s http://127.0.0.1:8080/healthz
curl -s http://127.0.0.1:8080/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"offline-echo","messages":[{"role":"user","content":"hello"}]}'
curl -s http://127.0.0.1:8080/metrics
```

Python 3.11+; no package installation is required.

## Architecture

```mermaid
flowchart LR
    C[HTTP client] --> V[Size, auth and request validation]
    V --> Q[Bounded queue and workers]
    Q --> P[Provider adapter]
    P --> O[Offline fixture or configured HTTP endpoint]
    Q --> M[Metrics]
```

- Workers plus queue are bounded. Excess inference returns HTTP 429; deadlines return HTTP 504. A timed-out running call retains its capacity until it actually finishes.
- Rolling p50/p95 metrics are sampled from completed calls; errors/overload/timeouts are tracked separately.
- The optionally authenticated API accepts a small subset of the OpenAI chat completion shape. No streaming, tools, token accounting, retries, or provider-driven model routing.
- No prompt or credentials are logged. Requests and upstream responses have size caps. The upstream endpoint and model are operator-configured; redirects are disabled. Remote provider keys require HTTPS.
- The connection cap protects the local HTTP listener. Requests above this cap may be disconnected before inference-layer handling.

## Configured model adapter

Set `PROVIDER_ENDPOINT` to your existing compatible **complete** chat-completions endpoint, `PROVIDER_MODEL` to its configured model, and optionally `PROVIDER_API_KEY` and `GATEWAY_TOKEN`. Do not commit credentials. This intentionally makes no provider calls until you configure a provider.

## Tests

```bash
python -m unittest discover -s tests -v
```

Exercises concurrency/backpressure, timeout behavior, validation, sanitized errors, local HTTP authentication, adapter contract, and metrics. The HTTP tests use loopback; no provider key, GPU or cloud billing.

## Next steps

Real-provider compatibility matrix, independent sustained-load benchmarks, Prometheus exposition, OpenTelemetry, model routing, and an authenticated production deployment behind a hardened reverse proxy. Results are not claimed before measurement.

Maintained by [Azimjon Yusupov](https://github.com/zimiDev).
