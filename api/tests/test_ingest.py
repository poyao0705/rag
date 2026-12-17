import asyncio
import copy
import hashlib
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import bs4
import httpx
import pytest
from openai import APIError, AsyncOpenAI
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql import Delete, Select

from core.embeddings import EMBEDDING_DIM
from documents.schemas import ProvisionBase
from scripts import ingest as ingest_module
from scripts.helpers.extraction import (
    _extract_annex_title,
    _extract_division_title,
    _is_data_table,
    _provision_key,
    clean_block_text,
    clean_soup,
    extract_provisions,
)
from scripts.ingest import (
    CELLAR_CELEX_BASE_URL,
    SOURCES,
    _chunk_provision,
    _to_provision,
    fetch_source_html,
    ingest_source,
)

CACHE_DIR = Path(tempfile.gettempdir()) / "eu_ai_act"


def test_preserves_exponent_and_cleans_footnote_parens() -> None:
    html = """
    <html><body>
      <div id="enc_1">
        <div id="cpt_V">
          <p class="title-division-1">CHAPTER V</p>
          <p class="title-division-2">GENERAL-PURPOSE AI MODELS</p>
          <div id="cpt_V.sct_1">
            <p class="title-division-1">SECTION 1</p>
            <p class="title-division-2">Classification rules</p>
            <div id="art_51">
              <p class="title-article-norm">Article 51</p>
              <div id="art_51.tit_1"><p class="stitle-article-norm">Classification</p></div>
              <p class="norm">Threshold is greater than 10<span class="superscript">25</span>.</p>
              <p class="norm">Council\xa0(<a href="#E0001" id="src.E0001"><span class="superscript">1</span></a>) rules.</p>
            </div>
          </div>
        </div>
      </div>
    </body></html>
    """
    provs = extract_provisions(html, "consolidated", "https://example.com")
    assert len(provs) == 1
    p = provs[0]
    assert p["chapter_number"] == "V"
    assert p["chapter_title"] == "GENERAL-PURPOSE AI MODELS"
    assert p["section_number"] == "1"
    assert p["section_title"] == "Classification rules"
    assert p["article_number"] == "51"
    assert "10^25." in p["content"]
    assert "()" not in p["content"]
    assert "Council rules." in p["content"]


def test_deleted_modref_replaced_and_normal_modref_stripped() -> None:
    html = """
    <html><body>
      <div id="enc_1">
        <div id="cpt_III">
          <p class="title-division-2">HIGH-RISK AI SYSTEMS</p>
          <div id="art_10">
            <p class="title-article-norm">Article 10</p>
            <div id="art_10.tit_1"><p class="stitle-article-norm">Data governance</p></div>
            <p class="modref"><a title="32026R1744: REPLACED">▼M1</a></p>
            <p class="norm">4. Data sets.</p>
            <p class="modref"><a title="32026R1744: DELETED">▼M1</a> —————</p>
            <p class="norm">6. Next paragraph.</p>
          </div>
        </div>
      </div>
    </body></html>
    """
    provs = extract_provisions(html, "consolidated", "https://example.com")
    content = provs[0]["content"]
    assert "▼M1" not in content
    assert "[Deleted by 32026R1744]" in content
    assert "4. Data sets." in content
    assert "6. Next paragraph." in content


def test_annex_title_fallbacks_and_data_table_formatting() -> None:
    html = """
    <html><body>
      <div id="anx_X">
        <p class="title-annex-1">ANNEX X</p>
        <p class="title-annex-1">Large-scale IT systems</p>
        <p class="norm">Body text.</p>
      </div>
      <div id="anx_XIV">
        <p class="title-annex-1">ANNEX XIV</p>
        <p class="norm">Codes for notified bodies</p>
        <table>
          <tr><td><p>AIP 0102</p></td><td><p>Annex I point 2</p></td></tr>
          <tr><td><p>AIP 0103</p></td><td><p>Annex I point 3</p></td></tr>
        </table>
      </div>
    </body></html>
    """
    provs = extract_provisions(html, "consolidated", "https://example.com")
    by_num = {p["annex_number"]: p for p in provs}
    assert by_num["X"]["title"] == "Large-scale IT systems"
    assert by_num["XIV"]["title"] == "Codes for notified bodies"
    assert "AIP 0102 | Annex I point 2" in by_num["XIV"]["content"]
    assert "AIP 0103 | Annex I point 3" in by_num["XIV"]["content"]


