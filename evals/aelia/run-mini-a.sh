#!/bin/bash
set -euo pipefail
: "${PY:?Set PY to an absolute Python interpreter path}"
model=${1:?Supply the exact local Qwen4 tag}
shasum -a 256 -c SHA256SUMS
export OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= TSAGENT_LLM_PROVIDER=ollama
"$PY" -m pytest -q tests/test_aelia_eval.py
out=$(mktemp -d "$PWD/mini-a.XXXXXX")
echo "Results: $out"
"$PY" -m evals.aelia.run A "$out" --port 11434 --model "$model" 2>&1 | tee "$out/run.log"
"$PY" - "$out" <<'PY'
import json, sys, statistics
from pathlib import Path
from evals.aelia.cases import cases
out = Path(sys.argv[1])
rows = [json.loads((out / f"A-{key}.json").read_text()) for key, _, _ in cases()]
times = [c["elapsed_s"] for r in rows for c in r["calls"]]
summary = dict(samples=len(rows), correct=sum(r["correct"] for r in rows),
               errors={r["key"]:r["error"] for r in rows if "error" in r},
               review=[r["key"] for r in rows if r["severe"]],
               miss=[r["key"] for r in rows if not r["correct"]],
               calls=len(times), first_s=times[0], later_median_s=statistics.median(times[1:]))
report = json.dumps(summary, ensure_ascii=False, indent=2)
(out / "summary.json").write_text(report+"\n")
print(report)
PY
