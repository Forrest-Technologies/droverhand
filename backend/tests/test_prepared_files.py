"""What a worker remembers of attachments it has already read."""

import json
import secrets
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import pytest
from test_agents_images import _png
from test_documents import pdf
from test_first_token import answered_by, ask, provider, worker_pool
from test_reading import scanned_pdf
from test_run_stream import Seed, seed_runs

from drover.files import prepared
from drover.files.model_images import fit_image
from drover.files.prepared import PreparedFiles
from drover.files.reading import Reading, extract
from drover.files.storage import storage_key
from drover.ids import uuid7
from drover.vault import Vault
from drover.worker.execute import Runner
from drover.worker.runtime import Runtime

_PDF = "application/pdf"
_LIMIT = 25 << 20
_SPACE = UUID(int=1)


@pytest.fixture
def work(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """One entry for each document that is really read and each picture that is really fitted."""
    done: list[str] = []

    async def reading(
        path: Path, media_type: str, max_bytes: int, pages: int, *, max_images: int = 0
    ) -> Reading:
        done.append("document")
        return await extract(path, media_type, max_bytes, pages, max_images=max_images)

    async def fitting(content: bytes) -> tuple[bytes, str, int, int] | None:
        done.append("picture")
        return await fit_image(content)

    monkeypatch.setattr(prepared, "extract", reading)
    monkeypatch.setattr(prepared, "fit_image", fitting)
    return done


def _file(folder: Path, content: bytes, name: str = "a") -> Path:
    path = folder / name
    path.write_bytes(content)
    return path


async def test_a_document_is_read_once_for_the_same_bytes_and_limits(
    tmp_path: Path, work: list[str]
) -> None:
    files = PreparedFiles()
    first = await files.document(_SPACE, _file(tmp_path, pdf(2)), _PDF, _LIMIT, 500)
    again = await files.document(_SPACE, _file(tmp_path, pdf(2), "b"), _PDF, _LIMIT, 500)
    assert "hello" in first.text and again == first
    assert work == ["document"]

    # A lower page limit is another answer, and so is a file with other bytes.
    fewer = await files.document(_SPACE, tmp_path / "a", _PDF, _LIMIT, 1)
    assert (fewer.read, fewer.total) == (1, 2)
    other = await files.document(_SPACE, _file(tmp_path, pdf(2, "other")), _PDF, _LIMIT, 500)
    assert "other" in other.text and "hello" not in other.text
    assert work == ["document"] * 3


async def test_a_scanned_document_keeps_its_pictures_for_the_same_allowance(
    tmp_path: Path, work: list[str]
) -> None:
    files = PreparedFiles()
    path = _file(tmp_path, scanned_pdf([(200, 100), (200, 100)]))
    both = await files.document(_SPACE, path, _PDF, _LIMIT, 500, max_images=20)
    assert len(both.pictures) == 2
    assert await files.document(_SPACE, path, _PDF, _LIMIT, 500, max_images=20) == both
    assert len(work) == 1
    one = await files.document(_SPACE, path, _PDF, _LIMIT, 500, max_images=1)
    none = await files.document(_SPACE, path, _PDF, _LIMIT, 500)
    assert (len(one.pictures), len(none.pictures)) == (1, 0)


async def test_a_picture_is_fitted_once_for_the_same_bytes(work: list[str]) -> None:
    files = PreparedFiles()
    large, small = _png(2_000, 10), _png(4, 3)
    first = await files.picture(_SPACE, large)
    assert first is not None and first[1:] == ("image/jpeg", 1_568, 8)
    assert await files.picture(_SPACE, large) == first
    # A picture that needs no change is remembered as such, without a copy of its bytes.
    unchanged = await files.picture(_SPACE, small)
    held = files.size
    assert unchanged == (small, "image/png", 4, 3)
    assert await files.picture(_SPACE, small) == unchanged
    assert files.size == held
    assert work == ["picture"] * 2


async def test_one_space_is_never_answered_from_what_another_space_had_read(
    tmp_path: Path, work: list[str]
) -> None:
    files = PreparedFiles()
    path = _file(tmp_path, pdf())
    for space in (uuid4(), uuid4()):
        await files.document(space, path, _PDF, _LIMIT, 500)
        await files.picture(space, _png(4, 3))
    assert work == ["document", "picture"] * 2


async def test_a_file_that_could_not_be_read_is_tried_again(
    tmp_path: Path, work: list[str]
) -> None:
    files = PreparedFiles()
    path = _file(tmp_path, b"%PDF-1.4 broken")
    for _ in range(2):
        assert (await files.document(_SPACE, path, _PDF, _LIMIT, 500)).reason
        assert (await files.document(_SPACE, tmp_path / "gone", _PDF, _LIMIT, 500)).reason
        assert await files.picture(_SPACE, b"not a picture") is None
    assert len(work) == 6 and files.size == 0


async def test_the_least_recently_used_files_give_way_to_the_bound(work: list[str]) -> None:
    pictures = [_png(2_000, height) for height in (10, 11, 12)]
    probe = PreparedFiles()
    for picture in pictures:
        await probe.picture(_SPACE, picture)
    work.clear()

    # Room for two of the three.
    files = PreparedFiles(limit=probe.size - 1)
    await files.picture(_SPACE, pictures[0])
    await files.picture(_SPACE, pictures[1])
    await files.picture(_SPACE, pictures[0])
    await files.picture(_SPACE, pictures[2])
    assert files.size < probe.size and len(work) == 3
    await files.picture(_SPACE, pictures[0])
    assert len(work) == 3
    await files.picture(_SPACE, pictures[1])
    assert len(work) == 4

    # One that is larger than the whole bound is answered and not kept.
    tiny = PreparedFiles(limit=1)
    assert await tiny.picture(_SPACE, pictures[0]) is not None
    assert tiny.size == 0


async def test_the_next_run_of_a_conversation_does_not_read_its_attachment_again(
    database: asyncpg.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    work: list[str],
) -> None:
    monkeypatch.setenv("Files__Root", str(tmp_path))
    seed = await seed_runs(database, 0)
    vault = Vault([secrets.token_bytes(32)])
    async with provider() as model, worker_pool(database, []) as pool:
        await answered_by(database, pool, seed, vault, model.origin, secrets.token_urlsafe(16))
        runtime = Runtime(pool, vault)

        async def answered(run: UUID) -> str:
            """What the model was sent for the run."""
            before = len(model.bodies)
            assert await Runner(pool, runtime.execute).run_one()
            assert await database.fetchval("SELECT status FROM runs WHERE id=$1", run) == (
                "completed"
            )
            [sent] = model.bodies[before:]
            return sent

        run = await ask(database, seed)
        file = await _attach(database, seed, run, tmp_path, pdf(text="quarterly"))
        assert "quarterly" in await answered(run)
        assert work == ["document"]

        assert "quarterly" in await answered(await _ask_again(database, seed, run))
        assert work == ["document"]

        # The row still decides: nothing remembered is shown once the file is no longer attached.
        await database.execute("UPDATE files SET message_id=NULL WHERE id=$1", file)
        assert "quarterly" not in await answered(await _ask_again(database, seed, run))


async def _attach(
    database: asyncpg.Connection, seed: Seed, run: UUID, root: Path, content: bytes
) -> UUID:
    """Put a PDF on the message that started ``run``."""
    file = uuid4()
    key = storage_key(seed.space, file)
    (root / key).parent.mkdir()
    (root / key).write_bytes(content)
    await database.execute(
        """INSERT INTO files(id,space_id,audience_user_id,storage_key,name,content_type,size,sha256,
               created_by_user_id,thread_id,message_id)
           SELECT $2,space_id,principal_user_id,$3,'report.pdf','application/pdf',$4,$5,
                  principal_user_id,thread_id,trigger_message_id FROM runs WHERE id=$1""",
        run,
        file,
        key,
        len(content),
        "0" * 64,
    )
    await database.execute(
        """UPDATE messages SET parts=parts||$2::jsonb
            WHERE id=(SELECT trigger_message_id FROM runs WHERE id=$1)""",
        run,
        json.dumps([{"type": "file", "file_id": str(file), "name": "report.pdf"}]),
    )
    return file


async def _ask_again(database: asyncpg.Connection, seed: Seed, earlier: UUID) -> UUID:
    """A queued run for the next message of the conversation ``earlier`` ran in."""
    run, message = uuid4(), uuid7()
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_user_id,parts)
           SELECT $2,$3,$4,r.thread_id,
                  (SELECT max(position)+1 FROM messages m WHERE m.thread_id=r.thread_id),
                  'user',$4,'[{"type":"text","text":"And now?"}]'::jsonb
             FROM runs r WHERE r.id=$1""",
        earlier,
        message,
        seed.space,
        seed.user,
    )
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,root_run_id,depth,
               status,tainted,attempt,last_event_seq,trigger_message_id)
           SELECT $2,space_id,thread_id,bot_id,principal_user_id,'message',$2,0,'queued',false,0,0,$3
             FROM runs WHERE id=$1""",
        earlier,
        run,
        message,
    )
    return run
