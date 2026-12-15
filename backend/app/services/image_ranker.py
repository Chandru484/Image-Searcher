import re
from typing import List, Optional, Set, Tuple
from app.schemas.image_schema import ImageResult
from app.services.image_assessment import assess_result
from app.services.fact_identity import FACT_PROVIDERS, fact_demote_photos_enabled
from app.services.query_processor import AMBIGUOUS_BRAND_KEYS, KNOWN_BRANDS, ProcessedQuery, normalize_text
from app.thresholds import MIN_RELEVANCE_THRESHOLD, is_relevant_score


def tokenize(text: str) -> List[str]:
    """Extract lowercase alphanumeric tokens."""
    if not text:
        return []
    return re.findall(r"\b\w+\b", text.lower())


# Product forms that must not match a plain product query. A negative term is
# ignored when the user explicitly asked for it (for example "tomato ketchup").
NEGATIVE_KEYWORDS = {
    "tomato": ["ketchup", "sauce", "soup", "paste", "powder", "puree"],
    "onion": ["powder", "flakes", "paste", "sauce"],
    "potato": ["chips", "crisps", "flakes", "powder", "fries"],
    "milk": ["powder", "condensed", "chocolate"],
    "turmeric": ["powder"],
    "chilli": ["powder"],
    "chili": ["powder"],
    "oil": ["engine", "motor"],
}

# Score given to a result that matches a negative product form.
NEGATIVE_MATCH_SCORE = 0.35
# Score given to a result that carries a different, explicitly detected brand.
COMPETING_BRAND_SCORE = 0.20
# Score given when the brand matches but the product identity does not.
WRONG_PRODUCT_SCORE = 0.30
# Score given when the query and the title specify different package sizes.
# A size token never establishes identity, but a conflicting size is strong
# evidence of a different product variant.
SIZE_MISMATCH_SCORE = 0.30

# Measurement units used for package-size conflict checks. Pack counts
# ("pack", "pk", "x2") are excluded: they describe quantity, not measure.
SIZE_VALUE_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(kg|gm?|ml|l|ltr|litres?|liters?)\b",
    re.IGNORECASE,
)
_VOLUME_UNITS = {"l", "ltr", "litre", "litres", "liter", "liters"}


def _canonical_size(value: str, unit: str) -> str:
    """Normalize a size to '<number><base-unit>' so '1l' equals '1000ml'."""
    num = float(value)
    u = unit.lower()
    if u in _VOLUME_UNITS:
        return f"{num * 1000:g}ml"
    if u in ("gm", "g"):
        return f"{num:g}g"
    if u == "kg":
        return f"{num * 1000:g}g"
    return f"{num:g}{u}"


def _extract_sizes(text: str) -> Set[str]:
    """All canonical package sizes mentioned in a text."""
    return {
        _canonical_size(v, u)
        for v, u in SIZE_VALUE_RE.findall(normalize_text(text))
    }


# Declared-size phrasing without a unit, common on marketplace listings
# ("Packaging Size: 300", "Pack Size - 500"). The number is real size
# evidence but its unit is unknown, so it is compared numerically against
# the requested size rather than canonically.
DECLARED_SIZE_RE = re.compile(
    r"\b(?:pack(?:age)?s?|size)\s*[:\-–]?\s*(\d+(?:\.\d+)?)\s*"
    r"(kg|gm?|ml|l|ltr|litres?|liters?)?\b",
    re.IGNORECASE,
)


def _extract_declared_sizes(text: str):
    """(canonical_sizes, unitless_numbers) declared via 'size:' phrasing.

    Unit-ful declarations are already covered by _extract_sizes; the
    unitless numbers are returned separately for numeric comparison.
    """
    canon: Set[str] = set()
    unitless = set()
    for value, unit in DECLARED_SIZE_RE.findall(normalize_text(text)):
        if unit:
            canon.add(_canonical_size(value, unit))
        else:
            unitless.add(float(value))
    return canon, unitless


def _size_conflict(query_norm: str, prod_name: str) -> bool:
    """True when both sides state a size and none of them agree. A missing
    size on either side is neutral: absence of evidence is not a conflict.
    A unitless declared size ("Packaging Size: 300") conflicts when its
    number cannot equal any requested size under any unit."""
    q_sizes = _extract_sizes(query_norm)
    t_sizes = _extract_sizes(prod_name)
    if q_sizes and t_sizes and not (q_sizes & t_sizes):
        return True
    if q_sizes:
        q_numbers = {
            float(m.group(1))
            for s in q_sizes
            for m in [re.match(r"(\d+(?:\.\d+)?)", s)]
            if m
        }
        _, declared_unitless = _extract_declared_sizes(prod_name)
        if any(n not in q_numbers for n in declared_unitless):
            return True
    return False


def _without_sizes(tokens) -> Set[str]:
    """Drop package-size tokens: a size describes quantity, never identity."""
    return {t for t in tokens if not SIZE_TOKEN_RE.match(t)}

