import os

BASE_DIR     = os.path.dirname(os.path.abspath(__file__))
DATA_DIR     = os.path.join(BASE_DIR, "data")
JIFFY_FILE   = os.path.join(DATA_DIR, "Jiffy_Staples_Master_2Mar.xlsx")
JIOMART_FILE = os.path.join(DATA_DIR, "JioMart_Staples_CLEANED_Mapping.xlsx")

# Railway injects DATABASE_URL automatically when you add Postgres addon
DATABASE_URL = os.environ.get("DATABASE_URL", "")

HOST = "0.0.0.0"
PORT = int(os.environ.get("PORT", 8000))   # Railway injects PORT

SCORE_HIGH = 0.65
SCORE_MID  = 0.35

MAX_AI_CANDIDATES  = 10
MAX_SEARCH_RESULTS = 50

FAMILY_TO_CAT = {
    "MASALA SPICES & HERBS":   ["Masala"],
    "DRY FRUIT & NUTS":        ["Dry Fruits"],
    "ORGANIC STAPLES":         ["Atta","Rice","Dals","Millets-Organic","Oils","Masala"],
    "EDIBLE OIL & FATS":       ["Oils","Ghee"],
    "CEREALS & MINOR CEREALS": ["Rice","Millets-Organic","Sabudana-Poha","Wheat-Soya"],
    "PULSES & MINOR PULSES":   ["Dals"],
    "FLOUR & READY MIX":       ["Atta","Millets-Organic"],
    "SWEETNER & SUGAR":        ["Sugar-Salt-Jaggery"],
    "SALT & FORTIFIED SALT":   ["Sugar-Salt-Jaggery"],
    "GHEE":                    ["Ghee"],
    "PROCESSED FOOD":          None,
    "CONSUMABLES":             None,
    "TOBACCO & ACCESSORIES":   None,
    "CHILLED & FROZEN":        None,
}

CONFIDENCE_RULES = {
    "HIGH": {"accept_allowed": True,  "confirm_required": False},
    "MID":  {"accept_allowed": True,  "confirm_required": True},
    "LOW":  {"accept_allowed": False, "confirm_required": False},
}
