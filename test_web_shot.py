"""bin/web-shot: action parsing, plus a real run when a Chromium is cached."""

import http.server
import importlib.machinery
import importlib.util
import json
import os
import re
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent / "bin" / "web-shot"
loader = importlib.machinery.SourceFileLoader("web_shot", str(SCRIPT))
spec = importlib.util.spec_from_loader("web_shot", loader)
web_shot = importlib.util.module_from_spec(spec)
loader.exec_module(web_shot)

# The tests that drive a real Chromium skip on a machine with none in Playwright's cache
needs_chromium = pytest.mark.skipif(
    not web_shot.cached_chromium(), reason="no Chromium in Playwright's cache"
)


def fake_browser(path: Path) -> Path:
    path.parent.mkdir(parents=True)
    path.write_text("")
    return path


def test_the_newest_cached_chromium_is_found_in_linuxs_layout(monkeypatch, tmp_path):
    cache = tmp_path / ".cache" / "ms-playwright"
    fake_browser(cache / "chromium-999" / "chrome-linux" / "chrome")
    newest = fake_browser(cache / "chromium-1248" / "chrome-linux64" / "chrome")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert web_shot.cached_chromium() == newest


def test_the_newest_cached_chromium_is_found_in_macoss_layout(monkeypatch, tmp_path):
    """As `playwright install chromium` left it on GitHub's macos-latest."""
    cache = tmp_path / "Library" / "Caches" / "ms-playwright"
    app = "Google Chrome for Testing"
    fake_browser(
        cache
        / "chromium-999"
        / "chrome-mac"
        / "Chromium.app"
        / "Contents"
        / "MacOS"
        / "Chromium"
    )
    newest = fake_browser(
        cache
        / "chromium-1248"
        / "chrome-mac-arm64"
        / f"{app}.app"
        / "Contents"
        / "MacOS"
        / app
    )
    monkeypatch.setenv("HOME", str(tmp_path))
    assert web_shot.cached_chromium() == newest


