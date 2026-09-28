import pytest

from job_agent.layout_check import analyze, render_and_measure

FIXTURE = """<!doctype html><html><head><style>
@page { size: Letter; margin: 0.5in; }
body { margin: 0; font-size: 16px; }
.page { width: 300px; display: flow-root; }
ul { margin: 0; padding: 0; list-style: none; }
.b { display: inline-block; height: 10px; vertical-align: top; background: #000; }
</style></head><body><div class="page">BODY</div></body></html>"""


def _html(body: str) -> str:
    return FIXTURE.replace("BODY", body)


def test_analyze_flags_short_tail_only_on_multiline_blocks():
    raw = {
        "blocks": [
            {"ref": "a", "lines": 2, "last_line_fill": 0.12},
            {"ref": "b", "lines": 1, "last_line_fill": 0.10},
            {"ref": "c", "lines": 3, "last_line_fill": 0.85},
        ],
        "content_height_in": 9.8,
    }
    report = analyze(raw, pages=1)
    assert [t.ref for t in report.short_tails] == ["a"]
    assert report.fill == 0.98
    assert report.ok is False


def test_analyze_ok_when_full_and_no_tails():
    report = analyze({"blocks": [{"ref": "a", "lines": 2, "last_line_fill": 0.9}], "content_height_in": 9.7}, pages=1)
    assert report.ok is True
    assert report.to_dict()["ok"] is True


def test_analyze_not_ok_when_two_pages():
    report = analyze({"blocks": [], "content_height_in": 9.9}, pages=2)
    assert report.ok is False


@pytest.mark.browser
def test_measures_short_tail_in_real_browser(tmp_path):
    body = (
        '<ul>'
        '<li data-ref="short"><span class="b" style="width:140px"></span> <span class="b" style="width:140px"></span> <span class="b" style="width:20px"></span></li>'
        '<li data-ref="long"><span class="b" style="width:140px"></span> <span class="b" style="width:140px"></span> <span class="b" style="width:250px"></span></li>'
        '<li data-ref="single"><span class="b" style="width:40px"></span></li>'
        '</ul>'
    )
    raw, pages = render_and_measure(_html(body), tmp_path / "t.pdf")
    blocks = {b["ref"]: b for b in raw["blocks"]}
    assert blocks["short"]["lines"] == 2
    assert blocks["short"]["last_line_fill"] == pytest.approx(20 / 300, abs=0.02)
    assert blocks["long"]["last_line_fill"] == pytest.approx(250 / 300, abs=0.02)
    assert blocks["single"]["lines"] == 1
    assert pages == 1
    assert [t.ref for t in analyze(raw, pages).short_tails] == ["short"]


@pytest.mark.browser
def test_measures_page_fill(tmp_path):
    raw, pages = render_and_measure(_html('<div style="height:9.8in"></div>'), tmp_path / "t.pdf")
    assert pages == 1
    assert raw["content_height_in"] == pytest.approx(9.8, abs=0.02)


@pytest.mark.browser
def test_detects_overflow(tmp_path):
    raw, pages = render_and_measure(_html('<div style="height:20in"></div>'), tmp_path / "t.pdf")
    assert pages >= 2
    assert analyze(raw, pages).ok is False
