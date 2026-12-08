import re
from typing import Dict, List, Optional, Tuple
from app.services.language_translator import translate_query

# Comprehensive departmental-store category definitions
CATEGORY_PACKAGED_GROCERIES = "Packaged Groceries"
CATEGORY_FRUITS_VEGETABLES = "Fruits and Vegetables"
CATEGORY_PERSONAL_CARE = "Personal Care"
CATEGORY_HOUSEHOLD_PRODUCTS = "Household Products"
CATEGORY_BEVERAGES_SNACKS = "Beverages and Snacks"
CATEGORY_OTHER = "Other"

ALL_CATEGORIES = [
    CATEGORY_PACKAGED_GROCERIES,
    CATEGORY_FRUITS_VEGETABLES,
    CATEGORY_PERSONAL_CARE,
    CATEGORY_HOUSEHOLD_PRODUCTS,
    CATEGORY_BEVERAGES_SNACKS,
    CATEGORY_OTHER,
]

# Common Departmental Store Brand Dictionary (Multi-word brands first)
KNOWN_BRANDS: Dict[str, Tuple[str, str]] = {
    "surf excel": ("Surf Excel", CATEGORY_HOUSEHOLD_PRODUCTS),
    "aashirvaad": ("Aashirvaad", CATEGORY_PACKAGED_GROCERIES),
    "tata salt": ("Tata", CATEGORY_PACKAGED_GROCERIES),
    "tata tea": ("Tata", CATEGORY_BEVERAGES_SNACKS),
    "tata": ("Tata", CATEGORY_PACKAGED_GROCERIES),
    "parle-g": ("Parle", CATEGORY_BEVERAGES_SNACKS),
    "parle g": ("Parle", CATEGORY_BEVERAGES_SNACKS),
    "parle": ("Parle", CATEGORY_BEVERAGES_SNACKS),
    "milk bikis": ("Britannia", CATEGORY_BEVERAGES_SNACKS),
    "milkbikis": ("Britannia", CATEGORY_BEVERAGES_SNACKS),
    "good day": ("Britannia", CATEGORY_BEVERAGES_SNACKS),
    "goodday": ("Britannia", CATEGORY_BEVERAGES_SNACKS),
    "marie gold": ("Britannia", CATEGORY_BEVERAGES_SNACKS),
    "mariegold": ("Britannia", CATEGORY_BEVERAGES_SNACKS),
    "bourbon": ("Britannia", CATEGORY_BEVERAGES_SNACKS),
    "50-50": ("Britannia", CATEGORY_BEVERAGES_SNACKS),
    "dark fantasy": ("Sunfeast", CATEGORY_BEVERAGES_SNACKS),
    "dove": ("Dove", CATEGORY_PERSONAL_CARE),
    "colgate": ("Colgate", CATEGORY_PERSONAL_CARE),
    "close up": ("Close Up", CATEGORY_PERSONAL_CARE),
    "closeup": ("Close Up", CATEGORY_PERSONAL_CARE),
    "close-up": ("Close Up", CATEGORY_PERSONAL_CARE),
    "dant kanti": ("Patanjali", CATEGORY_PERSONAL_CARE),
    "himalaya": ("Himalaya", CATEGORY_PERSONAL_CARE),
    "dabur": ("Dabur", CATEGORY_PERSONAL_CARE),
    "santoor": ("Santoor", CATEGORY_PERSONAL_CARE),
    "medimix": ("Medimix", CATEGORY_PERSONAL_CARE),
    "cinthol": ("Godrej", CATEGORY_PERSONAL_CARE),
    "mysore sandal": ("Mysore Sandal", CATEGORY_PERSONAL_CARE),
    "pears": ("Pears", CATEGORY_PERSONAL_CARE),
    "hamam": ("Hamam", CATEGORY_PERSONAL_CARE),
    "dairy milk": ("Cadbury", CATEGORY_BEVERAGES_SNACKS),
    "dairymilk": ("Cadbury", CATEGORY_BEVERAGES_SNACKS),
    "cadbury": ("Cadbury", CATEGORY_BEVERAGES_SNACKS),
    "bournvita": ("Cadbury", CATEGORY_BEVERAGES_SNACKS),
    "oreo": ("Cadbury", CATEGORY_BEVERAGES_SNACKS),
    "kit kat": ("Nestle", CATEGORY_BEVERAGES_SNACKS),
    "kitkat": ("Nestle", CATEGORY_BEVERAGES_SNACKS),
    "munch": ("Nestle", CATEGORY_BEVERAGES_SNACKS),
    "perk": ("Cadbury", CATEGORY_BEVERAGES_SNACKS),
    "frooti": ("Frooti", CATEGORY_BEVERAGES_SNACKS),
    "maaza": ("Maaza", CATEGORY_BEVERAGES_SNACKS),
    "slice": ("Slice", CATEGORY_BEVERAGES_SNACKS),
    "pepsi": ("Pepsi", CATEGORY_BEVERAGES_SNACKS),
    "coca-cola": ("Coca-Cola", CATEGORY_BEVERAGES_SNACKS),
    "coca cola": ("Coca-Cola", CATEGORY_BEVERAGES_SNACKS),
    "coke": ("Coca-Cola", CATEGORY_BEVERAGES_SNACKS),
    "sprite": ("Sprite", CATEGORY_BEVERAGES_SNACKS),
    "thums up": ("Thums Up", CATEGORY_BEVERAGES_SNACKS),
    "maggi": ("Maggi", CATEGORY_BEVERAGES_SNACKS),
    "britannia": ("Britannia", CATEGORY_BEVERAGES_SNACKS),
    "sunfeast": ("Sunfeast", CATEGORY_BEVERAGES_SNACKS),
    "haldiram": ("Haldiram's", CATEGORY_BEVERAGES_SNACKS),
    "haldirams": ("Haldiram's", CATEGORY_BEVERAGES_SNACKS),
    "lay's": ("Lay's", CATEGORY_BEVERAGES_SNACKS),
    "lays": ("Lay's", CATEGORY_BEVERAGES_SNACKS),
    "kurkure": ("Kurkure", CATEGORY_BEVERAGES_SNACKS),
    "amul": ("Amul", CATEGORY_PACKAGED_GROCERIES),
    "fortune": ("Fortune", CATEGORY_PACKAGED_GROCERIES),
    "saffola": ("Saffola", CATEGORY_PACKAGED_GROCERIES),
    "dharampal": ("Catch", CATEGORY_PACKAGED_GROCERIES),
    "everest": ("Everest", CATEGORY_PACKAGED_GROCERIES),
    "mdh": ("MDH", CATEGORY_PACKAGED_GROCERIES),
    "nivea": ("Nivea", CATEGORY_PERSONAL_CARE),
    "head & shoulders": ("Head & Shoulders", CATEGORY_PERSONAL_CARE),
    "head and shoulders": ("Head & Shoulders", CATEGORY_PERSONAL_CARE),
    "pantene": ("Pantene", CATEGORY_PERSONAL_CARE),
    "garnier": ("Garnier", CATEGORY_PERSONAL_CARE),
    "lux": ("Lux", CATEGORY_PERSONAL_CARE),
    "lifebuoy": ("Lifebuoy", CATEGORY_PERSONAL_CARE),
    "dettol": ("Dettol", CATEGORY_PERSONAL_CARE),
    "pepsodent": ("Pepsodent", CATEGORY_PERSONAL_CARE),
    "sensodyne": ("Sensodyne", CATEGORY_PERSONAL_CARE),
    "vaseline": ("Vaseline", CATEGORY_PERSONAL_CARE),
    "ponds": ("Pond's", CATEGORY_PERSONAL_CARE),
    "pond's": ("Pond's", CATEGORY_PERSONAL_CARE),
    "gillette": ("Gillette", CATEGORY_PERSONAL_CARE),
    "whisper": ("Whisper", CATEGORY_PERSONAL_CARE),
    "stayfree": ("Stayfree", CATEGORY_PERSONAL_CARE),
    "ariel": ("Ariel", CATEGORY_HOUSEHOLD_PRODUCTS),
    "tide": ("Tide", CATEGORY_HOUSEHOLD_PRODUCTS),
    "vim": ("Vim", CATEGORY_HOUSEHOLD_PRODUCTS),
    "harpic": ("Harpic", CATEGORY_HOUSEHOLD_PRODUCTS),
    "colin": ("Colin", CATEGORY_HOUSEHOLD_PRODUCTS),
    "lizol": ("Lizol", CATEGORY_HOUSEHOLD_PRODUCTS),
    "comfort": ("Comfort", CATEGORY_HOUSEHOLD_PRODUCTS),
    "pril": ("Pril", CATEGORY_HOUSEHOLD_PRODUCTS),
    "godrej": ("Godrej", CATEGORY_HOUSEHOLD_PRODUCTS),
    "good knight": ("Good Knight", CATEGORY_HOUSEHOLD_PRODUCTS),
    "all out": ("All Out", CATEGORY_HOUSEHOLD_PRODUCTS),
    "hit": ("HIT", CATEGORY_HOUSEHOLD_PRODUCTS),
    "nescafe": ("Nescafe", CATEGORY_BEVERAGES_SNACKS),
    "bru": ("Bru", CATEGORY_BEVERAGES_SNACKS),
    "horlicks": ("Horlicks", CATEGORY_BEVERAGES_SNACKS),
    "boost": ("Boost", CATEGORY_BEVERAGES_SNACKS),
    "red label": ("Red Label", CATEGORY_BEVERAGES_SNACKS),
    "lipton": ("Lipton", CATEGORY_BEVERAGES_SNACKS),
    "taj mahal": ("Taj Mahal", CATEGORY_BEVERAGES_SNACKS),
    "patanjali": ("Patanjali", CATEGORY_PACKAGED_GROCERIES),
    "kellogg's": ("Kellogg's", CATEGORY_PACKAGED_GROCERIES),
    "kelloggs": ("Kellogg's", CATEGORY_PACKAGED_GROCERIES),
    "quaker": ("Quaker", CATEGORY_PACKAGED_GROCERIES),
    # Tamil Nadu Specific Iconic Brands
    "milky mist": ("Milky Mist", CATEGORY_PACKAGED_GROCERIES),
    "dabur hommade": ("Dabur Hommade", CATEGORY_PACKAGED_GROCERIES),
    "tata sampann": ("Tata Sampann", CATEGORY_PACKAGED_GROCERIES),
    "parachute": ("Parachute", CATEGORY_PERSONAL_CARE),
    "aavin": ("Aavin", CATEGORY_PACKAGED_GROCERIES),
    "aachi masala": ("Aachi", CATEGORY_PACKAGED_GROCERIES),
    "aachi": ("Aachi", CATEGORY_PACKAGED_GROCERIES),
    "sakthi masala": ("Sakthi", CATEGORY_PACKAGED_GROCERIES),
    "sakthi": ("Sakthi", CATEGORY_PACKAGED_GROCERIES),
    "idhayam": ("Idhayam", CATEGORY_PACKAGED_GROCERIES),
    "gold winner": ("Gold Winner", CATEGORY_PACKAGED_GROCERIES),
    "narasu's": ("Narasu's", CATEGORY_BEVERAGES_SNACKS),
    "narasus": ("Narasu's", CATEGORY_BEVERAGES_SNACKS),
    "cothas": ("Cothas", CATEGORY_BEVERAGES_SNACKS),
    "leo coffee": ("Leo", CATEGORY_BEVERAGES_SNACKS),
    "leo": ("Leo", CATEGORY_BEVERAGES_SNACKS),
    "avt": ("AVT", CATEGORY_BEVERAGES_SNACKS),
    "chakra gold": ("Chakra Gold", CATEGORY_BEVERAGES_SNACKS),
    "3 roses": ("3 Roses", CATEGORY_BEVERAGES_SNACKS),
    "vvd gold": ("VVD", CATEGORY_PACKAGED_GROCERIES),
    "vvd": ("VVD", CATEGORY_PACKAGED_GROCERIES),
    "anil": ("Anil", CATEGORY_PACKAGED_GROCERIES),
    "manna": ("Manna", CATEGORY_PACKAGED_GROCERIES),
    "lion dates": ("Lion", CATEGORY_PACKAGED_GROCERIES),
    "grb": ("GRB", CATEGORY_PACKAGED_GROCERIES),
    "udhaya krishna": ("Udhaya Krishna", CATEGORY_PACKAGED_GROCERIES),
    "udhaiyam": ("Udhaiyam", CATEGORY_PACKAGED_GROCERIES),
    "naga": ("Naga", CATEGORY_PACKAGED_GROCERIES),
    "arokya": ("Arokya", CATEGORY_PACKAGED_GROCERIES),
    "hatsun": ("Hatsun", CATEGORY_PACKAGED_GROCERIES),
    "bovonto": ("Bovonto", CATEGORY_BEVERAGES_SNACKS),
    "kalimark": ("Kalimark", CATEGORY_BEVERAGES_SNACKS),
    "sabena": ("Sabena", CATEGORY_HOUSEHOLD_PRODUCTS),
    "chandrika": ("Chandrika", CATEGORY_PERSONAL_CARE),
    "rin": ("Rin", CATEGORY_HOUSEHOLD_PRODUCTS),
    "wheel": ("Wheel", CATEGORY_HOUSEHOLD_PRODUCTS),
    "meera": ("Meera", CATEGORY_PERSONAL_CARE),
    "clinic plus": ("Clinic Plus", CATEGORY_PERSONAL_CARE),
    "gokul santol": ("Gokul Santol", CATEGORY_PERSONAL_CARE),
    "cuticura": ("Cuticura", CATEGORY_PERSONAL_CARE),
}

