import json
from pathlib import Path
from oc_rsi.benchmark import run_preflight

rep = run_preflight()
for split in ("train", "test"):
    print(f"=== {split.upper()} ===")
    for r in rep[split]:
        print(
            "  {task_id:24s} total={total_tests:2d} pub={public_tests} "
            "empty={empty_rate:.2f} gold={gold_rate:.2f} ok={ok}".format(**r)
        )
print("ALL_OK:", rep["all_ok"])
out = Path(__file__).resolve().parent.parent / "results" / "preflight.json"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(rep, indent=2), encoding="utf-8")
assert rep["all_ok"], "Preflight failed!"
