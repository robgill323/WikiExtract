"""Streamlit UI for fetching Wikipedia summaries."""
from __future__ import annotations

import io
import json
import os
from typing import Iterable, List

import streamlit as st

from fetch_wikipedia_summaries import (
    DEFAULT_INPUT_FILE,
    SummaryResult,
    fetch_summary,
    read_titles_from_file,
    strip_html,
)


def load_default_titles() -> List[str]:
    """Load titles from the default file if it exists; otherwise return an empty list."""
    if os.path.exists(DEFAULT_INPUT_FILE):
        try:
            return read_titles_from_file(DEFAULT_INPUT_FILE)
        except OSError:
            return []
    return []


def parse_uploaded_titles(upload) -> List[str]:
    if upload is None:
        return []
    try:
        content = upload.getvalue().decode("utf-8", errors="ignore")
    except Exception:
        return []
    return [line.strip() for line in content.splitlines() if line.strip()]


def parse_manual_titles(text: str) -> List[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def dedupe_preserve_order(titles: Iterable[str]) -> List[str]:
    seen = set()
    ordered: List[str] = []
    for title in titles:
        if title not in seen:
            seen.add(title)
            ordered.append(title)
    return ordered


def display_rows(results: Iterable[SummaryResult]) -> List[dict]:
    rows: List[dict] = []
    for res in results:
        row = dict(res.__dict__)
        if row.get("display_title"):
            row["display_title"] = strip_html(str(row["display_title"]))
        rows.append(row)
    return rows


def results_to_json(results: Iterable[SummaryResult]) -> str:
    return json.dumps([res.__dict__ for res in results], ensure_ascii=False, indent=2)


def results_to_csv(results: Iterable[SummaryResult]) -> str:
    buffer = io.StringIO()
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
    import csv

    csv_writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    csv_writer.writeheader()
    for res in results:
        csv_writer.writerow(res.__dict__)
    return buffer.getvalue()


def main() -> None:
    st.set_page_config(page_title="Wikipedia Summaries", layout="wide")
    st.title("Wikipedia Summaries Explorer")
    st.caption(
        "Enter titles manually or upload a text file (one title per line) and fetch summaries via the Wikipedia APIs."
    )

    default_titles = load_default_titles()
    manual_input = st.text_area(
        "Titles (one per line)",
        value="\n".join(default_titles),
        height=180,
        placeholder="e.g. The Matrix\nInception\nThe Mandalorian",
    )
    uploaded_file = st.file_uploader("Or upload a .txt file", type=["txt"])
    lang = st.text_input("Language code", value="en", max_chars=5)

    if st.button("Fetch summaries"):
        all_titles = dedupe_preserve_order(
            parse_manual_titles(manual_input) + parse_uploaded_titles(uploaded_file)
        )
        if not all_titles:
            st.warning("Please provide at least one title.")
            st.stop()

        progress = st.progress(0, text="Fetching summaries...")
        results: List[SummaryResult] = []
        for idx, title in enumerate(all_titles, start=1):
            results.append(fetch_summary(title, lang=lang or "en", prefer_media=True))
            progress.progress(idx / len(all_titles), text=f"Fetched {idx}/{len(all_titles)}")
        progress.empty()

        status_counts = {}
        for res in results:
            status_counts[res.status] = status_counts.get(res.status, 0) + 1

        st.success(
            f"Completed fetching {len(results)} titles. Status breakdown: "
            + ", ".join(f"{k}: {v}" for k, v in status_counts.items())
        )

        table_data = display_rows(results)
        st.dataframe(table_data, use_container_width=True, hide_index=True)

        json_payload = results_to_json(results)
        csv_payload = results_to_csv(results)

        st.download_button(
            "Download JSON",
            data=json_payload,
            file_name="summaries.json",
            mime="application/json",
        )
        st.download_button(
            "Download CSV",
            data=csv_payload,
            file_name="summaries.csv",
            mime="text/csv",
        )

        errors = [res for res in results if res.status != "ok"]
        if errors:
            st.subheader("Errors")
            for err in errors:
                st.write(f"{err.title}: {err.status} ({err.error})")


if __name__ == "__main__":
    main()
