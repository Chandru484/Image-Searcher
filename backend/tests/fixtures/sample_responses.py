"""
Sample response fixtures mimicking real external provider APIs for deterministic testing.
"""

OPEN_FOOD_FACTS_TATA_SALT = {
    "count": 1,
    "page": 1,
    "page_size": 5,
    "products": [
        {
            "code": "8901030383794",
            "product_name": "Tata Salt",
            "product_name_en": "Tata Salt Vacuum Evaporated Iodised Salt",
            "brands": "Tata",
            "image_url": "https://images.openfoodfacts.org/images/products/890/103/038/3794/front_en.12.400.jpg",
            "image_front_url": "https://images.openfoodfacts.org/images/products/890/103/038/3794/front_en.12.400.jpg",
            "image_front_small_url": "https://images.openfoodfacts.org/images/products/890/103/038/3794/front_en.12.200.jpg",
            "categories": "Groceries, Condiments, Salts, Iodised salts",
            "url": "https://world.openfoodfacts.org/product/8901030383794",
            "creator": "openfoodfacts-contributors",
        }
    ],
}

OPEN_FOOD_FACTS_PARLE_G = {
    "count": 1,
    "page": 1,
    "page_size": 5,
    "products": [
        {
            "code": "8901719101037",
            "product_name": "Parle-G Original Gluco Biscuits",
            "product_name_en": "Parle-G Glucose Biscuits",
            "brands": "Parle, Parle-G",
            "image_url": "https://images.openfoodfacts.org/images/products/890/171/910/1037/front_en.18.400.jpg",
            "image_front_url": "https://images.openfoodfacts.org/images/products/890/171/910/1037/front_en.18.400.jpg",
            "image_front_small_url": "https://images.openfoodfacts.org/images/products/890/171/910/1037/front_en.18.200.jpg",
            "categories": "Snacks, Sweet snacks, Biscuits and cakes, Biscuits",
            "url": "https://world.openfoodfacts.org/product/8901719101037",
            "creator": "kiliweb",
        }
    ],
}

OPEN_FOOD_FACTS_AASHIRVAAD = {
    "count": 1,
    "page": 1,
    "page_size": 5,
    "products": [
        {
            "code": "8901725181221",
            "product_name": "Aashirvaad Shudh Chakki Atta",
            "product_name_en": "Aashirvaad Whole Wheat Flour",
            "brands": "Aashirvaad, ITC",
            "image_url": "https://images.openfoodfacts.org/images/products/890/172/518/1221/front_en.24.400.jpg",
            "image_front_url": "https://images.openfoodfacts.org/images/products/890/172/518/1221/front_en.24.400.jpg",
            "image_front_small_url": "https://images.openfoodfacts.org/images/products/890/172/518/1221/front_en.24.200.jpg",
            "categories": "Plant-based foods and beverages, Flours, Wheat flours, Atta",
            "url": "https://world.openfoodfacts.org/product/8901725181221",
            "creator": "openfoodfacts-contributors",
        }
    ],
}

WIKIMEDIA_COMMONS_APPLE = {
    "query": {
        "pages": {
            "12345": {
                "pageid": 12345,
                "ns": 6,
                "title": "File:Red Apple isolated on white.jpg",
                "imageinfo": [
                    {
                        "url": "https://upload.wikimedia.org/wikipedia/commons/1/15/Red_Apple.jpg",
                        "descriptionurl": "https://commons.wikimedia.org/wiki/File:Red_Apple_isolated_on_white.jpg",
                        "thumburl": "https://upload.wikimedia.org/wikipedia/commons/thumb/1/15/Red_Apple.jpg/640px-Red_Apple.jpg",
                        "mime": "image/jpeg",
                        "size": 542000,
                        "extmetadata": {
                            "Artist": {"value": "Abeles photographer"},
                            "LicenseShortName": {"value": "CC BY-SA 4.0"},
                            "UsageTerms": {"value": "Creative Commons Attribution-Share Alike 4.0"},
                        },
                    }
                ],
            }
        }
    }
}

WIKIMEDIA_COMMONS_BANANA = {
    "query": {
        "pages": {
            "23456": {
                "pageid": 23456,
                "ns": 6,
                "title": "File:Ripe Bananas on bunch.jpg",
                "imageinfo": [
                    {
                        "url": "https://upload.wikimedia.org/wikipedia/commons/4/4c/Bananas.jpg",
                        "descriptionurl": "https://commons.wikimedia.org/wiki/File:Ripe_Bananas_on_bunch.jpg",
                        "thumburl": "https://upload.wikimedia.org/wikipedia/commons/thumb/4/4c/Bananas.jpg/640px-Bananas.jpg",
                        "mime": "image/jpeg",
                        "size": 412000,
                        "extmetadata": {
                            "Artist": {"value": "Steve Hopson"},
                            "LicenseShortName": {"value": "CC BY-SA 3.0"},
                        },
                    }
                ],
            }
        }
    }
}

