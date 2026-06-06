import hashlib
import json
import re
from urllib.parse import quote_plus
from typing import Any

import httpx

from app.models.recommendation import (
    ProductRecommendation,
    RecommendationRequest,
    RecommendationResponse,
)
from app.utils.config import settings


SERPAPI_ENDPOINT = "https://serpapi.com/search.json"
GEMINI_ENDPOINT_TEMPLATE = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "{model}:generateContent"
)
GROQ_CHAT_COMPLETIONS_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
BLOCKED_TERMS = (
    "shoe",
    "sneaker",
    "loafer",
    "sandal",
    "heel",
    "boot",
    "footwear",
    "bag",
    "handbag",
    "clutch",
    "watch",
    "belt",
    "wallet",
    "jewel",
    "jewelry",
    "necklace",
    "earring",
    "ring",
    "bracelet",
    "sunglass",
    "perfume",
    "fragrance",
    "cap",
    "hat",
    "scarf",
    "tie",
    "sock",
    "accessor",
)
RETAILER_SEARCH_URLS = {
    "myntra": "https://www.myntra.com/{slug}?rawQuery={query}",
    "ajio": "https://www.ajio.com/search/?text={query}",
    "nykaa fashion": "https://www.nykaafashion.com/catalogsearch/result/?q={query}",
    "zara india": "https://www.zara.com/in/en/search?searchTerm={query}",
    "h&m india": "https://www2.hm.com/en_in/search-results.html?q={query}",
    "amazon india": "https://www.amazon.in/s?k={query}",
}
CLOTHING_TERMS = (
    "shirt",
    "t-shirt",
    "tee",
    "top",
    "blouse",
    "kurta",
    "kurti",
    "saree",
    "lehenga",
    "dress",
    "jeans",
    "trouser",
    "pants",
    "skirt",
    "blazer",
    "jacket",
    "hoodie",
    "sweater",
    "cardigan",
    "co-ord",
    "suit",
    "anarkali",
    "sherwani",
)


def _scan_text(preferences: RecommendationRequest) -> str:
    scan = preferences.scan_analysis
    if not scan:
        return ""
    return " ".join(
        [
            scan.style,
            " ".join(scan.colors),
            scan.clothing_type,
            scan.occasion,
            scan.recommendations_context,
        ]
    )


def _extract_json(text: str) -> Any:
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL)
    raw = fenced.group(1) if fenced else text
    start_obj = raw.find("{")
    start_arr = raw.find("[")
    starts = [idx for idx in (start_obj, start_arr) if idx != -1]
    if not starts:
        raise ValueError("The model did not return JSON.")
    start = min(starts)
    end = raw.rfind("}" if raw[start] == "{" else "]")
    if end == -1 or end <= start:
        raise ValueError("The model did not return complete JSON.")
    return json.loads(raw[start : end + 1])


def _queries(preferences):
    scan = preferences.scan_analysis
    gender = preferences.gender
    body_type = preferences.body_type
    occasion = preferences.occasion
    weather = preferences.weather
    style = preferences.style
    color = preferences.color_preference
    family = preferences.ethnic_or_western
    formality = preferences.formality

    if scan:
        colors = " ".join(scan.colors[:3])
        return [
            f"{gender} {scan.style} {scan.clothing_type} {scan.occasion} {colors} clothing India",
            f"{gender} {style} {occasion} {color} apparel India",
            f"{colors} {scan.style} clothing India",
            f"{scan.clothing_type} matching outfits {colors} India",
            f"{scan.recommendations_context} clothing India",
        ]

    clothing_focus = "ethnic wear" if family == "ethnic" else "western wear"
    if family == "fusion":
        clothing_focus = "indo western wear"
    if formality in {"formal", "semi-formal"}:
        clothing_focus = "formal clothing"
    if occasion == "festive":
        clothing_focus = "festive clothing"

    return [
        f"{gender} {style} {occasion} {clothing_focus} {color} India",
        f"{gender} {body_type} body type {style} {occasion} clothing India",
        f"{gender} {weather} weather {style} {clothing_focus} India",
        f"{color} {style} {occasion} apparel for {gender} India",
        f"{gender} {formality} {family} outfit clothing India",
    ]


def _parse_price(value: Any) -> float:
    if isinstance(value, int | float):
        return float(value)
    text = str(value or "")
    numbers = re.findall(r"\d+(?:,\d{2,3})*(?:\.\d+)?|\d+(?:\.\d+)?", text)
    if not numbers:
        return 0.0
    return float(numbers[0].replace(",", ""))


def _category_for(title: str) -> str:
    lower = title.lower()
    for term in CLOTHING_TERMS:
        if term in lower:
            return term
    return "clothing"


