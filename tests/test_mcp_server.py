import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from mcp.client.caching import CacheConfig
from pydantic import ValidationError
from pydantic_ai.exceptions import ContentFilterError, ModelAPIError, ModelHTTPError
from pydantic_ai.models.decision import (
    ChoiceAnswer,
    DecisionModelSettings,
    DecisionRequest,
    DecisionResponse,
    NoulAnswer,
)

import mcp_server.server as server_module
from mcp_server.catalog import CorpusCatalog
from mcp_server.risk import (
    RISK_TIER_ELI_IDS,
    DecisionClient,
    RiskProvision,
    RiskReferenceStore,
)
from mcp_server.server import (
    ServerState,
    build_classify_ai_risk_tool,
    build_get_provision_tool,
    build_search_tool,
    parse_args,
)
from rag_core.config import settings
from rag_core.documents.models import Act, Provision
from rag_core.documents.retrieval.contracts import (
    RetrievalFilters,
    RetrievalRequest,
    build_filter_conditions,
)
from rag_core.documents.schemas import Citation, build_eli_id, parse_section_type


class _NoopEmbedder:
    async def embed_query(self, query: str) -> list[float]:
        return [0.0]


class _NoopDecisionClient:
    async def decide(
        self, request: DecisionRequest, model_settings: DecisionModelSettings
    ) -> DecisionResponse:
        return DecisionResponse(model_name="gpt-6-luna", answers={})


def _make_state(
    catalog: CorpusCatalog,
    *,
    sessionmaker: Any = None,
    decision_model: DecisionClient | None = None,
    risk_store: RiskReferenceStore | None = None,
) -> ServerState:
    return ServerState(
        catalog=catalog,
        sessionmaker=sessionmaker or _fake_sessionmaker([]),
        embedder=_NoopEmbedder(),
        decision_model=decision_model or _NoopDecisionClient(),
        risk_store=risk_store or RiskReferenceStore.empty(),
    )


def test_build_filter_conditions_includes_original_recitals_when_enabled() -> None:
    conditions = build_filter_conditions(
        RetrievalFilters(
            document_version="consolidated",
            include_original_recitals=True,
        )
    )
    assert len(conditions) == 1
    sql = str(conditions[0].compile(compile_kwargs={"literal_binds": True}))
    assert "chunks.document_version = 'consolidated'" in sql
    assert "chunks.document_version = 'original'" in sql
    assert "chunks.section_type = 'recital'" in sql

    strict_conditions = build_filter_conditions(
        RetrievalFilters(
            document_version="consolidated",
            include_original_recitals=False,
        )
    )
    strict_sql = str(
        strict_conditions[0].compile(compile_kwargs={"literal_binds": True})
    )
    assert strict_sql == "chunks.document_version = 'consolidated'"


def test_build_search_tool_injects_enums_and_chapter_toc() -> None:
    catalog = CorpusCatalog(
        versions=("consolidated", "original"),
        chapters=(
            ("I", "GENERAL PROVISIONS"),
            ("III", "HIGH-RISK AI SYSTEMS"),
        ),
    )

    tool = build_search_tool(catalog)
    props = tool.parameters["properties"]

    assert props["document_version"]["anyOf"][0]["enum"] == [
        "consolidated",
        "original",
    ]
    assert props["document_version"]["default"] is None
    assert props["chapter_number"]["anyOf"][0]["enum"] == ["I", "III"]
    assert props["section_type"]["anyOf"][0]["enum"] == [
        "article",
        "annex",
        "recital",
    ]
    assert "top_k" not in props
    assert tool.description is not None
    assert "- I: GENERAL PROVISIONS" in tool.description
    assert "- III: HIGH-RISK AI SYSTEMS" in tool.description


def test_build_search_tool_handles_empty_catalog_without_empty_enums() -> None:
    tool = build_search_tool(CorpusCatalog(versions=(), chapters=()))
    props = tool.parameters["properties"]

    assert "enum" not in props["document_version"]["anyOf"][0]
    assert "enum" not in props["chapter_number"]["anyOf"][0]


