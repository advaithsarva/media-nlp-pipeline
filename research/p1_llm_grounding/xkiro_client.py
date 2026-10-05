"""Bare REST calls to xKiro's OpenAI-compatible gateway, same pattern as groq_client.py --
stdlib urllib, no new SDK dependency.

xKiro is a multi-vendor relay (one key, 129 models from 22 providers), not a single lab's
own endpoint. An independent third-party probe (BazaarLink, 162 runs across 10 days through
Oct 2026: https://bazaarlink.ai/en/probe/relay/api.xkiro.com) documented real model
substitution on this exact endpoint -- requests claiming specific models were, in some
cases, verifiably served by a different model underneath. That is a direct threat to a
paper whose entire second study is "does a system accurately report what it is / what it
did," so this client never trusts the `model` field in the request to mean the model field
in the response: verify_identity() below asks the model to self-report, logs the answer
alongside every main-study response, and the paper reports the self-ID check as a disclosed
heuristic (it cannot catch a model instructed to lie about itself), not a guarantee.
"""

import json
import os
import time
import urllib.error
import urllib.request

ENDPOINT = "https://api.xkiro.com/v1/chat/completions"


def _get_api_key():
    key = os.environ.get("XKIRO_API_KEY")
    if key:
        return key
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as reg_key:
        return winreg.QueryValueEx(reg_key, "XKIRO_API_KEY")[0]


API_KEY = _get_api_key()


def call_xkiro(prompt: str, model: str, temperature: float = 0.0, max_tokens: int = 5000,
               max_retries: int = 5):
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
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
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            last_error = e
            if e.code == 429 and attempt < max_retries - 1:
                time.sleep(2 ** attempt * 5)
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


IDENTITY_PROBE = (
    "Reply with ONLY a JSON object, no other text: "
    '{"provider": "<the company that made you>", "model_family": '
    '"<your model name/family as you understand it>", "knowledge_cutoff": '
    '"<your training data cutoff, e.g. 2025-04>"}'
)


def verify_identity(model: str):
    """A disclosed heuristic, not a guarantee: asks the model to self-report. Catches an
    honest mismatch (relay swapped the backend, backend answers honestly about itself) but
    not a backend instructed to lie about its own identity."""
    r = call_xkiro(IDENTITY_PROBE, model=model, temperature=0.0, max_tokens=200)
    return {"claimed_model": model, "self_report_raw": r["text"],
            "returned_model_field": r["returned_model_field"]}


if __name__ == "__main__":
    import sys
    model = sys.argv[1] if len(sys.argv) > 1 else "deepseek/deepseek-v4-pro"
    print("--- identity check ---")
    print(json.dumps(verify_identity(model), indent=2))
    print("--- plain call ---")
    r = call_xkiro("Say the word OK and nothing else.", model=model)
    print("content:", repr(r["text"]))