@pytest.mark.parametrize("source", SOURCES, ids=lambda s: s["version"])
def test_full_cached_eu_ai_act_invariants(source: dict[str, str]) -> None:
    version = source["version"]
    celex_id = source["celex_id"]
    cache_path = CACHE_DIR / f"{version}_{celex_id}.xhtml"
    if not cache_path.exists():
        pytest.skip(
            f"Run `uv run --project api python -m scripts.ingest --dry-run` to cache {cache_path}"
        )

    html = cache_path.read_text(encoding="utf-8")
    provs = extract_provisions(html, version, f"https://example.com/{celex_id}")

    # Zero uncaptured non-heading nodes inside enacting terms (#enc_1)
    # assert find_leftover_enc_text(html) == []

    arts = [p for p in provs if p["section_type"] == "article"]
    anxs = [p for p in provs if p["section_type"] == "annex"]
    rcts = [p for p in provs if p["section_type"] == "recital"]

    if version == "original":
        assert (len(rcts), len(arts), len(anxs)) == (180, 113, 13)
    else:
        assert (len(rcts), len(arts), len(anxs)) == (0, 119, 14)

    # All required titles & hierarchy metadata populated
    assert all(a["chapter_number"] and a["chapter_title"] for a in arts)
    assert all(a["section_title"] for a in arts if a["section_number"])
    assert all(x["title"] != f"Annex {x['annex_number']}" for x in anxs)

    # Zero leaked amendment arrows or empty footnote parens
    for p in provs:
        assert "▼" not in p["content"]
        assert "►" not in p["content"]
        assert "()" not in p["content"]

    # Key regulatory checks
    art_by_num = {a["article_number"]: a for a in arts}
    assert art_by_num["1"]["title"] == "Subject matter"
    assert "10^25" in art_by_num["51"]["content"]

    if version == "consolidated":
        assert "[Deleted by 32026R1744]" in art_by_num["10"]["content"]
        anx14 = next(x for x in anxs if x["annex_number"] == "XIV")
        assert "AIP 0102 |" in anx14["content"]


# ---------------------------------------------------------------------------
# Extraction helper branch coverage
# ---------------------------------------------------------------------------


def test_clean_soup_handles_deleted_modref_without_celex_and_noise() -> None:
    html = """
    <html><body>
      <hr class="separator-annex"/>
      <p class="oj-note">Footnote body</p>
      <p class="footnote">Consolidated footnote</p>
      <p class="arrow">►</p>
      <p class="modref"><a title=": DELETED">▼M1</a></p>
      <p>Keep <a id="ntc1-x">(<span class="oj-super oj-note-tag">1</span>)</a>10<span class="oj-super">25</span></p>
    </body></html>
    """
    soup = clean_soup(html)
    text = soup.get_text(" ", strip=True)
    assert "[Deleted]" in text
    assert "Footnote body" not in text
    assert "Consolidated footnote" not in text
    assert "►" not in text
    assert "(1)" not in text
    assert "10 ^25" in text or "10^25" in text


def test_is_data_table_and_clean_block_text_branches() -> None:
    # 1-row layout table (not a data table) vs multi-row data table (with tbody)
    html = """
    <div id="art_5">
      <p class="oj-normal">1.\nIntro line<br/>continued.</p>
      <table><tbody>
        <tr><td><p>(a)</p></td><td><p>prohibited practice</p></td></tr>
      </tbody></table>
      <table><tbody>
        <tr><td><p>Col A</p></td><td><p>Col B</p></td></tr>
        <tr><td><p>Val 1</p></td><td><p>Val 2</p></td></tr>
      </tbody></table>
      <p>—</p><p>dash item</p>
    </div>
    """
    soup = bs4.BeautifulSoup(html, "html.parser")
    tables = soup.find_all("table")
    assert _is_data_table(tables[0]) is False
    assert _is_data_table(tables[1]) is True

    art = soup.find("div", id="art_5")
    assert isinstance(art, bs4.Tag)
    out = clean_block_text(art)
    assert "(a) prohibited practice" in out
    assert "Col A | Col B" in out
    assert "Val 1 | Val 2" in out
    assert "— dash item" in out