def _is_clothing(item: dict[str, Any]) -> bool:
    haystack = " ".join(
        str(item.get(key, "")) for key in ("title", "snippet", "source", "category")
    ).lower()
    if any(term in haystack for term in BLOCKED_TERMS):
        return False
    return any(term in haystack for term in CLOTHING_TERMS)


def _product_id(title: str, url: str) -> str:
    digest = hashlib.sha1(f"{title}|{url}".encode("utf-8")).hexdigest()[:12]
    return f"serpapi-{digest}"


def _ai_product_id(title: str, url: str, source: str) -> str:
    digest = hashlib.sha1(f"{title}|{url}".encode("utf-8")).hexdigest()[:12]
    return f"{source}-{digest}"


def _search_url(title: str, brand: str, preferences: RecommendationRequest) -> str:
    query = quote_plus(f"{title} {brand} {preferences.gender} {preferences.occasion} buy online India")
    slug = quote_plus(title.lower().replace(" ", "-"))
    template = RETAILER_SEARCH_URLS.get(brand.lower(), "https://www.google.com/search?tbm=shop&q={query}")
    return template.format(query=query, slug=slug)


def _image_url(title: str, category: str, index: int) -> str:
    query = quote_plus(f"{title} {category} fashion clothing")
    return f"https://source.unsplash.com/900x1200/?{query}&sig={index}"


def _normalize_product(item: dict[str, Any]) -> ProductRecommendation | None:
    title = str(item.get("title") or "").strip()
    image = str(item.get("thumbnail") or item.get("image") or "").strip()
    product_url = str(item.get("link") or item.get("product_link") or "").strip()
    if not title or not image.startswith("http") or not product_url.startswith("http"):
        return None

    brand = str(
        item.get("source")
        or item.get("seller")
        or item.get("merchant")
        or title.split()[0]
        or "Store"
    ).strip()
    price = _parse_price(item.get("extracted_price") or item.get("price"))

    return ProductRecommendation(
        id=_product_id(title, product_url),
        title=title[:160],
        brand=brand[:80],
        price=price,
        image=image,
        product_url=product_url,
        category=_category_for(title),
    )


async def _search_serpapi(query: str) -> list[dict[str, Any]]:
    if not settings.serpapi_api_key:
        return []

    params = {
        "engine": "google_shopping",
        "q": query,
        "gl": "in",
        "hl": "en",
        "api_key": settings.serpapi_api_key,
        "num": 20,
    }
    async with httpx.AsyncClient(timeout=35) as client:
        try:
            response = await client.get(SERPAPI_ENDPOINT, params=params)
        except httpx.RequestError as exc:
            raise ValueError(f"Shopping search request failed for query: {query}") from exc
    if response.status_code >= 400:
        return []
    data = response.json()
    return data.get("shopping_results") or data.get("inline_shopping_results") or []


def _groq_prompt(preferences: RecommendationRequest) -> str:
    scan = _scan_text(preferences) or "No image scan was provided."
    return f"""Create 12 personalized fashion clothing recommendations for an Indian shopping app.

User preferences:
- gender: {preferences.gender}
- age: {preferences.age}
- body type: {preferences.body_type}
- occasion: {preferences.occasion}
- weather: {preferences.weather}
- style: {preferences.style}
- color preference: {preferences.color_preference}
- clothing family: {preferences.ethnic_or_western}
- formality: {preferences.formality}
- scan context: {scan}

Return JSON only:
{{
  "products": [
    {{
      "title": "specific clothing item name",
      "brand": "one Indian or India-available fashion retailer",
      "price": 1999,
      "category": "shirt"
    }}
  ]
}}

Rules:
- Return exactly 12 products.
- Recommend clothing only: tops, shirts, t-shirts, dresses, kurtas, sarees, trousers, jeans, skirts, jackets, blazers, co-ords.
- Do not include shoes, watches, jewelry, bags, belts, perfume, eyewear, hats, caps, scarves, ties, socks, or accessories.
- Match the style, color, weather, body type, and occasion.
- Use realistic INR prices as numbers.
- Use varied categories and brands."""


def _normalize_groq_product(
    item: dict[str, Any],
    preferences: RecommendationRequest,
    index: int,
    source: str,
) -> ProductRecommendation | None:
    title = str(item.get("title") or "").strip()
    brand = str(item.get("brand") or "Myntra").strip()
    category = str(item.get("category") or _category_for(title)).strip()
    if not title:
        return None
    if any(term in f"{title} {category}".lower() for term in BLOCKED_TERMS):
        return None
    if category == "clothing":
        category = _category_for(title)
    product_url = _search_url(title, brand, preferences)
    return ProductRecommendation(
        id=_ai_product_id(title, product_url, source),
        title=title[:160],
        brand=brand[:80],
        price=_parse_price(item.get("price")) or 1999.0,
        image=_image_url(title, category, index),
        product_url=product_url,
        category=category[:80],
    )