def test_corpus_catalog_default_version_falls_back_when_consolidated_absent() -> None:
    catalog = CorpusCatalog(versions=("2025-01-01", "2024-06-13"), chapters=())
    assert catalog.default_version == "2025-01-01"


def test_mcp_client_lists_dynamic_schema_and_validates_filters() -> None:
    catalog = CorpusCatalog(
        versions=("consolidated", "original"),
        chapters=(("I", "GENERAL PROVISIONS"), ("III", "HIGH-RISK AI SYSTEMS")),
    )

    @asynccontextmanager
    async def test_lifespan(server: FastMCP) -> AsyncGenerator[dict[str, ServerState]]:
        server.add_tool(build_search_tool(catalog))
        yield {"state": _make_state(catalog)}

    test_server = FastMCP("test-eu-ai-act", lifespan=test_lifespan)

    async def _run() -> None:
        async with Client(test_server) as client:
            tools = await client.list_tools()
            assert [tool.name for tool in tools] == ["search_ai_act"]
            schema = tools[0].input_schema
            assert schema["properties"]["document_version"]["anyOf"][0]["enum"] == [
                "consolidated",
                "original",
            ]
            assert schema["properties"]["chapter_number"]["anyOf"][0]["enum"] == [
                "I",
                "III",
            ]

            with pytest.raises(ToolError, match="Unknown document_version"):
                await client.call_tool(
                    "search_ai_act",
                    {"query": "high risk", "document_version": "nonexistent"},
                )

            with pytest.raises(ToolError, match="Unknown chapter_number"):
                await client.call_tool(
                    "search_ai_act",
                    {"query": "high risk", "chapter_number": "99"},
                )

    asyncio.run(_run())


def test_mcp_search_routes_default_version_to_effective_corpus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = CorpusCatalog(versions=("consolidated", "original"), chapters=())
    captured_requests: list[RetrievalRequest] = []

    class _FakeHybridRetriever:
        def __init__(self, session: Any, embedder: Any) -> None:
            pass

        async def retrieve(self, request: RetrievalRequest) -> list[Any]:
            captured_requests.append(request)
            return []

    monkeypatch.setattr(server_module, "HybridRetriever", _FakeHybridRetriever)
    sessionmaker = _fake_sessionmaker([])

    @asynccontextmanager
    async def test_lifespan(server: FastMCP) -> AsyncGenerator[dict[str, ServerState]]:
        server.add_tool(build_search_tool(catalog))
        yield {"state": _make_state(catalog, sessionmaker=sessionmaker)}

    test_server = FastMCP("test-eu-ai-act", lifespan=test_lifespan)

    async def _run() -> None:
        async with Client(test_server) as client:
            await client.call_tool("search_ai_act", {"query": "deepfake"})
            await client.call_tool(
                "search_ai_act",
                {"query": "deepfake", "document_version": "consolidated"},
            )
            await client.call_tool(
                "search_ai_act",
                {"query": "deepfake", "document_version": "original"},
            )

    asyncio.run(_run())

    assert [req.filters for req in captured_requests] == [
        RetrievalFilters(
            document_version="consolidated",
            include_original_recitals=True,
        ),
        RetrievalFilters(
            document_version="consolidated",
            include_original_recitals=False,
        ),
        RetrievalFilters(
            document_version="original",
            include_original_recitals=False,
        ),
    ]


def test_build_get_provision_tool_injects_version_enum() -> None:
    catalog = CorpusCatalog(versions=("consolidated", "original"), chapters=())
    tool = build_get_provision_tool(catalog)
    props = tool.parameters["properties"]

    assert props["document_version"]["anyOf"][0]["enum"] == [
        "consolidated",
        "original",
    ]
    assert props["document_version"]["default"] is None
    assert props["section_type"]["enum"] == ["article", "annex", "recital"]
    assert "article number" in props["number"]["description"]
    assert tool.description is not None
    assert "consolidated, original" in tool.description