def test_division_title_and_annex_title_all_branches() -> None:
    # Original OJ division title + missing division title
    oj_html = """
    <div id="cpt_I">
      <div class="eli-title"><p class="oj-ti-section-2">GENERAL PROVISIONS</p></div>
    </div>
    <div id="cpt_II"><p>No title class here</p></div>
    """
    oj_soup = bs4.BeautifulSoup(oj_html, "html.parser")
    cpt1 = oj_soup.find("div", id="cpt_I")
    cpt2 = oj_soup.find("div", id="cpt_II")
    assert isinstance(cpt1, bs4.Tag) and isinstance(cpt2, bs4.Tag)
    assert _extract_division_title(cpt1) == "GENERAL PROVISIONS"
    assert _extract_division_title(cpt2) is None

    # Annex with empty spacer <p> before subtitle, and annex with no subtitle at all
    anx_html = """
    <div id="anx_II">
      <p class="title-annex-1">ANNEX II</p>
      <p>   </p>
      <p class="norm">Criminal offences list</p>
    </div>
    <div id="anx_XV">
      <p class="title-annex-1">ANNEX XV</p>
    </div>
    <div id="anx_XVI"></div>
    """
    anx_soup = bs4.BeautifulSoup(anx_html, "html.parser")
    anx2 = anx_soup.find("div", id="anx_II")
    anx15 = anx_soup.find("div", id="anx_XV")
    anx16 = anx_soup.find("div", id="anx_XVI")
    assert (
        isinstance(anx2, bs4.Tag)
        and isinstance(anx15, bs4.Tag)
        and isinstance(anx16, bs4.Tag)
    )
    assert _extract_annex_title(anx2, "II") == "Criminal offences list"
    assert _extract_annex_title(anx15, "XV") == "Annex XV"
    assert _extract_annex_title(anx16, "XVI") == "Annex XVI"


def test_extract_provisions_recital_bare_article_and_provision_key() -> None:
    html = """
    <html><body>
      <div id="rct_1"><p>(1) First recital text.</p></div>
      <div id="art_4a"><p>Article 4a</p><p>Standalone article without tit_1 or chapter.</p></div>
      <div id="art_1">
        <p>Article 1</p>
        <div id="art_1.tit_1"><p>Subject matter`</p></div>
        <p>1. Purpose.</p>
      </div>
      <div id="anx_I">
        <p class="oj-doc-ti">ANNEX I</p>
        <p class="oj-doc-ti">Harmonisation legislation</p>
        <p>Item 1.</p>
      </div>
    </body></html>
    """
    provs = extract_provisions(html, "original", "https://example.com")
    keys = [_provision_key(p) for p in provs]
    assert keys == [("recital", "1"), ("article", "4a"), ("article", "1"), ("annex", "I")]

    by_key = {_provision_key(p): p for p in provs}
    assert by_key[("recital", "1")]["title"] == "Recital 1"
    assert by_key[("article", "4a")]["title"] == "Article 4a"
    assert by_key[("article", "4a")]["chapter_number"] is None
    assert by_key[("article", "1")]["title"] == "Subject matter"


# ---------------------------------------------------------------------------
# _to_provision & _chunk_provision branch coverage
# ---------------------------------------------------------------------------


def test_to_provision_maps_all_section_types() -> None:
    art = _to_provision(
        {
            "section_type": "article",
            "article_number": "50",
            "chapter_number": "IV",
            "chapter_title": "TRANSPARENCY",
            "title": "Transparency obligations",
            "content": "Article 50\nTransparency obligations\n1. Providers...",
        }
    )
    anx = _to_provision(
        {
            "section_type": "annex",
            "annex_number": "III",
            "title": "High-risk AI systems",
            "content": "ANNEX III\nHigh-risk AI systems\n1. Biometrics",
        }
    )
    rct = _to_provision(
        {
            "section_type": "recital",
            "recital_number": 7,
            "title": "Recital 7",
            "content": "(7) Fundamental rights.",
        }
    )

    assert art.eli_id == "art_50"
    assert anx.eli_id == "anx_III"
    assert rct.eli_id == "rct_7" and rct.recital_number == 7