def test_no_cached_chromium_is_none(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert web_shot.cached_chromium() is None


class Request:
    def __init__(self, resource_type="fetch"):
        self.resource_type = resource_type


class Feed:
    """A stand-in for a tab: a feed whose scroll handler fetches the next page, `pages` times, each fetch
    starting `delay_ms` after the scroll and taking `fetch_ms`. Its clock moves only in wait_for_timeout;
    with `polls` set, a request is always in flight."""

    def __init__(self, pages=0, fetch_ms=200, delay_ms=0, polls=False):
        self.now, self.height, self.left = 0, 1000, pages
        self.fetch_ms, self.delay_ms = fetch_ms, delay_ms
        self.network = web_shot.Network(clock=lambda: self.now / 1000)
        self.fetch = None  # (request, when it ends)
        self.starts = None  # when a scroll's delayed fetch starts
        if polls:
            self.network.started(Request())

    def evaluate(self, js):
        if js.startswith("window.scrollTo"):
            if self.left and self.fetch is None and self.starts is None:
                self.starts = self.now + self.delay_ms
                self.start_due()
            return None
        return self.height

    def start_due(self):
        if self.starts is not None and self.now >= self.starts:
            self.starts, self.fetch = None, (Request(), self.now + self.fetch_ms)
            self.network.started(self.fetch[0])

    def wait_for_timeout(self, ms):
        self.now += ms
        self.start_due()
        if self.fetch and self.now >= self.fetch[1]:
            self.network.ended(self.fetch[0])
            self.fetch, self.left, self.height = None, self.left - 1, self.height + 400


def test_scroll_all_ends_within_three_seconds_on_a_page_that_is_done():
    feed = Feed()
    web_shot.scroll_all(feed, feed.network)
    assert feed.now <= 3000


def test_scroll_all_waits_out_a_fetch_slower_than_its_quiet_window():
    feed = Feed(pages=2, fetch_ms=5000)
    web_shot.scroll_all(feed, feed.network)
    assert feed.left == 0


def test_scroll_all_waits_for_a_loader_that_starts_its_fetch_late():
    """A debounced or throttled scroll handler fetches the next page a while after the scroll."""
    feed = Feed(pages=2, delay_ms=1500)
    web_shot.scroll_all(feed, feed.network)
    assert feed.left == 0


def test_an_open_event_stream_does_not_hold_up_scroll_all():
    feed = Feed()
    feed.network.started(Request("eventsource"))
    web_shot.scroll_all(feed, feed.network)
    assert feed.now <= 3000


def test_scroll_all_ends_on_a_page_that_never_stops_polling():
    feed = Feed(polls=True)
    web_shot.scroll_all(feed, feed.network)
    assert feed.now <= 7000


def test_parses_actions():
    assert web_shot.parse_action(
        "click #legend button[data-series=human]"
    ) == web_shot.Action("click", ("#legend button[data-series=human]",))
    assert web_shot.parse_action("shot chart #trajectory .card").args == (
        "chart",
        "#trajectory .card",
    )
    assert web_shot.parse_action("shot whole").args == ("whole",)
    assert web_shot.parse_action("  wait 500 ").args == ("500",)
    assert web_shot.parse_action("eval document.body.remove()").args == (
        "document.body.remove()",
    )
    assert web_shot.parse_action("text").args == ()
    assert web_shot.parse_action("text main .form").args == ("main .form",)
    assert web_shot.parse_action("links apply|airtable").args == ("apply|airtable",)
    assert web_shot.parse_action("scroll-all").args == ()


@pytest.mark.parametrize(
    "bad", ["jump #x", "click", "wait", "wait soon", "shot", "eval", "scroll-all now"]
)
def test_rejects_bad_actions(bad):
    with pytest.raises(web_shot.UsageError):
        web_shot.parse_action(bad)


def test_a_wrong_count_of_arguments_shows_the_actions_form():
    with pytest.raises(web_shot.UsageError, match=re.escape("shot NAME [SELECTOR]")):
        web_shot.parse_action("shot")


def test_an_unknown_action_shows_every_actions_form():
    with pytest.raises(web_shot.UsageError) as raised:
        web_shot.parse_action("shot:full")
    for form in ("click SELECTOR", "wait MS", "shot NAME [SELECTOR]", "scroll-all"):
        assert form in str(raised.value)


def test_the_first_lines_of_help_list_the_actions(capsys):
    with pytest.raises(SystemExit):
        web_shot.main(["-h"])
    head = "\n".join(capsys.readouterr().out.splitlines()[:25])
    assert "shot NAME [SELECTOR]" in head and "scroll-all" in head


def test_a_local_path_becomes_a_file_url(tmp_path):
    page = tmp_path / "p.html"
    page.write_text("<p>")
    assert web_shot.page_url(str(page)) == page.resolve().as_uri()
    assert web_shot.page_url("https://example.com/a") == "https://example.com/a"


@needs_chromium
def test_clicks_shoots_and_reports_page_errors(tmp_path):
    page = tmp_path / "p.html"
    page.write_text(
        "<button id=\"b\" onclick=\"document.getElementById('t').textContent='on'\">x</button>"
        '<p id="t">off</p><script>setTimeout(() => { throw new Error("boom") }, 0)</script>'
    )
    run = subprocess.run(
        [
            str(SCRIPT),
            "--out",
            str(tmp_path / "out"),
            "--do",
            "click #b",
            "--do",
            "wait 50",
            "--do",
            "shot text #t",
            str(page),
        ],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert run.returncode == 3, run.stderr
    assert "boom" in run.stderr
    assert "no doctype in p.html" in run.stderr  # a path, as well as a file:// URL
    shots = run.stdout.split()
    assert [Path(s).name for s in shots] == ["text.png", "final.png"]
    assert all(Path(s).stat().st_size > 0 for s in shots)


def cli(*args):
    return subprocess.run(
        [str(SCRIPT), *map(str, args)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


@needs_chromium
def test_eval_prints_its_value_as_json_where_it_runs(tmp_path):
    """A doctype after a comment still counts, so this page loads as it is. A value JSON can't hold
    still prints as JSON, and a script that navigates leaves no value."""
    page = tmp_path / "p.html"
    page.write_text(
        "<!-- a mockup -->\n<!DOCTYPE html><meta charset=utf-8><title>Tëst</title><p id=t>hello</p>",
        encoding="utf-8",
    )
    run = cli(
        "--out",
        tmp_path / "out",
        "--do",
        "eval document.title",
        "--do",
        "text #t",
        "--do",
        "eval [1, {a: null}, document.compatMode]",
        "--do",
        "eval console.log('ignored')",
        "--do",
        "eval Promise.resolve(2)",
        "--do",
        "eval (() => { const a = {n: NaN, low: -Infinity}; a.self = a; return a })()",
        "--do",
        "eval location.reload()",
        "--do",
        "text #t",
        page,
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout.splitlines() == [
        '"Tëst"',
        "hello",
        '[1, {"a": null}, "CSS1Compat"]',
        "undefined",
        "2",
        '{"n": "NaN", "low": "-Infinity", "self": "[Circular]"}',
        "undefined",
        "hello",
        str(tmp_path / "out" / "final.png"),
    ]
    assert run.stderr == ""


@needs_chromium
@pytest.mark.parametrize(
    "flags, look",
    [
        ([], ["rgb(255, 255, 255)", "2s"]),
        (["--color-scheme", "light"], ["rgb(255, 255, 255)", "2s"]),
        (["--color-scheme", "dark", "--reduced-motion"], ["rgb(0, 0, 0)", "0s"]),
    ],
)
def test_the_page_sees_the_color_scheme_and_motion_asked_for(tmp_path, flags, look):
    """A page's prefers-color-scheme and prefers-reduced-motion media queries match the flags; without
    them, light and full motion, as before."""
    page = tmp_path / "p.html"
    page.write_text(
        "<!doctype html><style>"
        "body { background: rgb(1, 2, 3); transition: color 2s }"
        "@media (prefers-color-scheme: light) { body { background: rgb(255, 255, 255) } }"
        "@media (prefers-color-scheme: dark) { body { background: rgb(0, 0, 0) } }"
        "@media (prefers-reduced-motion: reduce) { body { transition-duration: 0s } }"
        "</style><p>hi</p>"
    )
    run = cli(
        "--out",
        tmp_path / "out",
        *flags,
        "--do",
        "eval (s => [s.backgroundColor, s.transitionDuration])(getComputedStyle(document.body))",
        page,
    )
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout.splitlines()[0]) == look


@needs_chromium
def test_variants_runs_the_actions_at_desktop_and_phone_widths_light_and_dark(
    tmp_path,
):
    """Each variant sees its own viewport and scheme, names its shots after itself and
    reports its own errors: here only the dark phone's page throws."""
    page = tmp_path / "p.html"
    page.write_text(
        "<!doctype html><style>body { margin: 0; background: rgb(255, 255, 255) }"
        "@media (prefers-color-scheme: dark) { body { background: rgb(0, 0, 0) } }"
        "</style><p id=t>hi</p><script>"
        "if (innerWidth < 500 && matchMedia('(prefers-color-scheme: dark)').matches)"
        " setTimeout(() => { throw new Error('too narrow and dark') }, 0)</script>"
    )
    out = tmp_path / "out"
    run = cli(
        *("--out", out, "--size", "1000x700", "--variants", "--do", "wait 50"),
        *("--do", "eval [innerWidth, getComputedStyle(document.body).backgroundColor]"),
        *("--do", "shot top #t", page),
    )
    assert run.returncode == 3, run.stderr
    expected = []
    for variant, width, background in [
        ("desktop-light", 1000, "rgb(255, 255, 255)"),
        ("desktop-dark", 1000, "rgb(0, 0, 0)"),
        ("phone-light", 400, "rgb(255, 255, 255)"),
        ("phone-dark", 400, "rgb(0, 0, 0)"),
    ]:
        expected += [
            f"== {variant}",
            json.dumps([width, background]),
            str(out / f"top.{variant}.png"),
            str(out / f"final.{variant}.png"),
        ]
        assert png_size(out / f"final.{variant}.png")[0] == width
    assert run.stdout.splitlines() == expected
    assert run.stderr.splitlines() == ["phone-dark: page error: too narrow and dark"]
    assert not (out / "final.png").exists()


def test_variants_does_not_go_with_a_color_scheme(tmp_path):
    run = cli("--variants", "--color-scheme", "dark", tmp_path / "p.html")
    assert run.returncode == 2
    assert "--color-scheme: not allowed with argument --variants" in run.stderr


def png_size(path):
    """(width, height) from a PNG's header."""
    header = Path(path).read_bytes()[16:24]
    return int.from_bytes(header[:4], "big"), int.from_bytes(header[4:], "big")


@needs_chromium
def test_a_shot_taller_than_1500px_is_also_saved_in_pieces(tmp_path):
    """The fewest pieces of at most 1400px, of equal height but for the last. Pieces an earlier run
    left in the folder go."""
    page = tmp_path / "p.html"
    page.write_text(
        "<!doctype html><style>body { margin: 0 } div { background: teal }</style>"
        '<div id="tall" style="height: 1501px"></div><div id="edge" style="height: 1500px"></div>'
    )
    out = tmp_path / "out"
    out.mkdir()
    for stale in ("edge.part1.png", "final.part4.png"):
        (out / stale).write_bytes(b"")
    run = cli(
        "--out",
        out,
        "--size",
        "200x300",
        "--do",
        "shot tall #tall",
        "--do",
        "shot edge #edge",
        page,
    )
    assert run.returncode == 0, run.stderr
    names = ["tall", "tall.part1", "tall.part2", "edge", "final"]
    names += [f"final.part{n}" for n in (1, 2, 3)]
    assert run.stdout.splitlines() == [str(out / f"{name}.png") for name in names]
    assert sorted(p.name for p in out.iterdir()) == sorted(f"{n}.png" for n in names)
    sizes = {name: png_size(out / f"{name}.png") for name in names}
    assert sizes["tall"] == (200, 1501)
    assert [sizes[f"tall.part{n}"] for n in (1, 2)] == [(200, 751), (200, 750)]
    assert sizes["final"] == (200, 3001)
    assert [sizes[f"final.part{n}"] for n in (1, 2, 3)] == [
        (200, 1001),
        (200, 1001),
        (200, 999),
    ]


@needs_chromium
def test_an_element_shot_covers_children_that_overflow_it_unless_it_clips_them(
    tmp_path,
):
    """A badge hung over a box's corner is in the box's shot; one its box hides isn't."""
    badge = "position: absolute; top: -10px; right: -20px; width: 30px; height: 20px"
    page = tmp_path / "p.html"
    page.write_text(
        "<!doctype html><style>body { margin: 0 } .box { position: absolute; left: 50px;"
        " width: 100px; height: 40px }</style>"
        f'<div id="hung" class="box" style="top: 50px"><span style="{badge}"></span></div>'
        f'<div id="clipped" class="box" style="top: 150px; overflow: hidden">'
        f'<span style="{badge}"></span></div>'
    )
    run = cli(
        "--out",
        tmp_path / "out",
        "--size",
        "400x300",
        "--do",
        "shot hung #hung",
        "--do",
        "shot clipped #clipped",
        page,
    )
    assert run.returncode == 0, run.stderr
    assert png_size(tmp_path / "out/hung.png") == (120, 50)
    assert png_size(tmp_path / "out/clipped.png") == (100, 40)


@needs_chromium
def test_an_element_shot_skips_fixed_children_and_reaches_into_a_scroller(tmp_path):
    """A child fixed to the window isn't the element's; an element scrolled out of an
    inner scroller's view is scrolled back into it."""
    page = tmp_path / "p.html"
    page.write_text(
        "<!doctype html><style>body { margin: 0 }</style>"
        '<div id="far" style="margin-top: 1200px; width: 100px; height: 40px">'
        '<span style="position: fixed; top: 0; left: 300px; width: 20px; height: 20px">'
        "</span></div>"
        '<div style="height: 100px; overflow: auto"><div style="height: 500px"></div>'
        '<div id="inner" style="width: 80px; height: 30px; background: teal"></div></div>'
    )
    run = cli(
        "--out",
        tmp_path / "out",
        "--size",
        "400x300",
        "--do",
        "shot far #far",
        "--do",
        "shot inner #inner",
        page,
    )
    assert run.returncode == 0, run.stderr
    assert png_size(tmp_path / "out/far.png") == (100, 40)
    assert png_size(tmp_path / "out/inner.png") == (80, 30)


@needs_chromium
def test_a_file_without_a_doctype_loads_inside_a_standard_skeleton(tmp_path):
    """As an Artifact file, which its publisher wraps. Its relative URLs and #links still work, and no
    file is written beside it. Given as a file:// URL with a fragment and an unescaped space, it still
    matches, and loading it again doesn't repeat the note."""
    site = tmp_path / "my site"
    site.mkdir()
    (site / "app.js").write_text("document.getElementById('r').textContent = 'ran'")
    (site / "style.css").write_text("#r { color: rgb(0, 128, 0) }")
    (site / "dot.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="3" height="2"/>'
    )
    (site / "page.html").write_text(
        '<title>Art</title><link rel="stylesheet" href="style.css">'
        '<p id="r">not run</p><img id="i" src="dot.svg">'
        '<div id="h" hidden style="display: block">hidden</div>'
        '<a id="go" href="#far">far</a><div style="height: 2000px"></div><h2 id="far">far</h2>'
        '<a id="again" href="page.html">again</a><script src="app.js"></script>',
        encoding="utf-8",
    )
    run = cli(
        "--out",
        tmp_path / "out",
        "--size",
        "200x300",
        "--do",
        "click #go",
        "--do",
        "eval [document.compatMode, document.characterSet,"
        " document.querySelector('meta[name=viewport]').content,"
        " getComputedStyle(document.getElementById('h')).display,"
        " document.getElementById('r').textContent,"
        " getComputedStyle(document.getElementById('r')).color,"
        " document.getElementById('i').naturalWidth,"
        " location.href, scrollY > 0]",
        "--do",
        "click #again",
        "--do",
        "eval [location.href, document.compatMode]",
        f"file://{site / 'page.html'}#top",
    )
    assert run.returncode == 0, run.stderr
    first, again = run.stdout.splitlines()[:2]
    assert json.loads(first) == [
        "CSS1Compat",
        "UTF-8",
        "width=device-width, initial-scale=1, viewport-fit=cover",
        "none",
        "ran",
        "rgb(0, 128, 0)",
        3,
        (site / "page.html").as_uri() + "#far",
        True,
    ]
    assert json.loads(again) == [(site / "page.html").as_uri(), "CSS1Compat"]
    assert run.stderr.splitlines() == [
        (
            "no doctype in page.html: loaded it inside a standard skeleton"
            " (doctype, charset, viewport, [hidden] rule)"
        )
    ]
    assert sorted(p.name for p in site.iterdir()) == [
        "app.js",
        "dot.svg",
        "page.html",
        "style.css",
    ]


SIDEWAYS_PAGE = """<!doctype html><style>body { margin: 0; position: absolute; width: 100% }</style>
<button id="more" onclick="more()">more</button><button id="clip" onclick="clip()">clip</button>
<button id="closed" onclick="closed()">closed</button>
<div style="overflow-x: auto"><table><tr><td>CELL</td></tr></table></div>
<p>See <a class="ref" href="#x">https://example.com/LINK<span>!</span></a></p>
<pre>LINE</pre>
<div style="transform: translateZ(0)">
  <div class="big" style="position: fixed; left: 0; width: 1500px">big</div>
</div>
<x-wide style="display: block"></x-wide>
<x-scroll style="display: block"><div style="width: 2600px">slotted</div></x-scroll>
<div style="position: fixed; bottom: 0; width: 2000px">banner</div>
<div style="overflow: hidden; height: 20px">
  <div class="tip" style="position: absolute; left: 1000px; width: 100px">tip</div>
</div>
<div style="overflow: hidden; position: relative; height: 20px">
  <div style="position: absolute; left: 1900px; width: 100px">held</div>
</div>
<div style="contain: paint"><div style="width: 2500px">contained</div></div>
<div style="content-visibility: auto"><div style="width: 2400px">contained too</div></div>
<script>
document.querySelector("x-wide").attachShadow({mode: "open"}).innerHTML =
  '<div style="width: 1200px">shadow</div>';
document.querySelector("x-scroll").attachShadow({mode: "open"}).innerHTML =
  '<div style="overflow-x: auto"><slot></slot></div>';
function more() {
  for (const w of [3000, 2900, 2800, 2700, 2600])
    document.body.insertAdjacentHTML("beforeend", `<div class="add" style="width: ${w}px">${w}</div>`);
}
function clip() { document.body.style.overflowX = "hidden"; }
function closed() {  // a culprit the walk can't see
  const host = document.createElement("div");
  host.attachShadow({mode: "closed"}).innerHTML = '<div style="width: 1000px">unseen</div>';
  document.body.replaceChildren(host);
  document.body.style.overflowX = "";
}
</script>"""


@needs_chromium
def test_says_what_makes_the_page_scroll_sideways_at_load_and_at_each_shot(tmp_path):
    """Only what widens the page counts: not a table in a box that scrolls, a banner fixed to the
    viewport, a box held in by a clipping or containing box, or what a shadow root slots into a box
    that scrolls; but a box that escapes a clipping one, one fixed inside a transform, and one in a
    shadow root count. A link counts, not the span inside it. The page's absolutely positioned body,
    whose offsetParent is null, doesn't hide what's in it, and scrolling sideways doesn't move the
    edges."""
    page = tmp_path / "p.html"
    page.write_text(
        SIDEWAYS_PAGE.replace("CELL", "w" * 120)
        .replace("LINK", "d" * 60)
        .replace("LINE", "p" * 80)
    )
    run = cli(
        "--out",
        tmp_path / "out",
        "--size",
        "390x300",
        "--do",
        "shot before",
        "--do",
        "click #more",
        "--do",
        "eval scrollTo(1000, 0)",
        "--do",
        "shot after",
        "--do",
        "click #clip",
        "--do",
        "shot clipped",
        "--do",
        "click #closed",
        page,
    )
    assert run.returncode == 0, run.stderr
    lines = run.stderr.splitlines()
    assert lines[:4] == [
        "scrolls sideways (load, shot before): page 1500px wide, viewport 390px",
        '  div.big "big" reaches 1500px',
        '  div "shadow" reaches 1200px',
        '  div.tip "tip" reaches 1100px',
    ]
    # Where text ends depends on the font
    link = re.compile(r'  a\.ref "https://example\.com/d{20}\.\.\." reaches (\d+)px')
    line = re.compile(r'  text in pre "p{40}\.\.\." reaches (\d+)px')
    texts = sorted(lines[4:6])  # "  a.ref" sorts first
    assert link.fullmatch(texts[0]) and line.fullmatch(texts[1]), texts
    reached = [int(link.fullmatch(texts[0])[1]), int(line.fullmatch(texts[1])[1])]
    assert all(390 < px < 1100 for px in reached), reached
    assert lines[6:] == [
        "scrolls sideways (shot after): page 3000px wide, viewport 390px",
        '  div.add "3000" reaches 3000px',
        '  div.add "2900" reaches 2900px',
        '  div.add "2800" reaches 2800px',
        '  div.add "2700" reaches 2700px',
        '  div.add "2600" reaches 2600px',
        "  and 5 more",
        "scrolls sideways (shot final): page 1000px wide, viewport 390px",
        "  found no element that reaches past the viewport",
    ]


@needs_chromium
def test_an_action_that_fails_keeps_what_came_before(tmp_path):
    page = tmp_path / "p.html"
    page.write_text(
        '<!doctype html><style>body { margin: 0 }</style><div style="width: 500px">w</div>'
    )
    run = cli(
        "--out",
        tmp_path / "out",
        "--size",
        "390x300",
        "--do",
        "shot early",
        "--do",
        "eval throw new Error('stop')",
        page,
    )
    assert run.returncode == 1
    assert run.stdout.splitlines() == [str(tmp_path / "out" / "early.png")]
    lines = run.stderr.splitlines()
    assert lines[:2] == [
        "scrolls sideways (load, shot early): page 500px wide, viewport 390px",
        '  div "w" reaches 500px',
    ]
    assert len(lines) == 3, run.stderr  # one line says what failed
    assert lines[2].startswith("web-shot: eval throw new Error('stop') failed: ")
    assert lines[2].endswith("Error: stop")


@needs_chromium
def test_a_page_that_does_not_load_says_so_in_one_line(tmp_path):
    with socket.socket() as closed:  # bound but not listening: connections are refused
        closed.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{closed.getsockname()[1]}/"
        run = cli("--out", tmp_path / "out", url)
    assert run.returncode == 1
    assert run.stdout == ""
    assert run.stderr.startswith(f"web-shot: couldn't load {url}: ")
    assert len(run.stderr.splitlines()) == 1, run.stderr


@needs_chromium
def test_a_page_that_breaks_the_sideways_check_still_gets_its_shots(tmp_path):
    page = tmp_path / "p.html"
    page.write_text(
        "<!doctype html><script>window.getComputedStyle = () => { throw new Error('mine') }</script>"
        '<div style="width: 2000px">w</div>'
    )
    run = cli("--out", tmp_path / "out", page)
    assert run.returncode == 0, run.stderr
    assert run.stdout.splitlines() == [str(tmp_path / "out" / "final.png")]
    lines = run.stderr.splitlines()
    assert [line.split(": ", 1)[0] for line in lines] == [
        "couldn't check sideways scrolling at load",
        "couldn't check sideways scrolling at shot final",
    ]
    assert all("mine" in line for line in lines)


@pytest.mark.parametrize(
    "content",
    [
        b"<!doctype html><p>hi",
        b"\xef\xbb\xbf<!DOCTYPE html><p>hi",
        b" \n<!-- a mockup -->\n<?xml version='1.0'?>\n<!DocType html><p>hi",
        "<!doctype html><p>hi".encode("utf-16"),
        "<p>hi".encode("utf-16"),
    ],
)
def test_a_page_that_starts_with_a_doctype_or_is_utf16_is_left_alone(content):
    assert web_shot.in_skeleton(content) is None


@pytest.mark.parametrize(
    "content",
    [
        b"<p>hi",
        b"\xef\xbb\xbf<p>hi",
        b"<!-- <!doctype html> --><p>hi",
        b"<!-- <!doctype html>",
    ],
)
def test_a_page_without_a_doctype_goes_after_the_skeleton_without_its_bom(content):
    page = web_shot.in_skeleton(content)
    assert page.startswith(b'<!doctype html>\n<meta charset="utf-8">\n')
    assert page.endswith(content.removeprefix(b"\xef\xbb\xbf"))
    assert b"\xef\xbb\xbf" not in page


def test_only_a_local_html_file_gets_the_skeleton(tmp_path):
    for name in ("a.HTM", "b.svg", "c.txt"):
        (tmp_path / name).write_text("<p>hi")
    assert web_shot.local_html(str(tmp_path / "a.HTM")) == tmp_path / "a.HTM"
    assert (
        web_shot.local_html((tmp_path / "a.HTM").as_uri() + "#x") == tmp_path / "a.HTM"
    )
    assert web_shot.local_html(str(tmp_path / "b.svg")) is None
    assert web_shot.local_html(str(tmp_path / "c.txt")) is None
    assert web_shot.local_html(str(tmp_path / "missing.html")) is None
    assert web_shot.local_html("https://example.com/a.html") is None


def test_repeated_errors_collapse_to_one_line_with_a_count():
    assert web_shot.collapse(["a", "b", "a", "a"]) == ["a (x3)", "b"]


@needs_chromium
def test_prints_text_and_links_after_loading_an_endless_page(tmp_path):
    page = tmp_path / "p.html"
    page.write_text(
        '<!doctype html><main><h1>Form</h1><a href="https://airtable.com/f">Apply now</a><a href="/about">About</a></main>'
        '<div id="feed"></div><script>'
        'let n = 0; function more() { if (n >= 30) return; const d = document.createElement("p");'
        ' d.style.height = "400px"; d.textContent = "item " + (++n); feed.appendChild(d); }'
        "for (let i = 0; i < 3; i++) more();"
        'addEventListener("scroll", () => setTimeout(() => { more(); more(); }, 50));'
        'for (let i = 0; i < 5; i++) console.error("same noise");'
        "</script>"
    )
    run = subprocess.run(
        [
            str(SCRIPT),
            "--out",
            str(tmp_path / "out"),
            "--do",
            "scroll-all",
            "--do",
            "text main",
            "--do",
            "links airtable",
            "--do",
            "text #feed",
            str(page),
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert run.returncode == 3, run.stderr
    lines = run.stdout.splitlines()
    assert lines[0] == "Form"
    assert "Apply now -> https://airtable.com/f" in lines
    assert "About -> " not in run.stdout
    assert "item 30" in run.stdout
    assert run.stderr.strip().splitlines() == ["console error: same noise (x5)"]
    assert lines[lines.index("item 30") + 1].endswith("/final.png")


@needs_chromium
def test_cookies_are_sent_with_the_page(tmp_path):
    """For apps that keep who you are in a cookie, so web-shot can skip their login page."""

    class EchoCookie(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = f"<p id=c>{self.headers.get('Cookie', 'none')}</p>".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), EchoCookie)
    # A 10 ms shutdown poll, not the default half second
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    try:
        run = subprocess.run(
            [
                str(SCRIPT),
                "--out",
                str(tmp_path / "out"),
                "--cookie",
                "user_id=2",
                "--cookie",
                "tz=UTC",
                "--do",
                "text #c",
                f"http://127.0.0.1:{server.server_port}/items/1",
            ],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    finally:
        server.shutdown()
    assert run.returncode == 0, run.stderr
    assert run.stdout.splitlines()[0] == "user_id=2; tz=UTC"


@pytest.mark.parametrize("cookie", ["user_id", "=2"])
def test_rejects_a_cookie_that_isnt_name_equals_value(tmp_path, cookie):
    run = subprocess.run(
        [str(SCRIPT), "--cookie", cookie, "http://127.0.0.1:9/"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 2
    assert "NAME=VALUE" in run.stderr


def test_cookies_need_an_http_page(tmp_path):
    page = tmp_path / "p.html"
    page.write_text("<p>hi</p>")
    run = subprocess.run(
        [str(SCRIPT), "--out", str(tmp_path / "out"), "--cookie", "a=1", str(page)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert run.returncode == 2
    assert "http(s)" in run.stderr


def aged(path, hours):
    """Sets path's mtime `hours` back from now."""
    when = time.time() - hours * 3600
    os.utime(path, (when, when))


@needs_chromium
def test_a_run_removes_its_output_folders_last_written_over_72_hours_ago(tmp_path):
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    folders = {}
    # name: (the folder's age, its file's age), in hours
    for name, (folder_age, file_age) in {
        "web-shot-old": (73, 73),
        "web-shot-recent": (71, 71),
        "web-shot-touched": (73, 1),  # a later shot replaced a file inside
        "other-old": (73, 73),
    }.items():
        folder = tmp / name
        folder.mkdir()
        (folder / "final.png").write_bytes(b"x")
        aged(folder / "final.png", file_age)
        aged(folder, folder_age)
        folders[name] = folder
    page = tmp_path / "p.html"
    page.write_text("<!doctype html><p>hi</p>")
    run = subprocess.run(
        [str(SCRIPT), str(page)],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
        env={**os.environ, "TMPDIR": str(tmp)},
    )
    assert run.returncode == 0, run.stderr
    assert not folders["web-shot-old"].exists()
    assert all(
        folders[n].exists()
        for n in ["web-shot-recent", "web-shot-touched", "other-old"]
    )
    (shot,) = run.stdout.split()
    assert Path(shot).parent.parent == tmp


@needs_chromium
def test_a_run_keeps_the_old_output_folder_it_is_told_to_write_to(tmp_path):
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    out = tmp / "web-shot-reused"
    out.mkdir()
    (out / "before.png").write_bytes(b"x")
    aged(out / "before.png", 73)
    aged(out, 73)
    page = tmp_path / "p.html"
    page.write_text("<!doctype html><p>hi</p>")
    run = subprocess.run(
        [str(SCRIPT), "--out", str(out), str(page)],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
        env={**os.environ, "TMPDIR": str(tmp)},
    )
    assert run.returncode == 0, run.stderr
    assert (out / "before.png").exists()


def test_view_is_an_action_with_a_name():
    assert web_shot.parse_action("view fold") == web_shot.Action("view", ("fold",))
    with pytest.raises(web_shot.UsageError, match="view NAME"):
        web_shot.parse_action("view")


def test_a_local_path_keeps_its_fragment(tmp_path):
    page = tmp_path / "p.html"
    page.write_text("x")
    assert web_shot.page_url(f"{page}#slip") == page.resolve().as_uri() + "#slip"
    # A file whose own name holds a # is that file.
    odd = tmp_path / "a#b.html"
    odd.write_text("x")
    assert web_shot.page_url(str(odd)) == odd.resolve().as_uri()


def tall_page(path, color="rgb(200, 0, 0)"):
    """A page 3000px tall that shows its hash, so a shot of the viewport differs from the page's."""
    path.write_text(
        f"<!doctype html><style>body {{ margin: 0; height: 3000px; background: {color} }}"
        "p { margin: 0 }</style>"
        "<p id=t></p><script>t.textContent = location.hash</script>"
    )
    return path


@needs_chromium
def test_view_shoots_what_the_viewport_shows_not_the_whole_page(tmp_path):
    page = tall_page(tmp_path / "p.html")
    out = tmp_path / "out"
    run = cli("--out", out, "--size", "500x400", "--do", "view fold", page)
    assert run.returncode == 0, run.stderr
    assert run.stdout.split()[0] == str(out / "fold.png")
    assert png_size(out / "fold.png") == (500, 400)
    assert png_size(out / "final.png") == (500, 3000)


@needs_chromium
def test_sizes_runs_the_actions_once_at_each_size(tmp_path):
    page = tall_page(tmp_path / "p.html")
    out = tmp_path / "out"
    run = cli(
        *("--out", out, "--sizes", "360x640,390x664", "--montage"),
        *("--do", "eval innerWidth", "--do", "view fold", page),
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout.splitlines() == [
        "== 360x640",
        "360",
        str(out / "fold.360x640.png"),
        str(out / "final.360x640.png"),
        str(out / "final.360x640.part1.png"),
        str(out / "final.360x640.part2.png"),
        str(out / "final.360x640.part3.png"),
        "== 390x664",
        "390",
        str(out / "fold.390x664.png"),
        str(out / "final.390x664.png"),
        str(out / "final.390x664.part1.png"),
        str(out / "final.390x664.part2.png"),
        str(out / "final.390x664.part3.png"),
        "== montage",
        str(out / "fold.montage.png"),
    ]
    assert png_size(out / "fold.360x640.png") == (360, 640)
    assert png_size(out / "fold.390x664.png") == (390, 664)
    # One row: both tiles side by side, and no taller than the taller tile and its label.
    width, height = png_size(out / "fold.montage.png")
    assert 360 + 390 <= width <= 360 + 390 + 100, width
    assert 664 <= height <= 664 + 100, height


@needs_chromium
def test_several_pages_make_a_montage_with_a_column_each_and_a_row_per_size(tmp_path):
    """Each page's runs are named after it: its file's stem, or its #fragment."""
    one = tall_page(tmp_path / "one.html")
    two = tall_page(tmp_path / "two.html", "rgb(0, 0, 200)")
    out = tmp_path / "out"
    run = cli(
        *("--out", out, "--sizes", "300x200,400x300", "--montage"),
        *("--do", "text #t", "--do", "view fold", one, f"{two}#slip"),
    )
    assert run.returncode == 0, run.stderr
    lines = run.stdout.splitlines()
    assert [line for line in lines if line.startswith("==")] == [
        "== one.300x200",
        "== one.400x300",
        "== slip.300x200",
        "== slip.400x300",
        "== montage",
    ]
    assert lines[lines.index("== slip.300x200") + 1] == "#slip"
    assert lines[-1] == str(out / "fold.montage.png")
    assert png_size(out / "fold.slip.400x300.png") == (400, 300)
    # Two columns as wide as the widest tile, two rows as tall as theirs.
    width, height = png_size(out / "fold.montage.png")
    assert 800 <= width <= 800 + 100, width
    assert 500 <= height <= 500 + 150, height
    from PIL import Image

    image = Image.open(out / "fold.montage.png").convert("RGB")
    # The first page fills the left column and the second the right, in both rows.
    reds = [x for x in range(width) if image.getpixel((x, height - 60)) == (200, 0, 0)]
    blues = [x for x in range(width) if image.getpixel((x, height - 60)) == (0, 0, 200)]
    assert len(reds) == len(blues) == 400 and max(reds) < min(blues)


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (["--sizes", "300x200,400x300", "--variants"], "--sizes doesn't go with"),
        (["--sizes", "300x200", "--size", "400x300"], "--sizes doesn't go with"),
        (["--sizes", "300x200,wide"], "size is WxH"),
        (["--montage", "--do", "view fold"], "--montage needs more than one run"),
        (["--montage", "--variants"], "--montage needs a shot or view action"),
    ],
)
def test_rejects_options_that_do_not_go_together(tmp_path, args, says):
    run = cli(*args, tall_page(tmp_path / "p.html"))
    assert run.returncode == 2, run.stdout
    assert says in run.stderr


def test_two_pages_that_would_share_a_name_are_refused(tmp_path):
    (tmp_path / "a").mkdir()
    run = cli(tall_page(tmp_path / "p.html"), tall_page(tmp_path / "a" / "p.html"))
    assert run.returncode == 2, run.stdout
    assert "share the name p" in run.stderr and "#fragment" in run.stderr


@pytest.mark.parametrize(
    ("page", "label"),
    [
        ("https://example.com/reports/old.html", "old"),
        ("https://example.com/app#slip-lead", "slip-lead"),
        ("https://example.com/", "example-com"),
        # A label is part of a file's name, so it holds nothing a path could use.
        ("https://example.com/app#/settings/../../up", "settings-up"),
        ("https://example.com/app#/", "app"),
    ],
)
def test_a_page_is_named_for_its_fragment_else_its_file_else_its_host(page, label):
    assert web_shot.page_label(page) == label


def test_a_size_given_twice_is_refused(tmp_path):
    run = cli("--sizes", "300x200,300x200", tall_page(tmp_path / "p.html"))
    assert run.returncode == 2, run.stdout
    assert "300x200 twice" in run.stderr


def test_a_page_named_montage_is_refused_where_its_shots_would_be_overwritten(
    tmp_path,
):
    pages = [tall_page(tmp_path / "montage.html"), tall_page(tmp_path / "other.html")]
    run = cli("--montage", "--do", "view fold", *pages)
    assert run.returncode == 2, run.stdout
    assert "montage" in run.stderr and "#fragment" in run.stderr