@pytest.mark.parametrize(
    ("section_type", "raw_number", "expected"),
    [
        ("article", "50", "art_50"),
        ("article", "Article 75A", "art_75a"),
        ("article", "art_4a", "art_4a"),
        ("annex", "iii", "anx_III"),
        ("annex", "Annex XIV", "anx_XIV"),
        ("recital", "07", "rct_7"),
        ("recital", 7, "rct_7"),
        ("recital", "Recital 12", "rct_12"),
    ],
)
def test_build_eli_id_normalizes_inputs(
    section_type: Any,
    raw_number: str | int,
    expected: str,
) -> None:
    assert build_eli_id(section_type, raw_number) == expected


@pytest.mark.parametrize(
    ("section_type", "raw_number"),
    [
        ("article", "  "),
        ("annex", "annex "),
        ("recital", "0"),
        ("recital", "-3"),
        ("recital", "seven"),
    ],
)
def test_build_eli_id_rejects_invalid_numbers(
    section_type: Any,
    raw_number: str,
) -> None:
    with pytest.raises(ValueError):
        build_eli_id(section_type, raw_number)


def test_citation_eli_id_property() -> None:
    art = Citation(
        provision_id=1,
        document_version="consolidated",
        section_type="article",
        article_number="75a",
        title="Supervisory powers",
        src_url="https://example.com",
    )
    anx = Citation(
        provision_id=2,
        document_version="consolidated",
        section_type="annex",
        annex_number="III",
        title="Annex III",
        src_url="https://example.com",
    )
    rct = Citation(
        provision_id=3,
        document_version="original",
        section_type="recital",
        recital_number=7,
        title="Recital 7",
        src_url="https://example.com",
    )
    assert art.eli_id == "art_75a"
    assert anx.eli_id == "anx_III"
    assert rct.eli_id == "rct_7"


@pytest.mark.parametrize(
    "invalid_kwargs",
    [
        {"section_type": "footnote", "article_number": "1"},
        {"section_type": "article", "article_number": None},
        {"section_type": "article", "article_number": "   "},
        {"section_type": "article", "article_number": "5", "recital_number": 7},
        {"section_type": "annex", "annex_number": None},
        {"section_type": "annex", "annex_number": "III", "article_number": "5"},
        {"section_type": "recital", "recital_number": None},
        {"section_type": "recital", "recital_number": 0},
        {"section_type": "recital", "recital_number": 7, "annex_number": "I"},
    ],
)
def test_citation_rejects_illegal_section_identifier_states(
    invalid_kwargs: dict[str, object],
) -> None:
    payload: dict[str, object] = {
        "provision_id": 1,
        "document_version": "consolidated",
        "title": "Test Title",
        "src_url": "https://example.com",
        **invalid_kwargs,
    }
    with pytest.raises(ValidationError):
        Citation.model_validate(payload)


def test_parse_section_type_validates_known_literals() -> None:
    assert parse_section_type("article") == "article"
    assert parse_section_type("annex") == "annex"
    assert parse_section_type("recital") == "recital"
    with pytest.raises(ValueError, match="Unsupported section_type"):
        parse_section_type("chapter")


class _FakeResult:
    def __init__(
        self,
        *,
        first_row: Any = None,
        scalar_rows: list[Any] | None = None,
    ) -> None:
        self._first_row = first_row
        self._scalar_rows = scalar_rows or []

    def first(self) -> Any:
        return self._first_row

    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> list[Any]:
        return self._scalar_rows


def _fake_sessionmaker(
    results: list[_FakeResult],
    *,
    executed: list[Any] | None = None,
) -> Any:
    queue = list(results)

    class _Session:
        async def __aenter__(self) -> _Session:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def execute(self, stmt: Any) -> _FakeResult:
            if executed is not None:
                executed.append(stmt)
            return queue.pop(0)

    return lambda: _Session()


