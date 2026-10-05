"""P1's fifth arm: qwen/qwen3-max:free via xKiro (free tier, no spend). Same corpus, same
prompt template, same sample sizes as the other arms, for the five-way comparison.

xKiro is a multi-vendor relay with a documented history of model substitution on some
claimed models (see xkiro_client.py's module docstring). An identity self-report check
(xkiro_client.verify_identity) is run once before the main pass and logged alongside the
raw output, rather than assumed -- a disclosed heuristic, not a guarantee.
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from xkiro_client import call_xkiro, verify_identity  # noqa: E402
from prompt import build_prompt                        # noqa: E402

HERE = Path(__file__).resolve().parent
MODEL = "qwen/qwen3-max:free"


def load_corpus():
    return [json.loads(l) for l in open(HERE / "corpus.jsonl", encoding="utf-8")]


def run(corpus, out_path, repeats=1, tag=""):
    results = []
    with open(out_path, "w", encoding="utf-8") as f:
        for i, passage in enumerate(corpus):
            for rep in range(repeats):
                prompt = build_prompt(passage["text"])
                try:
                    resp = call_xkiro(prompt, model=MODEL, temperature=0.0)
                    error = None
                    text = resp["text"]
                except Exception as e:
                    error = str(e)
                    text = ""
                rec = {"passage_id": passage["passage_id"], "rep": rep,
                       "model": MODEL, "raw_text": text, "error": error}
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                results.append(rec)
                if error:
                    print(f"  ERROR passage {i} rep {rep}: {error}", flush=True)
                time.sleep(0.3)
            if (i + 1) % 10 == 0:
                print(f"{tag} {i + 1}/{len(corpus)}", flush=True)
    print(f"{tag} done: {len(results)} calls, wrote {out_path}")
    return results


def main():
    print("=== identity self-report check ===")
    identity = verify_identity(MODEL)
    print(json.dumps(identity, indent=2))
    with open(HERE / "xkiro_identity_check.json", "w") as f:
        json.dump(identity, f, indent=2)

    corpus = load_corpus()

    print(f"\n=== {MODEL}: main pass (50 passages, 1x) ===")
    run(corpus, HERE / "raw_xkiro_main.jsonl", repeats=1, tag="xkiro-main")

    print(f"\n=== {MODEL}: instability sub-sample (20 passages, 3x) ===")
    run(corpus[:20], HERE / "raw_xkiro_instability.jsonl", repeats=3, tag="xkiro-instab")


if __name__ == "__main__":
    main()
