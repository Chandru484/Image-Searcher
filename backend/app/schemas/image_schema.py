from typing import List, Optional, Union
from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict


class ImageResult(BaseModel):
    product_name: str = Field(..., description="Name of the product or item")
    brand: Optional[str] = Field(None, description="Identified or provider-reported brand")
    category: str = Field(..., description="Standardized category of the product")
    image_url: str = Field(..., description="Direct URL to the high-resolution image")
    thumbnail_url: Optional[str] = Field(None, description="Direct URL to a thumbnail or preview image")
    source: str = Field(..., description="Provider name (e.g. Open Food Facts, Wikimedia Commons)")
    source_url: Optional[str] = Field(None, description="Original web page URL for attribution and details")
    license: Optional[str] = Field(None, description="Image license terms")
    creator: Optional[str] = Field(None, description="Photographer, author or contributor")
    match_type: str = Field(..., description="Match type: exact_product, same_brand, category_match, generic_keyword")
    relevance: float = Field(..., ge=0.0, le=1.0, description="Calculated relevance score between 0.0 and 1.0")
    is_unbranded: bool = Field(False, description="True if the image represents an unbranded photograph or commodity without brand packaging")

    # AI Verification fields (optional)
    ai_verified: Optional[bool] = Field(None, description="AI verification result: True=relevant, False=not relevant, None=not verified")
    ai_confidence: Optional[float] = Field(None, ge=0.0, le=1.0, description="AI confidence score for verification")
    ai_product_match: Optional[str] = Field(None, description="Product name identified by AI")
    ai_brand_match: Optional[str] = Field(None, description="Brand identified by AI")
    ai_category_match: Optional[str] = Field(None, description="Category identified by AI")
    ai_reasoning: Optional[str] = Field(None, description="AI reasoning for verification result")
    ai_detected_variant: Optional[str] = Field(None, description="Product variant identified by AI")
    ai_detected_size: Optional[str] = Field(None, description="Package size identified by AI")
    ai_packaging_visible: Optional[bool] = Field(None, description="Whether genuine product packaging is visible")
    ai_catalogue_quality: Optional[str] = Field(None, description="AI assessment of catalogue presentation quality")
    ai_rejection_reason: Optional[str] = Field(None, description="AI rejection reason if deemed unsuitable")
    ai_verification_key: Optional[str] = Field(None, description="Identity key the AI verdict was computed against (query|brand|variant|size)")
    ai_verified_at: Optional[float] = Field(None, description="Unix timestamp of the AI verification")

    # Stage 3.62B quality-contract dimensions (all optional, backward compatible)
    provenance: Optional[str] = Field(None, description="Image origin: manufacturer_official, authorized_retailer, established_retailer, other_web_source, unknown")
    provenance_domain: Optional[str] = Field(None, description="Domain the image was hosted on")
    provenance_evidence: Optional[str] = Field(None, description="Why this provenance was assigned")
    presentation_score: Optional[float] = Field(None, ge=0.0, le=1.0, description="Heuristic catalogue-presentation score")
    presentation_flags: Optional[list] = Field(None, description="Presentation evidence flags")
    white_background: Optional[str] = Field(None, description="likely / unknown / unlikely - never fabricated")
    page_type: Optional[str] = Field(None, description="Source page type: product_listing / editorial / design_portfolio / unknown")
    page_type_evidence: Optional[str] = Field(None, description="Basis for the page-type classification")
    usage_rights: Optional[str] = Field(None, description="commercial_use_verified / conditional / noncommercial_only / rights_unknown / prohibited")
    usage_rights_evidence: Optional[str] = Field(None, description="Basis for the usage-rights classification")
    attribution_required: Optional[bool] = Field(None, description="Whether reuse requires attribution")


class SearchResponse(BaseModel):
    query: str
    original_query: Optional[str] = None
    detected_language: Optional[str] = None
    translated_query: Optional[str] = None
    brand: Optional[str] = None
    category: str
    unbranded_only: bool = False
    total_results: int
    results: List[ImageResult]


class BatchSearchRequest(BaseModel):
    queries: List[str] = Field(..., min_length=1, max_length=50, description="List of product query strings")
    limit_per_query: int = Field(3, ge=1, le=10, description="Max images per query")
    unbranded: bool = Field(False, description="Default unbranded setting for queries")


class BatchSearchResponse(BaseModel):
    total_queries: int
    results: List[SearchResponse]


class ProductSaveRequest(BaseModel):
    product_name: str
    brand: Optional[str] = None
    category: str
    image_url: str
    thumbnail_url: Optional[str] = None
    source: str
    source_url: Optional[str] = None
    license: Optional[str] = None
    creator: Optional[str] = None
    match_type: Optional[str] = None
    relevance: Optional[float] = None
    is_unbranded: Optional[bool] = False


class SavedProductResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: Union[str, int]
    product_name: str
    brand: Optional[str] = None
    category: str
    image_url: str
    local_image_path: Optional[str] = None
    thumbnail_url: Optional[str] = None
    source: str
    source_url: Optional[str] = None
    license: Optional[str] = None
    creator: Optional[str] = None
    match_type: Optional[str] = None
    relevance: Optional[float] = None
    is_unbranded: Optional[bool] = False
    created_at: Optional[datetime] = None


class CategoryItem(BaseModel):
    id: str
    label: str
    description: str
    examples: List[str]


class CategoriesResponse(BaseModel):
    categories: List[CategoryItem]


class ForwardSearchRequest(BaseModel):
    query: str = Field(..., description="Product query to search")
    external_api_url: str = Field(..., description="External API endpoint to send the search results to")
    headers: Optional[dict] = Field(default_factory=dict, description="Optional custom headers (e.g. Authorization, Content-Type, API keys)")
    limit: int = Field(5, ge=1, le=10, description="Number of relevant images to retrieve")
    unbranded: bool = Field(False, description="Search for unbranded/generic produce")


class ForwardSearchResponse(BaseModel):
    status: str = Field(..., description="Success or failure status")
    external_api_url: str = Field(..., description="Destination external API URL")
    external_status_code: int = Field(..., description="HTTP status code received from external API")
    external_response: Optional[Union[dict, list, str]] = Field(None, description="Response returned by the external API")
    search_data: SearchResponse = Field(..., description="The product image search data that was sent")


class HealthResponse(BaseModel):
    status: str
    app_name: str
    version: str
    database: str
    providers: dict