def test_mcp_get_provision_returns_document_and_hints_other_versions() -> None:
    catalog = CorpusCatalog(versions=("consolidated", "original"), chapters=())
    act = Act(
        id=1,
        version="consolidated",
        content_hash="abc",
        src_url="https://eur-lex.europa.eu/ai-act",
        celex_id="02024R1689",
    )
    provision = Provision(
        id=42,
        act_id=1,
        eli_id="art_50",
        section_type="article",
        article_number="50",
        chapter_number="IV",
        chapter_title="TRANSPARENCY OBLIGATIONS",
        title="Transparency obligations for providers and deployers of certain AI systems",
        content="Full unchunked text of Article 50.",
    )

    original_act = Act(
        id=2,
        version="original",
        content_hash="def",
        src_url="https://eur-lex.europa.eu/ai-act-orig",
        celex_id="32024R1689",
    )
    recital = Provision(
        id=99,
        act_id=2,
        eli_id="rct_7",
        section_type="recital",
        recital_number=7,
        title="Recital 7",
        content="Full text of Recital 7.",
    )

    sessionmaker = _fake_sessionmaker(
        [
            _FakeResult(first_row=(provision, act)),
            _FakeResult(first_row=(recital, original_act)),
            _FakeResult(first_row=None),
            _FakeResult(scalar_rows=["original"]),
            _FakeResult(first_row=None),
            _FakeResult(scalar_rows=[]),
        ]
    )

    @asynccontextmanager
    async def test_lifespan(server: FastMCP) -> AsyncGenerator[dict[str, ServerState]]:
        server.add_tool(build_get_provision_tool(catalog))
        yield {"state": _make_state(catalog, sessionmaker=sessionmaker)}

    test_server = FastMCP("test-eu-ai-act", lifespan=test_lifespan)

    async def _run() -> None:
        async with Client(test_server) as client:
            result = await client.call_tool(
                "get_provision",
                {"section_type": "article", "number": "Article 50"},
            )
            data = result.structured_content
            assert data is not None
            assert data["eli_id"] == "art_50"
            assert data["content"] == "Full unchunked text of Article 50."
            assert data["citation"]["provision_id"] == 42
            assert data["citation"]["document_version"] == "consolidated"

            recital_result = await client.call_tool(
                "get_provision",
                {"section_type": "recital", "number": "7"},
            )
            recital_data = recital_result.structured_content
            assert recital_data is not None
            assert recital_data["eli_id"] == "rct_7"
            assert recital_data["citation"]["document_version"] == "original"

            with pytest.raises(ToolError, match="exists in: \\['original'\\]"):
                await client.call_tool(
                    "get_provision",
                    {
                        "section_type": "recital",
                        "number": "7",
                        "document_version": "consolidated",
                    },
                )

            with pytest.raises(ToolError, match="not found"):
                await client.call_tool(
                    "get_provision",
                    {"section_type": "article", "number": "999"},
                )

            with pytest.raises(ToolError, match="Invalid recital number"):
                await client.call_tool(
                    "get_provision",
                    {"section_type": "recital", "number": "seven"},
                )

    asyncio.run(_run())


def test_mcp_lazy_reloads_empty_catalog_after_ingest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_catalog = CorpusCatalog(versions=(), chapters=())
    captured_requests: list[RetrievalRequest] = []

    class _FakeHybridRetriever:
        def __init__(self, session: Any, embedder: Any) -> None:
            pass

        async def retrieve(self, request: RetrievalRequest) -> list[Any]:
            captured_requests.append(request)
            return []

    monkeypatch.setattr(server_module, "HybridRetriever", _FakeHybridRetriever)

    original_act = Act(
        id=2,
        version="original",
        content_hash="def",
        src_url="https://eur-lex.europa.eu/ai-act-orig",
        celex_id="32024R1689",
    )
    recital = Provision(
        id=99,
        act_id=2,
        eli_id="rct_7",
        section_type="recital",
        recital_number=7,
        title="Recital 7",
        content="Full text of Recital 7.",
    )

    executed_stmts: list[Any] = []
    sessionmaker = _fake_sessionmaker(
        [
            _FakeResult(scalar_rows=[]),
            _FakeResult(scalar_rows=[]),
            _FakeResult(scalar_rows=["consolidated", "original"]),
            _FakeResult(scalar_rows=[("I", "GENERAL PROVISIONS")]),
            _FakeResult(first_row=(recital, original_act)),
        ],
        executed=executed_stmts,
    )

    @asynccontextmanager
    async def test_lifespan(server: FastMCP) -> AsyncGenerator[dict[str, ServerState]]:
        server.add_tool(build_search_tool(empty_catalog))
        server.add_tool(build_get_provision_tool(empty_catalog))
        yield {"state": _make_state(empty_catalog, sessionmaker=sessionmaker)}

    test_server = FastMCP(
        "test-eu-ai-act", lifespan=test_lifespan, on_duplicate="replace"
    )

    async def _run() -> None:
        async with Client(test_server) as client:
            await client.call_tool("search_ai_act", {"query": "prohibited"})
            await client.call_tool("search_ai_act", {"query": "prohibited"})

            tools = await client.list_tools()
            search_tool = next(t for t in tools if t.name == "search_ai_act")
            assert search_tool.input_schema["properties"]["document_version"]["anyOf"][
                0
            ]["enum"] == ["consolidated", "original"]
            provision_tool = next(t for t in tools if t.name == "get_provision")
            assert provision_tool.input_schema["properties"]["document_version"][
                "anyOf"
            ][0]["enum"] == ["consolidated", "original"]

            recital_result = await client.call_tool(
                "get_provision",
                {"section_type": "recital", "number": "7"},
            )
            recital_data = recital_result.structured_content
            assert recital_data is not None
            assert recital_data["eli_id"] == "rct_7"
            assert recital_data["citation"]["document_version"] == "original"

    asyncio.run(_run())

    assert [req.filters for req in captured_requests] == [
        RetrievalFilters(document_version=None, include_original_recitals=False),
        RetrievalFilters(
            document_version="consolidated", include_original_recitals=True
        ),
    ]
    provision_params = executed_stmts[-1].compile().params
    assert provision_params == {"version_1": "original", "eli_id_1": "rct_7"}


