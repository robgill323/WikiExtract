#!/usr/bin/env python3
"""CLI utility to fetch Wikipedia summaries for a list of titles."""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from html import unescape
from dataclasses import dataclass
from typing import Iterable, List, Optional
from urllib.parse import quote

import requests

USER_AGENT = "wikiextract/0.1 (https://example.com; contact@example.com)"
SUMMARY_ENDPOINT = "https://{lang}.wikipedia.org/api/rest_v1/page/summary/{title}"
ACTION_API_ENDPOINT = "https://{lang}.wikipedia.org/w/api.php"
DEFAULT_INPUT_FILE = "titles.txt"
TARGET_SECTION_TITLES = ["premise", "plot", "synopsis", "overview"]


@dataclass
class SummaryResult:
    title: str
    display_title: Optional[str]
    description: Optional[str]
    extract: Optional[str]
    premise: Optional[str]
    url: Optional[str]
    status: str
    error: Optional[str] = None


def fetch_summary(title: str, lang: str = "en", prefer_media: bool = False) -> SummaryResult:
    """Fetch a summary with a search fallback.

    If the initial page is a disambiguation, the fallback can rewrite the title (e.g., to a film/TV entry when
    prefer_media is True).
    """
    encoded_title = quote(title.replace(" ", "_"))
    url = SUMMARY_ENDPOINT.format(lang=lang, title=encoded_title)
    headers = {"User-Agent": USER_AGENT}

    try:
        response = requests.get(url, headers=headers, timeout=10)
    except requests.RequestException as exc:
        return SummaryResult(
            title=title,
            display_title=None,
            description=None,
            extract=None,
            premise=None,
            url=None,
            status="network_error",
            error=str(exc),
        )

    if response.status_code == 404:
        return SummaryResult(
            title=title,
            display_title=None,
            description=None,
            extract=None,
            premise=None,
            url=url,
            status="not_found",
            error="Page not found",
        )

    if not response.ok:
        return SummaryResult(
            title=title,
            display_title=None,
            description=None,
            extract=None,
            premise=None,
            url=url,
            status="http_error",
            error=f"HTTP {response.status_code}",
        )

    try:
        data = response.json()
    except ValueError as exc:  # pragma: no cover - defensive
        return SummaryResult(
            title=title,
            display_title=None,
            description=None,
            extract=None,
            premise=None,
            url=url,
            status="parse_error",
            error=f"Invalid JSON: {exc}",
        )
    if is_disambiguation_page(data):
        alt_title = search_best_title(title, lang=lang, prefer_media=prefer_media)
        if alt_title and alt_title.casefold() != title.casefold():
            return fetch_summary(alt_title, lang=lang, prefer_media=prefer_media)
        return SummaryResult(
            title=title,
            display_title=data.get("displaytitle"),
            description=data.get("description"),
            extract=data.get("extract"),
            premise=None,
            url=data.get("content_urls", {}).get("desktop", {}).get("page"),
            status="disambiguation",
            error="Disambiguation page",
        )

    return SummaryResult(
        title=title,
        display_title=data.get("displaytitle"),
        description=data.get("description"),
        extract=data.get("extract"),
        premise=fetch_premise(title, lang=lang),
        url=data.get("content_urls", {}).get("desktop", {}).get("page"),
        status="ok",
        error=None,
    )


def is_disambiguation_page(data: dict) -> bool:
    """Detect disambiguation pages based on response hints."""
    desc = (data.get("description") or "").lower()
    extract = (data.get("extract") or "").lower()
    page_type = (data.get("type") or "").lower()
    markers = [
        "may refer to",
        "referred to by the same term",
        "disambiguation page",
    ]
    if page_type == "disambiguation":
        return True
    return any(marker in desc for marker in markers) or any(marker in extract for marker in markers)


def search_best_title(title: str, lang: str = "en", prefer_media: bool = False) -> Optional[str]:
    """Use the action API search to find the best matching main-namespace title.

    When prefer_media is True, try film/TV flavored queries first.
    """
    base_url = ACTION_API_ENDPOINT.format(lang=lang)
    headers = {"User-Agent": USER_AGENT}
    queries = [title]
    if prefer_media:
        queries = [
            f"{title} film",
            f"{title} movie",
            f"{title} tv series",
            f"{title} television series",
            title,
        ]

    for q in queries:
        try:
            resp = requests.get(
                base_url,
                headers=headers,
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": q,
                    "srlimit": 1,
                    "srnamespace": 0,
                    "format": "json",
                },
                timeout=10,
            )
            if not resp.ok:
                continue
            data = resp.json()
        except requests.RequestException:
            continue
        except ValueError:
            continue

        hits = data.get("query", {}).get("search", [])
        if hits:
            return hits[0].get("title")
    return None


