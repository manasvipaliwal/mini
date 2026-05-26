import base64
import json
import re

import httpx

from app.models.recommendation import ScanAnalysis
from app.utils.config import settings


GEMINI_ENDPOINT_TEMPLATE = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "{model}:generateContent"
)
GROQ_CHAT_COMPLETIONS_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"


def _extract_json(text: str) -> dict:
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL)
    raw = fenced.group(1) if fenced else text
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("The model did not return JSON.")
    return json.loads(raw[start : end + 1])


def _clean_analysis(payload: dict) -> ScanAnalysis:
    colors = payload.get("colors") or []
    if isinstance(colors, str):
        colors = [part.strip() for part in colors.split(",") if part.strip()]
    if not isinstance(colors, list):
        colors = []

    return ScanAnalysis(
        style=str(payload.get("style") or "casual").strip(),
        colors=[str(color).strip() for color in colors if str(color).strip()][:8],
        clothing_type=str(payload.get("clothing_type") or "clothing").strip(),
        occasion=str(payload.get("occasion") or "daily").strip(),
        recommendations_context=str(
            payload.get("recommendations_context")
            or "Recommend clothing that coordinates with the visible outfit."
        ).strip(),
    )


def _fallback_analysis() -> ScanAnalysis:
    return ScanAnalysis(
        style="casual minimal",
        colors=["neutral", "seasonal"],
        clothing_type="visible apparel",
        occasion="daily",
        recommendations_context=(
            "AI image analysis is not configured or unavailable, so use a conservative everyday apparel profile."
        ),
    )


async def analyze_fashion_image(image_bytes: bytes, mime_type: str) -> ScanAnalysis:
    if settings.groq_api_key:
        groq = await _analyze_with_groq(image_bytes, mime_type)
        if groq:
            return groq

    if not settings.gemini_api_key:
        return _fallback_analysis()

    gemini = await _analyze_with_gemini(image_bytes, mime_type)
    return gemini or _fallback_analysis()


def _prompt() -> str:
    return """Analyze this fashion image for a styling and shopping app.
Return JSON only with exactly these fields:
{
  "style": "short style aesthetic",
  "colors": ["dominant wearable colors"],
  "clothing_type": "visible clothing categories only",
  "occasion": "best matching occasion",
  "recommendations_context": "one concise sentence to guide matching clothing recommendations"
}

Rules:
- Analyze clothing only.
- Do not recommend shoes, bags, watches, jewelry, eyewear, or accessories.
- If the image is unclear, still infer conservatively from visible clothing."""


async def _analyze_with_groq(image_bytes: bytes, mime_type: str) -> ScanAnalysis | None:
    image_url = f"data:{mime_type};base64,{base64.b64encode(image_bytes).decode('ascii')}"
    body = {
        "model": settings.groq_model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _prompt()},
                    {"type": "image_url", "image_url": {"url": image_url}},
                ],
            }
        ],
        "temperature": 0.2,
        "max_completion_tokens": 700,
        "response_format": {"type": "json_object"},
    }

    async with httpx.AsyncClient(timeout=45) as client:
        try:
            response = await client.post(
                GROQ_CHAT_COMPLETIONS_ENDPOINT,
                headers={"Authorization": f"Bearer {settings.groq_api_key}"},
                json=body,
            )
        except httpx.RequestError:
            return None

    if response.status_code >= 400:
        return None

    text = response.json().get("choices", [{}])[0].get("message", {}).get("content", "")
    try:
        return _clean_analysis(_extract_json(text))
    except (json.JSONDecodeError, ValueError):
        return None


async def _analyze_with_gemini(image_bytes: bytes, mime_type: str) -> ScanAnalysis | None:
    body = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": _prompt()},
                    {
                        "inline_data": {
                            "mime_type": mime_type,
                            "data": base64.b64encode(image_bytes).decode("ascii"),
                        }
                    },
                ],
            }
        ],
        "generationConfig": {
            "temperature": 0.2,
            "response_mime_type": "application/json",
        },
    }

    async with httpx.AsyncClient(timeout=45) as client:
        try:
            response = await client.post(
                GEMINI_ENDPOINT_TEMPLATE.format(model=settings.gemini_model),
                params={"key": settings.gemini_api_key},
                json=body,
            )
        except httpx.RequestError:
            return None

    if response.status_code >= 400:
        return None

    data = response.json()
    text = (
        data.get("candidates", [{}])[0]
        .get("content", {})
        .get("parts", [{}])[0]
        .get("text", "")
    )
    try:
        return _clean_analysis(_extract_json(text))
    except (json.JSONDecodeError, ValueError):
        return None
