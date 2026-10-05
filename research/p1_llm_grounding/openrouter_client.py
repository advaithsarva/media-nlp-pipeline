"""Bare REST calls to OpenRouter's OpenAI-compatible endpoint, same pattern as
groq_client.py/xkiro_client.py -- stdlib urllib, no new SDK dependency.

Target model: nvidia/nemotron-3-ultra-550b-a55b:free -- verified live against
openrouter.ai/api/v1/models before use (pricing.prompt == pricing.completion == "0"), not
assumed from a secondhand "best free models" post; those turned out to be wrong for a
different relay in this same study (xkiro_client.py's module docstring). A real NVIDIA
model (hugging_face_id nvidia/NVIDIA-Nemotron-3-Ultra-550B-A55B-BF16), not an anonymous
"stealth" entry, so no separate identity-verification step is used here the way
xkiro_client.py's verify_identity() is -- OpenRouter is a marketplace over named-vendor
models, not a relay with a documented substitution history.

reasoning_effort defaults to "medium" here rather than the model's own "high" default,
per this paper's own Section IV-K finding on a different model: high reasoning effort can
burn the entire completion budget on internal reasoning and return nothing, so medium is
the safer default until a given model is specifically ablated.

Two things found by hand before settling on these defaults:
  1. Unlike Groq's gpt-oss models, this model does not separate its reasoning into its own
     response field -- the full chain of thought (including, observed directly, manual
     character-by-character index counting toward an offset) lands in `message.content`
     alongside the final JSON answer. At max_tokens=8000 this truncated mid-reasoning on a
     non-trivial fraction of passages, before ever emitting the JSON array (a genuine
     parse failure, not a client bug). Raising max_tokens to 20000 let it reliably
     converge (one spot-checked passage used 5357 completion tokens end-to-end once given
     room, well under the higher cap).
  2. OpenRouter's free-tier routing for this model produced several `getaddrinfo failed`
     / read-timeout errors during testing -- consistent with flaky community-hosted
     backend availability behind the free routing tier, not a code bug. These are now
     retried the same way a 429 is, rather than failing the passage outright on the first
     transient network error.
"""

import json
import os
import time
import urllib.error
import urllib.request

ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"


def _get_api_key():
    key = os.environ.get("OPENROUTER_API")
    if key:
        return key
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as reg_key:
        return winreg.QueryValueEx(reg_key, "OPENROUTER_API")[0]


API_KEY = _get_api_key()


def call_openrouter(prompt: str, model: str, temperature: float = 0.0, max_tokens: int = 20000,
                     reasoning_effort: str = "medium", max_retries: int = 5):
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "reasoning": {"effort": reasoning_effort},
    }).encode("utf-8")
    req = urllib.request.Request(ENDPOINT, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {API_KEY}",
        "User-Agent": "curl/8.4.0",
        "Accept": "*/*",
    })
    last_error = None
    for attempt in range(max_retries):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if "choices" not in data:
                raise RuntimeError(f"no 'choices' in response: {json.dumps(data)[:500]}")
            break
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError,
                ConnectionError, RuntimeError) as e:
            last_error = e
            retryable = isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError,
                                        RuntimeError)) or (
                isinstance(e, urllib.error.HTTPError) and e.code == 429)
            if retryable and attempt < max_retries - 1:
                time.sleep(2 ** attempt * 3)
                continue
            raise
    else:
        raise last_error

    usage = data.get("usage", {})
    message = data["choices"][0]["message"]
    return {
        "text": message.get("content", "") or "",
        "prompt_tokens": usage.get("prompt_tokens", 0),
        "completion_tokens": usage.get("completion_tokens", 0),
        "returned_model_field": data.get("model", ""),
        "raw": data,
    }


if __name__ == "__main__":
    r = call_openrouter("Say the word OK and nothing else.", model="nvidia/nemotron-3-ultra-550b-a55b:free")
    print("content:", repr(r["text"]))
    print("returned model field:", r["returned_model_field"])
