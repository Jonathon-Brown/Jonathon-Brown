"""Draws the glass tray on the profile page: one steel ball for every public contribution of the past year,
plus the colored balls that visitors dropped in. Runs every day from .github/workflows/update-contribution-tray.yml.

To try it by hand:  GITHUB_TOKEN="$(gh auth token)" python3 update-tray.py
If Python complains about certificates on a Mac, put SSL_CERT_FILE=/etc/ssl/cert.pem in front.

To take someone's name off the page: block them on GitHub, delete their entry from visitor-balls.json, then press
"Run workflow" on the Actions page.
"""
import json, os, random, re, sys, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from math import atan2, degrees, hypot, pi, sqrt
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
OWNER = "Jonathon-Brown"
TITLES = {"Drop a blue ball": "blue", "Drop a green ball": "green", "Drop a violet ball": "violet"}
LETTERS = json.loads((HERE / "letter-shapes.json").read_text())

LEFT, RIGHT, FLOOR = 60, 786, 256           # inside of the tray, in picture units
WIDE, DEEP = RIGHT - LEFT, 104              # DEEP is how high a full heap stands
PIPE, MOUTH = 423, 50                       # the pipe the balls fall out of
BIG = 13                                    # the glowing ball is this big everywhere on the page
MOST = 3800                                 # shortcut: more balls than this are not drawn, raise it if the file may pass 200 KB
LOOP, GRAVITY = 16, 1500


# ---------- numbers and visitors ----------
def fetch_count(token):
    query = "query($who:String!){user(login:$who){contributionsCollection{contributionCalendar{totalContributions}}}}"
    request = urllib.request.Request(
        "https://api.github.com/graphql",
        json.dumps({"query": query, "variables": {"who": OWNER}}).encode(),
        {"Authorization": f"bearer {token}", "Content-Type": "application/json", "User-Agent": "contribution-tray"})
    with urllib.request.urlopen(request, timeout=30) as answer:
        return read_count(json.load(answer))


def read_count(answer):
    if answer.get("errors"):
        raise ValueError(f"GitHub answered with an error: {answer['errors']}")
    count = answer["data"]["user"]["contributionsCollection"]["contributionCalendar"]["totalContributions"]
    if type(count) is not int or count < 0:
        raise ValueError("GitHub sent a count that is not a number")
    return count


def good_login(login):
    return isinstance(login, str) and re.fullmatch(r"[A-Za-z0-9-]{1,39}", login) is not None


def add_ball(visitors, title, login, count):
    """Adds or recolors one visitor's ball. Returns its color, or None when the title or login is not allowed."""
    color = TITLES.get(title)
    if not color or not good_login(login):
        return None
    for v in visitors:
        if v["login"].lower() == login.lower():
            v["color"] = color
            return color
    # its place in the heap: on top today, slowly buried as new balls arrive
    visitors.append({"login": login, "color": color, "place": max(0, count + len(visitors) - 1)})
    return color


def add_waiting(visitors, issues, count):
    """Adds a ball for every open request, oldest first, so a run that failed is repaired by the next one.
    Returns the number and color of each request that got its ball."""
    done = []
    for issue in sorted(issues, key=lambda i: i["number"]):
        color = add_ball(visitors, issue["title"], (issue.get("author") or {}).get("login"), count)
        if color:
            done.append((int(issue["number"]), color))
    return done


# ---------- the heap ----------
def ball_size(total):
    """Balls only change size when the heap outgrows the tray, so it looks the same from day to day."""
    room = 105
    while room < total:
        room *= 1.4
    return min(BIG * .96, sqrt(WIDE * DEEP * .8 / (room * pi)))


