"""What the knowledge routes take and answer."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from drover.knowledge.pages import Kind


class BaseBot(BaseModel):
    botId: UUID
    canWrite: bool = False


class KnowledgeBase(BaseModel):
    """``botId`` is set for the base that is one bot's own, and ``name`` for a shared one.
    ``unchecked`` counts the pages from outside that no person has checked."""

    id: UUID
    name: str | None
    botId: UUID | None
    bots: list[BaseBot]
    pages: int
    unchecked: int
    updatedAt: datetime


class KnowledgeBases(BaseModel):
    """``maxPages`` and ``maxPageCharacters`` are null where the server sets no limit."""

    bases: list[KnowledgeBase]
    pages: int
    maxPages: int | None
    maxPageCharacters: int | None


class SaveKnowledgeBase(BaseModel):
    """``name`` is left out for a bot's own base, which is called after its bot."""

    name: str | None = None
    bots: list[BaseBot] = Field(default_factory=list, max_length=500)


class PageListed(BaseModel):
    id: UUID
    path: str
    title: str
    tainted: bool
    updatedAt: datetime


class PageSource(BaseModel):
    """Where a page came from, as far as the reader may see it."""

    threadId: UUID | None
    messageId: UUID | None
    fileId: UUID | None
    fileName: str | None


class PageLink(BaseModel):
    """A link in the text. ``id`` and ``title`` are null when no page is at the path."""

    path: str
    id: UUID | None
    title: str | None


class LinkedFrom(BaseModel):
    id: UUID
    path: str
    title: str


class KnowledgePage(BaseModel):
    id: UUID
    baseId: UUID
    path: str
    title: str
    text: str
    tainted: bool
    source: PageSource | None
    links: list[PageLink]
    linkedFrom: list[LinkedFrom]
    createdAt: datetime
    updatedAt: datetime


class CreateKnowledgePage(BaseModel):
    path: str
    title: str
    text: str = ""


class ChangeKnowledgePage(CreateKnowledgePage):
    """``expectedUpdatedAt`` is ``updatedAt`` of the page as the person read it."""

    expectedUpdatedAt: datetime


class ApproveKnowledgePage(BaseModel):
    expectedUpdatedAt: datetime


class ChangedPage(BaseModel):
    """``changeId`` is what Undo takes, or null when nothing changed."""

    page: KnowledgePage | None
    changeId: UUID | None


class PageChange(BaseModel):
    """One line of the history. ``pageId`` may be of a page that is gone. Lines with the same
    ``operationId`` were made together and are undone together."""

    id: UUID
    number: int
    pageId: UUID
    operationId: UUID
    kind: Kind
    path: str
    title: str
    userId: UUID | None
    botId: UUID | None
    threadId: UUID | None
    at: datetime


class PageHistory(BaseModel):
    """``older`` is the ``before`` of the next page of lines, or null at the end."""

    changes: list[PageChange]
    older: int | None


class PageVersion(BaseModel):
    path: str
    title: str
    text: str
    tainted: bool


class PageChangeDetail(BaseModel):
    """The page before and after the change. Null means that there was no page."""

    change: PageChange
    before: PageVersion | None
    after: PageVersion | None


class SearchKnowledge(BaseModel):
    """What to look for. It is sent in the body, so no address or log of addresses holds it."""

    query: str = ""


class SearchMatch(BaseModel):
    start: int
    length: int


class PageFound(BaseModel):
    id: UUID
    path: str
    title: str
    tainted: bool
    snippet: str
    matches: list[SearchMatch]


class GraphLink(BaseModel):
    """``to`` is null when no page is at the path."""

    from_: UUID = Field(serialization_alias="from")
    to: UUID | None
    path: str


class KnowledgeGraph(BaseModel):
    pages: list[PageListed]
    links: list[GraphLink]