COMMON_TERM_SPLITS: Dict[str, str] = {
    "milkbikis": "milk bikis",
    "milk-bikis": "milk bikis",
    "closeup": "close up",
    "close-up": "close up",
    "goodday": "good day",
    "good-day": "good day",
    "mariegold": "marie gold",
    "marie-gold": "marie gold",
    "dairymilk": "dairy milk",
    "dairy-milk": "dairy milk",
    "bournvita": "bournvita",
    "bourn-vita": "bournvita",
    "kitkat": "kit kat",
    "kit-kat": "kit kat",
    "surfexcel": "surf excel",
    "tatasalt": "tata salt",
    "dovesoap": "dove soap",
    "aashirvaadatta": "aashirvaad atta",
    "darkfantasy": "dark fantasy",
    "dantkanti": "dant kanti",
    "redlabel": "red label",
    "tajmahal": "taj mahal",
    # Tamil Nadu brand & staple splits
    "aavinpaal": "aavin milk",
    "aavinghee": "aavin ghee",
    "aachimasala": "aachi masala",
    "sakthimasala": "sakthi masala",
    "idhayamennai": "idhayam oil",
    "goldwinner": "gold winner",
    "narasuscoffee": "narasus coffee",
    "anilsemiya": "anil semiya",
    "hamamsoap": "hamam soap",
    "ponniarisi": "ponni rice",
    "idliarisi": "idli rice",
}