# Title evidence that marks a blank packaging mockup, design template or
# stock asset (illustration/vector/clipart) rather than a product photo.
# Ordinary media words such as "photo", "image" or "photography" are not
# evidence on their own.
MOCKUP_TITLE_TOKENS = {
    "mockup", "mockups", "template", "templates", "psd", "wireframe",
    "clipart", "logo",
}
MOCKUP_TITLE_PHRASES = {
    "packaging design", "design template", "ad template", "label design",
    "blank packaging", "blank pack", "blank carton", "blank bottle",
    "blank label", "blank design", "packaging mockup",
    "stock illustration", "stock illustrations",
    "vector illustration", "vector illustrations",
    "vector graphic", "vector graphics",
    "vector art", "vector arts", "clip art",
    "stock vector", "stock vectors",
}
# Score given when a title carries mockup/design-template evidence.
MOCKUP_MATCH_SCORE = 0.60

# Package-size tokens ("1kg", "500g", "2l") describe quantity, not product
# identity, so they must not be required in a result title.
SIZE_TOKEN_RE = re.compile(
    r"^\d+(\.\d+)?\s*(kg|gm?|ml|l|ltr|litres?|liters?|packs?|pk|x\d+)$",
    re.IGNORECASE,
)

# Brand-only queries ask for the brand, not one exact product. These results
# are accepted as brand-level matches and never claim exact product identity.
BRAND_ONLY_BASE_SCORE = 0.80
BRAND_ONLY_BONUS = 0.04

# Packaging words that do not change product identity.
GENERIC_TITLE_TOKENS = {
    "pack", "packs", "packet", "packets", "bottle", "bottles", "tetra",
    "pouch", "box", "carton", "sachet", "combo", "offer", "new",
    "buy", "online", "image", "images", "photo", "photos",
    "product", "products", "of", "the", "and", "with", "for", "in",
}

# A processed product form (powder, paste, chips...) and a fresh form
# (fresh, root, whole...) must not substitute for each other.
PROCESSED_FORM_TOKENS = {
    "powder", "paste", "sauce", "ketchup", "puree", "soup", "chips",
    "crisps", "flakes", "fries", "syrup", "juice", "extract", "podi", "thool",
}

# Explicitly registered compound product words. When a result title contains
# one of these tokens, its parts are also exposed for product-identity
# matching, so a query for "paste" can match the title word "toothpaste".
# Only listed compounds are split; there is no unrestricted substring or
# fuzzy matching ("price" never matches "rice").
COMPOUND_WORD_PARTS = {
    "toothpaste": {"tooth", "paste"},
    "toothbrush": {"tooth", "brush"},
    "handwash": {"hand", "wash"},
    "dishwash": {"dish", "wash"},
    "haircare": {"hair", "care"},
    "skincare": {"skin", "care"},
    "groundnut": {"ground", "nut"},
    "sunfloweroil": {"sunflower", "oil"},
    "milkpowder": {"milk", "powder"},
}
FRESH_FORM_TOKENS = {
    "fresh", "raw", "root", "roots", "whole", "leaf", "leaves",
    "bulb", "bulbs", "stick", "sticks",
}


def _negative_terms(query_tokens: Set[str], query_norm: str) -> List[str]:
    """Return negative product forms for the query, minus requested terms."""
    terms: List[str] = []
    for key, negs in NEGATIVE_KEYWORDS.items():
        pattern = r"(?<!\w)" + re.escape(key) + r"(?!\w)"
        if key in query_tokens or re.search(pattern, query_norm):
            terms.extend(negs)
    return [t for t in terms if t not in query_tokens]


def _known_brands_in_text(text: str) -> Set[str]:
    """Find known brand names inside a product title or provider brand field."""
    found: Set[str] = set()
    norm = normalize_text(text)
    if not norm:
        return found
    for key, (canonical, _category) in KNOWN_BRANDS.items():
        pattern = r"(?<!\w)" + re.escape(key) + r"(?!\w)"
        if re.search(pattern, norm):
            found.add(normalize_text(canonical))
            found.add(normalize_text(key))
    return found


# Brands that are also ordinary English words. For these, a bare title
# token is ambiguous evidence ("closeup" describes photography, not the
# Closeup brand), so brand matching additionally requires provider brand
# metadata or proximity to a product word.
AMBIGUOUS_BRAND_TERMS = {"close up", "closeup", "close-up"}
# Maximum token distance between an ambiguous brand phrase and a product
# word for the brand evidence to count ("Closeup Red Hot Toothpaste" = 3).
AMBIGUOUS_BRAND_MAX_GAP = 3


def _is_ambiguous_brand(q_brand: str) -> bool:
    squashed = q_brand.replace(" ", "").replace("-", "")
    return squashed in {t.replace(" ", "").replace("-", "") for t in AMBIGUOUS_BRAND_TERMS}


