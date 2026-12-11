"""Writes the replay site: seven static pages and the data they read. Synthetic data. Not for clinical use.

The site needs no server, no keys and no network beyond the page files themselves: every figure is in
``data.js`` and ``traces.js``, both made from one replay bundle (docs/bundle-format.md).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from handover.site.data import build_data, build_traces, second_read_summary

PAGES = Path(__file__).with_name("pages")
NOTE = "Synthetic data. Not for clinical use."


def _js(name: str, value, run_id: str) -> str:
    return (f"// Made by `handover site` from run {run_id}. {NOTE}\n"
            f"window.{name} = " + json.dumps(value, ensure_ascii=False, separators=(",", ":")) + ";\n")


def build_site(bundle: dict, out_dir: Path, repeats: list[dict] | tuple = (), cloud: list[dict] | tuple = (),
               second_read: dict | None = None) -> Path:
    """Build the site for one bundle into ``out_dir`` (page files there are replaced) and return ``out_dir``.

    ``repeats`` holds the ``scores.json`` of other runs of the same comparison; the results page lists them.
    ``cloud`` holds the ``cloud.json`` of Meko Cloud showcase runs, in the order given; the Meko Cloud page
    shows them and says so when there is none. ``second_read`` is a second reading of the judged flags
    (``recorded/judge-second-read.json``); the results page gives its counts beside the limits."""
    data = build_data(bundle, repeats)
    data["cloud"] = [dict(c) for c in cloud]
    data["second_read"] = second_read_summary(second_read) if second_read else None
    traces = build_traces(bundle, data)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(PAGES, out_dir, dirs_exist_ok=True)
    (out_dir / "data.js").write_text(_js("WARD", data, data["run"]), encoding="utf-8")
    (out_dir / "traces.js").write_text(_js("TRACES", traces, data["run"]), encoding="utf-8")
    return out_dir