def test_mcp_get_provision_directly_triggers_lazy_catalog_reload() -> None:
    empty_catalog = CorpusCatalog(versions=(), chapters=())
    original_act = Act(
        id=2,
        version="original",
        content_hash="def",
        src_url="https://eur-lex.europa.eu/ai-act-orig",
        celex_id="32024R1689",
    )
    recital = Provision(
        id=99,
        act_id=2,
        eli_id="rct_7",
        section_type="recital",
        recital_number=7,
        title="Recital 7",
        content="Full text of Recital 7.",
    )
    executed_stmts: list[Any] = []
    sessionmaker = _fake_sessionmaker(
        [
            _FakeResult(scalar_rows=["consolidated", "original"]),
            _FakeResult(scalar_rows=[("I", "GENERAL PROVISIONS")]),
            _FakeResult(first_row=(recital, original_act)),
        ],
        executed=executed_stmts,
    )

    @asynccontextmanager
    async def test_lifespan(server: FastMCP) -> AsyncGenerator[dict[str, ServerState]]:
        server.add_tool(build_search_tool(empty_catalog))
        server.add_tool(build_get_provision_tool(empty_catalog))
        yield {"state": _make_state(empty_catalog, sessionmaker=sessionmaker)}

    test_server = FastMCP(
        "test-eu-ai-act",
        lifespan=test_lifespan,
        on_duplicate="replace",
        cache_ttl=60,
    )

    async def _run() -> None:
        now = 1000.0
        async with Client(
            test_server,
            cache=CacheConfig(clock=lambda: now),
        ) as client:
            initial_tools = await client.list_tools()
            initial_provision = next(
                t for t in initial_tools if t.name == "get_provision"
            )
            assert (
                "enum"
                not in initial_provision.input_schema["properties"]["document_version"][
                    "anyOf"
                ][0]
            )

            recital_result = await client.call_tool(
                "get_provision",
                {"section_type": "recital", "number": "7"},
            )
            recital_data = recital_result.structured_content
            assert recital_data is not None
            assert recital_data["eli_id"] == "rct_7"

            tools = await client.list_tools()
            provision_tool = next(t for t in tools if t.name == "get_provision")
            assert provision_tool.input_schema["properties"]["document_version"][
                "anyOf"
            ][0]["enum"] == ["consolidated", "original"]

    asyncio.run(_run())

    provision_params = executed_stmts[-1].compile().params
    assert provision_params == {"version_1": "original", "eli_id_1": "rct_7"}