def _contradictory_url_brands(result: dict, q_brand: str) -> Set[str]:
    """Known brands found in the image/page URLs that contradict the query
    brand. A matching title must never override contradictory URL evidence:
    a "Lifebuoy"-titled image served from a Medimix product page is not a
    Lifebuoy product.

    The check is per-URL and conservative: a URL that also names the queried
    brand is treated as consistent (manufacturer/distributor pages and
    editorial coverage legitimately mention several brands, e.g. a Bovonto
    article hosted under a Kalimark URL). Only distinctive brand keys act as
    evidence — common-word keys like "hit" or "vim" are too ambiguous.
    """
    if not q_brand:
        return set()
    q_canonical = normalize_text(q_brand)
    texts = [
        result.get("source_url") or "",
        result.get("image_url") or "",
        result.get("thumbnail_url") or "",
    ]
    found: Set[str] = set()
    for raw in texts:
        norm = normalize_text(raw)
        if not norm:
            continue
        url_brands = {
            normalize_text(canonical)
            for key, (canonical, _cat) in KNOWN_BRANDS.items()
            if key not in AMBIGUOUS_BRAND_KEYS
            and len(key.replace(" ", "").replace("-", "")) >= 4
            and re.search(r"(?<!\w)" + re.escape(key) + r"(?!\w)", norm)
        }
        others = url_brands - {q_canonical}
        if others and q_canonical not in url_brands:
            found |= others
    return found


def _brand_spans(q_brand: str, prod_tokens: List[str]) -> List[Tuple[int, int]]:
    """Token-index spans where the brand phrase occurs in the title,
    covering spaced, hyphenated and squashed variants ("close up" /
    "close-up" / "closeup")."""
    squashed = q_brand.replace(" ", "").replace("-", "")
    variants = {tuple(tokenize(q_brand)), (squashed,)} if squashed else set()
    spans = []
    for i in range(len(prod_tokens)):
        for variant in variants:
            n = len(variant)
            if n and tuple(prod_tokens[i:i + n]) == variant:
                spans.append((i, i + n - 1))
    return spans


def _ambiguous_brand_confirmed(
    q_brand: str,
    prod_name: str,
    provider_brand: str,
    product_words: Set[str],
) -> bool:
    """Second-chance check for ambiguous common-word brands: provider brand
    metadata, or the brand phrase within AMBIGUOUS_BRAND_MAX_GAP tokens of a
    query product word in either direction."""
    provider_norm = normalize_text(provider_brand or "")
    squash = lambda s: s.replace(" ", "").replace("-", "")
    if provider_norm and (
        q_brand in provider_norm
        or provider_norm in q_brand
        or squash(q_brand) == squash(provider_norm)
        or squash(q_brand) in squash(provider_norm)
    ):
        return True
    if not product_words:
        return False
    prod_tokens = tokenize(prod_name)
    product_positions = [
        i for i, t in enumerate(prod_tokens) if t in product_words
    ]
    if not product_positions:
        return False
    for start, end in _brand_spans(q_brand, prod_tokens):
        for p in product_positions:
            gap = max(start - p, p - end, 0)
            if gap <= AMBIGUOUS_BRAND_MAX_GAP:
                return True
    return False


def _brand_tokens(*texts: str) -> Set[str]:
    """All tokens that identify a brand, so they do not count as product words."""
    tokens: Set[str] = set()
    for text in texts:
        if not text:
            continue
        for label in _known_brands_in_text(text):
            tokens |= set(tokenize(label))
    return tokens


def _title_product_words(text: str, brand_tokens: Set[str]) -> Set[str]:
    """Product words of a title: query brand, packaging and filler are removed."""
    tokens = set(tokenize(normalize_text(text)))
    tokens -= GENERIC_TITLE_TOKENS | brand_tokens
    # Pure digits are kept: variant/stage numbers ("lactogen 1") are real
    # product identity, unlike single-letter noise.
    words = {t for t in tokens if len(t) > 1 or t.isdigit()}
    # Registered compounds also expose their parts ("toothpaste" -> "paste").
    for token in tokens:
        words |= COMPOUND_WORD_PARTS.get(token, set())
    return words


def _compound_expand(tokens: Set[str]) -> Set[str]:
    """Replace registered compound tokens with their component words, so a
    one-word query ("handwash") matches titles written as "hand wash" and
    vice versa. Only listed compounds are expanded."""
    expanded: Set[str] = set()
    for token in tokens:
        expanded |= COMPOUND_WORD_PARTS.get(token, {token})
    return expanded


def _token_match(a: str, b: str) -> bool:
    """Match a word to a near variant, such as biscuit/biscuits."""
    if a == b:
        return True
    if len(a) < 4 or len(b) < 4:
        return False
    return a.startswith(b) or b.startswith(a)


# Different names for the same product. Only true synonyms belong here:
# "gingelly oil" is the standard Indian English name for sesame oil.
PRODUCT_SYNONYMS = {
    "sesame": {"gingelly"},
    "gingelly": {"sesame"},
}


def _has_title_match(word: str, title_words: Set[str]) -> bool:
    candidates = {word} | PRODUCT_SYNONYMS.get(word, set())
    return any(_token_match(c, other) for c in candidates for other in title_words)


def _phrase_norm(text: str) -> str:
    """Normalize a phrase so "parle-g" and "parle g" compare equal."""
    return re.sub(r"[\s\-_]+", " ", normalize_text(text)).strip()


def _phrase_in(phrase: str, text: str) -> bool:
    """Return True when the whole phrase appears in the text."""
    if not phrase or not text:
        return False
    return f" {_phrase_norm(phrase)} " in f" {_phrase_norm(text)} "