def strip_html(text: str) -> str:
    cleaned = re.sub(r"<[^>]+>", "", text)
    return unescape(cleaned).strip()


def clean_premise_text(text: str) -> str:
    """Lightly clean premise text: drop heading/footnote clutter and trim whitespace."""
    # Remove [edit] artifacts.
    text = text.replace("[edit]", "")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and lines[0].casefold() in TARGET_SECTION_TITLES:
        lines = lines[1:]
    # Drop bare citation lines that start with caret markers.
    lines = [line for line in lines if not line.startswith("^")]
    return "\n".join(lines).strip()


def fetch_premise(title: str, lang: str = "en") -> Optional[str]:
    """Fetch the Premise/Plot section using the MediaWiki action API."""
    encoded_title = title.replace("_", " ")  # keep spaces for API params
    base_url = ACTION_API_ENDPOINT.format(lang=lang)
    headers = {"User-Agent": USER_AGENT}

    # First, list sections to find the index of the desired heading.
    try:
        sections_resp = requests.get(
            base_url,
            headers=headers,
            params={
                "action": "parse",
                "page": encoded_title,
                "prop": "sections",
                "format": "json",
            },
            timeout=10,
        )
        if not sections_resp.ok:
            return None
        sections_data = sections_resp.json()
    except requests.RequestException:
        return None
    except ValueError:
        return None

    sections = sections_data.get("parse", {}).get("sections", []) or []
    target_index: Optional[str] = None
    for section in sections:
        heading = (section.get("line") or "").casefold()
        if heading in TARGET_SECTION_TITLES:
            target_index = section.get("index")
            break

    if not target_index:
        return None

    # Fetch the section HTML.
    try:
        text_resp = requests.get(
            base_url,
            headers=headers,
            params={
                "action": "parse",
                "page": encoded_title,
                "prop": "text",
                "section": target_index,
                "format": "json",
            },
            timeout=10,
        )
        if not text_resp.ok:
            return None
        text_data = text_resp.json()
    except requests.RequestException:
        return None
    except ValueError:
        return None

    html_text = (
        text_data.get("parse", {})
        .get("text", {})
        .get("*")
        or ""
    )
    if not html_text:
        return None
    cleaned = strip_html(html_text)
    return clean_premise_text(cleaned) or None


def read_titles_from_file(path: str) -> List[str]:
    with open(path, "r", encoding="utf-8") as handle:
        return [line.strip() for line in handle if line.strip()]


def write_json(results: Iterable[SummaryResult], output: Optional[str]) -> None:
    payload = [result.__dict__ for result in results]
    if output:
        with open(output, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
    else:
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")


def write_csv(results: Iterable[SummaryResult], output: Optional[str]) -> None:
    fieldnames = [
        "title",
        "display_title",
        "description",
        "extract",
        "premise",
        "url",
        "status",
        "error",
    ]
    dest = open(output, "w", encoding="utf-8", newline="") if output else sys.stdout
    writer = csv.DictWriter(dest, fieldnames=fieldnames)
    writer.writeheader()
    for result in results:
        writer.writerow(result.__dict__)
    if output:
        dest.close()


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch Wikipedia summaries for titles.")
    parser.add_argument("--titles", nargs="*", help="List of titles to fetch")
    parser.add_argument(
        "--input",
        "-i",
        help=f"Path to a file containing one title per line (defaults to {DEFAULT_INPUT_FILE} if present)",
    )
    parser.add_argument("--lang", default="en", help="Wikipedia language code (default: en)")
    parser.add_argument(
        "--format",
        choices=["json", "csv"],
        default="json",
        help="Output format (default: json)",
    )
    parser.add_argument("--output", "-o", help="Output file (defaults to stdout)")
    parser.add_argument(
        "--prefer-media",
        action="store_true",
        help="Bias disambiguation fallback toward film/TV entries when possible",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)

    titles: List[str] = []
    if args.titles:
        titles.extend(args.titles)
    if args.input:
        titles.extend(read_titles_from_file(args.input))
    elif os.path.exists(DEFAULT_INPUT_FILE):
        titles.extend(read_titles_from_file(DEFAULT_INPUT_FILE))

    if not titles:
        sys.stderr.write("No titles provided. Use --titles or --input.\n")
        return 1

    results = [fetch_summary(title, lang=args.lang, prefer_media=args.prefer_media) for title in titles]

    if args.format == "json":
        write_json(results, args.output)
    else:
        write_csv(results, args.output)

    errors = [r for r in results if r.status != "ok"]
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