WIKIMEDIA_COMMONS_TOMATO = {
    "query": {
        "pages": {
            "34567": {
                "pageid": 34567,
                "ns": 6,
                "title": "File:Ripe Fresh Red Tomato.jpg",
                "imageinfo": [
                    {
                        "url": "https://upload.wikimedia.org/wikipedia/commons/8/89/Tomato_je.jpg",
                        "descriptionurl": "https://commons.wikimedia.org/wiki/File:Ripe_Fresh_Red_Tomato.jpg",
                        "thumburl": "https://upload.wikimedia.org/wikipedia/commons/thumb/8/89/Tomato_je.jpg/640px-Tomato_je.jpg",
                        "mime": "image/jpeg",
                        "size": 395000,
                        "extmetadata": {
                            "Artist": {"value": "Tomato Artist"},
                            "LicenseShortName": {"value": "CC BY-SA 4.0"},
                        },
                    }
                ],
            }
        }
    }
}

OPEN_BEAUTY_FACTS_DOVE = {
    "count": 1,
    "page": 1,
    "page_size": 5,
    "products": [
        {
            "code": "8717163684212",
            "product_name": "Dove Beauty Bar Soap",
            "product_name_en": "Dove White Beauty Bar",
            "brands": "Dove, Unilever",
            "image_url": "https://images.openbeautyfacts.org/images/products/871/716/368/4212/front_en.10.400.jpg",
            "image_front_url": "https://images.openbeautyfacts.org/images/products/871/716/368/4212/front_en.10.400.jpg",
            "image_front_small_url": "https://images.openbeautyfacts.org/images/products/871/716/368/4212/front_en.10.200.jpg",
            "categories": "Hygiene, Bath and shower, Soaps",
            "url": "https://world.openbeautyfacts.org/product/8717163684212",
            "creator": "beauty-contributor",
        }
    ],
}

OPEN_BEAUTY_FACTS_COLGATE = {
    "count": 1,
    "page": 1,
    "page_size": 5,
    "products": [
        {
            "code": "8901314010545",
            "product_name": "Colgate Strong Teeth Dental Cream",
            "product_name_en": "Colgate Toothpaste",
            "brands": "Colgate",
            "image_url": "https://images.openbeautyfacts.org/images/products/890/131/401/0545/front_en.8.400.jpg",
            "image_front_url": "https://images.openbeautyfacts.org/images/products/890/131/401/0545/front_en.8.400.jpg",
            "image_front_small_url": "https://images.openbeautyfacts.org/images/products/890/131/401/0545/front_en.8.200.jpg",
            "categories": "Oral hygiene, Toothpaste",
            "url": "https://world.openbeautyfacts.org/product/8901314010545",
            "creator": "colgate-contributor",
        }
    ],
}

OPEN_PRODUCTS_FACTS_SURF_EXCEL = {
    "count": 1,
    "page": 1,
    "page_size": 5,
    "products": [
        {
            "code": "8901030001018",
            "product_name": "Surf Excel Quick Wash Detergent Powder",
            "product_name_en": "Surf Excel Detergent",
            "brands": "Surf Excel, Hindustan Unilever",
            "image_url": "https://images.openproductsfacts.org/images/products/890/103/000/1018/front_en.6.400.jpg",
            "image_front_url": "https://images.openproductsfacts.org/images/products/890/103/000/1018/front_en.6.400.jpg",
            "image_front_small_url": "https://images.openproductsfacts.org/images/products/890/103/000/1018/front_en.6.200.jpg",
            "categories": "Cleaning products, Laundry detergents",
            "url": "https://world.openproductsfacts.org/product/8901030001018",
            "creator": "products-contributor",
        }
    ],
}

OPENVERSE_APPLE = {
    "result_count": 2,
    "results": [
        {
            "identifier": "abc123",
            "title": "Red Apple",
            "creator": "Abeles photographer",
            "creator_url": "https://example.com/creator/abeles",
            "url": "https://live.staticflickr.com/123/abc123.jpg",
            "thumbnail": "https://live.staticflickr.com/123/abc123_m.jpg",
            "license": "CC BY",
            "license_version": "4.0",
            "source": "flickr.com",
            "foreign_landing_url": "https://flickr.com/photos/abeles/123",
            "attribution": "Red Apple by Abeles photographer, CC BY 4.0",
        },
        {
            "identifier": "def456",
            "title": "Green Apple on Tree",
            "creator": "Nature photographer",
            "creator_url": "https://example.com/creator/nature",
            "url": "https://live.staticflickr.com/456/def456.jpg",
            "thumbnail": "https://live.staticflickr.com/456/def456_m.jpg",
            "license": "CC BY-SA",
            "license_version": "4.0",
            "source": "flickr.com",
            "foreign_landing_url": "https://flickr.com/photos/nature/456",
            "attribution": "Green Apple on Tree by Nature photographer, CC BY-SA 4.0",
        },
    ],
}