def _phrase_in_or_plural(phrase: str, text: str) -> bool:
    """Word-boundary phrase containment tolerant of a trailing plural
    ('s'/'es') on the phrase's last token: 'tomato' matches 'tomatoes',
    but 'rice' never matches 'price'."""
    if _phrase_in(phrase, text):
        return True
    p = _phrase_norm(phrase)
    t = _phrase_norm(text)
    if not p or not t:
        return False
    head, _, last = p.rpartition(" ")
    last_pat = re.escape(last) + r"(?:e?s)?"
    pattern = (
        r"(?<!\w)"
        + (re.escape(head) + r"\s+" if head else "")
        + last_pat
        + r"(?!\w)"
    )
    return re.search(pattern, t) is not None


def _form_conflict(query_tokens: Set[str], prod_tokens: Set[str]) -> bool:
    """
    Return True when the user asked for one product form and the result shows
    the opposite form. Explicit intent wins over incidental token overlap.
    """
    requested_processed = query_tokens & PROCESSED_FORM_TOKENS
    requested_fresh = query_tokens & FRESH_FORM_TOKENS
    if requested_processed and (prod_tokens & FRESH_FORM_TOKENS) and not (prod_tokens & requested_processed):
        return True
    if requested_fresh and (prod_tokens & PROCESSED_FORM_TOKENS) and not (prod_tokens & requested_fresh):
        return True
    return False


def _has_mockup_evidence(text: str) -> bool:
    """Return True when a title describes a mockup, template or stock asset."""
    norm = normalize_text(text)
    if not norm:
        return False
    if set(tokenize(norm)) & MOCKUP_TITLE_TOKENS:
        return True
    return any(_phrase_in(phrase, norm) for phrase in MOCKUP_TITLE_PHRASES)