CATEGORY_KEYWORDS: Dict[str, List[str]] = {
    CATEGORY_FRUITS_VEGETABLES: [
        "apple", "banana", "tomato", "potato", "onion", "orange", "mango", "lemon",
        "lime", "grape", "grapes", "watermelon", "papaya", "pineapple", "strawberry",
        "guava", "pomegranate", "carrot", "cucumber", "cabbage", "cauliflower", "spinach",
        "garlic", "ginger", "capsicum", "chilli", "chili", "coriander", "mint", "fruit",
        "fruits", "vegetable", "vegetables", "produce", "beetroot", "radish", "pea", "peas",
        "drumstick", "shallots", "small onion", "plantain", "curry leaves", "brinjal", "okra",
        "bottle gourd", "ridge gourd", "snake gourd", "bitter gourd"
    ],
    CATEGORY_PERSONAL_CARE: [
        "soap", "shampoo", "conditioner", "toothpaste", "toothbrush", "paste", "tooth paste",
        "lotion", "cream", "face wash", "body wash", "deodorant", "perfume", "hair oil", "body oil",
        "sunscreen", "serum", "moisturizer", "shaving", "razor", "sanitary", "pad", "cleanser",
        "balm", "cosmetic", "lipstick", "lip balm", "gel", "shikakai"
    ],
    CATEGORY_HOUSEHOLD_PRODUCTS: [
        "detergent", "washing powder", "detergent powder", "liquid detergent", "dishwash", "bar soap",
        "floor cleaner", "toilet cleaner", "glass cleaner", "scrubber", "sponge", "broom", "mop",
        "insecticide", "mosquito", "repellent", "fabric conditioner", "bleach", "freshener", "cleaner"
    ],
    CATEGORY_BEVERAGES_SNACKS: [
        "biscuit", "biscuits", "cookie", "cookies", "bikis", "chips", "crisps", "snack", "snacks",
        "juice", "drink", "cola", "soda", "tea", "coffee", "water", "beverage", "energy drink",
        "wafers", "namkeen", "noodles", "instant noodles", "pasta", "chocolate", "candy"
    ],
    CATEGORY_PACKAGED_GROCERIES: [
        "atta", "flour", "rice", "dal", "pulses", "salt", "sugar", "oil", "cooking oil",
        "mustard oil", "sunflower oil", "ghee", "butter", "spice", "spices", "masala",
        "turmeric", "chilli powder", "cumin", "grain", "grains", "oats", "cereal", "honey",
        "jam", "sauce", "ketchup", "mayonnaise", "vinegar", "semiya", "vermicelli", "rava",
        "gingelly oil", "sesame oil", "sambar powder", "rasam powder", "asafoetida",
        "paneer", "curd", "milk", "mustard", "cardamom", "fenugreek", "fennel", "cloves",
        "cinnamon", "pepper", "poha", "jaggery", "crystal salt", "cashew", "raisins",
        "jeeragam", "kadugu", "vendhayam", "elakkai", "sompu", "soambu", "perungayam"
    ],
}


