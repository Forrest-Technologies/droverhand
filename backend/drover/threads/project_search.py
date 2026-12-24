"""Projects by name and project files by file name, beside the messages a search finds.

Every member of a space can read its projects and their files, and row-level security keeps to the
space. File contents are not searched.
"""

from typing import Any
from uuid import UUID

_FIRST = 10
_MORE = 50


def _page(found: str, order: str) -> str:
    # The total comes back even when the page asked for lies past the end.
    return f"""
WITH found AS MATERIALIZED ({found})
SELECT counted.total, page.*
FROM (SELECT count(*) AS total FROM found) AS counted
LEFT JOIN (SELECT * FROM found ORDER BY {order} OFFSET $3 LIMIT $4) AS page ON true
ORDER BY {order}
"""  # noqa: S608 - only this module's own text goes in.


_PROJECTS = _page(
    """
    SELECT p.id, p.name
    FROM projects p
    WHERE p.name ILIKE $1 AND ($2::uuid IS NULL OR p.id = $2::uuid)
    """,
    "name, id",
)
_FILES = _page(
    """
    SELECT f.id, f.name, f.size, f.created_at, p.id AS project_id, p.name AS project_name
    FROM files f
    JOIN projects p ON p.space_id = f.space_id AND p.id = f.project_id
    WHERE f.name ILIKE $1 AND ($2::uuid IS NULL OR f.project_id = $2::uuid)
    """,
    "name, id",
)


def _pattern(words: str) -> str:
    """The words anywhere in a name, with the characters LIKE gives a meaning taken as text."""
    escaped = words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def _projects(
    db: Any, words: str, project: UUID | None, skip: int, take: int, wait: float
) -> dict[str, object]:
    rows = await db.fetch(_PROJECTS, _pattern(words), project, skip, take, timeout=wait)
    return {
        "projects": [
            {"projectId": row["id"], "name": row["name"]} for row in rows if row["id"] is not None
        ],
        "projectTotal": rows[0]["total"],
    }


async def _files(
    db: Any, words: str, project: UUID | None, skip: int, take: int, wait: float
) -> dict[str, object]:
    rows = await db.fetch(_FILES, _pattern(words), project, skip, take, timeout=wait)
    return {
        "projectFiles": [
            {
                "fileId": row["id"],
                "projectId": row["project_id"],
                "projectName": row["project_name"],
                "fileName": row["name"],
                "sizeBytes": row["size"],
                "uploadedAt": row["created_at"],
            }
            for row in rows
            if row["id"] is not None
        ],
        "projectFileTotal": rows[0]["total"],
    }


async def first(db: Any, words: str, project: UUID | None, wait: float) -> dict[str, object]:
    """Both sections as the first page of a search shows them."""
    return await _projects(db, words, project, 0, _FIRST, wait) | await _files(
        db, words, project, 0, _FIRST, wait
    )


async def more(
    db: Any, section: str, words: str, project: UUID | None, skip: int, wait: float
) -> dict[str, object]:
    """The next page of one section."""
    read = _projects if section == "projects" else _files
    return await read(db, words, project, skip, _MORE, wait)