def calculate_relevance(
    result: dict,
    query_info: ProcessedQuery,
) -> Tuple[float, str]:
    """
    Deterministically calculate relevance (0.0 to 1.0) and assign match_type:
    exact_product, same_brand, category_match or generic_keyword.

    Rules:
    - A branded query needs matching brand evidence. A different explicit brand
      (from the provider field or from the product title) is rejected.
    - Brand match alone is not product identity. The product words of the query
      must also appear in the title.
    - Missing provider brand data is "unknown brand", not "unbranded". It is
      accepted only with product or category evidence.
    - A plain product query must not match a different product form such as
      ketchup for "tomato".
    """
    prod_name = normalize_text(result.get("product_name", ""))
    raw_brand = result.get("brand")
    brand = normalize_text(raw_brand or "")
    cat = result.get("category", "")

    provider_says_unbranded = (
        bool(result.get("is_unbranded"))
        or (result.get("source") in ("Wikimedia Commons", "Openverse"))
        or not bool(raw_brand)
    )

    if query_info.unbranded_only and not provider_says_unbranded and brand:
        return 0.10, "generic_keyword"

    query_norm = query_info.normalized_query
    query_tokens = set(tokenize(query_norm))
    prod_tokens = set(tokenize(prod_name))
    # Compound-aware evidence view: registered compounds also contribute their
    # parts ("toothpaste" counts as "tooth" + "paste") so queries like
    # "tooth paste" can match the compound title. Negative/form checks keep
    # the raw prod_tokens so a compound part is never treated as a literal
    # product-form token it does not contain.
    prod_evidence_tokens = set(prod_tokens)
    for token in prod_tokens:
        prod_evidence_tokens |= COMPOUND_WORD_PARTS.get(token, set())
    # Package sizes are quantity, not identity: they must not count as
    # evidence on either side (a "600ml" bicycle bottle is not a "Bovonto
    # 600ml" match).
    prod_evidence_tokens = _without_sizes(prod_evidence_tokens)

    if not prod_name:
        # No title evidence: keep only a weak hint for a brandless photo.
        return (0.50 if provider_says_unbranded else 0.35), "generic_keyword"

    cleaned_norm = normalize_text(query_info.cleaned_terms)
    cleaned_tokens = set(tokenize(cleaned_norm))

    query_evidence_tokens = _without_sizes(_compound_expand(query_tokens))
    evidence_overlap = (
        len(query_evidence_tokens & prod_evidence_tokens)
        / max(len(query_evidence_tokens), 1)
    )
    if cleaned_tokens:
        cleaned_evidence_tokens = _without_sizes(_compound_expand(cleaned_tokens))
        evidence_overlap = max(
            evidence_overlap,
            len(cleaned_evidence_tokens & prod_evidence_tokens)
            / max(len(cleaned_evidence_tokens), 1),
        )
    token_overlap = evidence_overlap

    # Exact-phrase checks use word boundaries, never raw substring matching:
    # "rice" must not match inside "price".
    is_exact_phrase = (
        (query_norm == prod_name)
        or _phrase_in_or_plural(query_norm, prod_name)
        or _phrase_in_or_plural(prod_name, query_norm)
    )
    if cleaned_norm and (
        _phrase_in_or_plural(cleaned_norm, prod_name)
        or _phrase_in_or_plural(prod_name, cleaned_norm)
    ):
        is_exact_phrase = True

    detected_brands = _known_brands_in_text(prod_name) | _known_brands_in_text(raw_brand or "")

    q_brand = normalize_text(query_info.brand or "")

    # Product identity words, computed before brand matching so ambiguous
    # common-word brands can require brand/product proximity.
    query_brand_tokens = _brand_tokens(q_brand)
    query_product_terms = getattr(query_info, "product_terms", None)
    if not query_product_terms:
        query_product_terms = [
            t for t in (cleaned_tokens - query_brand_tokens - GENERIC_TITLE_TOKENS)
            if len(t) > 1 or t.isdigit()
        ]
    product_words = {
        t for t in query_product_terms
        if t not in GENERIC_TITLE_TOKENS
        and (len(t) > 1 or t.isdigit())
        and not SIZE_TOKEN_RE.match(t)
    }

    brand_matched = False
    if q_brand:
        brand_matched = (
            q_brand in brand
            or q_brand in prod_name
            or (brand and brand in q_brand)
            or q_brand in detected_brands
        )
        # Ambiguous common-word brands ("Closeup" is also a photography
        # term): a bare title token is not affirmative brand evidence.
        # Require provider brand metadata or brand/product proximity.
        if brand_matched and _is_ambiguous_brand(q_brand):
            brand_matched = _ambiguous_brand_confirmed(
                q_brand, prod_name, brand, product_words
            )

    # A different explicit brand, from provider metadata or from a known brand
    # name in the title, must not pass a branded search.
    competing_brand = False
    if q_brand and not brand_matched:
        other_brands = detected_brands - {q_brand}
        if brand:
            competing_brand = True
        elif other_brands:
            competing_brand = True

    # Product identity: compare the product words of the query with the product
    # words of the title. Sizes and packaging words are ignored.
    title_product_words = _title_product_words(prod_name, query_brand_tokens)
    product_overlap = {w for w in product_words if _has_title_match(w, title_product_words)}
    product_covered = bool(product_words) and all(
        _has_title_match(w, title_product_words) for w in product_words
    )

    # Fresh-produce identity gate: form words ("fresh", "root", "whole"...) and
    # package sizes are not product identity. A fresh-produce result must
    # still name the actual product words, so matching only a modifier such
    # as "dragon" cannot pass for "dragon fruit".
    fresh_identity_ok = True
    if query_info.is_fresh_produce:
        fresh_identity_words = {
            w for w in product_words
            if w not in FRESH_FORM_TOKENS and not SIZE_TOKEN_RE.match(w)
        }
        fresh_identity_ok = not fresh_identity_words or all(
            _has_title_match(w, title_product_words) for w in fresh_identity_words
        )
    # A brand key with product words, such as "parle-g", must appear in full.
    identity_phrase = getattr(query_info, "identity_phrase", None)
    identity_covered = _phrase_in(identity_phrase, prod_name) if identity_phrase else False
    brand_only_query = bool(getattr(query_info, "is_brand_only", False))
    # Variant numbers ("nan pro 2", "lactogen 1") are hard identity: when the
    # query carries a digit product term, the title must cover ALL product
    # words - identity_phrase alone must not bypass a conflicting variant.
    has_variant_digit = any(t.isdigit() for t in product_words)
    product_identity_covered = (identity_covered or product_covered) and (
        product_covered or not has_variant_digit
    )

    # A query with no identity tokens at all (only package sizes or filler)
    # cannot identify a product; never let a size phrase produce a match.
    if (
        not query_evidence_tokens
        and not product_words
        and not identity_phrase
        and not brand_only_query
    ):
        return 0.10, "generic_keyword"

    # Contradictory brand evidence in the image or source-page URL vetoes a
    # branded match even when the title itself names the queried brand.
    if q_brand and _contradictory_url_brands(result, q_brand):
        return COMPETING_BRAND_SCORE, "generic_keyword"

    # Negative product-form and fresh/processed form checks. These apply to all
    # queries, but a form word the user asked for is never a negative.
    has_negative = False
    if not q_brand or brand_matched:
        neg_terms = _negative_terms(query_evidence_tokens, query_norm)
        has_negative = any(nt in prod_evidence_tokens for nt in neg_terms)
    form_conflict = _form_conflict(query_evidence_tokens, prod_evidence_tokens)

    if q_brand:
        # Scenario A: user asked for a brand.
        if brand_only_query:
            # Broad brand query: any product of this brand is useful, but the
            # result is a brand-level match, not an exact product match.
            if brand_matched and not competing_brand:
                score = BRAND_ONLY_BASE_SCORE + (BRAND_ONLY_BONUS * evidence_overlap)
                match_type = "same_brand"
            elif competing_brand:
                score = COMPETING_BRAND_SCORE
                match_type = "generic_keyword"
            else:
                score = 0.45 + (0.15 * evidence_overlap)
                match_type = "generic_keyword"
        elif brand_matched and product_identity_covered:
            score = 0.95 + min(0.05, 0.05 * evidence_overlap)
            match_type = "exact_product"
        elif brand_matched and not product_words and not identity_phrase:
            # The query carried only a brand plus a package size (or other
            # non-identity terms): brand evidence IS the strongest identity
            # available, so this is an honest brand-level match, never an
            # exact-product claim. A registered identity phrase ("parle-g")
            # still demands its own product evidence.
            score = BRAND_ONLY_BASE_SCORE + (BRAND_ONLY_BONUS * evidence_overlap)
            match_type = "same_brand"
        elif brand_matched:
            # The user named a product, and this item is another product of the
            # same brand. It is not the requested product.
            score = WRONG_PRODUCT_SCORE
            match_type = "generic_keyword"
        elif competing_brand:
            score = COMPETING_BRAND_SCORE
            match_type = "generic_keyword"
        else:
            # A branded query requires affirmative brand evidence. A title
            # that merely shares product words (or used to share only a size
            # token) is a substitution risk, not a match.
            score = 0.45 + (0.15 * evidence_overlap)
            match_type = "generic_keyword"
    elif provider_says_unbranded:
        # Scenario B: no brand requested, brandless photo.
        if is_exact_phrase or evidence_overlap >= 0.8:
            score = 0.96 + min(0.04, 0.04 * evidence_overlap)
            match_type = "exact_product"
        elif cat and (cat == query_info.category or query_info.is_fresh_produce) and evidence_overlap > 0 and fresh_identity_ok:
            score = 0.85 + (0.10 * evidence_overlap)
            match_type = "category_match"
        elif evidence_overlap >= 0.5 and fresh_identity_ok:
            score = 0.70 + (0.10 * (evidence_overlap - 0.5))
            match_type = "generic_keyword"
        else:
            score = 0.45 + (0.20 * evidence_overlap)
            match_type = "generic_keyword"
    else:
        # Scenario C: branded packaging, but the user did not ask for a brand.
        if is_exact_phrase or evidence_overlap == 1.0:
            score = 0.82 + (0.05 * evidence_overlap)
            match_type = "exact_product"
        elif cat and cat == query_info.category and (
            evidence_overlap > 0 or not query_info.is_fresh_produce
        ):
            # Packaged goods in the requested category are useful even when the
            # title uses another product word. Fresh produce still needs a
            # matching product token, so an unrelated item cannot pass.
            score = 0.70 + (0.10 * evidence_overlap)
            match_type = "category_match"
        elif evidence_overlap >= 0.5:
            score = 0.68 + (0.04 * evidence_overlap)
            match_type = "generic_keyword"
        else:
            score = 0.45 + (0.15 * evidence_overlap)
            match_type = "generic_keyword"

    if has_negative or form_conflict:
        score = min(score, NEGATIVE_MATCH_SCORE)
        match_type = "generic_keyword"

    # Conflicting package sizes mark a different variant ("Bovonto 600ml"
    # must not accept a "Bovonto 750ml" pack). Applies to every scenario.
    if _size_conflict(query_norm, prod_name):
        score = min(score, SIZE_MISMATCH_SCORE)
        match_type = "generic_keyword"

    # A requested package size the title does not confirm cannot claim
    # exact-product identity: brand + product evidence caps at same_brand.
    # Branded queries only; unbranded matches keep their own semantics.
    q_sizes = _extract_sizes(query_norm)
    if q_brand and match_type == "exact_product" and q_sizes:
        t_sizes = _extract_sizes(prod_name)
        _, t_unitless = _extract_declared_sizes(prod_name)
        if not (t_sizes & q_sizes) and not t_unitless:
            match_type = "same_brand"
            score = min(score, BRAND_ONLY_BASE_SCORE + BRAND_ONLY_BONUS)

    # Blank packaging mockups, design templates and stock illustrations
    # carry product words but are not photographs of the product: they
    # never claim exact identity.
    if match_type in ("exact_product", "same_brand") and _has_mockup_evidence(prod_name):
        score = min(score, MOCKUP_MATCH_SCORE)
        match_type = "generic_keyword"

    score = max(0.0, min(1.0, score))
    return round(score, 2), match_type


