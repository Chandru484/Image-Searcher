# StoreImage Finder — Product Image Quality Contract

**Status:** Permanent, governing requirement for all StoreImage Finder development.
**Audience:** Every contributor, human or agent, working on this repository.

## Business context

StoreImage Finder supplies authentic product images for e-commerce departmental
stores and grocery retailers in Tamil Nadu, India (examples: Kalimark Bovonto,
Aachi, Sakthi, Closeup, Vim, and other Indian grocery / personal-care /
household products).

The objective is **not** to find visually attractive images. Every accepted
image must represent the **actual product the store sells**.

## Non-negotiable rules

1. **Authentic product identity is mandatory.** Brand, product, variant and
   package size must match the query. A size match alone never establishes
   identity.
2. **Indian-market packaging accuracy matters.** Prefer genuine
   Indian-market packaging where identifiable.
3. **Identity and presentation are independent dimensions.** A white
   background never proves authenticity; authenticity never excuses a
   promotional poster or collage.
4. **Provenance must be tracked.** Distinguish the search provider (DDGS,
   Openverse, ...) from the image's actual origin (manufacturer, retailer,
   other web source).
5. **Presentation quality is strictly evaluated.** Prefer isolated product
   packshots on pure white backgrounds; reject banners, collages, mockups
   and watermarked imagery.
6. **Commercial usage rights are classified separately.** Suitable image !=
   cleared image. "Publicly accessible" != "commercially reusable".
   Unknown rights remain `rights_unknown`.
7. **AI-generated or fabricated branded packaging is prohibited**, as are
   modified labels, visually-similar substitutions, wrong sizes/variants,
   unrelated stock, and promotional material.
8. **Zero results are preferable to incorrect substitutions.** Never pad or
   weaken validation to hit a result count.
9. **Do not weaken existing identity protections** (brand matching, variant
   protection, compound-word identity, fresh-vs-processed, negative-form
   matching, relevance threshold) to increase result counts.
10. **All providers share one validation/ranking architecture.** New
    providers (e.g. SearXNG) feed candidates into the same gates; they do not
    get a private, weaker path.

## Scoring architecture

Four independent dimensions — never collapsed into one opaque score where a
strong dimension can compensate for a failed one:

- **A. Product identity** — does this image depict the requested product?
- **B. Provenance confidence** — manufacturer / authorized retailer /
  established retailer / other / unknown.
- **C. Presentation quality** — white background, isolation, sharpness,
  full packaging, no promo/collage/mockup/watermark.
- **D. Usage rights** — verified / conditional / noncommercial / unknown /
  prohibited.

Acceptance requires explicit gates on each dimension. Thresholds must be
benchmarked against real accepted and rejected images, not guessed.

## Provider guidance

Provider order remains: DDGS → fact providers → Openverse → Tavily.
SearXNG is evaluated as a supplementary candidate source only; any
integration must pass this contract's gates identically.