class ProcessedQuery:
    def __init__(
        self,
        raw_query: str,
        normalized_query: str,
        brand: Optional[str] = None,
        category: str = CATEGORY_OTHER,
        cleaned_terms: str = "",
        is_fresh_produce: bool = False,
        original_query: Optional[str] = None,
        detected_language: str = "english",
        translated_query: Optional[str] = None,
        unbranded_only: bool = False,
        is_generic_query: bool = False,
    ):
        self.raw_query = raw_query
        self.normalized_query = normalized_query
        self.brand = brand
        self.category = category
        self.cleaned_terms = cleaned_terms
        self.is_fresh_produce = is_fresh_produce
        self.original_query = original_query or raw_query
        self.detected_language = detected_language
        self.translated_query = translated_query or raw_query
        self.unbranded_only = unbranded_only
        self.is_generic_query = is_generic_query

    def to_dict(self) -> dict:
        return {
            "raw_query": self.raw_query,
            "normalized_query": self.normalized_query,
            "brand": self.brand,
            "category": self.category,
            "cleaned_terms": self.cleaned_terms,
            "is_fresh_produce": self.is_fresh_produce,
            "original_query": self.original_query,
            "detected_language": self.detected_language,
            "translated_query": self.translated_query,
            "unbranded_only": self.unbranded_only,
            "is_generic_query": self.is_generic_query,
        }