class Heap:
    """Balls dropped one by one: each falls, rolls off what it hits, and stops in the first pocket. y points up."""

    def __init__(self):
        self.balls, self.columns = [], {}

    def add(self, x, y, r):
        self.columns.setdefault(int(x // 16), []).append((x, y, r))
        self.balls.append((x, y, r))

    def near(self, x, reach):
        for c in range(int((x - reach) // 16), int((x + reach) // 16) + 1):
            yield from self.columns.get(c, ())

    def fall(self, x, r, below=1e9):
        y, hit = r, None
        for b in self.near(x, r + BIG):
            reach = r + b[2]
            if abs(x - b[0]) < reach:
                top = b[1] + sqrt(reach ** 2 - (x - b[0]) ** 2)
                if y < top <= below + 1e-6:
                    y, hit = top, b
        return y, hit

    def land(self, x, r):
        y, on = self.fall(x, r)
        came_from = None
        for _ in range(400):
            if not on:
                return x, y
            side, reach = 1 if x >= on[0] else -1, r + on[2]
            stops = [(on[1], on[0] + side * reach, None)]                      # rolls right off this ball
            wall = WIDE - r if side > 0 else r
            if side * (wall - on[0]) < reach:
                stops.append((on[1] + sqrt(reach ** 2 - (wall - on[0]) ** 2), wall, "rest"))
            if on[1] < r:
                stops.append((r, on[0] + side * sqrt(reach ** 2 - (r - on[1]) ** 2), "rest"))
            for b in self.near(on[0], reach + r + BIG):
                if b is on or b is came_from:
                    continue
                dx, dy, other = b[0] - on[0], b[1] - on[1], r + b[2]
                d = hypot(dx, dy)
                if d >= reach + other or not d:
                    continue
                along = (reach ** 2 - other ** 2 + d * d) / (2 * d)
                off = sqrt(max(0, reach ** 2 - along ** 2))
                for s in (1, -1):
                    px, py = on[0] + (dx * along - s * dy * off) / d, on[1] + (dy * along + s * dx * off) / d
                    if on[1] < py <= y + 1e-6 and side * (px - x) >= -1e-6:
                        stops.append((py, px, b))
            y, x, what = max(stops, key=lambda s: s[0])
            if what == "rest":
                return x, y
            if what is None:
                came_from = None
                y, on = self.fall(x, r, y)
            elif side * (what[0] - x) > 0:                                     # held from both sides
                return x, y
            else:
                came_from, on = on, what
        return x, y


def build_heap(total, small, colors):
    heap, dice = Heap(), random.Random(26)
    for i in range(total):
        r = small * (.95 + .1 * dice.random())
        tries = [dice.random() for _ in range(3)]
        if colors.get(i) == "newest":
            r, tries = min(BIG, small * 1.9), [.5]
        elif i in colors:
            r = min(BIG, small * 1.3)
        spots = [heap.land(r + t * (WIDE - 2 * r), r) for t in tries]
        # lowest spot wins, with a gentle hill under the pipe
        heap.add(*min(spots, key=lambda p: p[1] + 68 * abs(p[0] / WIDE - .5) ** 1.5), r)
    return heap


def color_of_balls(count, visitors, total):
    """Which ball in the heap has which color."""
    colors = {total - 1: "newest"} if count else {}
    for v in visitors:
        p = min(v["place"], total - 1)
        colors[next(q for q in (*range(p, -1, -1), *range(p + 1, total)) if q not in colors)] = v["color"]
    return colors


# ---------- movement ----------
RISE, DROP = "cubic-bezier(.333,.667,.667,1)", "cubic-bezier(.333,0,.667,.333)"      # exact curves of a thrown ball


def keyframes(name, stops, form):
    out = [f"{t / LOOP * 100:.2f}%{{{form(v)}{f';animation-timing-function:{ease}' if ease else ''}}}" for t, v, ease in stops]
    return f"@keyframes {name}{{{''.join(out)}}}"


def journey(name, heap, ball, leave, drop):
    """One ball is drawn up into the pipe, falls back out, bounces and settles exactly where it was."""
    x, y, r = ball
    pipe_x, inside = PIPE - LEFT, FLOOR - MOUTH + r + 6
    up = .62
    pull = "cubic-bezier(.5,0,.8,.5)"
    across = [(0, 0, None), (leave + .2, 0, pull), (leave + up * .9, pipe_x - x, None)]
    height = [(0, 0, None), (leave, 0, "ease-in-out"), (leave + .16, -1.2, pull), (leave + up, inside - y, None)]
    # where it touches down on the way: under the pipe, then two shorter hops
    touch = [(pipe_x + (x - pipe_x) * k) for k in (0, .68, .93)]
    points = [(tx, heap.fall(tx, r)[0]) for tx in touch] + [(x, y)]
    t = drop
    across.append((t, pipe_x - x, None))
    height.append((t, inside - y, DROP))
    speed = sqrt(2 * GRAVITY * (inside - points[0][1]))
    t += speed / GRAVITY
    for (x0, y0), (x1, y1), keep in zip(points, points[1:], (.36, .4, .3)):
        speed = max(speed * keep, sqrt(max(0, 2 * GRAVITY * (y1 - y0 + 1.5))))
        flight = (speed + sqrt(speed ** 2 - 2 * GRAVITY * (y1 - y0))) / GRAVITY
        across += [(t, x0 - x, None)]
        height += [(t, y0 - y, RISE), (t + speed / GRAVITY, y0 + speed ** 2 / (2 * GRAVITY) - y, DROP)]
        t += flight
    rock = .9 if x >= pipe_x else -.9
    across += [(t, 0, "ease-out"), (t + .12, rock, "ease-in-out"), (t + .34, -rock * .4, "ease-in-out"), (t + .55, 0, None), (LOOP, 0, None)]
    height += [(t, 0, None), (LOOP, 0, None)]
    css = keyframes(name + "x", across, lambda v: f"transform:translate({v:.1f}px,0)")
    css += keyframes(name + "y", height, lambda v: f"transform:translate(0,{-v:.1f}px)")
    css += "".join(f".{name}{a}{{animation:{name}{a} {LOOP}s linear infinite}}" for a in "xy")
    return css, drop + sqrt(2 * (inside - points[0][1]) / GRAVITY)


def pick_movers(heap, colors, newest):
    """Up to three balls near the pipe with nothing resting on them."""
    found = []
    fixed = range(len(heap.balls) - (1 if newest else 0))
    for i in fixed:
        x, y, r = heap.balls[i]
        if abs(x + LEFT - PIPE) > 105 or y + r > FLOOR - MOUTH - 40:
            continue
        if any(b[1] > y + .1 and hypot(b[0] - x, b[1] - y) < r + b[2] + .6 for b in heap.near(x, r + BIG + 1)):
            continue
        found.append(i)
    dice = random.Random(len(heap.balls))
    dice.shuffle(found)
    return found[:3]


# ---------- drawing ----------
def text(words, x, y, size, fill, end=False):
    """Letters drawn as shapes, because pictures on GitHub cannot load fonts."""
    at, parts = 0, []
    for a, b in zip(words, words[1:] + " "):
        if a not in LETTERS["shapes"]:
            continue
        if a != " ":
            parts.append(f'<use href="#c{ord(a)}" x="{at}"/>')
        at += LETTERS["shapes"][a][0] + LETTERS["pairs"].get(a + b, 0)
    k = size / 1000
    return f'<g fill="{fill}" transform="translate({x - at * k if end else x:.1f} {y})scale({k:.4g})">{"".join(parts)}</g>'


def width(words, size):
    return sum(LETTERS["shapes"].get(a, [0])[0] + LETTERS["pairs"].get(a + b, 0) for a, b in zip(words, words[1:] + " ")) * size / 1000


def shorten(words, size, room):
    if width(words, size) <= room:
        return words
    while width(words + "...", size) > room:
        words = words[:-1]
    return words + "..."


def name_list(visitors):
    """The newest visitors, up to three, as many as fit on one line. Never anything but a checked login."""
    names = [shorten("@" + v["login"], 16, 160) for v in reversed(visitors) if good_login(v["login"])][:3]
    while len(names) > 1 and width(", ".join(names), 16) > 345:
        names.pop()
    return names


LOOKS = {
    "night": dict(
        ink="#F2EFE6", soft="#B4BCC6", quiet="#8B949E",
        steel=("#FFFFFF", "#E2EAF2", "#A0AEBD", "#4B5765", "#131920", "#566679", "#BDD0E4"),
        rim="#79BBFF", shade="#05070A", shade_on=.42, sweep_on=.08,
        wall=("#18202A", "#080B0F"),
        shell=("#33383E", "#17191D", "#0B0D10"), tube=("#4E82B4", "#24394E", "#1B2026", "#0C0E11", "#07080A", "#1A1D21"), edge=("#E9F1FA", "#8E9AA8", "#39424D"),
        glass="#BFDCFF", glass_on=.07, floor_on=.75,
        hot=("#FFFEFA", "#FFEBD8", "#FFC79C", "#FF8C4C", "#FF5A1F"), glow="#FF5A1F", glow_on=.8, warm="#FF8A4C"),
    "morning": dict(
        ink="#171813", soft="#4B4A43", quiet="#6B6A62",
        steel=("#FFFFFF", "#F6F6F4", "#C3C5C6", "#74777A", "#2B2D2F", "#808386", "#DCDDDC"),
        rim="#FFFFFF", shade="#2A2B2C", shade_on=.12, sweep_on=0,
        wall=("#FFFFFF", "#DEDCD6"),
        shell=("#4A4B45", "#22231D", "#12130F"), tube=("#1B1C18", "#2A2B26", "#55564F", "#1D1E19", "#0F100C", "#2A2B26"), edge=("#FFFFFF", "#B4B2AA", "#77756D"),
        glass="#FFFFFF", glass_on=.3, floor_on=.4,
        hot=("#FFC2A6", "#FF8250", "#FF5F26", "#F54E12", "#C93A06"), glow="#FF5A1F", glow_on=.55, warm="#FF6A33"),
}
COLORS = {"blue": ("#CFE9FF", "#5FB2FF", "#298AF0", "#1462BC", "#0A3A78"),
          "green": ("#DDFBE9", "#63DBA0", "#22A06B", "#157A51", "#0A5236"),
          "violet": ("#E6DEFF", "#A48CFF", "#7C5CFF", "#5334D2", "#2E1A86")}


def stops(colors, places):
    return "".join(f'<stop offset="{p}" stop-color="{c}"/>' for c, p in zip(colors, places))


def draw(count, visitors, today, mode):
    look = LOOKS[mode]
    night = mode == "night"
    visitors = visitors[-1000:]
    shown = min(count, MOST - len(visitors))
    total = shown + len(visitors)
    small = ball_size(total)
    colors = color_of_balls(shown, visitors, total)
    heap = build_heap(total, small, colors)
    newest = heap.balls[-1] if shown else None

    movers = pick_movers(heap, colors, newest)
    resting = Heap()
    for i, b in enumerate(heap.balls):
        if i not in movers and not (newest and i == total - 1):
            resting.add(*b)

    def place(i):
        x, y, r = heap.balls[i]
        kind = colors.get(i, "s")[0]
        if kind == "s":
            kind += str(min(2, int((r / small - .95) * 30)))
        return f'<use href="#{kind}" x="{x + LEFT:.1f}" y="{FLOOR - y:.1f}"/>'

    still = "".join(place(i) for i in range(total) if i not in movers and not (newest and i == total - 1))

    css = moving = shadows = ""
    for k, i in enumerate(movers):
        more, _ = journey("m" + str(k), resting, heap.balls[i], 4.95 + .22 * k, (7.1, 7.55, 8.7)[k])
        css += more
        x, y, r = heap.balls[i]
        moving += f'<g class="m{k}x"><g class="m{k}y">{place(i)}</g></g>'
        shadows += f'<g class="m{k}x"><g class="m{k}y"><circle cx="{x + LEFT:.1f}" cy="{FLOOR - y:.1f}" r="{r + 8:.1f}" fill="url(#shadow)"/></g></g>'

    lit = hot = halo = glint = ""
    if newest:
        nx, ny = newest[0] + LEFT, FLOOR - newest[1]
        more, landed = journey("n", resting, newest, 4.5, 10.1)
        css += more
        away = [(0, 1, None), (4.6, 1, "ease-in"), (5.0, 0, None), (landed - .28, 0, "ease-in"), (landed, 1, "ease-out"), (LOOP, 1, None)]
        css += keyframes("lit", away, lambda v: f"opacity:{v}") + f".lit{{animation:lit {LOOP}s linear infinite}}"
        hint = [(0, 0, None), (4.9, 0, "ease-in"), (5.1, 1, "ease-out"), (5.7, 0, None), (9.2, 0, "ease-in"), (10.1, 1, "ease-out"), (10.7, 0, None), (LOOP, 0, None)]
        css += keyframes("hint", hint, lambda v: f"opacity:{v}") + f".hint{{animation:hint {LOOP}s linear infinite}}"
        css += "@keyframes breathe{from{opacity:.72}to{opacity:1}}.breathe{animation:breathe 2s ease-in-out infinite alternate}"
        # every ball near the glow catches it on the side that faces it
        for x, y, r in resting.balls:
            dx, dy = nx - x - LEFT, ny - FLOOR + y
            d = hypot(dx, dy)
            strength = 1 / (1 + (max(0, d - newest[2] - r) / 26) ** 2)
            if strength > (.06 if small > 5 else .3):
                lit += (f'<use href="#w" transform="translate({x + LEFT:.1f} {FLOOR - y:.1f})rotate({degrees(atan2(dy, dx)):.0f})scale({r / 10:.3f})" '
                        f'opacity="{min(1, strength * 1.15):.2f}"/>')
        glint = (f'<radialGradient id="glint" gradientUnits="userSpaceOnUse" cx="{nx:.1f}" cy="{ny:.1f}" r="230"><stop stop-color="{look["warm"]}"/><stop offset="1" stop-color="{look["warm"]}" stop-opacity="0"/></radialGradient>'
                 '<g class="lit" fill="url(#glint)"><rect x="60" y="119.5" width="726" height="2.6" opacity=".6"/><rect x="42" y="129" width="762" height="4" rx="2"/><rect x="44" y="255" width="758" height="2.6" rx="1.3"/><rect x="42" y="257" width="762" height="12" opacity=".28"/></g>')
        flame = [(0, 1, None), (4.94, 1, "ease-in"), (5.1, 0, None), (10.16, 0, "ease-out"), (10.36, 1, None), (LOOP, 1, None)]
        css += keyframes("flame", flame, lambda v: f"opacity:{v}") + f".flame{{animation:flame {LOOP}s linear infinite}}"
        path = '<g class="nx"><g class="ny"><g transform="translate({:.1f} {:.1f})">{}</g></g></g>'
        halo = path.format(nx, ny, f'<g class="flame"><circle class="breathe" r="{newest[2] * 5.4:.1f}" fill="url(#halo)"/></g>')
        hot = path.format(nx, ny, f'<use href="#o" transform="scale({newest[2] / 10:.3f})"/>')

    shine = '<ellipse cx="-2.9" cy="-5" rx="3.7" ry="2.1" transform="rotate(-24 -2.9 -5)" fill="url(#shine)"/>'
    balls = f'<g id="s"><circle r="10" fill="url(#steel)"/>{shine}</g>'
    balls += "".join(f'<g id="s{k}"><use href="#s" transform="scale({small * (.967 + .033 * k) / 10:.3f})"/></g>' for k in range(3))
    for name, tones in COLORS.items():
        balls += f'<radialGradient id="g{name[0]}" cx=".42" cy=".34" r=".74" fx=".34" fy=".22">{stops(tones, (0, .2, .5, .8, 1))}</radialGradient>'
        balls += f'<radialGradient id="l{name[0]}"><stop offset=".4" stop-color="{tones[1]}" stop-opacity=".6"/><stop offset="1" stop-color="{tones[1]}" stop-opacity="0"/></radialGradient>'
        balls += f'<g id="{name[0]}"><g transform="scale({min(BIG, small * 1.3) / 10:.3f})"><circle r="19" fill="url(#l{name[0]})"/><circle r="10" fill="url(#g{name[0]})"/>{shine}</g></g>'

    big = f"{count:,}"
    first, second = f"public contribution{'s' * (count != 1)}", "in the past year"
    updated = f"Updated {today.day} {today:%B} {today.year}"
    names = name_list(visitors)
    invite = f"Newest visitors: {', '.join(names)}" if names else "Be the first to drop a ball in"
    wide = (text(big, 40, 80 if count < 1000 else 74, 88, look["ink"]) + text(f"{first} {second}", 43, 107, 16, look["soft"])
            + text(updated, 803, 107, 16, look["quiet"], True)
            + (text("Newest visitors:", 803, 55, 16, look["soft"], True) + text(", ".join(names), 803, 81, 16, look["ink"], True) if names
               else text(invite, 803, 81, 16, look["ink"], True)))
    phone = (text(big, 40, 102 if count < 1000 else 95, min(130, 340 / width(big, 1)), look["ink"]) + text(first, 462, 34, 31, look["ink"]) + text(second, 462, 68, 31, look["ink"])
             + text(shorten("Newest: " + names[0], 31, 360) if names else "Drop the first ball in", 462, 102, 31, look["soft"]))
    used = sorted(set(re.findall(r'href="#c(\d+)"', wide + phone)))
    shapes = "".join(f'<path id="c{c}" d="{LETTERS["shapes"][chr(int(c))][1]}"/>' for c in used)
    spoken = escape(f"{big} {first} {second}. {invite}. {updated}.")

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 846 320" width="846" height="320" role="img" aria-labelledby="t"><title id="t">{spoken}</title>
<style>{css}.phone{{display:none}}@media (max-width:560px){{.wide{{display:none}}.phone{{display:inline}}}}@media (prefers-reduced-motion:reduce){{*{{animation:none!important}}}}.hint{{opacity:0}}</style>
<defs>
<radialGradient id="steel" cx=".42" cy=".32" r=".8" fx=".35" fy=".2">{stops(look["steel"], (0, .2, .42, .61, .78, .9, 1))}</radialGradient>
<radialGradient id="shine"><stop stop-color="#fff" stop-opacity=".98"/><stop offset=".45" stop-color="#fff" stop-opacity=".75"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></radialGradient>
<radialGradient id="hot" cx=".46" cy=".42" r=".62" fx=".4" fy=".34">{stops(look["hot"], (0, .3, .62, .86, 1))}</radialGradient>
<radialGradient id="halo"><stop stop-color="{look["glow"]}" stop-opacity="{look["glow_on"]}"/><stop offset=".2" stop-color="{look["glow"]}" stop-opacity="{look["glow_on"] * .62}"/><stop offset=".5" stop-color="{look["glow"]}" stop-opacity="{look["glow_on"] * .2}"/><stop offset="1" stop-color="{look["glow"]}" stop-opacity="0"/></radialGradient>
<linearGradient id="warm" x1="0" x2="1"><stop offset=".45" stop-color="{look["warm"]}" stop-opacity="0"/><stop offset="1" stop-color="{look["warm"]}"/></linearGradient>
<linearGradient id="wall" x2="0" y2="1">{stops(look["wall"], (0, 1))}</linearGradient>
<linearGradient id="shell" x2="0" y2="1">{stops(look["shell"], (0, .3, 1))}</linearGradient>
<linearGradient id="edge" x2="0" y2="1">{stops(look["edge"], (0, .45, 1))}</linearGradient>
<linearGradient id="ring">{stops((look["edge"][1], look["edge"][0], look["edge"][1], look["edge"][2], look["edge"][1]), (0, .2, .5, .8, 1))}</linearGradient>
<linearGradient id="side">{stops(look["edge"], (0, .5, 1))}</linearGradient>
<linearGradient id="tube">{stops(look["tube"], (0, .05, .2, .42, .8, 1))}</linearGradient>
<linearGradient id="deep" x2="0" y2="1"><stop offset=".35" stop-color="{look["shade"]}" stop-opacity="0"/><stop offset="1" stop-color="{look["shade"]}" stop-opacity="{look["shade_on"]}"/></linearGradient>
<linearGradient id="sweep"><stop stop-color="{look["rim"]}" stop-opacity="{look["sweep_on"]}"/><stop offset=".4" stop-color="{look["rim"]}" stop-opacity="0"/><stop offset=".6" stop-color="{look["shade"]}" stop-opacity="0"/><stop offset="1" stop-color="{look["shade"]}" stop-opacity="{look["shade_on"] * .8}"/></linearGradient>
<linearGradient id="glass" x2="0" y2="1"><stop stop-color="{look["glass"]}" stop-opacity="{look["glass_on"]}"/><stop offset=".5" stop-color="{look["glass"]}" stop-opacity="{look["glass_on"] * .2}"/><stop offset="1" stop-color="{look["glass"]}" stop-opacity="{look["glass_on"] * .5}"/></linearGradient>
<linearGradient id="fade" x2="0" y2="1"><stop stop-color="#fff"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>
<linearGradient id="appear" gradientUnits="userSpaceOnUse" y1="0" y2="30" x2="0"><stop stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#fff"/></linearGradient>
<mask id="mirror" maskUnits="userSpaceOnUse" x="0" y="271" width="846" height="49"><rect y="271" width="846" height="49" fill="url(#fade)"/></mask>
<mask id="top" maskUnits="userSpaceOnUse" x="390" y="0" width="66" height="70"><rect x="390" width="66" height="70" fill="url(#appear)"/></mask>
<radialGradient id="shadow"><stop offset=".3" stop-color="{look["shade"]}" stop-opacity=".3"/><stop offset=".62" stop-color="{look["shade"]}" stop-opacity=".14"/><stop offset="1" stop-color="{look["shade"]}" stop-opacity="0"/></radialGradient>
<clipPath id="inside"><rect x="60" y="121" width="726" height="135"/></clipPath>
<clipPath id="out"><rect y="{MOUTH}" width="846" height="270"/></clipPath>
<filter id="soft" x="-5%" y="-20%" width="110%" height="140%"><feGaussianBlur stdDeviation="3"/></filter>
<filter id="behind" x="-5%" y="-20%" width="110%" height="140%"><feGaussianBlur in="SourceAlpha" stdDeviation="4"/></filter>
<g id="o"><circle r="10" fill="url(#hot)"/><ellipse cx="-2.9" cy="-5" rx="3.4" ry="1.9" transform="rotate(-24 -2.9 -5)" fill="url(#shine)"/></g>
<path id="w" d="M0 -9.6A9.6 9.6 0 0 1 0 9.6A12.4 12.4 0 0 0 0 -9.6" fill="url(#warm)"/>
{balls}{shapes}
</defs>
<g mask="url(#mirror)" opacity="{look["floor_on"]}"><g filter="url(#soft)" transform="matrix(1 0 0 -1 0 542)"><rect x="42" y="256" width="762" height="14" fill="url(#shell)"/><use href="#heap"/>{f'<g class="lit"><ellipse cx="{nx:.1f}" cy="240" rx="150" ry="46" fill="url(#halo)"/></g>' if newest else ""}</g></g>
<path d="M60 121H786V260H60Z" fill="url(#wall)"/>
<path d="M46 131L60 121V260H46ZM800 131L786 121V260H800Z" fill="url(#shell)"/>
<rect x="60" y="119.5" width="726" height="2.6" fill="url(#edge)" opacity=".6"/>
<use href="#heap" filter="url(#behind)" opacity=".7"/>
<g clip-path="url(#inside)">{shadows}</g>
<g id="heap">{still}</g><g clip-path="url(#out)">{moving}</g>
<path d="M60 121H786V256H60Z" fill="url(#deep)"/><path d="M60 121H786V256H60Z" fill="url(#sweep)"/>
<g class="lit">{lit}</g>
{halo}<g clip-path="url(#out)">{hot}</g>
<path d="M46 132H800V258H46Z" fill="url(#glass)"/>
<path d="M120 134H250L196 256H66ZM268 134H292L238 256H214Z" fill="{look["glass"]}" opacity="{look["glass_on"] * .5}"/>
<rect x="43" y="255" width="760" height="16" rx="2" fill="url(#shell)"/>
<g fill="url(#edge)"><rect x="42" y="129" width="762" height="5" rx="2.5"/><rect x="44" y="255" width="758" height="2.6" rx="1.3"/><rect x="44" y="269" width="758" height="2.4" rx="1.2" opacity=".75"/></g>
<g fill="url(#side)"><rect x="42" y="129" width="6" height="143" rx="3"/><rect x="798" y="129" width="6" height="143" rx="3"/></g>
{glint}<g mask="url(#top)"><path d="M403 0V{MOUTH}A20 3.4 0 0 0 443 {MOUTH}V0Z" fill="url(#tube)"/><path d="M402.4 25A20.6 3.4 0 0 0 443.6 25" fill="none" stroke="url(#ring)" stroke-width="2.8" stroke-linecap="round"/></g>
<g class="hint"><ellipse cx="423" cy="{MOUTH + 3}" rx="34" ry="22" fill="url(#halo)"/></g>
<path d="M402.4 {MOUTH}A20.6 3.6 0 0 0 443.6 {MOUTH}" fill="none" stroke="url(#ring)" stroke-width="3.2" stroke-linecap="round"/>
<g class="wide">{wide}</g><g class="phone">{phone}</g>
</svg>'''


# ---------- saving ----------
def save(files):
    """Writes every file next to the old one first, checks it, and only then swaps them all in."""
    ready = []
    for path, content in files.items():
        if path.suffix == ".svg":
            ET.fromstring(content)
            if content.count("<use") < 20 or len(content.encode()) > 200_000:
                raise ValueError(f"{path.name} looks blank or is too big")
        new = path.with_name(path.name + ".new")
        new.write_text(content)
        ready.append((new, path))
    for new, path in ready:
        os.replace(new, path)


def main():
    """update-tray.py [requests.json]: the open issues, as listed by the workflow. Those that got a ball go to requests.json.done"""
    visitors = json.loads((HERE / "visitor-balls.json").read_text())
    count = fetch_count(os.environ["GITHUB_TOKEN"])
    done = add_waiting(visitors, json.loads(Path(sys.argv[1]).read_text()), count) if len(sys.argv) > 1 else []
    today = datetime.now(timezone.utc)
    save({HERE / "pictures" / f"tray-{mode}.svg": draw(count, visitors, today, mode) for mode in LOOKS}
         | {HERE / "visitor-balls.json": json.dumps(visitors, indent=1) + "\n"})
    if len(sys.argv) > 1:
        Path(sys.argv[1] + ".done").write_text("".join(f"{number} {color}\n" for number, color in done))
    print(count, "contributions,", len(visitors), "visitor balls")


if __name__ == "__main__":
    main()