def test_chunk_provision_strips_duplicate_headers_splits_long_and_handles_empty() -> None:
    # Multi-chunk article: header prepended to every chunk, no duplicate title on chunk 0
    long_body = "\n".join(
        f"{i}. Providers of AI systems shall maintain thorough technical documentation and compliance records."
        for i in range(1, 50)
    )
    art = ProvisionBase(
        eli_id="art_5",
        section_type="article",
        article_number="5",
        chapter_number="II",
        title="Prohibited AI practices",
        content=f"Article 5\nProhibited AI practices'\n{long_body}",
    )
    art_chunks = _chunk_provision(art, "consolidated", "https://example.com")
    assert len(art_chunks) > 1
    assert [c.chunk_index for c in art_chunks] == list(range(len(art_chunks)))
    for c in art_chunks:
        assert c.content.startswith("Article 5 — Prohibited AI practices\n")
        assert c.document_version == "consolidated"
        assert c.article_number == "5"
        assert c.chapter_number == "II"
    assert art_chunks[0].content.count("Prohibited AI practices") == 1

    # Annex with empty body after title lines -> still emits 1 header-only chunk
    empty_anx = ProvisionBase(
        eli_id="anx_XIV",
        section_type="annex",
        annex_number="XIV",
        title="Codes",
        content="ANNEX XIV\nCodes",
    )
    anx_chunks = _chunk_provision(empty_anx, "consolidated", "https://example.com")
    assert len(anx_chunks) == 1
    assert anx_chunks[0].content == "Annex XIV — Codes"

    # Recital
    rct = ProvisionBase(
        eli_id="rct_1",
        section_type="recital",
        recital_number=1,
        title="Recital 1",
        content="(1) Purpose of this Regulation.",
    )
    rct_chunks = _chunk_provision(rct, "original", "https://example.com")
    assert len(rct_chunks) == 1
    assert rct_chunks[0].content == "Recital 1\n(1) Purpose of this Regulation."


# ---------------------------------------------------------------------------
# Stateful in-memory DB & fake OpenAI helpers for end-to-end ingest tests
# ---------------------------------------------------------------------------


SAMPLE_HTML_V1 = """
<html><body>
  <div id="rct_1"><p>(1) First recital.</p></div>
  <div id="enc_1">
    <div id="cpt_II">
      <p class="title-division-2">PROHIBITED AI PRACTICES</p>
      <div id="art_5">
        <p class="title-article-norm">Article 5</p>
        <div id="art_5.tit_1"><p class="stitle-article-norm">Prohibited AI practices</p></div>
        {art5_body}
      </div>
    </div>
  </div>
  <div id="anx_III">
    <p class="title-annex-1">ANNEX III</p>
    <p class="title-annex-2">High-risk AI systems</p>
    <p class="norm">1. Biometrics.</p>
  </div>
</body></html>
"""


def _make_html(num_art5_paragraphs: int, extra_note: str = "") -> str:
    body = "\n".join(
        f'<p class="norm">{i}. Prohibited AI practice clause {i} {extra_note} '
        + ("covering manipulation and social scoring safeguards. " * 6)
        + "</p>"
        for i in range(1, num_art5_paragraphs + 1)
    )
    return SAMPLE_HTML_V1.format(art5_body=body)


def _deterministic_vector(text: str) -> list[float]:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    seed = int.from_bytes(digest[:4], "big") / 1_000_000.0
    return [seed] + [0.0] * (EMBEDDING_DIM - 1)


