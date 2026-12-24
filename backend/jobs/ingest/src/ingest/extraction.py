import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Required, TypedDict

import bs4
import httpx

CELLAR_CELEX_BASE_URL = "https://publications.europa.eu/resource/celex"
HEADERS = {"Accept": "application/xhtml+xml", "Accept-Language": "eng"}
SOURCES = {
    "original": "32024R1689",
    "consolidated": "02024R1689-20260727",
}

NOISE_SELECTOR = 'hr, p.oj-note, p.footnote, p.arrow, a[id^="ntc"], a[id^="src."]'


class ExtractedProvision(TypedDict, total=False):
    section_type: Required[str]
    title: Required[str]
    content: Required[str]
    document_version: str
    source_url: str
    recital_number: int | None
    article_number: str | None
    annex_number: str | None
    chapter_number: str | None
    chapter_title: str | None
    section_number: str | None
    section_title: str | None


def clean_soup(html: str) -> bs4.BeautifulSoup:
    soup = bs4.BeautifulSoup(html, "html.parser")
    for tag in soup.select(NOISE_SELECTOR):
        tag.decompose()
    for modref in soup.select("p.modref"):
        link = modref.find("a")
        title = str(link.get("title", "")) if link else ""
        if "DELETED" in title:
            celex = title.split(":", 1)[0].strip()
            modref.replace_with(
                f"\n[Deleted by {celex}]\n" if celex else "\n[Deleted]\n"
            )
        else:
            modref.decompose()
    for sup in soup.select("span.oj-super, span.superscript"):
        sup.replace_with(f"^{sup.get_text(strip=True)}")
    return soup


