"""LLM + speech-to-text through OpenAI-compatible APIs (Groq by default, free tier).

* ``theses``     — key points of a reference answer (offline, in ``python -m prep``)
* ``judge``      — grade a user's answer against the theses: factual errors + completeness
* ``transcribe`` — Whisper speech-to-text for voice answers
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field

import httpx

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


THESES_SYSTEM = (
    "Ты готовишь материалы для тренажёра технических собеседований (Python, ML, DL, NLP, LLM). "
    "Дан вопрос, краткий эталонный ответ (так отвечают на собеседовании) и полный ответ для контекста. "
    "Выдели ключевые тезисы, которые должен раскрыть хороший ответ на собеседовании.\n"
    "Правила: 3–8 тезисов; каждый — одна короткая проверяемая фраза по-русски; термины как в оригинале; "
    "опирайся прежде всего на краткий эталон, из полного бери только действительно важное; "
    "ничего не выдумывай; формулы в LaTeX внутри $...$ только если без них нельзя.\n"
    'Верни JSON: {"theses": ["...", "..."]}'
)

JUDGE_SYSTEM = (
    "Ты строгий, но справедливый интервьюер на техническом собеседовании. Оцени ответ кандидата.\n"
    "Даны: вопрос, пронумерованные ключевые тезисы эталона, краткий эталонный ответ и ответ кандидата. "
    "Ответ кандидата может быть расшифровкой голоса: игнорируй ошибки распознавания, оговорки, "
    "слова-паразиты, транслит терминов («батч норм» = BatchNorm) и порядок изложения.\n"
    "1) Для КАЖДОГО тезиса укажи статус: covered — мысль раскрыта (другими словами тоже считается), "
    "partial — затронута поверхностно или неточно, missed — нет.\n"
    "2) Выпиши фактические ошибки — утверждения кандидата, противоречащие эталону или общеизвестным фактам. "
    "severity: major — грубая ошибка в сути, minor — неточность. Отсутствие тезиса — это не ошибка. "
    "Не придумывай ошибки, если их нет.\n"
    "3) comment — 1–2 предложения: что главное улучшить.\n"
    "Пиши по-русски, кратко. Верни только JSON:\n"
    '{"theses": [{"n": 1, "status": "covered|partial|missed", "note": "коротко, если не covered"}], '
    '"errors": [{"claim": "что сказал кандидат", "correction": "как правильно", "severity": "major|minor"}], '
    '"comment": "..."}'
)

JUDGE_NO_THESES_HINT = (
    "Тезисы ещё не выделены: сначала сам выдели 3–6 ключевых тезисов из эталона, "
    'пронумеруй и для каждого добавь в ответе поле "text".'
)


@dataclass
class ThesisVerdict:
    text: str
    status: str  # covered | partial | missed
    note: str = ""


@dataclass
class Verdict:
    score: float  # 0..10
    completeness: float  # 0..1
    theses: list[ThesisVerdict] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)  # claim, correction, severity
    comment: str = ""

    def to_dict(self) -> dict:
        return {
            "score": self.score,
            "completeness": self.completeness,
            "theses": [t.__dict__ for t in self.theses],
            "errors": self.errors,
            "comment": self.comment,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Verdict":
        return cls(
            score=d["score"], completeness=d["completeness"],
            theses=[ThesisVerdict(**t) for t in d.get("theses", [])],
            errors=d.get("errors", []), comment=d.get("comment", ""),
        )


MAJOR_PENALTY = 2.0
MINOR_PENALTY = 0.5


def compute_score(statuses: list[str], errors: list[dict]) -> tuple[float, float]:
    """Completeness = (covered + 0.5·partial) / n; score = 10·completeness − penalties."""
    if not statuses:
        return 0.0, 0.0
    value = {"covered": 1.0, "partial": 0.5}
    completeness = sum(value.get(s, 0.0) for s in statuses) / len(statuses)
    penalty = sum(MAJOR_PENALTY if e.get("severity") == "major" else MINOR_PENALTY for e in errors)
    score = max(0.0, min(10.0, 10 * completeness - penalty))
    return round(score, 1), round(completeness, 3)


def _extract_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise LLMError(f"no JSON in response: {text[:200]}") from None
        return json.loads(m.group(0))


class LLMClient:
    def __init__(self, api_key: str, base_url: str, model: str, stt_model: str = "whisper-large-v3-turbo",
                 timeout: float = 120, transport: httpx.AsyncBaseTransport | None = None):
        self.model = model
        self.stt_model = stt_model
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _post(self, path: str, **kwargs) -> httpx.Response:
        for attempt in range(6):
            resp = await self._http.post(path, **kwargs)
            if resp.status_code == 429 or resp.status_code >= 500:
                wait = float(resp.headers.get("retry-after", 0) or 0) or 2 * 2**attempt
                log.warning("API %s, retry in %.0fs", resp.status_code, wait)
                await asyncio.sleep(min(wait, 60))
                continue
            return resp
        raise LLMError("API: too many retries (rate limit?)")

    async def chat_json(self, system: str, user: str, model: str | None = None) -> dict:
        model = model or self.model
        body = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
        }
        if "gpt-oss" in model:
            body["reasoning_effort"] = "low"  # fewer hidden tokens: they count toward rate limits
        for _ in range(4):
            resp = await self._post("/chat/completions", json=body)
            if resp.status_code == 400 and "reasoning_effort" in body and "reasoning" in resp.text:
                body.pop("reasoning_effort")
                continue
            if resp.status_code == 400 and "response_format" in body:
                body.pop("response_format")  # provider without JSON mode
                continue
            if resp.status_code >= 400:
                raise LLMError(f"{resp.status_code}: {resp.text[:300]}")
            content = resp.json()["choices"][0]["message"]["content"] or ""
            return _extract_json(content)
        raise LLMError("bad request")

    async def theses(self, question: str, short_md: str, full_md: str, model: str | None = None) -> list[str]:
        # The short answer is the reference; a slice of the full one is enough as context
        # (free tiers limit tokens per minute/day).
        context = full_md[:2500] if short_md else full_md[:6000]
        user = (f"Вопрос:\n{question}\n\nКраткий эталон:\n{short_md or '(нет)'}\n\n"
                f"Полный ответ (контекст, может быть обрезан):\n{context}")
        data = await self.chat_json(THESES_SYSTEM, user, model=model)
        out = [str(t).strip() for t in data.get("theses", []) if str(t).strip()]
        if not out:
            raise LLMError("empty theses")
        return out[:8]

    async def judge(self, question: str, theses: list[str], reference_md: str, answer: str) -> Verdict:
        numbered = "\n".join(f"{i}. {t}" for i, t in enumerate(theses, 1)) or JUDGE_NO_THESES_HINT
        user = (f"Вопрос:\n{question}\n\nКлючевые тезисы:\n{numbered}\n\n"
                f"Краткий эталон:\n{reference_md[:6000]}\n\nОтвет кандидата:\n{answer[:6000]}")
        data = await self.chat_json(JUDGE_SYSTEM, user)
        raw = data.get("theses") or []
        by_n = {}
        for i, t in enumerate(raw, 1):
            if isinstance(t, dict):
                by_n[int(t.get("n") or i)] = t
        items: list[ThesisVerdict] = []
        if theses:
            for i, text in enumerate(theses, 1):
                t = by_n.get(i, {})
                status = t.get("status") if t.get("status") in ("covered", "partial", "missed") else "missed"
                items.append(ThesisVerdict(text, status, str(t.get("note") or "").strip()))
        else:
            for t in by_n.values():
                status = t.get("status") if t.get("status") in ("covered", "partial", "missed") else "missed"
                items.append(ThesisVerdict(str(t.get("text") or "").strip(), status, str(t.get("note") or "").strip()))
        errors = [
            {"claim": str(e.get("claim", "")).strip(), "correction": str(e.get("correction", "")).strip(),
             "severity": "major" if e.get("severity") == "major" else "minor"}
            for e in data.get("errors") or [] if isinstance(e, dict) and e.get("claim")
        ]
        score, completeness = compute_score([t.status for t in items], errors)
        return Verdict(score, completeness, items, errors, str(data.get("comment") or "").strip())

    async def transcribe(self, audio: bytes, filename: str = "voice.ogg", language: str = "ru") -> str:
        resp = await self._post(
            "/audio/transcriptions",
            files={"file": (filename, audio, "audio/ogg")},
            data={"model": self.stt_model, "language": language, "response_format": "json",
                  "temperature": "0"},
        )
        if resp.status_code >= 400:
            raise LLMError(f"STT {resp.status_code}: {resp.text[:300]}")
        return (resp.json().get("text") or "").strip()
