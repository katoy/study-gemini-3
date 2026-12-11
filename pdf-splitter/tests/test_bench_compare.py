import json
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent / "bench"))

import compare


def test_chapter_metrics_require_sample_specific_ground_truth(tmp_path):
    samples = tmp_path / "samples"
    engine = tmp_path / "engine"
    samples.mkdir()
    engine.mkdir()
    (samples / "p1.gt.txt").write_text("第1章", encoding="utf-8")
    (engine / "p1.txt").write_text("第1章\n本文", encoding="utf-8")
    (engine / "timings.json").write_text(json.dumps({"p1": 1.0}), encoding="utf-8")

    unknown = compare.evaluate(engine, samples, None)
    assert unknown["chapters"] == "-"
    assert unknown["false_chapters"] == "-"

    known = compare.evaluate(engine, samples, {"p1"})
    assert known["chapters"] == "1/1"
    assert known["false_chapters"] == "0"