def _normalize_line(text: str) -> str:
    text = text.replace("\xa0", " ")
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"\s+\^", "^", text)
    text = re.sub(r"\s+([,.;:])", r"\1", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def clean_text(el: bs4.Tag) -> str:
    return _normalize_line(el.get_text(" ", strip=True))


def _is_data_table(table: bs4.Tag) -> bool:
    tbody = table.find("tbody", recursive=False)
    container = tbody if isinstance(tbody, bs4.Tag) else table
    return len(container.find_all("tr", recursive=False)) > 1


def clean_block_text(el: bs4.Tag) -> str:
    parts: list[str] = []

    def walk(node: bs4.element.PageElement) -> None:
        if isinstance(node, bs4.element.NavigableString):
            parts.append(str(node))
            return
        if not isinstance(node, bs4.Tag):
            return
        if node.name == "tr":
            table = node.find_parent("table")
            if isinstance(table, bs4.Tag) and _is_data_table(table):
                cells = [
                    clean_text(td)
                    for td in node.find_all(["td", "th"], recursive=False)
                ]
                parts.append("\n" + " | ".join(c for c in cells if c) + "\n")
                return
        is_block = node.name in ("p", "div", "tr", "br")
        if is_block:
            parts.append("\n")
        for child in node.children:
            walk(child)
        if is_block:
            parts.append("\n")

    walk(el)
    lines = [_normalize_line(line) for line in "".join(parts).splitlines()]
    text = "\n".join(line for line in lines if line)
    return re.sub(r"(?m)^(\d+\.|[a-z]\.|\([a-z0-9]+\)|—|-)\n", r"\1 ", text)


def _extract_division_title(div: bs4.Tag) -> str | None:
    title_el = div.select_one(
        ":scope > div.eli-title p.oj-ti-section-2, :scope > p.title-division-2"
    )
    return clean_text(title_el) if title_el else None


def _extract_annex_title(div: bs4.Tag, anx_num: str) -> str:
    title_els = div.select("p.oj-doc-ti, p.title-annex-1, p.title-annex-2")
    if len(title_els) >= 2:
        return clean_text(title_els[-1])
    if title_els:
        nxt = title_els[0].find_next_sibling("p")
        while isinstance(nxt, bs4.Tag) and not clean_text(nxt):
            nxt = nxt.find_next_sibling("p")
        if isinstance(nxt, bs4.Tag):
            return clean_text(nxt)
    return f"Annex {anx_num}"


def extract_provisions(
    html: str, version: str, source_url: str
) -> list[ExtractedProvision]:
    soup = clean_soup(html)
    provisions: list[ExtractedProvision] = []

    for div in soup.find_all("div", id=re.compile(r"^rct_[0-9]+$")):
        raw_id = str(div["id"])
        try:
            num = int(raw_id.removeprefix("rct_"))
        except ValueError as exc:
            raise ValueError(f"Malformed recital id {raw_id!r}") from exc
        if num <= 0:
            continue
        provisions.append(
            {
                "document_version": version,
                "section_type": "recital",
                "recital_number": num,
                "title": f"Recital {num}",
                "content": clean_block_text(div),
                "source_url": source_url,
            }
        )

    for div in soup.find_all("div", id=re.compile(r"^art_[^.]+$")):
        art_id = str(div["id"])
        art_num = art_id.removeprefix("art_")
        tit_div = div.find("div", id=f"{art_id}.tit_1")
        cpt_div = div.find_parent("div", id=re.compile(r"^cpt_[IVX]+$"))
        sct_div = div.find_parent("div", id=re.compile(r"^cpt_[IVX]+\.sct_\d+$"))

        provisions.append(
            {
                "document_version": version,
                "section_type": "article",
                "chapter_number": str(cpt_div["id"]).removeprefix("cpt_")
                if cpt_div
                else None,
                "chapter_title": _extract_division_title(cpt_div) if cpt_div else None,
                "section_number": str(sct_div["id"]).split(".sct_", 1)[1]
                if sct_div
                else None,
                "section_title": _extract_division_title(sct_div) if sct_div else None,
                "article_number": art_num,
                "title": clean_text(tit_div).rstrip("`'")
                if tit_div
                else f"Article {art_num}",
                "content": clean_block_text(div),
                "source_url": source_url,
            }
        )

    for div in soup.find_all("div", id=re.compile(r"^anx_[IVX]+$")):
        anx_num = str(div["id"]).removeprefix("anx_")

        provisions.append(
            {
                "document_version": version,
                "section_type": "annex",
                "annex_number": anx_num,
                "title": _extract_annex_title(div, anx_num),
                "content": clean_block_text(div),
                "source_url": source_url,
            }
        )

    return provisions


def _provision_key(p: ExtractedProvision) -> tuple[str, str]:
    section = p["section_type"]
    num = (
        p.get("article_number")
        or p.get("annex_number")
        or str(p.get("recital_number", ""))
    )
    return (section, str(num))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch and inspect EU AI Act XHTML provision extraction."
    )
    parser.add_argument(
        "--version",
        choices=["original", "consolidated", "all"],
        default="all",
        help="Which version(s) to extract (default: all).",
    )
    parser.add_argument(
        "--provision",
        help="Inspect a specific provision (e.g. 'article:50', 'annex:III', 'recital:1').",
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="Optional directory to write <version>.json files for full inspection.",
    )
    args = parser.parse_args()

    selected = (
        list(SOURCES.items())
        if args.version == "all"
        else [(args.version, SOURCES[args.version])]
    )

    by_version: dict[str, list[ExtractedProvision]] = {}
    with httpx.Client(timeout=30.0, headers=HEADERS, follow_redirects=True) as client:
        for version, celex_id in selected:
            url = f"{CELLAR_CELEX_BASE_URL}/{celex_id}"
            resp = client.get(url)
            resp.raise_for_status()
            by_version[version] = extract_provisions(resp.text, version, url)

    for version, provs in by_version.items():
        counts = Counter(p["section_type"] for p in provs)
        total_chars = sum(len(p["content"]) for p in provs)
        print(
            f"\n[{version}] total={len(provs)} "
            f"(recitals={counts['recital']}, articles={counts['article']}, annexes={counts['annex']}) "
            f"| chars={total_chars:,}"
        )

        if args.provision:
            want_type, _, want_num = args.provision.partition(":")
            matches = [
                p for p in provs if _provision_key(p) == (want_type.lower(), want_num)
            ]
            for m in matches:
                print(json.dumps(m, indent=2, ensure_ascii=False))
        else:
            for key in [("article", "4"), ("article", "50"), ("annex", "III")]:
                match = next((p for p in provs if _provision_key(p) == key), None)
                if match:
                    preview = match["content"][:180].replace("\n", " / ")
                    print(f"  {key[0]} {key[1]} ({match['title']}): {preview}...")

        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            out_file = args.out / f"{version}.json"
            out_file.write_text(
                json.dumps(provs, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            print(f"  wrote {out_file}")

    if "original" in by_version and "consolidated" in by_version:
        orig = {
            _provision_key(p): p
            for p in by_version["original"]
            if p["section_type"] != "recital"
        }
        cons = {
            _provision_key(p): p
            for p in by_version["consolidated"]
            if p["section_type"] != "recital"
        }
        added = [f"{t} {n}" for t, n in cons if (t, n) not in orig]
        removed = [f"{t} {n}" for t, n in orig if (t, n) not in cons]
        modified = [
            f"{t} {n}"
            for t, n in orig
            if (t, n) in cons and orig[(t, n)]["content"] != cons[(t, n)]["content"]
        ]
        print("\n=== Original vs Consolidated (Articles & Annexes) ===")
        print(f"  Added ({len(added)}): {added}")
        print(f"  Removed ({len(removed)}): {removed}")
        print(f"  Modified ({len(modified)}): {modified}")


if __name__ == "__main__":
    main()