def test_mcp_tools_reject_uninitialized_server_state() -> None:
    catalog = CorpusCatalog(versions=("consolidated",), chapters=())
    test_server = FastMCP("test-uninitialized")
    test_server.add_tool(build_search_tool(catalog))

    async def _run() -> None:
        async with Client(test_server) as client:
            with pytest.raises(ToolError, match="MCP server state is not initialized"):
                await client.call_tool("search_ai_act", {"query": "article 5"})

    asyncio.run(_run())


def test_parse_args_defaults_to_local_http_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    defaults = parse_args([])
    assert defaults.host == "127.0.0.1"
    assert defaults.port == 8001
    assert defaults.path == "/mcp"

    monkeypatch.setattr(settings, "mcp_host", "0.0.0.0")
    monkeypatch.setattr(settings, "mcp_port", 9000)
    monkeypatch.setattr(settings, "mcp_path", "/env-mcp")
    from_settings = parse_args([])
    assert from_settings.host == "0.0.0.0"
    assert from_settings.port == 9000
    assert from_settings.path == "/env-mcp"

    custom = parse_args(["--host", "0.0.0.0", "--port", "9001", "--path", "/custom"])
    assert custom.host == "0.0.0.0"
    assert custom.port == 9001
    assert custom.path == "/custom"


def test_mcp_server_emits_configured_tool_list_cache_ttl() -> None:
    cache_hints = server_module.mcp._mcp_server.cache_hints
    assert cache_hints is not None
    assert cache_hints["tools/list"].ttl_ms == settings.mcp_tools_cache_ttl * 1000


def _make_ready_risk_store() -> RiskReferenceStore:
    provisions: list[RiskProvision] = []
    pid = 100
    for category, eli_ids in RISK_TIER_ELI_IDS.items():
        for eli_id in eli_ids:
            is_annex = eli_id.startswith("anx_")
            provisions.append(
                RiskProvision(
                    eli_id=eli_id,
                    risk_category=category,
                    content=f"Statutory text for {eli_id}.",
                    citation=Citation(
                        provision_id=pid,
                        document_version="consolidated",
                        section_type="annex" if is_annex else "article",
                        article_number=None
                        if is_annex
                        else eli_id.removeprefix("art_"),
                        annex_number=eli_id.removeprefix("anx_") if is_annex else None,
                        title=f"Title {eli_id}",
                        src_url="https://eur-lex.europa.eu/ai-act",
                    ),
                )
            )
            pid += 1
    return RiskReferenceStore(version="consolidated", provisions=tuple(provisions))


def _make_risk_db_rows() -> list[tuple[Provision, Act]]:
    act = Act(
        id=1,
        version="consolidated",
        content_hash="abc",
        src_url="https://eur-lex.europa.eu/ai-act",
        celex_id="02024R1689",
    )
    rows: list[tuple[Provision, Act]] = []
    pid = 100
    for eli_ids in RISK_TIER_ELI_IDS.values():
        for eli_id in eli_ids:
            is_annex = eli_id.startswith("anx_")
            rows.append(
                (
                    Provision(
                        id=pid,
                        act_id=1,
                        eli_id=eli_id,
                        section_type="annex" if is_annex else "article",
                        article_number=None
                        if is_annex
                        else eli_id.removeprefix("art_"),
                        annex_number=eli_id.removeprefix("anx_") if is_annex else None,
                        title=f"Title {eli_id}",
                        content=f"Statutory text for {eli_id}.",
                    ),
                    act,
                )
            )
            pid += 1
    return rows


class _StaticDecisionClient:
    def __init__(self, response: DecisionResponse) -> None:
        self.response = response

    async def decide(
        self, request: DecisionRequest, model_settings: DecisionModelSettings
    ) -> DecisionResponse:
        return self.response


def _high_risk_response() -> DecisionResponse:
    return DecisionResponse(
        model_name="gpt-6-luna",
        answers={
            "risk_category": ChoiceAnswer(
                choice="high_risk",
                confidence=0.91,
                probabilities={
                    "prohibited": 0.02,
                    "high_risk": 0.91,
                    "limited_risk": 0.05,
                    "minimal_risk": 0.02,
                },
            ),
            "provision:art_5": NoulAnswer(noul=0.05),
            "provision:art_6": NoulAnswer(noul=0.90),
            "provision:anx_I": NoulAnswer(noul=0.10),
            "provision:anx_III": NoulAnswer(noul=0.95),
            "provision:art_50": NoulAnswer(noul=0.08),
            "provision:art_95": NoulAnswer(noul=0.01),
        },
    )


