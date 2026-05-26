import hashlib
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


def _queries(preferences: RecommendationRequest) -> list[str]:
    scan = preferences.scan_analysis
    colors = " ".join(scan.colors[:3]) if scan else preferences.color_preference
    clothing = scan.clothing_type if scan else ""
    style = scan.style if scan else preferences.style
    context = scan.recommendations_context if scan else ""
    base = (
        f"{preferences.gender} {preferences.ethnic_or_western} {preferences.formality} "
        f"{style} {preferences.occasion} {preferences.weather} {colors} clothing"
    )
    return [
        f"{base} {clothing} buy online India",
        f"{preferences.gender} {style} shirts tops dresses trousers buy online India",
        f"{preferences.ethnic_or_western} {preferences.occasion} apparel {context} buy online India",
        f"{preferences.gender} {preferences.formality} clothing outfit pieces buy online India",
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
    if settings.environment == "development" or not settings.serpapi_api_key:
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
        except httpx.RequestError:
            return []
    if response.status_code >= 400:
        return []
    data = response.json()
    return data.get("shopping_results") or data.get("inline_shopping_results") or []


def _fallback_products(preferences: RecommendationRequest) -> list[ProductRecommendation]:
    # Used only if live search returns fewer than 12 clothing products.
    style = preferences.scan_analysis.style if preferences.scan_analysis else preferences.style
    gender = preferences.gender.lower()
    weather = preferences.weather.lower()
    occasion = preferences.occasion.lower()
    family = preferences.ethnic_or_western
    formal = preferences.formality in {"formal", "semi-formal", "smart casual"}
    warm = any(term in weather for term in ("hot", "warm", "humid", "summer"))
    cold = any(term in weather for term in ("cold", "cool", "winter"))

    if family == "ethnic" or "wedding" in occasion or "festive" in occasion:
        seeds = [
            ("Chikankari Cotton Kurta", "Myntra", 1999, "kurta"),
            ("Printed Anarkali Kurta Set", "Ajio", 3299, "anarkali"),
            ("Pastel Banarasi Saree", "Nykaa Fashion", 4599, "saree"),
            ("Silk Blend Lehenga Set", "Myntra", 5999, "lehenga"),
            ("Linen Nehru Jacket Kurta", "Ajio", 3899, "kurta"),
            ("Embroidered Co-ord Kurta Set", "Nykaa Fashion", 2899, "co-ord"),
            ("Cotton Straight Kurti", "Amazon India", 1299, "kurti"),
            ("Festive Brocade Sherwani", "Myntra", 5499, "sherwani"),
            ("Block Print Palazzo Set", "Ajio", 2499, "trousers"),
            ("Ivory Angrakha Kurta", "Nykaa Fashion", 2799, "kurta"),
            ("Organza Saree", "Myntra", 3999, "saree"),
            ("Handloom Cotton Kurta", "Amazon India", 1599, "kurta"),
        ]
    elif formal or "office" in occasion or "work" in occasion:
        seeds = [
            ("Oxford Cotton Shirt", "Myntra", 1799, "shirt"),
            ("Structured Single-Breasted Blazer", "Ajio", 4299, "blazer"),
            ("Wide-Leg Tailored Trousers", "Zara India", 2990, "trousers"),
            ("Poplin Work Shirt", "Nykaa Fashion", 1799, "shirt"),
            ("Fine Knit Polo", "H&M India", 1499, "knitwear"),
            ("Pleated Midi Skirt", "Zara India", 2890, "skirt"),
            ("Linen Blend Blazer", "Myntra", 3499, "blazer"),
            ("Straight Fit Chinos", "Amazon India", 1899, "trousers"),
            ("Minimal Shirt Dress", "H&M India", 2499, "dress"),
            ("Cotton Twill Overshirt", "Ajio", 2299, "jacket"),
            ("Sleeveless Shell Top", "Myntra", 999, "top"),
            ("Crepe Co-ord Set", "Nykaa Fashion", 3499, "co-ord"),
        ]
    else:
        seeds = [
            ("Relaxed Linen Shirt", "Myntra", 1899, "shirt"),
            ("Breton Cotton T-Shirt", "H&M India", 799, "t-shirt"),
            ("Straight Fit Jeans", "Amazon India", 2299, "jeans"),
            ("Utility Overshirt", "Ajio", 2499, "jacket"),
            ("Ribbed Knit Top", "Myntra", 999, "top"),
            ("Soft Cotton Co-ord Set", "Nykaa Fashion", 3499, "co-ord"),
            ("Lightweight Hoodie", "H&M India", 1599, "hoodie"),
            ("Denim Jacket", "Amazon India", 3299, "jacket"),
            ("Cotton Cargo Trousers", "Ajio", 2199, "trousers"),
            ("Casual Shirt Dress", "Myntra", 2499, "dress"),
            ("Textured Cardigan", "Nykaa Fashion", 2599, "cardigan"),
            ("Boxy Cotton Shirt", "Zara India", 2990, "shirt"),
        ]

    if warm:
        seeds = [seed for seed in seeds if seed[3] not in {"hoodie", "cardigan"}] + [
            ("Breathable Linen Trousers", "Myntra", 2199, "trousers"),
            ("Sleeveless Cotton Top", "H&M India", 899, "top"),
        ]
    elif cold:
        seeds = [
            ("Merino Knit Sweater", "Myntra", 2899, "knitwear"),
            ("Wool Blend Overshirt", "Ajio", 3499, "jacket"),
        ] + seeds

    if "men" in gender:
        seeds = [seed for seed in seeds if seed[3] not in {"dress", "skirt", "saree", "lehenga", "kurti"}]
    elif "women" in gender:
        seeds = [seed for seed in seeds if seed[3] not in {"sherwani"}]

    top_up = [
        ("Cotton Oxford Shirt", "Myntra", 1799, "shirt"),
        ("Tailored Chinos", "Ajio", 2199, "trousers"),
        ("Linen Blend Blazer", "Myntra", 3499, "blazer"),
        ("Fine Knit Sweater", "H&M India", 1899, "knitwear"),
        ("Straight Fit Jeans", "Amazon India", 2299, "jeans"),
        ("Cotton Utility Jacket", "Ajio", 2499, "jacket"),
        ("Minimal Co-ord Set", "Nykaa Fashion", 3499, "co-ord"),
        ("Handloom Kurta", "Myntra", 1999, "kurta"),
    ]
    seen_seed_names = {seed[0].lower() for seed in seeds}
    for seed in top_up:
        if len(seeds) >= 12:
            break
        if seed[0].lower() not in seen_seed_names:
            seeds.append(seed)
            seen_seed_names.add(seed[0].lower())

    retailer_search = {
        "Myntra": "https://www.myntra.com/{slug}?rawQuery={query}",
        "Ajio": "https://www.ajio.com/search/?text={query}",
        "Nykaa Fashion": "https://www.nykaafashion.com/catalogsearch/result/?q={query}",
        "Zara India": "https://www.zara.com/in/en/search?searchTerm={query}",
        "H&M India": "https://www2.hm.com/en_in/search-results.html?q={query}",
        "Amazon India": "https://www.amazon.in/s?k={query}",
    }
    products = []
    for index, (name, brand, price, category) in enumerate(seeds[:12]):
        title = name if name.lower().startswith(style.lower()) else f"{style} {name}".strip()
        query = quote_plus(f"{title} {preferences.gender} {preferences.occasion}")
        slug = quote_plus(title.lower().replace(" ", "-"))
        products.append(
            ProductRecommendation(
                id=f"fallback-{index + 1:03d}",
                title=title,
                brand=brand,
                price=float(price),
                image=(
                    "https://images.unsplash.com/photo-1558769132-cb1aea458c5e"
                    f"?auto=format&fit=crop&w=900&q=80&sig={index}"
                ),
                product_url=retailer_search.get(
                    brand,
                    "https://www.google.com/search?tbm=shop&q={query}",
                ).format(query=query, slug=slug),
                category=category,
            )
        )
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
        for product in _fallback_products(preferences):
            if product.title.lower() in seen:
                continue
            products.append(product)
            if len(products) >= 12:
                break

    return RecommendationResponse(products=products[:12])
