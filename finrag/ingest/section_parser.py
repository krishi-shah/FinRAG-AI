"""Split an EDGAR 10-K / 10-Q HTML document into Items, keeping tables intact as markdown.

v1 chopped raw text every 512 characters, which cut tables apart and lost the row and column labels
that give a number its meaning. Here every block knows which Item it belongs to, and every table is
kept whole with its caption.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, Comment, Declaration, Doctype, NavigableString, ProcessingInstruction, Tag

TEN_K_TITLES = {
    "1": "Business",
    "1A": "Risk Factors",
    "1B": "Unresolved Staff Comments",
    "1C": "Cybersecurity",
    "2": "Properties",
    "3": "Legal Proceedings",
    "4": "Mine Safety Disclosures",
    "5": "Market for Registrant's Common Equity",
    "6": "Reserved",
    "7": "Management's Discussion and Analysis",
    "7A": "Quantitative and Qualitative Disclosures About Market Risk",
    "8": "Financial Statements and Supplementary Data",
    "9": "Changes in and Disagreements with Accountants",
    "9A": "Controls and Procedures",
    "9B": "Other Information",
    "9C": "Foreign Jurisdictions that Prevent Inspections",
    "10": "Directors, Executive Officers and Corporate Governance",
    "11": "Executive Compensation",
    "12": "Security Ownership",
    "13": "Certain Relationships and Related Transactions",
    "14": "Principal Accountant Fees and Services",
    "15": "Exhibits and Financial Statement Schedules",
    "16": "Form 10-K Summary",
}
TEN_Q_TITLES = {
    "I.1": "Financial Statements",
    "I.2": "Management's Discussion and Analysis",
    "I.3": "Quantitative and Qualitative Disclosures About Market Risk",
    "I.4": "Controls and Procedures",
    "II.1": "Legal Proceedings",
    "II.1A": "Risk Factors",
    "II.2": "Unregistered Sales of Equity Securities",
    "II.3": "Defaults Upon Senior Securities",
    "II.4": "Mine Safety Disclosures",
    "II.5": "Other Information",
    "II.6": "Exhibits",
}

_BLOCK_TAGS = {
    "p",
    "div",
    "li",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "center",
    "blockquote",
    "section",
    "body",
    "font",
}
_ITEM_RE = re.compile(r"^\s*item\s*(\d{1,2}[a-c]?)\s*[.:\u2014\u2013-]?\s*(.{0,160})$", re.IGNORECASE)
_PART_RE = re.compile(r"^\s*part\s+(i{1,2}|iv|iii)\b", re.IGNORECASE)
_TOC_ROW = re.compile(r"^\s*(item|part)\s+[0-9ivx]", re.IGNORECASE)
_WS = re.compile(r"[ \t\u00a0\u200b]+")
_PREAMBLE = "0"  # cover page and anything before Item 1


@dataclass
class Block:
    kind: str  # "text" or "table"
    text: str


@dataclass
class Section:
    item: str
    title: str
    blocks: list[Block] = field(default_factory=list)

    @property
    def char_count(self) -> int:
        return sum(len(b.text) for b in self.blocks)


def _clean(text: str) -> str:
    return _WS.sub(" ", text).strip()


def _is_hidden(tag: Tag) -> bool:
    style = str(tag.get("style") or "").replace(" ", "").lower()
    return "display:none" in style or tag.name in {"ix:header", "script", "style", "head"}


def _merge_cells(cells: list[str]) -> list[str]:
    """EDGAR tables put '$', '(' and ')' or '%' in their own cells. Glue them back onto the number."""
    out: list[str] = []
    pending = ""
    for c in cells:
        if c in {"$", "(", "$("}:
            pending += c
            continue
        if c in {")", "%", ")%", "%)"} and out:
            out[-1] += c
            continue
        out.append(pending + c)
        pending = ""
    if pending:
        out.append(pending)
    return out


def table_to_markdown(table: Tag) -> str | None:
    rows: list[list[str]] = []
    for tr in table.find_all("tr"):
        cells = [_clean(td.get_text(" ")) for td in tr.find_all(["td", "th"])]
        cells = _merge_cells([c for c in cells if c])
        if cells:
            rows.append(cells)
    if not rows:
        return None
    if max(len(r) for r in rows) < 2:
        # Layout table used for a heading or a paragraph; treat as text.
        return None
    if sum(1 for r in rows if _TOC_ROW.match(r[0])) >= max(2, len(rows) // 2):
        return ""  # table of contents: drop it
    return "\n".join("| " + " | ".join(r) + " |" for r in rows)


def _iter_blocks(el: Tag):
    """Yield blocks in document order. A block is a table or the text of a leaf level block element."""
    for child in el.children:
        if isinstance(child, (Comment, Doctype, Declaration, ProcessingInstruction)):
            continue
        if isinstance(child, NavigableString):
            text = _clean(str(child))
            if text:
                yield Block("text", text)
            continue
        if not isinstance(child, Tag) or _is_hidden(child):
            continue
        if child.name == "table":
            md = table_to_markdown(child)
            if md:
                yield Block("table", md)
            elif md is None:
                text = _clean(child.get_text(" "))
                if text:
                    yield Block("text", text)
            continue
        has_block_child = any(
            isinstance(c, Tag) and (c.name in _BLOCK_TAGS or c.name == "table") for c in child.children
        )
        if child.name in _BLOCK_TAGS and not has_block_child:
            text = _clean(child.get_text(" "))
            if text:
                yield Block("text", text)
        else:
            yield from _iter_blocks(child)


def parse_filing_html(html: str, form: str) -> list[Section]:
    soup = BeautifulSoup(html, "lxml")
    root = soup.body or soup
    is_10q = form.upper().startswith("10-Q")
    titles = TEN_Q_TITLES if is_10q else TEN_K_TITLES

    sections: list[Section] = [Section(_PREAMBLE, "Cover and preamble")]
    part = "I"
    for block in _iter_blocks(root):
        if block.kind == "text" and len(block.text) < 200:
            pm = _PART_RE.match(block.text)
            if pm and len(block.text) < 80:
                part = pm.group(1).upper()
                continue
            m = _ITEM_RE.match(block.text)
            if m:
                number = m.group(1).upper()
                key = f"{part}.{number}" if is_10q else number
                if key == sections[-1].item:
                    continue  # running page header: still the same Item
                if key in titles:
                    heading_rest = _clean(m.group(2)).rstrip(".")
                    sections.append(Section(key, heading_rest or titles[key]))
                    continue
        sections[-1].blocks.append(block)

    return _drop_table_of_contents(sections)


def _drop_table_of_contents(sections: list[Section]) -> list[Section]:
    """Item headings show up twice: once in the table of contents and once for real.
    Keep the occurrence with the most content for each Item, in document order."""
    best: dict[str, int] = {}
    for i, s in enumerate(sections):
        if s.item not in best or s.char_count > sections[best[s.item]].char_count:
            best[s.item] = i
    keep = sorted(best.values())
    return [sections[i] for i in keep if sections[i].blocks]