class FakeEmbeddingClient:
    """Deterministic fake AsyncOpenAI client (no real model/network calls)."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.closed = False

    @property
    def embeddings(self) -> Any:
        return self

    async def create(
        self,
        *,
        model: str,
        input: list[str],
        dimensions: int,
    ) -> Any:
        self.calls.append(list(input))
        return SimpleNamespace(
            data=[
                SimpleNamespace(index=i, embedding=_deterministic_vector(text))
                for i, text in enumerate(input)
            ]
        )

    async def __aenter__(self) -> "FakeEmbeddingClient":
        return self

    async def __aexit__(self, *args: object) -> None:
        self.closed = True


class InMemoryDB:
    """Minimal transactional in-memory store executing ingest.py's SQL statements."""

    def __init__(
        self,
        *,
        force_none_act_id: bool = False,
        force_none_provision_id: bool = False,
    ) -> None:
        self.acts: dict[str, dict[str, Any]] = {}
        self.provisions: dict[tuple[int, str], dict[str, Any]] = {}
        self.chunks: dict[tuple[int, int], dict[str, Any]] = {}
        self._next_act_id = 1
        self._next_prov_id = 1
        self._next_chunk_id = 1
        self.commits = 0
        self.force_none_act_id = force_none_act_id
        self.force_none_provision_id = force_none_provision_id

    def snapshot(self) -> dict[str, Any]:
        return {
            "acts": copy.deepcopy(self.acts),
            "provisions": copy.deepcopy(self.provisions),
            "chunks": copy.deepcopy(self.chunks),
        }

    def _upsert_row(
        self,
        table_name: str,
        values: dict[str, Any],
        acts: dict[str, dict[str, Any]],
        provisions: dict[tuple[int, str], dict[str, Any]],
        counters: dict[str, int],
    ) -> int | None:
        if table_name == "acts":
            if self.force_none_act_id:
                return None
            version = values["version"]
            if version in acts:
                acts[version].update(values)
                return acts[version]["id"]
            act_id = counters["act"]
            counters["act"] += 1
            acts[version] = {"id": act_id, **values}
            return act_id

        if table_name == "provisions":
            if self.force_none_provision_id:
                return None
            key = (values["act_id"], values["eli_id"])
            if key in provisions:
                provisions[key].update(values)
                return provisions[key]["id"]
            prov_id = counters["prov"]
            counters["prov"] += 1
            provisions[key] = {"id": prov_id, **values}
            return prov_id

        raise AssertionError(f"Unexpected scalar statement on {table_name}")

    def sessionmaker(self) -> async_sessionmaker[AsyncSession]:
        db = self

        class _Session:
            def __init__(self) -> None:
                self._acts = copy.deepcopy(db.acts)
                self._provisions = copy.deepcopy(db.provisions)
                self._chunks = copy.deepcopy(db.chunks)
                self._counters = {
                    "act": db._next_act_id,
                    "prov": db._next_prov_id,
                    "chunk": db._next_chunk_id,
                }

            async def __aenter__(self) -> "_Session":
                return self

            async def __aexit__(self, *args: object) -> None:
                return None

            async def scalar(self, stmt: Any) -> Any:
                if isinstance(stmt, Select):
                    params = stmt.compile(dialect=postgresql.dialect()).params
                    row = self._acts.get(params["version_1"])
                    if row and row["content_hash"] == params["content_hash_1"]:
                        return row["id"]
                    return None

                values = {
                    c.name: getattr(param, "value", None)
                    for c, param in stmt._values.items()
                }
                return db._upsert_row(
                    stmt.table.name,
                    values,
                    self._acts,
                    self._provisions,
                    self._counters,
                )

            async def execute(self, stmt: Any) -> None:
                table_name = stmt.table.name
                if isinstance(stmt, Delete):
                    assert table_name == "chunks"
                    params = stmt.compile(dialect=postgresql.dialect()).params
                    prov_id = params["provision_id_1"]
                    min_idx = params["chunk_index_1"]
                    for k in [
                        k
                        for k in self._chunks
                        if k[0] == prov_id and k[1] >= min_idx
                    ]:
                        del self._chunks[k]
                    return

                if table_name == "chunks":
                    for raw_row in stmt._multi_values[0]:
                        row = {
                            getattr(k, "name", k): v for k, v in raw_row.items()
                        }
                        key = (row["provision_id"], row["chunk_index"])
                        if key in self._chunks:
                            self._chunks[key].update(row)
                        else:
                            chunk_id = self._counters["chunk"]
                            self._counters["chunk"] += 1
                            self._chunks[key] = {"id": chunk_id, **row}
                    return

                raise AssertionError(f"Unexpected execute statement on {table_name}")

            async def commit(self) -> None:
                db.acts = self._acts
                db.provisions = self._provisions
                db.chunks = self._chunks
                db._next_act_id = self._counters["act"]
                db._next_prov_id = self._counters["prov"]
                db._next_chunk_id = self._counters["chunk"]
                db.commits += 1

        return cast(async_sessionmaker[AsyncSession], _Session)


_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _mock_http_client(
    html_by_celex: dict[str, str], status: int = 200
) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        celex = request.url.path.rsplit("/", 1)[-1]
        if status != 200:
            return httpx.Response(status, request=request)
        return httpx.Response(200, text=html_by_celex[celex], request=request)

    return _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------------------
