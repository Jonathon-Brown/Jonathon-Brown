"""Checks update-tray.py without touching the internet or any file:  python3 test-tray.py"""
import importlib.util, re
import xml.etree.ElementTree as ET
from datetime import date
from math import hypot
from pathlib import Path

spec = importlib.util.spec_from_file_location("tray", Path(__file__).resolve().parent / "update-tray.py")
tray = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tray)
DAY = date(2026, 12, 22)


def fails(call):
    try:
        call()
    except Exception:
        return True


# counting
answer = lambda n: {"data": {"user": {"contributionsCollection": {"contributionCalendar": {"totalContributions": n}}}}}
assert tray.read_count(answer(312)) == 312
assert all(fails(lambda: tray.read_count(bad)) for bad in (answer(None), answer("312"), answer(-1), {"data": {"user": None}}, {"errors": ["no"], **answer(3)}))

# only the three exact titles and real logins get a ball, and everyone has one ball
guests = []
for title in ("drop a blue ball", "Drop a blue ball ", "Drop a red ball", "Drop a blue ball\n", "", None, "$(whoami)"):
    assert tray.add_ball(guests, title, "mona", 312) is None
for login in ("<script>", "a b", "a" * 40, "mona\n", "", None, "dependabot[bot]", '"; rm -rf'):
    assert tray.add_ball(guests, "Drop a blue ball", login, 312) is None
assert guests == []
assert tray.add_ball(guests, "Drop a blue ball", "mona", 312) == "blue"
assert tray.add_ball(guests, "Drop a green ball", "Mona", 312) == "green"
assert tray.add_ball(guests, "Drop a violet ball", "hubot", 312) == "violet"
assert [(g["login"], g["color"]) for g in guests] == [("mona", "green"), ("hubot", "violet")]

# every open request gets its ball, oldest first, and anything else in the list is left alone
waiting = [{"number": 9, "title": "Drop a violet ball", "author": {"login": "mona"}}, {"number": 4, "title": "Drop a blue ball", "author": {"login": "mona"}},
           {"number": 5, "title": "Hello", "author": {"login": "hubot"}}, {"number": 6, "title": "Drop a green ball", "author": {"login": "app/robot"}},
           {"number": 7, "title": "Drop a green ball", "author": None}, {"number": 8, "title": "Drop a green ball", "author": {"login": "hubot"}}]
people = []
assert tray.add_waiting(people, waiting, 312) == [(4, "blue"), (8, "green"), (9, "violet")]
assert [(p["login"], p["color"]) for p in people] == [("mona", "violet"), ("hubot", "green")]
assert tray.add_waiting(people, [], 312) == []

crowd = [{"login": f"visitor-{n}", "color": "blue", "place": 300 + n} for n in range(1200)]

# the pictures: one ball per contribution, valid, small, and nothing from outside gets through as code
for count in (0, 1, 312, 3000, 3790, 9999):
    for people in ([], guests, crowd[:10], crowd[:100], crowd):
        for mode in tray.LOOKS:
            svg = tray.draw(count, people, DAY, mode)
            ET.fromstring(svg)
            drawn = min(len(people), 1000)
            total = min(count, tray.MOST - drawn) + drawn
            assert len(re.findall(r'<use href="#(?:s\d|[bgvo])"', svg)) == total, (count, len(people))
            assert len(svg.encode()) < 200_000, (count, len(svg))
            assert "prefers-reduced-motion" in svg and "max-width" in svg and "Updated 22 December 2026" in svg
            assert not re.search(r"<script|<image|@import|https?://(?!www\.w3\.org/2000/svg)", svg)
nasty = tray.draw(5, [{"login": '<script>alert("x")</script>', "color": "blue", "place": 2}], DAY, "night")
assert "alert" not in nasty and "<script" not in nasty
assert "1 public contribution in" in tray.draw(1, [], DAY, "night") and "3,000 public" in tray.draw(3000, [], DAY, "night")

# the heap: nothing overlaps or leaves the tray, and tomorrow's heap is today's plus one
for total in (1, 40, 312, 1200):
    small = tray.ball_size(total)
    colors = tray.color_of_balls(total, [], total)
    today, tomorrow = tray.build_heap(total, small, colors).balls, tray.build_heap(total + 1, small, tray.color_of_balls(total + 1, [], total + 1)).balls
    assert today[:-1] == tomorrow[:total - 1]
    for i, (x, y, r) in enumerate(today):
        assert r - .01 <= x <= tray.WIDE - r + .01 and r - .01 <= y < tray.FLOOR - tray.MOUTH
        assert all(hypot(x - a, y - b) > r + c - .01 for a, b, c in today[:i]), (total, i)

print("All good.")
