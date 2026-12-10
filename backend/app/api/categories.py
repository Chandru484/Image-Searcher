from fastapi import APIRouter
from app.schemas.image_schema import CategoriesResponse, CategoryItem
from app.services.query_processor import (
    CATEGORY_PACKAGED_GROCERIES,
    CATEGORY_FRUITS_VEGETABLES,
    CATEGORY_PERSONAL_CARE,
    CATEGORY_BABY_CARE,
    CATEGORY_HOUSEHOLD_PRODUCTS,
    CATEGORY_BEVERAGES_SNACKS,
    CATEGORY_FROZEN_RTE,
    CATEGORY_OTHER,
)

router = APIRouter(prefix="/api/categories", tags=["Categories"])

CATEGORIES_DATA = [
    CategoryItem(
        id="all",
        label="All Categories",
        description="Search across all departmental-store departments",
        examples=["Apple", "Tata Salt", "Surf Excel", "Dove Soap", "Parle-G"],
    ),
    CategoryItem(
        id="packaged_groceries",
        label=CATEGORY_PACKAGED_GROCERIES,
        description="Packaged food staples, flour, rice, salt, spices, pulses, and cooking oils",
        examples=["Tata Salt", "Aashirvaad Atta", "Fortune Oil", "Maggi"],
    ),
    CategoryItem(
        id="fruits_and_vegetables",
        label=CATEGORY_FRUITS_VEGETABLES,
        description="Fresh supermarket fruits, vegetables, produce, and herbs",
        examples=["Apple", "Banana", "Tomato", "Potato", "Onion"],
    ),
    CategoryItem(
        id="personal_care",
        label=CATEGORY_PERSONAL_CARE,
        description="Soaps, shampoos, oral hygiene, skin care, and personal grooming items",
        examples=["Dove Soap", "Colgate", "Nivea Cream", "Head & Shoulders"],
    ),
    CategoryItem(
        id="baby_care",
        label=CATEGORY_BABY_CARE,
        description="Baby diapers, wipes, toiletries, formula and feeding products",
        examples=["Diapers", "Baby Wipes", "Cerelac", "Formula Milk"],
    ),
    CategoryItem(
        id="household_products",
        label=CATEGORY_HOUSEHOLD_PRODUCTS,
        description="Laundry detergents, surface cleaners, dishwash bars, and insect repellents",
        examples=["Surf Excel", "Vim Dishwash", "Ariel", "Harpic"],
    ),
    CategoryItem(
        id="beverages_and_snacks",
        label=CATEGORY_BEVERAGES_SNACKS,
        description="Biscuits, soft drinks, tea, coffee, wafers, chips, and confectionery",
        examples=["Parle-G", "Pepsi", "Lay's", "Nescafe", "Coca-Cola"],
    ),
    CategoryItem(
        id="frozen_and_ready_to_eat",
        label=CATEGORY_FROZEN_RTE,
        description="Frozen vegetables, frozen snacks, ready meals and instant foods",
        examples=["Frozen Peas", "Frozen Parotta", "Ready Meal", "Momos"],
    ),
    CategoryItem(
        id="other",
        label=CATEGORY_OTHER,
        description="General supermarket supplies and miscellaneous retail products",
        examples=["Notebook", "Batteries", "Storage Container"],
    ),
]


@router.get("", response_model=CategoriesResponse)
@router.get("/", response_model=CategoriesResponse, include_in_schema=False)
async def get_categories():
    """Retrieve supported product categories for catalogue filtering."""
    return CategoriesResponse(categories=CATEGORIES_DATA)
