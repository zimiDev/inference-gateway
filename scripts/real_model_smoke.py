"""Optional CPU integration smoke: real SmolLM2 model behind loopback HTTP.

This checks the transport and model-generation contract, not answer quality.
No keys, external inference endpoints, uploaded prompts or published weights.
"""
import json
import threading
import time
from urllib.request import Request, urlopen

from gateway.core import Gateway
from gateway.providers import HTTPProvider
from gateway.server import BoundedHTTPServer, make_handler

MODEL = "HuggingFaceTB/SmolLM2-135M-Instruct"
REVISION = "12fd25f"


class RealModel:
    def __init__(self):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        torch.set_num_threads(2)
        self.torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(
            MODEL, revision=REVISION, trust_remote_code=False
        )
        self.model = AutoModelForCausalLM.from_pretrained(
            MODEL, revision=REVISION, use_safetensors=True, trust_remote_code=False
        ).eval()
        print("Resolved model revision:", self.model.config._commit_hash)

    def complete(self, messages, model, max_tokens, timeout):
        ids = self.tokenizer.apply_chat_template(
            messages, tokenize=True, add_generation_prompt=True, return_tensors="pt"
        )
        with self.torch.inference_mode():
            outputs = self.model.generate(
                ids, attention_mask=self.torch.ones_like(ids),
                max_new_tokens=min(max_tokens, 24), do_sample=False,
                pad_token_id=self.tokenizer.eos_token_id,
            )
        text = self.tokenizer.decode(outputs[0, ids.shape[-1]:], skip_special_tokens=True).strip()
        if not text:
            raise ValueError("empty generated completion")
        return text


def launch(provider, mode):
    g = Gateway(provider, workers=1, queue_size=2, timeout=45)
    s = BoundedHTTPServer(("127.0.0.1", 0), make_handler(g, MODEL, "local-test", mode))
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    return g, s, t


def endpoint(server):
    return f"http://127.0.0.1:{server.server_port}/v1/chat/completions"


def close(running):
    g, s, t = running
    s.shutdown()
    s.server_close()
    t.join()
    g.close()


def main():
    upstream = launch(RealModel(), "local-real-model")
    try:
        front = launch(HTTPProvider(endpoint(upstream[1]), "local-test"), "http")
        try:
            for prompt in ("Name a primary color.", "Say hello in English."):
                payload = {"model": MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 24}
                req = Request(endpoint(front[1]), data=json.dumps(payload).encode(),
                              headers={"Content-Type": "application/json", "Authorization": "Bearer local-test"})
                start = time.monotonic()
                with urlopen(req, timeout=50) as response:
                    body = json.load(response)
                    assert response.status == 200
                text = body["choices"][0]["message"]["content"]
                assert isinstance(text, str) and text.strip()
                assert body["model"] == MODEL
                print(json.dumps({"mode": "real-local-model", "generated_characters": len(text),
                                  "client_ms": round((time.monotonic()-start)*1000, 3)}))
            assert front[0].metrics()["completed"] == 2
            assert upstream[0].metrics()["completed"] == 2
            print("PASS: two nonempty real model completions through gateway and upstream HTTP")
        finally:
            close(front)
    finally:
        close(upstream)


if __name__ == "__main__":
    main()
