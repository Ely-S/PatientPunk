"""Joining r/SCT's archive files. Made-up data, no API calls."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "studies" / "sct"))

import join_archive  # noqa: E402


@pytest.mark.skipif(shutil.which("zstd") is None, reason="needs the zstd command")
def test_join_keeps_only_top_level_sct_lines_and_never_overwrites(monkeypatch, tmp_path):
    def archive(path, *rows):
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["zstd", "-q", "-o", str(path)], input="\n".join(map(json.dumps, rows)).encode(), check=True)

    for kind in ("submissions", "comments"):
        archive(tmp_path / "h" / f"SCT_{kind}.zst", {"id": "a", "subreddit": "SCT"})
        archive(tmp_path / "m" / "2026-01" / f"{kind}.jsonl.zst", {"id": "b", "subreddit": "SCT"},
                {"id": "x", "subreddit": "ADHD", "crosspost_parent_list": [{"subreddit": "SCT"}]})
    monkeypatch.setattr(sys, "argv", ["join", "--history", str(tmp_path / "h"), "--monthly", str(tmp_path / "m"),
                                      "--out-dir", str(tmp_path), "--stem", "s"])
    join_archive.main()
    for kind in ("submissions", "comments"):
        assert [json.loads(line)["id"] for line in (tmp_path / f"s_{kind}.ndjson").read_text().splitlines()] == ["a", "b"]
    with pytest.raises(FileExistsError):
        join_archive.main()
