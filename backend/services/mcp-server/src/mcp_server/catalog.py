import copy
from collections.abc import Mapping
from dataclasses import dataclass

from fastmcp.exceptions import ToolError
from fastmcp.tools import Tool
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from rag_core.documents.models import Act, Provision
from rag_core.documents.retrieval.contracts import RetrievalFilters
from rag_core.documents.schemas import SectionType

DEFAULT_DOCUMENT_VERSION = "consolidated"
ORIGINAL_DOCUMENT_VERSION = "original"

BASE_SEARCH_DESCRIPTION = (
    "Search the EU AI Act using hybrid BM25 + vector retrieval. "
    "Leave section_type and chapter_number unset for general questions; "
    "only set them when the user explicitly narrows scope. "
    "Note: chapter_number applies to articles only (annexes and recitals have no chapter)."
)

BASE_GET_PROVISION_DESCRIPTION = (
    "Fetch the complete, unchunked text of a specific EU AI Act provision "
    "(article, annex, or recital) by its identifier. Use this when the user "
    "references a specific provision (e.g. Article 50, Annex III, Recital 7) "
    "or to read the full text of a provision found via search_ai_act."
)


@dataclass(frozen=True)
class CorpusCatalog:
    versions: tuple[str, ...]
    chapters: tuple[tuple[str, str | None], ...]

    @property
    def chapter_numbers(self) -> tuple[str, ...]:
        return tuple(number for number, _ in self.chapters)

    @property
    def default_version(self) -> str | None:
        if DEFAULT_DOCUMENT_VERSION in self.versions:
            return DEFAULT_DOCUMENT_VERSION
        return self.versions[0] if self.versions else None

    def _check_version(self, document_version: str) -> None:
        if self.versions and document_version not in self.versions:
            raise ToolError(
                f"Unknown document_version {document_version!r}. "
                f"Valid options: {list(self.versions)}"
            )

    def resolve_search_filters(
        self,
        *,
        document_version: str | None = None,
        section_type: SectionType | None = None,
        chapter_number: str | None = None,
    ) -> RetrievalFilters:
        if document_version is not None:
            self._check_version(document_version)
            target_version: str | None = document_version
            include_original_recitals = False
        else:
            target_version = self.default_version
            include_original_recitals = (
                target_version is not None
                and target_version != ORIGINAL_DOCUMENT_VERSION
                and ORIGINAL_DOCUMENT_VERSION in self.versions
            )

        if (
            chapter_number is not None
            and self.chapter_numbers
            and chapter_number not in self.chapter_numbers
        ):
            raise ToolError(
                f"Unknown chapter_number {chapter_number!r}. "
                f"Valid options: {list(self.chapter_numbers)}"
            )

        return RetrievalFilters(
            document_version=target_version,
            include_original_recitals=include_original_recitals,
            section_type=section_type,
            chapter_number=chapter_number,
        )

    def resolve_provision_version(
        self,
        *,
        section_type: SectionType,
        document_version: str | None = None,
    ) -> str:
        if document_version is not None:
            self._check_version(document_version)
            return document_version
        if section_type == "recital" and ORIGINAL_DOCUMENT_VERSION in self.versions:
            return ORIGINAL_DOCUMENT_VERSION
        return self.default_version or DEFAULT_DOCUMENT_VERSION

    def version_hint(self) -> str | None:
        if not self.versions:
            return None
        versions_str = ", ".join(self.versions)
        return (
            f"Available document_version values: {versions_str}. "
            "Leave document_version unset (null) for the latest effective text "
            "(consolidated articles & annexes plus original recitals), "
            "or pass a specific version to restrict strictly to that version."
        )

    def search_description(self) -> str:
        parts = [BASE_SEARCH_DESCRIPTION]
        if hint := self.version_hint():
            parts.append(hint)
        if self.chapters:
            chapter_lines = "\n".join(
                f"- {num}: {title}" if title else f"- {num}"
                for num, title in self.chapters
            )
            parts.append(f"Available chapters:\n{chapter_lines}")
        return "\n\n".join(parts)

    def get_provision_description(self) -> str:
        parts = [BASE_GET_PROVISION_DESCRIPTION]
        if hint := self.version_hint():
            parts.append(hint)
        return "\n\n".join(parts)


def apply_tool_metadata(
    tool: Tool,
    *,
    description: str,
    enum_fields: Mapping[str, tuple[str, ...]],
) -> Tool:
    schema = copy.deepcopy(tool.parameters)
    properties = schema.get("properties")
    if isinstance(properties, dict):
        for prop_name, values in enum_fields.items():
            if not values:
                continue
            prop_schema = properties.get(prop_name)
            if not isinstance(prop_schema, dict):
                continue
            any_of = prop_schema.get("anyOf")
            if not isinstance(any_of, list):
                continue
            for option in any_of:
                if isinstance(option, dict) and option.get("type") == "string":
                    option["enum"] = list(values)
                    break

    return tool.model_copy(
        update={
            "parameters": schema,
            "description": description,
        }
    )


async def load_corpus_catalog(session: AsyncSession) -> CorpusCatalog:
    version_rows = (
        (await session.execute(select(col(Act.version)).order_by(col(Act.version))))
        .scalars()
        .all()
    )

    chapter_rows = (
        await session.execute(
            select(
                col(Provision.chapter_number),
                func.min(col(Provision.chapter_title)),
            )
            .where(col(Provision.chapter_number).is_not(None))
            .group_by(col(Provision.chapter_number))
            .order_by(func.min(col(Provision.id)))
        )
    ).all()

    chapters = tuple(
        (chapter_number, chapter_title)
        for chapter_number, chapter_title in chapter_rows
        if chapter_number is not None
    )
    return CorpusCatalog(versions=tuple(version_rows), chapters=chapters)