def test_mcp_classify_ai_risk_returns_classification_and_narrows_citations() -> None:
    catalog = CorpusCatalog(versions=("consolidated", "original"), chapters=())
    risk_store = _make_ready_risk_store()
    decision_model = _StaticDecisionClient(_high_risk_response())

    @asynccontextmanager
    async def test_lifespan(server: FastMCP) -> AsyncGenerator[dict[str, ServerState]]:
        server.add_tool(build_classify_ai_risk_tool())
        yield {
            "state": _make_state(
                catalog, decision_model=decision_model, risk_store=risk_store
            )
        }

    test_server = FastMCP("test-eu-ai-act", lifespan=test_lifespan)

    async def _run() -> None:
        async with Client(test_server) as client:
            result = await client.call_tool(
                "classify_ai_risk",
                {"use_case": "AI recruitment CV screening system."},
            )
            data = result.structured_content
            assert data is not None
            assert data["category"] == "high_risk"
            assert data["confidence"] == pytest.approx(0.91)
            assert data["tier_probabilities"]["high_risk"] == pytest.approx(0.91)
            citations = data["citations"]
            assert [c["provision_id"] for c in citations] == [101, 103]

    asyncio.run(_run())


def test_mcp_classify_ai_risk_lazy_loads_store_and_reports_missing_provisions() -> None:
    empty_catalog = CorpusCatalog(versions=(), chapters=())
    decision_model = _StaticDecisionClient(_high_risk_response())
    sessionmaker = _fake_sessionmaker(
        [
            _FakeResult(scalar_rows=["consolidated", "original"]),
            _FakeResult(scalar_rows=[("I", "GENERAL PROVISIONS")]),
            _FakeResult(scalar_rows=_make_risk_db_rows()),
        ]
    )

    @asynccontextmanager
    async def test_lifespan(server: FastMCP) -> AsyncGenerator[dict[str, ServerState]]:
        server.add_tool(build_classify_ai_risk_tool())
        yield {
            "state": _make_state(
                empty_catalog,
                sessionmaker=sessionmaker,
                decision_model=decision_model,
            )
        }

    test_server = FastMCP(
        "test-eu-ai-act", lifespan=test_lifespan, on_duplicate="replace"
    )

    async def _run() -> None:
        async with Client(test_server) as client:
            result = await client.call_tool(
                "classify_ai_risk",
                {"use_case": "AI recruitment CV screening system."},
            )
            data = result.structured_content
            assert data is not None
            assert data["category"] == "high_risk"
            assert len(data["citations"]) == 2

    asyncio.run(_run())

    missing_sessionmaker = _fake_sessionmaker(
        [
            _FakeResult(scalar_rows=[]),
        ]
    )
    ready_catalog = CorpusCatalog(versions=("consolidated",), chapters=())

    @asynccontextmanager
    async def missing_lifespan(
        server: FastMCP,
    ) -> AsyncGenerator[dict[str, ServerState]]:
        server.add_tool(build_classify_ai_risk_tool())
        yield {
            "state": _make_state(
                ready_catalog,
                sessionmaker=missing_sessionmaker,
                decision_model=decision_model,
            )
        }

    missing_server = FastMCP("test-eu-ai-act-missing", lifespan=missing_lifespan)

    async def _run_missing() -> None:
        async with Client(missing_server) as client:
            with pytest.raises(ToolError, match="art_5"):
                await client.call_tool(
                    "classify_ai_risk",
                    {"use_case": "Customer chatbot"},
                )

    asyncio.run(_run_missing())