def brand_evidence_brand(result: dict, query_info) -> Optional[str]:
    """Display brand when the candidate's own title/metadata affirmatively
    evidences the queried brand, else None.

    Provider brand extraction can fail while identity matching still proves
    the brand (e.g. a DDGS title containing "Bovonto"). This keeps matching
    evidence separate from extracted metadata: it never invents a brand,
    it only reports the queried brand when title evidence supports it.
    """
    q_brand = normalize_text(query_info.brand or "")
    if not q_brand:
        return None
    prod_name = normalize_text(result.get("product_name") or "")
    raw_brand = result.get("brand") or ""
    brand = normalize_text(raw_brand)
    detected = _known_brands_in_text(prod_name) | _known_brands_in_text(raw_brand)
    matched = (
        q_brand in brand
        or q_brand in prod_name
        or (brand and brand in q_brand)
        or q_brand in detected
    )
    if matched and _is_ambiguous_brand(q_brand):
        terms = getattr(query_info, "product_terms", None) or []
        product_words = {
            t for t in terms
            if t not in GENERIC_TITLE_TOKENS
            and (len(t) > 1 or t.isdigit())
            and not SIZE_TOKEN_RE.match(t)
        }
        matched = _ambiguous_brand_confirmed(
            q_brand, prod_name, brand, product_words
        )
    return query_info.brand if matched else None


