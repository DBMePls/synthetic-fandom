from __future__ import annotations

import re
from typing import Any

_CHAPTER_HEADING_RE = re.compile(
    r"^\s*(?:#{1,3}\s+)?(?:(?:chapter|ch\.?)\s+(?:\d+|[ivxlcdm]+|one|two|three|four|five|six|seven|eight|nine|ten)\b.*|part\s+(?:\d+|[ivxlcdm]+)\b.*|(?:prologue|epilogue|interlude)\b.*)$",
    re.MULTILINE | re.IGNORECASE,
)

_MD_HEADING_RE = re.compile(r"^#{1,2}\s+\S.*$", re.MULTILINE)
_DIVIDER_RE = re.compile(r"^\s*(?:={3,}|\*{3,}|-{3,})\s*$", re.MULTILINE)
_PURE_DIVIDER_LINE_RE = re.compile(r"^[=\*\-~_\s#]+$")


def _clean_heading_title(raw_line: str, index: int) -> str:
    cleaned = raw_line.strip().lstrip("#").strip()
    if not cleaned or _PURE_DIVIDER_LINE_RE.match(cleaned):
        return f"Chapter {index}"
    return cleaned


def _split_by_matches(
    text: str,
    matches: list[re.Match[str]],
    *,
    is_divider_only: bool = False,
    keep_short_leading: bool = False,
) -> list[dict[str, Any]]:
    chapters: list[dict[str, Any]] = []
    if not matches:
        return chapters

    leading = text[: matches[0].start()].strip()
    if leading:
        word_count = len(leading.split())
        if is_divider_only or keep_short_leading or word_count >= 30:
            chapters.append(
                {
                    "title": "Chapter 1" if (is_divider_only or keep_short_leading) else "Prologue",
                    "raw_text": leading,
                    "word_count": word_count,
                    "author_note": "",
                }
            )

    for idx, match in enumerate(matches):
        body_start = match.end()
        body_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        body = text[body_start:body_end].strip()
        if not body:
            continue
        title = (
            f"Chapter {len(chapters) + 1}"
            if is_divider_only
            else _clean_heading_title(match.group(0), len(chapters) + 1)
        )
        chapters.append(
            {
                "title": title,
                "raw_text": body,
                "word_count": len(body.split()),
                "author_note": "",
            }
        )

    return chapters


def split_manuscript_into_chapters(
    raw_text: str, *, delimiter_regex: str | None = None
) -> list[dict[str, Any]]:
    """Deterministically split a multi-chapter manuscript into verbatim chapter dicts."""
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        raise ValueError("Manuscript text is empty")

    if delimiter_regex is not None and delimiter_regex.strip():
        try:
            pattern = re.compile(delimiter_regex, re.MULTILINE)
        except re.error as exc:
            raise ValueError(f"Invalid delimiter_regex: {exc}") from exc
        matches = list(pattern.finditer(normalized))
        if matches:
            is_div = all(
                bool(_PURE_DIVIDER_LINE_RE.match(m.group(0).strip())) for m in matches
            )
            split_items = _split_by_matches(
                normalized, matches, is_divider_only=is_div, keep_short_leading=True
            )
            if split_items:
                return split_items
        return [
            {
                "title": "Chapter 1",
                "raw_text": normalized,
                "word_count": len(normalized.split()),
                "author_note": "",
            }
        ]

    # 1. Primary: explicit Chapter / Ch. / Part / Prologue / Epilogue headings
    primary_matches = list(_CHAPTER_HEADING_RE.finditer(normalized))
    if len(primary_matches) >= 2:
        split_items = _split_by_matches(normalized, primary_matches)
        if split_items:
            return split_items
    elif len(primary_matches) == 1:
        single_title = _clean_heading_title(primary_matches[0].group(0), 1)
        body = normalized[primary_matches[0].end() :].strip()
        if body:
            return [
                {
                    "title": single_title,
                    "raw_text": body,
                    "word_count": len(body.split()),
                    "author_note": "",
                }
            ]

    # 2. Secondary: Markdown H1/H2 headings (at least 2)
    md_matches = list(_MD_HEADING_RE.finditer(normalized))
    if len(md_matches) >= 2:
        split_items = _split_by_matches(normalized, md_matches)
        if split_items:
            return split_items

    # 3. Tertiary: explicit divider lines (===, ***, ---)
    div_matches = list(_DIVIDER_RE.finditer(normalized))
    if div_matches:
        split_items = _split_by_matches(normalized, div_matches, is_divider_only=True)
        if len(split_items) >= 2:
            return split_items

    # Fallback: single chapter
    return [
        {
            "title": "Chapter 1",
            "raw_text": normalized,
            "word_count": len(normalized.split()),
            "author_note": "",
        }
    ]
