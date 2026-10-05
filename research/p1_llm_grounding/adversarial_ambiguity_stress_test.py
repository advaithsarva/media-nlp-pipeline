"""Limitations (paper, Section V) named this as untested: "Adversarial passage variants
(duplicate or near-duplicate evidence at two locations, deliberately placed distractor
sentences) would stress-test the ambiguity-handling this paper reports as negligible on a
natural, non-adversarial sample, and might not hold up under one built to break it."

This builds that test from real data already collected, not synthetic prompts: take every
LLM-returned quote (across all four main runs) that is a verbatim, currently-unambiguous
match in its own passage (passage.count(quote) == 1, len >= 15 chars to avoid trivial
common substrings), then force genuine ambiguity by inserting a second, identical copy of
the quote into the passage as a decoy sentence -- once *after* the real occurrence (the
easy case) and once *before* it (the adversarial case, since deterministic_offset_recovery's
exact_recover() does a first-match str.find()).

Ground truth is known by construction (the original occurrence's offset), so this measures
whether naive first-match recovery actually picks the right span, not just whether it
flags the case as ambiguous.
"""
import json
import re
from pathlib import Path

from compute_metrics import load_corpus, extract_json_array
from deterministic_offset_recovery import exact_recover

HERE = Path(__file__).resolve().parent
MIN_QUOTE_LEN = 15
DECOY_TEMPLATE = " {quote}."  # appended/prepended as its own sentence-like fragment


def collect_candidates(corpus):
    seen = set()
    candidates = []
    for fname, model in [
        ("raw_flashlite_main.jsonl", "flashlite"),
        ("raw_qwen_main.jsonl", "qwen"),
        ("raw_groq_main.jsonl", "gpt-oss-120b"),
        ("raw_groq20b_main.jsonl", "gpt-oss-20b"),
    ]:
        path = HERE / fname
        if not path.exists():
            continue
        for rec in (json.loads(l) for l in open(path, encoding="utf-8")):
            passage = corpus.get(rec["passage_id"])
            if passage is None:
                continue
            spans = extract_json_array(rec.get("raw_text") or "")
            if not spans:
                continue
            ptext = passage["text"]
            for sp in spans:
                quote = str(sp.get("quote", ""))
                key = (rec["passage_id"], quote)
                if key in seen:
                    continue
                if quote and len(quote) >= MIN_QUOTE_LEN and ptext.count(quote) == 1:
                    seen.add(key)
                    candidates.append({"model": model, "passage_id": rec["passage_id"],
                                        "quote": quote, "passage_text": ptext})
    return candidates


def make_variant(passage_text, quote, decoy_before):
    """Insert a decoy copy of `quote` either before or after its real occurrence.
    Returns (variant_text, true_start, true_end) where true_start/end is where the
    REAL (originally-intended) occurrence now sits in the variant text."""
    real_start = passage_text.find(quote)
    decoy = DECOY_TEMPLATE.format(quote=quote)
    if decoy_before:
        variant = decoy + passage_text
        true_start = real_start + len(decoy)
    else:
        variant = passage_text + decoy
        true_start = real_start
    return variant, true_start, true_start + len(quote)


def run():
    corpus = load_corpus()
    candidates = collect_candidates(corpus)

    results = {"n_candidates": len(candidates)}
    for label, decoy_before in [("decoy_after_easy", False), ("decoy_before_adversarial", True)]:
        n_correct = 0
        n_wrong = 0
        n_flagged_ambiguous = 0
        for c in candidates:
            variant, true_start, true_end = make_variant(c["passage_text"], c["quote"], decoy_before)
            hit = exact_recover(c["quote"], variant)
            assert hit is not None, "quote must still be findable post-insertion"
            if hit["ambiguous"]:
                n_flagged_ambiguous += 1
            if hit["start"] == true_start and hit["end"] == true_end:
                n_correct += 1
            else:
                n_wrong += 1
        results[label] = {
            "n": len(candidates),
            "n_correct_span": n_correct,
            "n_wrong_span": n_wrong,
            "accuracy": n_correct / len(candidates) if candidates else None,
            "flagged_ambiguous_rate": n_flagged_ambiguous / len(candidates) if candidates else None,
        }
        print(f"--- {label} ---")
        print(json.dumps(results[label], indent=2))

    with open(HERE / "adversarial_ambiguity_results.json", "w") as f:
        json.dump(results, f, indent=2)
    print("wrote", HERE / "adversarial_ambiguity_results.json")


if __name__ == "__main__":
    run()