def rank_and_filter_results(
    raw_results: List[dict],
    query_info: ProcessedQuery,
    limit: int = 5,
) -> List[ImageResult]:
    """
    Score results, assign match_type, sort by descending relevance and trim to
    limit. Results below MIN_RELEVANCE_THRESHOLD are dropped, so the returned
    list and the MongoDB cache use the same relevance contract.
    """
    scored_items: List[ImageResult] = []

    for item in raw_results:
        is_unbranded = (
            bool(item.get("is_unbranded"))
            or (item.get("source") in ("Wikimedia Commons", "Openverse"))
            or not bool(item.get("brand"))
        )

        if query_info.unbranded_only and not is_unbranded:
            continue

        relevance, match_type = calculate_relevance(item, query_info)
        if not is_relevant_score(relevance):
            continue

        # Identity evidence outranks provider metadata gaps: when the title
        # affirmatively evidences the queried brand, the result is branded
        # even if the provider failed to extract a brand field.
        if brand_evidence_brand(item, query_info):
            is_unbranded = False

        # Independent quality-contract dimensions (Stage 3.62B): provenance,
        # presentation and usage rights are metadata, never substitutes for
        # the identity score above.
        assessment = assess_result(item)

        scored_item = ImageResult(
            product_name=item.get("product_name") or query_info.raw_query,
            brand=None if is_unbranded else (item.get("brand") or query_info.brand),
            category=item.get("category") or query_info.category,
            image_url=item["image_url"],
            thumbnail_url=item.get("thumbnail_url") or item["image_url"],
            source=item.get("source", "Unknown Source"),
            source_url=item.get("source_url"),
            license=item.get("license"),
            creator=item.get("creator"),
            match_type=match_type,
            relevance=relevance,
            is_unbranded=is_unbranded,
            **assessment,
        )
        scored_items.append(scored_item)

    # Accepted DDGS images lead the final list; other providers fill the
    # remaining slots. When FACT_DEMOTE_PHOTOS_ENABLED=true, crowdsourced fact
    # provider photos sort behind retailer/web photos of equal relevance.
    demote_facts = fact_demote_photos_enabled()
    scored_items.sort(
        key=lambda x: (
            1 if (x.source or "") == "DDGS Images" else 0,
            0 if (demote_facts and (x.source or "") in FACT_PROVIDERS) else 1,
            x.relevance,
            1 if x.match_type == "exact_product" else (0.8 if x.match_type == "same_brand" else 0.5),
            1 if x.is_unbranded and not query_info.brand else 0,
            1 if x.thumbnail_url else 0,
        ),
        reverse=True,
    )

    return scored_items[:limit]


def _domain_of(url: str) -> str:
    """Privacy-safe origin domain for diagnostics (no path/query)."""
    try:
        from urllib.parse import urlparse
        host = urlparse(url if "://" in url else f"https://{url}").netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def diagnose_candidates(
    raw_results: List[dict],
    query_info: ProcessedQuery,
) -> dict:
    """
    Stage 3.62C — privacy-safe candidate-level rejection diagnostics.

    Replays the same funnel the pipeline applies (valid URL -> dedupe ->
    relevance) and reports, per candidate, the provider, origin domain,
    truncated title, score, match_type and machine-readable rejection
    reasons. No query text, secrets or personal data are included.
    """
    from app.services.image_validator import is_valid_url_syntax, normalize_image_url

    query_norm = query_info.normalized_query
    query_tokens = set(tokenize(query_norm))
    query_evidence_tokens = _without_sizes(_compound_expand(query_tokens))
    q_brand = normalize_text(query_info.brand or "")
    neg_terms = _negative_terms(query_evidence_tokens, query_norm)

    seen_urls = set()
    accepted = 0
    reason_counts: dict = {}
    rejections: List[dict] = []
    valid_count = 0

    def bump(reason: str) -> None:
        reason_counts[reason] = reason_counts.get(reason, 0) + 1

    for item in raw_results:
        provider = item.get("source") or "unknown"
        title = (item.get("product_name") or "")[:80]
        domain = _domain_of(item.get("image_url") or "")
        base = {"provider": provider, "domain": domain, "title": title}

        url = item.get("image_url") or ""
        if not is_valid_url_syntax(url):
            bump("invalid_url")
            if len(rejections) < 12:
                rejections.append({**base, "decision": "rejected", "reasons": ["invalid_url"]})
            continue
        valid_count += 1

        norm_url = normalize_image_url(url)
        if norm_url in seen_urls:
            bump("duplicate")
            if len(rejections) < 12:
                rejections.append({**base, "decision": "rejected", "reasons": ["duplicate"]})
            continue
        seen_urls.add(norm_url)

        try:
            score, match_type = calculate_relevance(item, query_info)
        except Exception:
            score, match_type = 0.0, "generic_keyword"

        if not is_relevant_score(score):
            reasons = ["below_threshold"]
            prod_name = normalize_text(item.get("product_name") or "")
            prod_evidence = set(tokenize(prod_name))
            for token in list(prod_evidence):
                prod_evidence |= COMPOUND_WORD_PARTS.get(token, set())
            prod_evidence = _without_sizes(prod_evidence)
            detected = _known_brands_in_text(prod_name) | _known_brands_in_text(
                item.get("brand") or ""
            )
            if q_brand:
                brand_hit = (
                    q_brand in normalize_text(item.get("brand") or "")
                    or q_brand in prod_name
                    or q_brand in detected
                )
                if not brand_hit and (detected - {q_brand} or item.get("brand")):
                    reasons.append("brand_mismatch")
                elif not brand_hit:
                    reasons.append("missing_brand_evidence")
            if _size_conflict(query_norm, prod_name):
                reasons.append("package_size_mismatch")
            if any(nt in prod_evidence for nt in neg_terms):
                reasons.append("negative_product_form")
            if _form_conflict(query_evidence_tokens, prod_evidence):
                reasons.append("product_form_conflict")
            if match_type == "generic_keyword" and score <= WRONG_PRODUCT_SCORE + 0.01:
                reasons.append("wrong_product_or_variant")
            if _has_mockup_evidence(prod_name):
                reasons.append("mockup_or_template")
            for r in reasons:
                bump(r)
            if len(rejections) < 12:
                rejections.append({
                    **base,
                    "decision": "rejected",
                    "score": round(score, 2),
                    "match_type": match_type,
                    "reasons": reasons,
                })
            continue

        accepted += 1
        bump("accepted")
        if len(rejections) < 12:
            rejections.append({
                **base,
                "decision": "accepted",
                "score": round(score, 2),
                "match_type": match_type,
            })

    return {
        "raw_candidates": len(raw_results),
        "valid_url_candidates": valid_count,
        "unique_candidates": len(seen_urls),
        "accepted_candidates": accepted,
        "reason_counts": reason_counts,
        "candidates": rejections,
    }


