from dataclasses import asdict, dataclass, field
from pathlib import Path

from playwright.sync_api import sync_playwright
from pypdf import PdfReader

from job_agent import config

# Groups a block's client rects into visual lines (rects that overlap vertically
# share a line), then reports how far the last line reaches across the block's
# content box.
MEASURE_JS = """
() => {
  const page = document.querySelector('.page');
  const blocks = [];
  for (const el of document.querySelectorAll('[data-ref]')) {
    const cs = getComputedStyle(el);
    const box = el.getBoundingClientRect();
    const left = box.left + parseFloat(cs.paddingLeft) + parseFloat(cs.borderLeftWidth);
    const width = el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    const range = document.createRange();
    range.selectNodeContents(el);
    const rects = [...range.getClientRects()].filter(r => r.width > 0).sort((a, b) => a.top - b.top);
    const lines = [];
    for (const r of rects) {
      const cur = lines[lines.length - 1];
      if (cur && r.top < cur.bottom - 3) {
        cur.right = Math.max(cur.right, r.right);
        cur.bottom = Math.max(cur.bottom, r.bottom);
      } else {
        lines.push({ bottom: r.bottom, right: r.right });
      }
    }
    const lastRight = lines.length ? lines[lines.length - 1].right : left;
    blocks.push({ ref: el.dataset.ref, lines: lines.length, last_line_fill: (lastRight - left) / width });
  }
  return { blocks, content_height_in: page.getBoundingClientRect().height / 96 };
}
"""


@dataclass
class ShortTail:
    ref: str
    lines: int
    last_line_fill: float


@dataclass
class LayoutReport:
    pages: int
    fill: float
    short_tails: list[ShortTail] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.pages <= config.MAX_PAGES and self.fill >= config.MIN_PAGE_FILL and not self.short_tails

    def to_dict(self) -> dict:
        d = asdict(self)
        d["ok"] = self.ok
        return d


def analyze(raw: dict, pages: int) -> LayoutReport:
    tails = [
        ShortTail(b["ref"], b["lines"], round(b["last_line_fill"], 2))
        for b in raw["blocks"]
        if b["lines"] >= 2 and b["last_line_fill"] < config.MIN_LAST_LINE_FILL
    ]
    fill = round(raw["content_height_in"] / config.PRINTABLE_HEIGHT_IN, 3)
    return LayoutReport(pages=pages, fill=fill, short_tails=tails)


def render_and_measure(html: str, pdf_path: Path) -> tuple[dict, int]:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            page.emulate_media(media="print")
            page.set_content(html, wait_until="load")
            raw = page.evaluate(MEASURE_JS)
            page.pdf(path=str(pdf_path), prefer_css_page_size=True, print_background=True)
        finally:
            browser.close()
    return raw, len(PdfReader(str(pdf_path)).pages)