def normalize_text(text: str) -> str:
    """Strip extraneous whitespace and punctuation, lowercase string."""
    if not text:
        return ""
    text = text.strip().lower()
    text = re.sub(r"\s+", " ", text)
    return text


def process_query(
    raw_query: str,
    requested_category: Optional[str] = None,
    unbranded: bool = False,
) -> ProcessedQuery:
    """
    Analyze search query. Automatically detects Tamil and Tanglish,
    translates to English, identifies brand and product category.
    If unbranded=True, prioritizes generic commodity terms and strips brand constraint.
    """
    if not raw_query or not raw_query.strip():
        return ProcessedQuery(
            raw_query="",
            normalized_query="",
            brand=None,
            category=CATEGORY_OTHER,
            cleaned_terms="",
            is_fresh_produce=False,
            original_query=raw_query,
            detected_language="english",
            translated_query="",
            unbranded_only=unbranded,
            is_generic_query=True,
        )

    # 1. Detect language & Translate Tamil/Tanglish -> English
    eng_query, detected_lang, matched_term = translate_query(raw_query)
    norm = normalize_text(eng_query)

    # Normalize common glued brand/commodity words (e.g. 'milkbikis' -> 'milk bikis', 'closeup' -> 'close up')
    for glued, separated in COMMON_TERM_SPLITS.items():
        pattern = r"\b" + re.escape(glued) + r"\b"
        norm = re.sub(pattern, separated, norm)

    # 2. Detect Brand
    detected_brand: Optional[str] = None
    default_brand_category: Optional[str] = None
    remaining_terms = norm

    sorted_brands = sorted(KNOWN_BRANDS.keys(), key=lambda b: -len(b))
    for b_key in sorted_brands:
        pattern = r"\b" + re.escape(b_key) + r"\b"
        if re.search(pattern, norm):
            canonical, cat = KNOWN_BRANDS[b_key]
            detected_brand = canonical
            default_brand_category = cat
            remaining_terms = re.sub(pattern, "", remaining_terms).strip()
            remaining_terms = re.sub(r"\s+", " ", remaining_terms)
            break

    # If unbranded search is explicitly requested, ignore brand and use generic product term
    if unbranded:
        detected_brand = None

    # 3. Detect Category
    detected_category = CATEGORY_OTHER
    is_fresh_produce = False

    tokens = set(re.findall(r"\b\w+\b", norm))
    produce_keywords = set(CATEGORY_KEYWORDS[CATEGORY_FRUITS_VEGETABLES])
    processed_food_terms = {"powder", "paste", "masala", "thool", "podi", "sauce", "ketchup", "crush", "syrup", "juice", "drink"}

    if (tokens & produce_keywords) and not (tokens & processed_food_terms) and not detected_brand:
        detected_category = CATEGORY_FRUITS_VEGETABLES
        is_fresh_produce = True
    elif default_brand_category and not unbranded:
        detected_category = default_brand_category

    if detected_category == CATEGORY_OTHER:
        for cat, keywords in CATEGORY_KEYWORDS.items():
            if cat == CATEGORY_FRUITS_VEGETABLES and (tokens & processed_food_terms):
                continue
            if any(re.search(r"\b" + re.escape(kw) + r"\b", norm) for kw in keywords):
                detected_category = cat
                if cat == CATEGORY_FRUITS_VEGETABLES:
                    is_fresh_produce = True
                break

    if requested_category and requested_category.lower() not in ("all", "", "any"):
        for standard_cat in ALL_CATEGORIES:
            if standard_cat.lower() == requested_category.lower() or standard_cat.lower().replace(" ", "_") == requested_category.lower():
                detected_category = standard_cat
                if detected_category == CATEGORY_FRUITS_VEGETABLES:
                    is_fresh_produce = True
                break

    cleaned_terms = remaining_terms if (remaining_terms and remaining_terms != norm) else norm
    is_generic = (detected_brand is None)

    return ProcessedQuery(
        raw_query=eng_query,
        normalized_query=norm,
        brand=detected_brand,
        category=detected_category,
        cleaned_terms=cleaned_terms,
        is_fresh_produce=is_fresh_produce,
        original_query=raw_query,
        detected_language=detected_lang,
        translated_query=eng_query,
        unbranded_only=unbranded,
        is_generic_query=is_generic,
    )
