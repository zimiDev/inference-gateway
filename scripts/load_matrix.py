"""Bounded, repeatable loopback load checks; not production or real-model capacity."""
import argparse
import json
import platform
from pathlib import Path
from scripts.benchmark import run

CASES = [
    ("normal", 600, 4, 4, 12, 10),
    ("burst", 1000, 24, 4, 4, 35),
    ("repeat-normal", 300, 2, 2, 8, 10),
]

def validate(result, name):
    counts = result["status_counts"]
    assert sum(counts.values()) == result["requests"], (name, counts)
    assert set(counts) <= {"200", "429"}, (name, counts)
    assert counts.get("200", 0) > 0, (name, counts)
    assert result["successful_client_p95_ms"] is not None
    assert result["successful_client_p95_ms"] >= result["successful_client_p50_ms"] >= 0
    if name in ("normal", "repeat-normal"):
        assert counts.get("200") == result["requests"], (name, counts)
    if name == "burst":
        assert counts.get("429", 0) > 0, (name, counts)
    metrics = result["gateway_metrics"]
    assert metrics["failed"] == 0 and metrics["timed_out"] == 0 and metrics["in_flight"] == 0, metrics
    assert metrics["completed"] == counts.get("200", 0), metrics
    assert metrics["overloaded"] == counts.get("429", 0), metrics

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=Path("load-matrix.json"))
    args=parser.parse_args()
    results=[]
    for case in CASES:
        name,*params=case
        result=run(*params)
        validate(result,name)
        results.append({"scenario":name,**result})
        print(name,json.dumps(result,sort_keys=True),flush=True)
    report={"scope":"synthetic loopback HTTP; fresh gateway per scenario; not a production or LLM benchmark",
            "python":platform.python_version(),"platform":platform.platform(),"cases":results}
    args.output.write_text(json.dumps(report,indent=2)+"\n")
    print("All 1,900 requests accounted for; overload and normal-load checks passed.")

if __name__=="__main__": main()