async def _generate_with_groq(preferences: RecommendationRequest) -> list[ProductRecommendation]:
    if not settings.groq_api_key:
        return []

    body = {
        "model": settings.groq_model,
        "messages": [
            {
                "role": "system",
                "content": "You are a fashion recommendation engine. Return valid JSON only.",
            },
            {"role": "user", "content": _groq_prompt(preferences)},
        ],
        "temperature": 0.45,
        "max_completion_tokens": 2200,
        "response_format": {"type": "json_object"},
    }

    async with httpx.AsyncClient(timeout=60) as client:
        try:
            response = await client.post(
                GROQ_CHAT_COMPLETIONS_ENDPOINT,
                headers={"Authorization": f"Bearer {settings.groq_api_key}"},
                json=body,
            )
        except httpx.RequestError:
            return []

    if response.status_code >= 400:
        return []

    text = response.json().get("choices", [{}])[0].get("message", {}).get("content", "")
    try:
        payload = _extract_json(text)
    except (json.JSONDecodeError, ValueError):
        return []

    raw_products = payload.get("products", []) if isinstance(payload, dict) else payload
    if not isinstance(raw_products, list):
        return []

    products: list[ProductRecommendation] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_products):
        if not isinstance(item, dict):
            continue
        product = _normalize_groq_product(item, preferences, index, "groq")
        if not product:
            continue
        key = product.title.lower().strip()
        if key in seen:
            continue
        seen.add(key)
        products.append(product)
        if len(products) >= 12:
            break
    return products


async def _generate_with_gemini(preferences: RecommendationRequest) -> list[ProductRecommendation]:
    if not settings.gemini_api_key:
        return []

    body = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": (
                            "You are a fashion recommendation engine. "
                            "Return valid JSON only.\n\n"
                            f"{_groq_prompt(preferences)}"
                        )
                    }
                ],
            }
        ],
        "generationConfig": {
            "temperature": 0.45,
            "maxOutputTokens": 2200,
            "response_mime_type": "application/json",
        },
    }

    async with httpx.AsyncClient(timeout=60) as client:
        try:
            response = await client.post(
                GEMINI_ENDPOINT_TEMPLATE.format(model=settings.gemini_model),
                params={"key": settings.gemini_api_key},
                json=body,
            )
        except httpx.RequestError:
            return []

    if response.status_code >= 400:
        return []

    data = response.json()
    text = (
        data.get("candidates", [{}])[0]
        .get("content", {})
        .get("parts", [{}])[0]
        .get("text", "")
    )
    try:
        payload = _extract_json(text)
    except (json.JSONDecodeError, ValueError):
        return []

    raw_products = payload.get("products", []) if isinstance(payload, dict) else payload
    if not isinstance(raw_products, list):
        return []

    products: list[ProductRecommendation] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_products):
        if not isinstance(item, dict):
            continue
        product = _normalize_groq_product(item, preferences, index, "gemini")
        if not product:
            continue
        key = product.title.lower().strip()
        if key in seen:
            continue
        seen.add(key)
        products.append(product)
        if len(products) >= 12:
            break
    return products


async def get_recommendations(
    preferences: RecommendationRequest,
) -> RecommendationResponse:
    products: list[ProductRecommendation] = []
    seen: set[str] = set()

    for query in _queries(preferences):
        for item in await _search_serpapi(query):
            if not _is_clothing(item):
                continue
            product = _normalize_product(item)
            if not product:
                continue
            key = product.product_url.unicode_string()
            title_key = product.title.lower().strip()
            if key in seen or title_key in seen:
                continue
            seen.add(key)
            seen.add(title_key)
            products.append(product)
            if len(products) >= 12:
                return RecommendationResponse(products=products[:12])

    if len(products) < 12:
        for product in await _generate_with_gemini(preferences):
            title_key = product.title.lower().strip()
            if title_key in seen:
                continue
            seen.add(title_key)
            products.append(product)
            if len(products) >= 12:
                break

    if len(products) < 12:
        for product in await _generate_with_groq(preferences):
            title_key = product.title.lower().strip()
            if title_key in seen:
                continue
            seen.add(title_key)
            products.append(product)
            if len(products) >= 12:
                break

    if len(products) < 12:
        raise ValueError("Unable to generate 12 clothing recommendations. Check GROQ_API_KEY or SERPAPI_API_KEY.")

    return RecommendationResponse(products=products[:12])
