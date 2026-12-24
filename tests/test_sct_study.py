"""The r/SCT study's scripts, on made-up items only."""
import json
import sqlite3
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "studies" / "sct"))

import draw_reading  # noqa: E402
import local_page  # noqa: E402
import reading_page  # noqa: E402
import sct_data  # noqa: E402


@pytest.mark.parametrize(("text", "minor"), [
    ("I'm 16 and this is me", True), ("im 15.", True), ("As a 17 year old", True), ("Me (16F) again", True), ("[M15] hello", True),
    ("I am only 14", True), ("When I was 15 it began", False), ("since 16 years old", False), ("I'm 17 mg into it", False),
    ("I'm 26", False), ("I'm 160 cm", False), ("My son (15M)", True), ("I'm 12 weeks in", False), ("I'm 10 years into this", False),
])
def test_stated_minor_reads_only_a_present_age(text, minor):
    assert bool(sct_data.STATED_MINOR.search(text)) == minor


def items(authors=400, per_author=2):
    levels, periods = sct_data.LEVELS, sct_data.PERIODS
    return [{"post_id": f"p{a}_{n}", "user_id": f"u{a}", "level": levels[a % 4], "period": periods[(a // 4) % 3],
             "text": ("I'm 16. " if a == 0 else "") + "x" * 600} for a in range(authors) for n in range(per_author)]


def test_draw_is_balanced_repeatable_and_one_per_author():
    chosen, minors = draw_reading.draw(items(), seed=1, min_chars=500, batches=2)
    again, _ = draw_reading.draw(items(), seed=1, min_chars=500, batches=2)
    assert chosen == again and len(chosen) == 150 and minors == 1
    assert len({i["user_id"] for i in chosen}) == 150 and "u0" not in {i["user_id"] for i in chosen}
    cells = [sum((i["level"], i["period"]) == c for i in chosen[:100]) for c in {(i["level"], i["period"]) for i in chosen}]
    assert len(cells) == 12 and min(cells) >= 8 and max(cells) <= 9


def test_usable_items_leaves_out_deleted_and_empty(tmp_path):
    db = tmp_path / "t.db"
    with sqlite3.connect(db) as conn:
        conn.executescript((ROOT / "schema.sql").read_text())
        conn.executemany("INSERT INTO users VALUES (?, 't', 0)", [("a",), ("deleted",)])
        conn.executemany("INSERT INTO posts (post_id, parent_id, user_id, title, body_text, post_date, scraped_at) VALUES (?,?,?,?,?,?,0)", [
            ("1", None, "a", "Title", "Body", 1_600_000_000), ("2", "1", "a", None, "[removed]", 1_700_000_000),
            ("3", "1", "deleted", None, "hi", 1_700_000_000), ("4", "1", "a", None, "hello", 1_710_000_000)])
    with sct_data.read_only(db) as conn:
        assert [(i["post_id"], i["text"], i["level"], i["period"]) for i in sct_data.usable_items(conn)] == [
            ("1", "Title\n\nBody", "2-4", "2012-2020"), ("4", "hello", "2-4", "2024-2026")]


@pytest.fixture
def page(tmp_path):
    log = local_page.Log(tmp_path / "log.jsonl")
    made_up = [{"post_id": f"p{n}", "text": f"made-up <b>{n}</b>", "replying_to": ""} for n in range(200)]
    return reading_page.make_app(made_up, log), log, [i["post_id"] for i in made_up]


def test_reading_starts_with_expectations_then_logs_themes(page, tmp_path):
    app, log, _ = page
    assert "Before you read" in app("/", {})[1] and "made-up" not in app("/", {})[1]
    app("/", {"expectations": ["Fog"]})
    assert "made-up &lt;b&gt;0" in app("/", {})[1]  # text is escaped
    app("/", {"post_id": ["p0"], "new": ["Fog: cloudy\nLate"], "note": ["n"]})
    app("/", {"post_id": ["p1"], "theme": ["Fog"], "new": ["fog"], "against": ["Late"]})  # not a second theme
    assert reading_page.themes(log) == {"Fog": "cloudy", "Late": ""}
    assert log.of("read")[1]["themes"] == ["Fog"] and log.of("read")[1]["against"] == ["Late"]
    app("/", {"undo": ["1"]})
    assert 'value="p1"' in app("/", {})[1] and 'value="Fog" checked' in app("/", {})[1]
    app("/themes", {"name": ["Late"], "into": ["Always late\nTime blind"], "reason": ["two things"]})
    app("/themes", {"name": ["Fog"], "into": [""], "reason": [""]})  # no reason: refused
    assert list(reading_page.themes(log)) == ["Fog", "Always late", "Time blind"]
    assert local_page.Log(tmp_path / "log.jsonl").events == log.events


def test_reading_stops_after_two_batches_in_a_row_with_nothing_new(page):
    app, log, order = page
    app("/", {"expectations": ["x"]})
    for n, post_id in enumerate(order[:175]):
        assert not reading_page.finished(order, log), n
        app("/", {"post_id": [post_id], "new": ["Early" if n < 100 else "Late one" if n == 110 else ""]})
    assert reading_page.finished(order, log) and "Done reading" in app("/", {})[1]


def test_page_answers_only_this_computer_and_its_own_forms(monkeypatch):
    seen, servers = [], []

    class Server(local_page.HTTPServer):
        def serve_forever(self):
            servers.append(self)

    monkeypatch.setattr(local_page, "HTTPServer", Server)
    local_page.serve(lambda path, form: (seen.append(form), ("", "<form></form>"))[1], 0, "t")
    server = servers[0]
    threading.Thread(target=lambda: local_page.BaseHTTPRequestHandler and super(Server, server).serve_forever(), daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    try:
        body = urllib.request.urlopen(url).read().decode()
        token = body.split('name="token" value="')[1].split('"')[0]
        for data, headers in ((b"a=1", {}), (f"a=1&token={token}".encode(), {"Host": "evil.example"})):
            with pytest.raises(urllib.error.HTTPError, match="403"):
                urllib.request.urlopen(urllib.request.Request(url, data, headers))
        urllib.request.urlopen(url, f"a=1&token={token}".encode())
        assert [f for f in seen if f] == [{"a": ["1"]}]
    finally:
        server.shutdown()
        server.server_close()