# fetch_source_html, ingest_source, idempotency, skip-on-hash, and main()
# ---------------------------------------------------------------------------


def test_fetch_source_html_success_and_error() -> None:
    async def _run() -> None:
        async with _mock_http_client({"32024R1689": "<html>ok</html>"}) as client:
            text, url = await fetch_source_html(client, "original", "32024R1689")
            assert text == "<html>ok</html>"
            assert url == f"{CELLAR_CELEX_BASE_URL}/32024R1689"

        async with _mock_http_client({}, status=503) as bad_client:
            with pytest.raises(httpx.HTTPStatusError):
                await fetch_source_html(bad_client, "original", "32024R1689")

    asyncio.run(_run())


def test_ingest_source_skips_when_content_hash_matches_and_is_idempotent() -> None:
    html = _make_html(num_art5_paragraphs=12)
    source = {"version": "original", "celex_id": "32024R1689"}
    db = InMemoryDB()
    fake_openai = FakeEmbeddingClient()

    async def _run() -> None:
        async with _mock_http_client({"32024R1689": html}) as http_client:
            # Run 1: fresh ingest
            await ingest_source(
                http_client,
                cast(AsyncOpenAI, fake_openai),
                db.sessionmaker(),
                source,
            )
            assert db.commits == 1
            assert len(db.acts) == 1
            assert len(db.provisions) == 3  # rct_1, art_5, anx_III
            assert len(db.chunks) > 3  # art_5 split into multiple chunks
            assert len(fake_openai.calls) >= 1

            # Verify every chunk's embedding matches its own content (no misalignment)
            for row in db.chunks.values():
                assert row["embedding"] == _deterministic_vector(row["content"])

            snap_after_run1 = db.snapshot()
            embed_calls_after_run1 = len(fake_openai.calls)

            # Run 2: exact same HTML -> skipped completely (0 new embed calls, 0 commits, identical DB)
            await ingest_source(
                http_client,
                cast(AsyncOpenAI, fake_openai),
                db.sessionmaker(),
                source,
            )
            assert db.commits == 1
            assert len(fake_openai.calls) == embed_calls_after_run1
            assert db.snapshot() == snap_after_run1

    asyncio.run(_run())


def test_ingest_source_reingests_on_hash_change_and_prunes_stale_chunks() -> None:
    html_v1 = _make_html(num_art5_paragraphs=18, extra_note="v1")
    html_v2 = _make_html(num_art5_paragraphs=2, extra_note="v2")
    source = {"version": "consolidated", "celex_id": "02024R1689-20260727"}
    db = InMemoryDB()
    fake_openai = FakeEmbeddingClient()

    async def _run() -> None:
        # Run 1: large art_5 produces multiple chunks
        async with _mock_http_client({"02024R1689-20260727": html_v1}) as client_v1:
            await ingest_source(
                client_v1, cast(AsyncOpenAI, fake_openai), db.sessionmaker(), source
            )
        act_id_v1 = db.acts["consolidated"]["id"]
        art5_prov_id_v1 = db.provisions[(act_id_v1, "art_5")]["id"]
        art5_chunks_v1 = [k for k in db.chunks if k[0] == art5_prov_id_v1]
        assert len(art5_chunks_v1) > 1

        # Run 2: updated HTML shrinks art_5 to 1 chunk -> same act/provision IDs, stale chunks pruned
        async with _mock_http_client({"02024R1689-20260727": html_v2}) as client_v2:
            await ingest_source(
                client_v2, cast(AsyncOpenAI, fake_openai), db.sessionmaker(), source
            )
        assert db.acts["consolidated"]["id"] == act_id_v1
        assert db.provisions[(act_id_v1, "art_5")]["id"] == art5_prov_id_v1
        art5_chunks_v2 = [k for k in db.chunks if k[0] == art5_prov_id_v1]
        assert len(art5_chunks_v2) == 1
        assert "v2" in db.chunks[(art5_prov_id_v1, 0)]["content"]

        # Run 3: repeat updated HTML -> identical outcome (skipped)
        snap_v2 = db.snapshot()
        commits_v2 = db.commits
        async with _mock_http_client({"02024R1689-20260727": html_v2}) as client_v2:
            await ingest_source(
                client_v2, cast(AsyncOpenAI, fake_openai), db.sessionmaker(), source
            )
        assert db.commits == commits_v2
        assert db.snapshot() == snap_v2

    asyncio.run(_run())


