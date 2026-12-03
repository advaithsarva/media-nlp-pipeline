"""ZERO UI Local Web Workbench for media-nlp-pipeline.

Pure Python stdlib HTTP server wrapping the deterministic media-nlp-pipeline.
Runs the full PipelineRunner (23 detectors) when all dependencies are present,
gracefully degrades to rules-only (21 detectors) if spaCy/VADER are absent,
or a YAML-driven regex/lexicon fallback if pysbd/jsonschema are absent.

    python ui.py --port 8000 --no-browser
"""

from __future__ import annotations

import argparse
import functools
import json
import mimetypes
import os
import re
import sys
import threading
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# Some locked-down Windows environments deny registry reads; mimetypes then raises
# PermissionError on first use (file_readers calls it). Make that read a no-op.
try:
    mimetypes.MimeTypes.read_windows_registry = lambda self, strict=True: None
except Exception:
    pass

ROOT = Path(__file__).resolve().parent
SRC_DIR = ROOT / "src"
CONF_DIR = ROOT / "conf"
UI_DIR = ROOT / "ui"
SAMPLE_PATH = ROOT / "data" / "raw" / "sample_article.txt"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def _safe_guess_type(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    table = {
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml",
    }
    if ext in table:
        return table[ext]
    try:
        ctype, _ = mimetypes.guess_type(path)
        return ctype or "application/octet-stream"
    except PermissionError:
        return "application/octet-stream"


def _load_sample_article() -> str:
    if SAMPLE_PATH.exists():
        return SAMPLE_PATH.read_text(encoding="utf-8")
    return (
        "Everyone knows the new transport bill was a disastrous decision.\n\n"
        "Sources say the minister ignored his own advisers, and critics claim the plan was "
        "shameful from the start. The mayor, a liar by any measure, told reporters that every "
        "single objection had been considered."
    )


class _SimpleYamlFallback:
    """Offline rules-only fallback directly driven by conf/taxonomy_v1.yaml when
    optional packages (spacy/vader/pysbd/jsonschema) are unavailable in the caller env."""

    def __init__(self, conf_dir: Path):
        import yaml

        with open(conf_dir / "taxonomy_v1.yaml", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        self.categories = raw.get("categories", [])
        self.version = raw.get("taxonomy", {}).get("version", "1.1.0")

    def process_text(self, text: str) -> dict:
        findings = []
        quote_ranges = [(m.start(), m.end()) for m in re.finditer(r'"[^"]*"|\u201c[^\u201d]*\u201d', text)]

        def in_quote(s: int, e: int) -> bool:
            return any(qs <= s and e <= qe for qs, qe in quote_ranges)

        sentences = [(m.start(), m.end(), m.group(0)) for m in re.finditer(r"[^.!?\n]+[.!?]?", text) if m.group(0).strip()]

        for cat in self.categories:
            cid = cat["id"]
            det = cat.get("detector", "")
            conf = float(cat.get("base_confidence", 0.85))
            if det == "lexicon":
                for term in cat.get("terms", []):
                    pat = re.compile(r"\b" + re.escape(term) + r"\b", re.IGNORECASE)
                    for m in pat.finditer(text):
                        findings.append(
                            {
                                "category": cid,
                                "rule_id": f"{cid}:lexicon",
                                "sentence_id": 0,
                                "text": text[m.start():m.end()],
                                "start_char": m.start(),
                                "end_char": m.end(),
                                "confidence": conf,
                                "in_quotation": in_quote(m.start(), m.end()),
                            }
                        )
            elif det in ("regex", "regex_unless"):
                for rx in cat.get("patterns", []):
                    try:
                        pat = re.compile(rx, re.IGNORECASE)
                    except re.error:
                        continue
                    for m in pat.finditer(text):
                        findings.append(
                            {
                                "category": cid,
                                "rule_id": f"{cid}:{det}",
                                "sentence_id": 0,
                                "text": text[m.start():m.end()],
                                "start_char": m.start(),
                                "end_char": m.end(),
                                "confidence": conf,
                                "in_quotation": in_quote(m.start(), m.end()),
                            }
                        )

        findings.sort(key=lambda f: (f["start_char"], f["end_char"], f["category"]))
        # Verify verbatim invariant
        for f in findings:
            assert text[f["start_char"]:f["end_char"]] == f["text"]

        word_count = len(re.findall(r"\b\w+\b", text))
        cat_scores = {}
        for f in findings:
            c = f["category"]
            entry = cat_scores.setdefault(c, {"count": 0, "raw": 0.0, "score": 0.0, "calibrated": False})
            entry["count"] += 1
            entry["raw"] = round(entry["raw"] + f["confidence"], 4)
            entry["score"] = round(min(1.0, entry["raw"] / max(1.0, len(sentences))), 4)

        return {
            "schema_version": "1.0.0",
            "document_id": "workbench-fallback",
            "stats": {
                "char_count": len(text),
                "word_count": word_count,
                "sentence_count": len(sentences),
            },
            "findings": findings,
            "category_scores": dict(sorted(cat_scores.items())),
            "composite": None,
            "severity": {},
            "composites": {},
            "notes": [
                "Scores are uncalibrated: no labelled evaluation set has been used yet.",
                "Every finding is a verbatim substring of the source text at [start_char, end_char).",
            ],
        }


class PipelineWorkbench:
    def __init__(self, conf_dir: Path = CONF_DIR):
        self.conf_dir = conf_dir
        self._lock = threading.Lock()
        self._runner = None
        self._fallback = None
        self.mode = "uninitialized"
        self.mode_note = ""
        self.taxonomy_meta: dict[str, dict] = {}
        self._load_taxonomy_meta()

    def _load_taxonomy_meta(self):
        try:
            import yaml

            with open(self.conf_dir / "taxonomy_v1.yaml", encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
            for cat in raw.get("categories", []):
                self.taxonomy_meta[cat["id"]] = {
                    "name": cat.get("name", cat["id"]),
                    "family": cat.get("family", "other"),
                    "detector": cat.get("detector", ""),
                }
        except Exception:
            self.taxonomy_meta = {}

    def _init_runner_unlocked(self):
        if self._runner is not None or self._fallback is not None:
            return
        # 1. Try full PipelineRunner (all 23 detectors including spaCy/VADER if installed)
        try:
            import main as pipeline_main

            runner = pipeline_main.PipelineRunner(self.conf_dir)
            # Test entity stage once if enabled so missing spaCy model degrades cleanly here
            if runner.entities is not None:
                try:
                    runner.process_document("Test sentence for entity readiness.")
                except Exception as ent_err:
                    # Fall back to rules-only PipelineRunner without entity detectors
                    p_conf, t_conf, s_conf = pipeline_main.load_configs(self.conf_dir)
                    t_conf = dict(t_conf)
                    t_conf["categories"] = [
                        c for c in t_conf.get("categories", [])
                        if c.get("detector") not in ("entity_blame", "entity_sentiment_split")
                    ]
                    from nlp_pipeline.deterministic_utils import _compute_config_hashes, _set_global_seeds
                    from taxonomy_tools.taxonomy_loader import load_taxonomy
                    from nlp_pipeline.rules_engine import RuleEngine
                    from nlp_pipeline.scoring_engine import ScoringEngine

                    _set_global_seeds(p_conf.get("pipeline", {}).get("seed", 42))
                    runner.taxonomy_conf = t_conf
                    runner.taxonomy = load_taxonomy(t_conf)
                    runner.entities = None
                    runner.rules = RuleEngine(runner.taxonomy)
                    runner.scorer = ScoringEngine(s_conf, runner.taxonomy)
                    runner.config_hashes = _compute_config_hashes(p_conf, t_conf, s_conf)
                    self._runner = runner
                    self.mode = "rules-only"
                    self.mode_note = f"Rules-only PipelineRunner (21 detectors; entity stage skipped: {type(ent_err).__name__})"
                    return
            self._runner = runner
            self.mode = "full"
            self.mode_note = f"Full deterministic PipelineRunner ({len(runner.taxonomy.categories)} detectors)"
            return
        except Exception as full_err:
            self._fallback = _SimpleYamlFallback(self.conf_dir)
            self.mode = "yaml-fallback"
            self.mode_note = f"YAML lexicon/regex fallback ({type(full_err).__name__}: {full_err})"

    def status(self) -> dict:
        with self._lock:
            self._init_runner_unlocked()
            return {
                "mode": self.mode,
                "mode_note": self.mode_note,
                "taxonomy_count": len(self.taxonomy_meta),
                "sample_available": SAMPLE_PATH.exists(),
            }

    def analyze(self, text: str) -> dict:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Input text must not be empty.")
        with self._lock:
            self._init_runner_unlocked()
            t0 = time.perf_counter()
            if self._runner is not None:
                record = self._runner.process_document(text)
            else:
                record = self._fallback.process_text(text)
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

        # Annotate findings with taxonomy family & verify verbatim invariant
        verified = 0
        for f in record.get("findings", []):
            meta = self.taxonomy_meta.get(f["category"], {})
            f["family"] = meta.get("family", "other")
            f["category_name"] = meta.get("name", f["category"])
            if text[f["start_char"]:f["end_char"]] == f["text"]:
                verified += 1

        total_f = len(record.get("findings", []))
        return {
            "mode": self.mode,
            "mode_note": self.mode_note,
            "elapsed_ms": elapsed_ms,
            "verbatim_verified": verified,
            "verbatim_total": total_f,
            "verbatim_ok": verified == total_f,
            "source_text": text,
            "record": record,
        }


def make_handler(wb: PipelineWorkbench):
    class ZeroNlpHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(UI_DIR), **kwargs)

        def guess_type(self, path):
            return _safe_guess_type(path)

        def log_message(self, format, *args):
            pass

        def _send_json(self, data: dict, status: int = HTTPStatus.OK):
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/status":
                self._send_json(wb.status())
                return
            if path == "/api/sample":
                self._send_json(
                    {
                        "name": "data/raw/sample_article.txt",
                        "text": _load_sample_article(),
                    }
                )
                return
            if path == "/":
                self.path = "/index.html"
            super().do_GET()

        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            if path != "/api/analyze":
                self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            try:
                body = json.loads(raw) if raw.strip() else {}
                self._send_json(wb.analyze(body.get("text", "")))
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self._send_json({"error": f"{type(exc).__name__}: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    return ZeroNlpHandler


def serve(host: str = "127.0.0.1", port: int = 8000, no_browser: bool = False):
    wb = PipelineWorkbench()
    httpd = ThreadingHTTPServer((host, port), make_handler(wb))
    actual_port = httpd.server_address[1]
    url = f"http://{host}:{actual_port}"
    print(f"[media-nlp-pipeline ZERO UI] Serving {url}")
    if not no_browser:
        threading.Timer(0.6, functools.partial(webbrowser.open, url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[media-nlp-pipeline ZERO UI] Shutting down.")
    finally:
        httpd.server_close()


def main(argv=None):
    p = argparse.ArgumentParser(description="ZERO UI workbench for media-nlp-pipeline")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--no-browser", action="store_true")
    args = p.parse_args(argv)
    serve(host=args.host, port=args.port, no_browser=args.no_browser)


if __name__ == "__main__":
    main()
