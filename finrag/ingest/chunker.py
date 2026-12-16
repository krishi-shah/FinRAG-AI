"""Pack parsed sections into retrieval chunks.

Rules:
* chunks never cross an Item boundary;
* text is packed by paragraph up to a token budget, with one paragraph of overlap;
* a table becomes its own chunk together with the short paragraph right before it (usually the caption
  that says "in millions"), and very long tables are split by rows with the header rows repeated.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from finrag.ingest.section_parser import Section

_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z(])")


def approx_tokens(text: str) -> int:
    return max(1, len(text) // 4)


@dataclass
class ChunkDraft:
    section: str
    section_title: str
    kind: str
    text: str

    @property
    def token_count(self) -> int:
        return approx_tokens(self.text)


def _split_long_paragraph(text: str, max_tokens: int) -> list[str]:
    if approx_tokens(text) <= max_tokens:
        return [text]
    parts: list[str] = []
    buf = ""
    for sentence in _SENTENCE.split(text):
        if buf and approx_tokens(buf + " " + sentence) > max_tokens:
            parts.append(buf)
            buf = sentence
        else:
            buf = f"{buf} {sentence}".strip()
    if buf:
        parts.append(buf)
    # A single sentence longer than the budget is hard cut.
    out: list[str] = []
    for p in parts:
        while approx_tokens(p) > max_tokens:
            out.append(p[: max_tokens * 4])
            p = p[max_tokens * 4 :]
        if p:
            out.append(p)
    return out


def _split_table(table: str, caption: str, max_tokens: int, header_rows: int = 2) -> list[str]:
    rows = table.split("\n")
    head = rows[:header_rows]
    body = rows[header_rows:]
    prefix = (caption + "\n" if caption else "") + "\n".join(head)
    if approx_tokens(prefix + "\n" + "\n".join(body)) <= max_tokens or not body:
        return [prefix + ("\n" + "\n".join(body) if body else "")]
    pieces: list[str] = []
    buf: list[str] = []
    for row in body:
        if buf and approx_tokens(prefix + "\n" + "\n".join(buf + [row])) > max_tokens:
            pieces.append(prefix + "\n" + "\n".join(buf))
            buf = []
        buf.append(row)
    if buf:
        pieces.append(prefix + "\n" + "\n".join(buf))
    return pieces


def chunk_sections(
    sections: list[Section],
    *,
    max_tokens: int = 700,
    table_max_tokens: int = 1200,
    caption_max_chars: int = 500,
) -> list[ChunkDraft]:
    drafts: list[ChunkDraft] = []
    for section in sections:
        buf: list[str] = []

        def flush(keep_overlap: bool = True, _section: Section = section) -> None:
            nonlocal buf
            if buf:
                drafts.append(ChunkDraft(_section.item, _section.title, "text", "\n\n".join(buf)))
                buf = buf[-1:] if keep_overlap and approx_tokens(buf[-1]) < max_tokens // 3 else []

        blocks = section.blocks
        for i, block in enumerate(blocks):
            if block.kind == "table":
                caption = ""
                if buf and len(buf[-1]) <= caption_max_chars:
                    caption = buf.pop()
                elif i > 0 and blocks[i - 1].kind == "text" and len(blocks[i - 1].text) <= caption_max_chars:
                    caption = blocks[i - 1].text
                flush(keep_overlap=False)
                for piece in _split_table(block.text, caption, table_max_tokens):
                    drafts.append(ChunkDraft(section.item, section.title, "table", piece))
                continue
            for para in _split_long_paragraph(block.text, max_tokens):
                if buf and approx_tokens("\n\n".join(buf + [para])) > max_tokens:
                    flush()
                buf.append(para)
        flush(keep_overlap=False)
    return [d for d in drafts if d.text.strip()]


def context_header(
    company: str,
    ticker: str,
    form: str,
    fiscal_year: int | None,
    fiscal_period: str | None,
    section: str,
    title: str,
) -> str:
    period = f"FY{fiscal_year}" if fiscal_year else "unknown period"
    if fiscal_period and fiscal_period != "FY":
        period += f" {fiscal_period}"
    return f"{company} ({ticker}) {form} {period} | Item {section}: {title}"