def test_ingest_source_raises_if_returning_id_is_none() -> None:
    html = _make_html(num_art5_paragraphs=1)
    source = {"version": "original", "celex_id": "32024R1689"}

    async def _run() -> None:
        async with _mock_http_client({"32024R1689": html}) as http_client:
            with pytest.raises(RuntimeError, match="Failed to upsert act"):
                await ingest_source(
                    http_client,
                    cast(AsyncOpenAI, FakeEmbeddingClient()),
                    InMemoryDB(force_none_act_id=True).sessionmaker(),
                    source,
                )

            with pytest.raises(RuntimeError, match="Failed to upsert provision"):
                await ingest_source(
                    http_client,
                    cast(AsyncOpenAI, FakeEmbeddingClient()),
                    InMemoryDB(force_none_provision_id=True).sessionmaker(),
                    source,
                )

    asyncio.run(_run())


def test_main_runs_all_sources_and_is_repeatable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = InMemoryDB()
    fake_openai = FakeEmbeddingClient()
    disposed = {"count": 0}

    class FakeEngine:
        async def dispose(self) -> None:
            disposed["count"] += 1

    html_map = {
        "32024R1689": _make_html(num_art5_paragraphs=4, extra_note="orig"),
        "02024R1689-20260727": _make_html(num_art5_paragraphs=4, extra_note="cons"),
    }

    monkeypatch.setattr(ingest_module, "setup_logging", lambda **_: None)
    monkeypatch.setattr(ingest_module, "create_db_engine", lambda: FakeEngine())
    monkeypatch.setattr(ingest_module, "create_sessionmaker", lambda _: db.sessionmaker())
    monkeypatch.setattr(ingest_module, "create_openai_client", lambda: fake_openai)
    monkeypatch.setattr(
        ingest_module.httpx,
        "AsyncClient",
        lambda **_: _mock_http_client(html_map),
    )

    # First full script run
    asyncio.run(ingest_module.main())
    assert set(db.acts.keys()) == {"original", "consolidated"}
    assert disposed["count"] == 1
    snap_first_run = db.snapshot()
    embed_calls_first_run = len(fake_openai.calls)

    # Second full script run -> exact same DB outcome, zero new embedding calls
    asyncio.run(ingest_module.main())
    assert disposed["count"] == 2
    assert db.snapshot() == snap_first_run
    assert len(fake_openai.calls) == embed_calls_first_run


def test_main_exits_cleanly_on_http_and_openai_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    disposed = {"count": 0}

    class FakeEngine:
        async def dispose(self) -> None:
            disposed["count"] += 1

    monkeypatch.setattr(ingest_module, "setup_logging", lambda **_: None)
    monkeypatch.setattr(ingest_module, "create_db_engine", lambda: FakeEngine())
    monkeypatch.setattr(
        ingest_module, "create_sessionmaker", lambda _: InMemoryDB().sessionmaker()
    )
    monkeypatch.setattr(
        ingest_module, "create_openai_client", lambda: FakeEmbeddingClient()
    )

    # 1. HTTP error -> SystemExit(1) + engine disposed
    monkeypatch.setattr(
        ingest_module.httpx,
        "AsyncClient",
        lambda **_: _mock_http_client({}, status=500),
    )
    with pytest.raises(SystemExit) as exc_http:
        asyncio.run(ingest_module.main())
    assert exc_http.value.code == 1
    assert disposed["count"] == 1

    # 2. OpenAI APIError -> SystemExit(1) + engine disposed
    async def fail_ingest(*args: object, **kwargs: object) -> None:
        req = cast(Any, httpx.Request("POST", "https://api.openai.com/v1/embeddings"))
        raise APIError("rate limit", req, body=None)

    monkeypatch.setattr(
        ingest_module.httpx,
        "AsyncClient",
        lambda **_: _mock_http_client({}),
    )
    monkeypatch.setattr(ingest_module, "ingest_source", fail_ingest)
    with pytest.raises(SystemExit) as exc_api:
        asyncio.run(ingest_module.main())
    assert exc_api.value.code == 1
    assert disposed["count"] == 2
