"""Turn k6 summaries (one per load level) and the API's /metrics into load/results/k6_report.md.

    python load/summarise.py --metrics load/results/server_metrics.txt --out load/results/k6_report.md \
        load/results/k6_summary_10.json load/results/k6_summary_25.json load/results/k6_summary_50.json
"""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

STEPS = ["register", "document", "document_status", "start", "answer", "report"]


def level(path: str) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    m = data["metrics"]
    dur = m["http_req_duration"]
    vus = int(m.get("vus_max", {}).get("max") or m.get("vus_max", {}).get("value") or 0)
    steps = {}
    for s in STEPS:
        sm = m.get(f"http_req_duration{{step:{s}}}")
        if sm and sm.get("count", 0):
            steps[s] = (sm["med"], sm["p(95)"], int(sm["count"]))
    return {"vus": vus, "rps": m["http_reqs"]["rate"], "p50": dur["med"], "p95": dur["p(95)"],
            "errors": m["http_req_failed"]["value"], "requests": int(m["http_reqs"]["count"]),
            "interviews": int(m.get("interviews_completed", {}).get("count", 0)),
            "interview_s": m.get("interview_seconds", {}).get("med"), "steps": steps}


def server_routes(metrics_text: str) -> list[tuple[str, float, int]]:
    """Mean latency per route from the Prometheus histogram sums and counts."""
    sums, counts = defaultdict(float), defaultdict(float)
    for line in metrics_text.splitlines():
        m = re.match(r'http_request_duration_seconds_(sum|count)\{method="(\w+)",route="([^"]+)"\} ([0-9.e+-]+)', line)
        if m:
            (sums if m[1] == "sum" else counts)[f"{m[2]} {m[3]}"] += float(m[4])
    rows = [(k, 1000 * sums[k] / counts[k], int(counts[k])) for k in counts if counts[k]]
    return sorted(rows, key=lambda r: -r[1])


def report(levels: list[dict], routes: list[tuple[str, float, int]]) -> str:
    out = ["| Users | Requests/s | p50 (ms) | p95 (ms) | Error rate | Requests | Interviews finished |",
           "|---:|---:|---:|---:|---:|---:|---:|"]
    for lv in levels:
        out.append(f"| {lv['vus']} | {lv['rps']:.1f} | {lv['p50']:.0f} | {lv['p95']:.0f} | {100 * lv['errors']:.2f}% "
                   f"| {lv['requests']} | {lv['interviews']} |")
    out += ["", "Per step, p50 / p95 in ms (requests):", "",
            "| Users | " + " | ".join(STEPS) + " |", "|---:|" + "---|" * len(STEPS)]
    for lv in levels:
        cells = [f"{lv['steps'][s][0]:.0f} / {lv['steps'][s][1]:.0f} ({lv['steps'][s][2]})" if s in lv["steps"] else "-"
                 for s in STEPS]
        out.append(f"| {lv['vus']} | " + " | ".join(cells) + " |")
    if routes:
        out += ["", "Server side (the API's /metrics, all levels together), slowest routes by mean time:", "",
                "| Route | Mean (ms) | Requests |", "|---|---:|---:|"]
        out += [f"| `{r}` | {ms:.0f} | {n} |" for r, ms, n in routes[:8]]
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("summaries", nargs="+")
    ap.add_argument("--metrics")
    ap.add_argument("--out")
    a = ap.parse_args()
    levels = sorted((level(p) for p in a.summaries), key=lambda lv: lv["vus"])
    routes = server_routes(Path(a.metrics).read_text(encoding="utf-8")) if a.metrics else []
    text = report(levels, routes)
    print(text)
    if a.out:
        Path(a.out).with_suffix(".tables.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
