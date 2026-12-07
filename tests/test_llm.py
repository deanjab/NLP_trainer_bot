import json

import httpx

from app.llm import LLMClient, compute_score


def test_compute_score():
    assert compute_score(["covered", "covered", "partial", "missed"], []) == (6.2, 0.625)
    assert compute_score(["covered"] * 4, [{"severity": "major"}, {"severity": "minor"}]) == (7.5, 1.0)
    assert compute_score(["missed"], [{"severity": "major"}]) == (0.0, 0.0)
    assert compute_score([], []) == (0.0, 0.0)


def chat_reply(content):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


async def test_judge_and_json_mode_fallback():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": "response_format unsupported"})
        return chat_reply('```json\n{"theses": [{"n": 1, "status": "covered"}, {"n": 2, "status": "partial",'
                          ' "note": "без формулы"}, {"n": 3, "status": "weird"}],'
                          ' "errors": [{"claim": "BN для NLP", "correction": "в NLP LayerNorm",'
                          ' "severity": "minor"}], "comment": "Добавь инференс."}\n```')

    llm = LLMClient("k", "https://x/v1", "m", transport=httpx.MockTransport(handler))
    v = await llm.judge("Что такое BN?", ["нормализация по батчу", "gamma и beta", "инференс"], "эталон",
                        "ответ кандидата")
    await llm.aclose()
    assert [t.status for t in v.theses] == ["covered", "partial", "missed"]
    assert v.theses[1].note == "без формулы"
    assert (v.score, v.completeness) == (4.5, 0.5)
    assert v.comment == "Добавь инференс."
    assert len(calls) == 2 and "1. нормализация по батчу" in calls[1]["messages"][1]["content"]


async def test_theses_and_transcribe():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/audio/transcriptions"):
            assert b"whisper-large-v3-turbo" in request.content and b'name="language"' in request.content
            return httpx.Response(200, json={"text": " батч норм нормализует активации "})
        return chat_reply('{"theses": ["a", " ", "b"]}')

    llm = LLMClient("k", "https://x/v1", "m", transport=httpx.MockTransport(handler))
    assert await llm.theses("q", "short", "full") == ["a", "b"]
    assert await llm.transcribe(b"OggS...") == "батч норм нормализует активации"
    await llm.aclose()