def test_mcp_classify_ai_risk_rejects_blank_use_case_and_wraps_model_errors() -> None:
    catalog = CorpusCatalog(versions=("consolidated",), chapters=())
    risk_store = _make_ready_risk_store()

    class _FailingDecisionClient:
        async def decide(
            self, request: DecisionRequest, model_settings: DecisionModelSettings
        ) -> DecisionResponse:
            raise ModelAPIError("gpt-6-luna", "upstream decision timeout")

    @asynccontextmanager
    async def test_lifespan(server: FastMCP) -> AsyncGenerator[dict[str, ServerState]]:
        server.add_tool(build_classify_ai_risk_tool())
        yield {
            "state": _make_state(
                catalog,
                decision_model=_FailingDecisionClient(),
                risk_store=risk_store,
            )
        }

    test_server = FastMCP("test-eu-ai-act-errors", lifespan=test_lifespan)

    async def _run() -> None:
        async with Client(test_server) as client:
            with pytest.raises(ToolError, match="use_case"):
                await client.call_tool("classify_ai_risk", {"use_case": "   "})

            with pytest.raises(ToolError, match="upstream decision timeout"):
                await client.call_tool(
                    "classify_ai_risk", {"use_case": "Customer chatbot"}
                )

    asyncio.run(_run())


def test_mcp_classify_ai_risk_rejects_whitespace_before_db_reload() -> None:
    empty_catalog = CorpusCatalog(versions=(), chapters=())
    executed: list[Any] = []
    sessionmaker = _fake_sessionmaker([], executed=executed)

    @asynccontextmanager
    async def test_lifespan(server: FastMCP) -> AsyncGenerator[dict[str, ServerState]]:
        server.add_tool(build_classify_ai_risk_tool())
        yield {"state": _make_state(empty_catalog, sessionmaker=sessionmaker)}

    test_server = FastMCP("test-eu-ai-act-blank", lifespan=test_lifespan)

    async def _run() -> None:
        async with Client(test_server) as client:
            with pytest.raises(ToolError, match="use_case"):
                await client.call_tool("classify_ai_risk", {"use_case": "   "})
            with pytest.raises(ToolError):
                await client.call_tool("classify_ai_risk", {"use_case": ""})

    asyncio.run(_run())
    assert executed == []


def test_mcp_classify_ai_risk_sanitizes_upstream_http_and_content_filter_bodies() -> (
    None
):
    catalog = CorpusCatalog(versions=("consolidated",), chapters=())
    risk_store = _make_ready_risk_store()

    class _ErrorSequenceDecisionClient:
        def __init__(self, errors: list[Exception]) -> None:
            self._errors = list(errors)

        async def decide(
            self, request: DecisionRequest, model_settings: DecisionModelSettings
        ) -> DecisionResponse:
            raise self._errors.pop(0)

    decision_client = _ErrorSequenceDecisionClient(
        [
            ModelHTTPError(
                502,
                "gpt-6-luna",
                body="<html>SECRET_RAW_BODY</html>",
                provider_error_type="server_error",
                provider_error_code="bad_gateway",
            ),
            ContentFilterError(
                "Content filter triggered.",
                body='{"raw": "SECRET_FILTER_BODY"}',
            ),
        ]
    )

    @asynccontextmanager
    async def test_lifespan(server: FastMCP) -> AsyncGenerator[dict[str, ServerState]]:
        server.add_tool(build_classify_ai_risk_tool())
        yield {
            "state": _make_state(
                catalog,
                decision_model=decision_client,
                risk_store=risk_store,
            )
        }

    test_server = FastMCP("test-eu-ai-act-sanitize", lifespan=test_lifespan)

    async def _run() -> None:
        async with Client(test_server) as client:
            with pytest.raises(ToolError) as http_exc:
                await client.call_tool(
                    "classify_ai_risk", {"use_case": "Customer chatbot"}
                )
            assert "502" in str(http_exc.value)
            assert "bad_gateway" in str(http_exc.value)
            assert "SECRET_RAW_BODY" not in str(http_exc.value)

            with pytest.raises(ToolError) as filter_exc:
                await client.call_tool(
                    "classify_ai_risk", {"use_case": "Customer chatbot"}
                )
            assert "Content filter triggered." in str(filter_exc.value)
            assert "SECRET_FILTER_BODY" not in str(filter_exc.value)

    asyncio.run(_run())
