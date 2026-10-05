"""P1's sixth arm: nvidia/nemotron-3-super-120b-a12b:free via OpenRouter (free tier, no
spend) -- NVIDIA's smaller Nemotron-3 reasoning model, used after nemotron-3-ultra-550b
proved impractically slow on OpenRouter's free routing (4 passages in 30+ minutes, one
spot-check hit ~7+ minutes for a single call). Super-120b spot-checked at ~97s/call with
clean convergence, still slow, so this arm runs a smaller, disclosed sub-sample (20 main +
5x3 instability) rather than the full 50 + 20x3 used by the other arms -- the same honest
partial-sample pattern already used elsewhere in this study (Qwen2.5-0.5B's 27/50, the
reasoning-effort ablation's n=15), not a silently shrunk study.
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from openrouter_client import call_openrouter  # noqa: E402
from prompt import build_prompt                 # noqa: E402

HERE = Path(__file__).resolve().parent
MODEL = "nvidia/nemotron-3-super-120b-a12b:free"
N_MAIN = 20
N_INSTABILITY = 5


def load_corpus():
    return [json.loads(l) for l in open(HERE / "corpus.jsonl", encoding="utf-8")]


def run(corpus, out_path, repeats=1, tag=""):
    results = []
    with open(out_path, "w", encoding="utf-8") as f:
        for i, passage in enumerate(corpus):
            for rep in range(repeats):
                prompt = build_prompt(passage["text"])
                try:
                    resp = call_openrouter(prompt, model=MODEL, temperature=0.0)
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
                time.sleep(0.5)
            if (i + 1) % 10 == 0:
                print(f"{tag} {i + 1}/{len(corpus)}", flush=True)
    print(f"{tag} done: {len(results)} calls, wrote {out_path}")
    return results


def main():
    corpus = load_corpus()

    print(f"=== {MODEL}: main pass ({N_MAIN} passages, 1x) ===")
    run(corpus[:N_MAIN], HERE / "raw_openrouter_main.jsonl", repeats=1, tag="openrouter-main")

    print(f"\n=== {MODEL}: instability sub-sample ({N_INSTABILITY} passages, 3x) ===")
    run(corpus[:N_INSTABILITY], HERE / "raw_openrouter_instability.jsonl", repeats=3,
        tag="openrouter-instab")


if __name__ == "__main__":
    main()
