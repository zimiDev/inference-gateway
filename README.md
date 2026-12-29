# Inference Gateway

[![Tests](https://github.com/zimiDev/inference-gateway/actions/workflows/tests.yml/badge.svg)](https://github.com/zimiDev/inference-gateway/actions/workflows/tests.yml)

A small, inspectable Python inference infrastructure project: bounded concurrency, per-request deadlines, provider abstraction, request validation and latency metrics, using only the standard library.

**Scope:** local development and engineering demonstration. The default offline echo provider is a deterministic test fixture, not an AI model. The OpenAI-compatible HTTP adapter is tested against a local HTTP fixture and a real local language model; external hosted providers and production load have not been validated. The gateway is bound to loopback, not intended to be exposed directly to the internet.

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

## Reproducible local HTTP benchmark

Run from the repository root:

```bash
python -m scripts.benchmark --requests 300 --clients 4 --workers 4 --queue 8
python -m scripts.benchmark --requests 300 --clients 16 --workers 2 --queue 2 --delay-ms 40
```

The first case measures an uncongested synthetic fixture; the second measures overload and rejection. Output includes status counts, successful throughput, client-observed p50/p95 and gateway metrics. This is loopback HTTP with a deterministic delay, **not** LLM inference throughput or production capacity.

### Measured local example (2026-12-28)

One local run, 300 requests each; deterministic delay fixture, not a hardware-independent performance guarantee.

| Scenario | HTTP 200 | HTTP 429 | Transport failures | Successful req/s | Successful client p95 |
|---|---:|---:|---:|---:|---:|
| 4 clients, 4 workers, 8 queue, 10 ms fixture | 300 | 0 | 0 | 331.94 | 14.262 ms |
| 16 clients, 2 workers, 2 queue, 40 ms fixture | 24 | 276 | 0 | 44.90 | 141.829 ms |

A rejected request is not successful throughput. Repeat on your own hardware; compare only runs with matching settings.

### Bounded load matrix (2026-12-29)

[![Load matrix](https://github.com/zimiDev/inference-gateway/actions/workflows/load-matrix.yml/badge.svg)](https://github.com/zimiDev/inference-gateway/actions/workflows/load-matrix.yml)

Run `python -m scripts.load_matrix --output load-matrix.json`. It checks 1,900 requests across three fresh gateway instances: normal load, bounded overload and repeat normal load. In the [recorded local run](docs/load-matrix-2026-12-29.json), both normal runs returned 900/900 HTTP 200; the 1,000-request burst returned 339 HTTP 200 and 661 HTTP 429, with zero transport failures. CI uploads a new JSON result for each run. This is a repeatable synthetic loopback test, not same-instance recovery, real model throughput, or production capacity certification.

## Optional real local model integration

`python -m scripts.real_model_smoke` starts two loopback HTTP servers: one serves the pretrained [HuggingFaceTB/SmolLM2-135M-Instruct](https://huggingface.co/HuggingFaceTB/SmolLM2-135M-Instruct) model (Apache 2.0, revision `12fd25f`), the other runs the gateway HTTP adapter. It requests two nonempty generated completions using synthetic prompts, and verifies the response model and both gateway counters. No remote inference service or API key is used.

Install the optional CPU dependencies with:

```bash
python -m pip install 'torch==2.6.0' --index-url https://download.pytorch.org/whl/cpu
python -m pip install 'transformers==4.48.3' 'safetensors>=0.5,<1'
python -m scripts.real_model_smoke
```

The workflow downloads public model weights (not included in this repository) and uses safetensors with remote code disabled. This is a transport/real-generation smoke test, not a quality benchmark or production-provider certification. [Verified CI run, 2026-12-28](https://github.com/zimiDev/inference-gateway/actions/runs/52237577465): two nonempty model-generated completions, 896.402 ms and 827.344 ms client-observed latency, both gateway counters equal 2. Resolved model revision `12fd25f77366fa6b3b4b768ec3050bf629380bac`. These are two illustrative requests, not a throughput or quality benchmark.

## Next steps

External hosted-provider compatibility matrix, independent production-scale load benchmarks, Prometheus exposition, OpenTelemetry, model routing, and an authenticated production deployment behind a hardened reverse proxy. Results are not claimed before measurement.

Maintained by [Azimjon Yusupov](https://github.com/zimiDev).
