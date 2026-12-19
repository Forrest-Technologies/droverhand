from uuid import uuid4

from drover.mcp.names import names
from drover.policy import DEFAULT
from drover.worker.web import extract, fetch


async def test_destinations() -> None:
    for url in (
        "http://127.0.0.1/",
        "http://169.254.169.254/",
        "http://[::1]/",
        "file:///etc/passwd",
        "http://someone:test@127.0.0.1",
    ):
        assert (await fetch(url, DEFAULT)).is_error


def test_hidden_page_text_and_limits() -> None:
    html = (
        "<title>title</title><script>bad</script><nav>bad</nav><p hidden>bad</p><main>Hello "
        + "x" * 20000
        + "</main>"
    )
    found = extract("https://example.test", "text/html", html, False).result
    assert isinstance(found, dict) and found["title"] == "title" and found["cut"]
    assert (
        isinstance(found["text"], str)
        and found["text"].startswith("Hello ")
        and len(found["text"]) == 20000
    )


def test_model_names_are_stable_and_bounded() -> None:
    a, b, c = uuid4(), uuid4(), uuid4()
    labels = names([(a, "a", "one.two"), (b, "a", "one_two"), (c, "b", "tool" * 20)])
    assert labels[a] == "a__one_two"
    assert labels[b].startswith(labels[a] + "_") and len(labels[b]) == len(labels[a]) + 7
    assert len(labels[c]) == 64
