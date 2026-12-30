from dataclasses import replace
from types import SimpleNamespace

import pytest

from ingestion.corpus import MANIFEST, TOKEN, chunks, extract, symbols
from ingestion.store import cache_key, prepare, select_hits
from retrieval.encoders import COMPARATOR, DIM, PREFERRED, Encoder, unit_vector

SOURCE = {"key": "example", "url": "https://fastapi.tiangolo.com/tutorial/example/"}


def test_original_manifest():
    assert len(MANIFEST["sources"]) == 20
    assert len(MANIFEST["smoke_sources"]) == 4
    cases = MANIFEST["cases"]
    assert len(cases) == 8 and sum(c["expected"] == "answer" for c in cases) == 6
    assert cases[5]["question"] == cases[6]["question"]
    assert set(cases[6]["scope"]) < set(cases[5]["scope"])


def test_extract_anchors_offsets_and_code():
    page = extract(
        SOURCE,
        """<nav>noise</nav><article>
    <h1 id="real">Title<a class="headerlink">¶</a></h1>
    <p>🚀 A <strong>real</strong> example</p>
    <h2 id="stable">Use <code>HTTPException</code></h2>
    <pre><code>if missing:
    raise HTTPException(status_code=404)</code></pre>
    </article>""",
    )
    assert len(page.passages) == 2
    assert "noise" not in page.article and "¶" not in page.article
    p = page.passages[1]
    assert (p.anchor, p.heading) == ("stable", "Use HTTPException")
    assert "\n    raise HTTPException(status_code=404)" in page.article[p.start : p.end] == p.body
    with pytest.raises(ValueError, match="mapping"):
        prepare([replace(page, passages=[replace(p, start=1)])], Encoder())


@pytest.mark.parametrize(
    "html",
    [
        "",
        "<article><h1>Missing ID</h1></article>",
        '<article><h1 id="a">A</h1><p>{* ../../docs_src/file.py *}</p></article>',
    ],
)
def test_reject_incomplete_render(html):
    with pytest.raises(ValueError):
        extract(SOURCE, html)


def test_oversized_code_keeps_token_coverage_and_indentation():
    text = "\n".join(f"    print({i})" for i in range(400))
    spans = list(chunks(text))
    assert len(spans) > 1 and spans[0][0] == 0 and spans[-1][1] == len(text)
    for i, (start, end) in enumerate(spans):
        assert len(TOKEN.findall(text[start:end])) <= 700
        if i:
            assert len(TOKEN.findall(text[start : spans[i - 1][1]])) <= 80
            assert start <= spans[i - 1][1]


def test_symbols_remain_whole():
    assert symbols("--reload-dir") == ["--reload-dir"]
    assert symbols("Depends(use_cache = False)") == ["use_cache", "use_cache=false"]
    assert symbols("use_cache=False", query=True) == ["use_cache=false"]
    assert symbols("RequestValidationError") == ["requestvalidationerror"]
    assert symbols("a simple sentence") == []


@pytest.mark.parametrize(
    "vector", [[1.0], [0.0] * DIM, [1.0] * DIM, [float("nan")] * DIM, [float("inf")] * DIM]
)
def test_bad_vectors_rejected(vector):
    with pytest.raises(ValueError):
        unit_vector(vector)


def test_encoder_cache_and_limits(monkeypatch):
    a, b = Encoder(PREFERRED), Encoder(COMPARATOR, call_limit=2)
    assert a.key("input") != b.key("input")
    assert a.document("Heading", "body") == "title: Heading | text: body"
    assert a.query("query") == "task: search result | query: query"
    with pytest.raises(RuntimeError):
        a.embed(["input"])
    monkeypatch.setattr(b, "_gemini", lambda texts, query: [[2] + [0] * (DIM - 1)])
    assert b.embed(["input"])[0][0] == 1.0
    with pytest.raises(ValueError, match="count"):
        b.embed(["a", "b"])


@pytest.mark.parametrize("model", [PREFERRED, COMPARATOR])
def test_gemini_sdk_contract_without_network(model):
    pytest.importorskip("google.genai")
    enc = Encoder(model, call_limit=2)

    def fake_call(*, model, contents, config):
        assert len(contents) == 2 and contents[0].parts[0].text == "first"
        assert config.output_dimensionality == 768
        if model == COMPARATOR:
            assert config.task_type == "RETRIEVAL_DOCUMENT"
        else:
            assert config.task_type is None
        return SimpleNamespace(embeddings=[SimpleNamespace(values=[1] + [0] * (DIM - 1))] * 2)

    enc.client = SimpleNamespace(models=SimpleNamespace(embed_content=fake_call))
    assert len(enc.embed(["first", "second"])) == 2


def test_cache_boundaries():
    base = ("demo", "v1", ["a", "b"], {"model": "m"}, "question")
    key = cache_key(*base)
    assert cache_key("demo", "v1", ["b", "a", "a"], {"model": "m"}, "question") == key
    for idx, change in enumerate(["query", "v2", ["a"], {"model": "m2"}, "other"]):
        assert cache_key(*base[:idx], change, *base[idx + 1 :]) != key
    with pytest.raises(ValueError, match="Incomplete evaluation"):
        cache_key("evaluation", *base[1:])


def test_literal_survives_eight_stronger_fused_hits():
    rows = [
        {
            "id": str(i),
            "source": str(i),
            "body": str(i),
            "matched": [],
            "score": 2 / (60 + i),
            "start_offset": 0,
            "end_offset": 1,
        }
        for i in range(9, 17)
    ]
    rows.append(
        {**rows[-1], "source": "target", "id": "target", "matched": ["--reload"], "score": 1 / 61}
    )
    hits = select_hits(rows)
    assert len(hits) == 8 and hits[-1]["source"] == "target"
