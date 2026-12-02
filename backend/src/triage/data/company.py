"""The fictional retailer behind the dataset, and its product catalog.

"Lumen" sells to customers in Ireland (English) and France (French), all in EUR.
Contact details use reserved ``.example`` domains and fictional numbers.
"""

from decimal import Decimal
from typing import Final, NamedTuple

from triage.domain.commerce import ProductCategory
from triage.domain.taxonomy import Language

COMPANY_NAME: Final = "Lumen"
CURRENCY: Final = "EUR"
CURRENCY_SYMBOL: Final = "€"

COUNTRY_BY_LANGUAGE: Final = {Language.EN: "IE", Language.FR: "FR"}
COUNTRY_NAME: Final = {"IE": "Ireland", "FR": "France"}
CARRIERS_BY_COUNTRY: Final = {"IE": ("An Post", "DPD"), "FR": ("Colissimo", "Chronopost")}

CITIES_BY_COUNTRY: Final = {
    "IE": (
        "Dublin",
        "Cork",
        "Galway",
        "Limerick",
        "Waterford",
        "Kilkenny",
        "Sligo",
        "Athlone",
        "Drogheda",
        "Dundalk",
        "Bray",
        "Navan",
        "Ennis",
        "Tralee",
        "Wexford",
    ),
    "FR": (
        "Paris",
        "Lyon",
        "Marseille",
        "Toulouse",
        "Nice",
        "Nantes",
        "Strasbourg",
        "Montpellier",
        "Bordeaux",
        "Lille",
        "Rennes",
        "Reims",
        "Grenoble",
        "Dijon",
        "Angers",
    ),
}

SUPPORT: Final = {
    "website": "https://www.lumen-shop.example",
    "email": "support@lumen-shop.example",
    "phone": "+353 1 555 0199",
    "hours": "Monday to Friday, 9am to 6pm (Irish time)",
}


class CatalogItem(NamedTuple):
    sku: str
    name: str
    category: ProductCategory
    unit_price: Decimal


def _items(
    category: ProductCategory, prefix: str, entries: list[tuple[str, str]]
) -> list[CatalogItem]:
    return [
        CatalogItem(f"{prefix}-{i:03d}", name, category, Decimal(price))
        for i, (name, price) in enumerate(entries, start=1)
    ]


CATALOG: Final[tuple[CatalogItem, ...]] = (
    *_items(
        ProductCategory.ELECTRONICS,
        "ELE",
        [
            ("Wireless Noise-Cancelling Headphones", "189.00"),
            ("Bluetooth Speaker Mini", "49.90"),
            ("USB-C Fast Charger 65W", "34.90"),
            ("Smartwatch Active 2", "229.00"),
            ("E-Reader Paperlight", "139.00"),
            ("Portable Power Bank 20000mAh", "39.90"),
            ("Mechanical Keyboard Compact", "99.00"),
            ("Webcam Full HD", "59.90"),
        ],
    ),
    *_items(
        ProductCategory.HOME,
        "HOM",
        [
            ("Linen Duvet Cover Double", "89.00"),
            ("Ceramic Table Lamp", "74.50"),
            ("Cast Iron Casserole 24cm", "119.00"),
            ("Bamboo Bath Towel Set", "45.00"),
            ("Scented Candle Fig & Cedar", "24.90"),
            ("Espresso Machine Compact", "249.00"),
            ("Wool Throw Blanket", "69.00"),
            ("Glass Storage Jars (Set of 6)", "29.90"),
        ],
    ),
    *_items(
        ProductCategory.FASHION,
        "FAS",
        [
            ("Organic Cotton T-Shirt", "24.00"),
            ("Merino Wool Jumper", "95.00"),
            ("Leather Ankle Boots", "159.00"),
            ("Waterproof Rain Jacket", "129.00"),
            ("Slim Fit Chinos", "65.00"),
            ("Canvas Tote Bag", "29.00"),
            ("Silk Scarf", "55.00"),
            ("Running Sneakers", "110.00"),
        ],
    ),
    *_items(
        ProductCategory.BEAUTY,
        "BEA",
        [
            ("Vitamin C Serum 30ml", "32.00"),
            ("Hydrating Face Cream 50ml", "28.50"),
            ("Natural Shampoo Bar", "12.90"),
            ("Eau de Parfum Rose 50ml", "79.00"),
            ("Bamboo Toothbrush (Pack of 4)", "9.90"),
            ("Mineral Sunscreen SPF50", "19.90"),
        ],
    ),
    *_items(
        ProductCategory.SPORTS,
        "SPO",
        [
            ("Yoga Mat Pro 6mm", "49.00"),
            ("Adjustable Dumbbells 2x10kg", "139.00"),
            ("Insulated Water Bottle 750ml", "27.00"),
            ("Cycling Helmet Urban", "79.90"),
            ("Resistance Bands Set", "22.00"),
            ("Hiking Backpack 30L", "89.00"),
        ],
    ),
    *_items(
        ProductCategory.BOOKS,
        "BOO",
        [
            ("The Art of Slow Cooking", "29.90"),
            ("Modern Python in Practice", "44.00"),
            ("Illustrated Atlas of Europe", "35.00"),
            ("Mindful Mornings Journal", "16.50"),
            ("Children's Bedtime Stories", "14.90"),
            ("Photography Field Guide", "27.50"),
        ],
    ),
)