def is_recoverable_title_gap(item: dict, query_info: ProcessedQuery) -> bool:
    """True only when a candidate failed due to insufficient title evidence
    and has NO contradictory brand, size, product-form, or mockup evidence.
    """
    prod_name = normalize_text(item.get("product_name") or "")
    raw_brand = item.get("brand") or ""
    brand = normalize_text(raw_brand)
    q_brand = normalize_text(query_info.brand or "")
    query_norm = query_info.normalized_query

    is_unbranded = (
        bool(item.get("is_unbranded"))
        or (item.get("source") in ("Wikimedia Commons", "Openverse"))
        or not bool(raw_brand)
    )
    if query_info.unbranded_only and not is_unbranded and brand:
        return False

    if _has_mockup_evidence(prod_name):
        return False
    if _size_conflict(query_norm, prod_name):
        return False

    prod_tokens = set(tokenize(prod_name))
    prod_evidence = set(prod_tokens)
    for token in prod_tokens:
        prod_evidence |= COMPOUND_WORD_PARTS.get(token, set())
    prod_evidence = _without_sizes(prod_evidence)

    query_tokens = set(tokenize(query_norm))
    query_evidence = _without_sizes(_compound_expand(query_tokens))
    if _form_conflict(query_evidence, prod_evidence):
        return False
    if not q_brand:
        neg_terms = _negative_terms(query_evidence, query_norm)
        if any(nt in prod_evidence for nt in neg_terms):
            return False

    if q_brand:
        detected = _known_brands_in_text(prod_name) | _known_brands_in_text(raw_brand)
        brand_matched = (
            q_brand in brand
            or q_brand in prod_name
            or (brand and brand in q_brand)
            or q_brand in detected
        )
        other_brands = detected - {q_brand}
        if not brand_matched and (brand or other_brands):
            return False

    return True


def ai_verdict_contradicts_query(ai_res, query_info: ProcessedQuery) -> bool:
    """True when AI-detected brand or package size contradicts the query."""
    q_brand = normalize_text(query_info.brand or "")
    det_brand = normalize_text(getattr(ai_res, "detected_brand", None) or getattr(ai_res, "brand_match", None) or "")
    if q_brand and det_brand:
        # Compare canonical/normalized brand names
        q_known = _known_brands_in_text(q_brand) | {q_brand}
        d_known = _known_brands_in_text(det_brand) | {det_brand}
        if not (q_known & d_known) and q_brand not in det_brand and det_brand not in q_brand:
            return True

    q_sizes = _extract_sizes(query_info.normalized_query)
    det_size = getattr(ai_res, "detected_size", None) or ""
    if q_sizes and det_size:
        d_sizes = _extract_sizes(det_size)
        if d_sizes and not (q_sizes & d_sizes):
            return True

    return False


__all__ = [
    "MIN_RELEVANCE_THRESHOLD",
    "NEGATIVE_KEYWORDS",
    "ai_verdict_contradicts_query",
    "calculate_relevance",
    "diagnose_candidates",
    "is_recoverable_title_gap",
    "rank_and_filter_results",
    "tokenize",
]
