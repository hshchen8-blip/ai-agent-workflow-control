"""Checks that the static page works from any path and shows the current code."""
import json
from pathlib import Path
import re
from textwrap import dedent

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "docs"


def test_site_uses_relative_paths_that_exist():
    html = (SITE / "index.html").read_text(encoding="utf-8")
    script = (SITE / "app.js").read_text(encoding="utf-8")
    paths = re.findall(r'(?:src|href)="([^"#$][^"$]*)"', html + script) + re.findall(r'fetch\("([^"]+)"', script)
    local = [path for path in paths if not path.startswith(("https:", "data:"))]
    assert len(local) == 5
    for path in local:
        assert not path.startswith("/") and (SITE / path).is_file(), path


def test_code_sample_matches_the_runner():
    lines = (ROOT / "skills/produce-episode/scripts/run_episode.py").read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if "for gate, g in" in line)
    end = next(i for i in range(start, len(lines)) if lines[i].strip() == "return notes")
    sample = (SITE / "data/gate_code.txt").read_text(encoding="utf-8")
    assert sample == dedent("\n".join(lines[start:end])) + "\n"


def test_figures_match_the_pipeline():
    figures = json.loads((SITE / "data/episode.json").read_text(encoding="utf-8"))
    pipeline = json.loads((ROOT / "skills/produce-episode/pipeline/episode_pipeline_v1.json").read_text(encoding="utf-8"))
    assert figures["gates"] == len(pipeline["gates"])
