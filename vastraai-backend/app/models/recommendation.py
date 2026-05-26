from typing import Literal

from pydantic import BaseModel, Field, HttpUrl


class ScanAnalysis(BaseModel):
    style: str = Field(..., min_length=1, max_length=120)
    colors: list[str] = Field(default_factory=list, max_length=8)
    clothing_type: str = Field(..., min_length=1, max_length=160)
    occasion: str = Field(..., min_length=1, max_length=120)
    recommendations_context: str = Field(..., min_length=1, max_length=800)


class RecommendationRequest(BaseModel):
    gender: str = Field(..., min_length=1, max_length=50)
    age: int = Field(..., ge=13, le=100)
    body_type: str = Field(..., min_length=1, max_length=80)
    occasion: str = Field(..., min_length=1, max_length=100)
    weather: str = Field(..., min_length=1, max_length=80)
    style: str = Field(..., min_length=1, max_length=100)
    color_preference: str = Field(..., min_length=1, max_length=100)
    ethnic_or_western: Literal["ethnic", "western", "fusion"]
    formality: Literal["casual", "smart casual", "semi-formal", "formal", "festive"]
    scan_analysis: ScanAnalysis | None = None


class ProductRecommendation(BaseModel):
    id: str
    title: str
    brand: str
    price: float = Field(..., ge=0)
    image: HttpUrl
    product_url: HttpUrl
    category: str


class RecommendationResponse(BaseModel):
    products: list[ProductRecommendation] = Field(..., min_length=12, max_length=12)
