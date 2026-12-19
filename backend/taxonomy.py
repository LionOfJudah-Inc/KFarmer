"""Canonical 16 Regions of Ghana and standardized Category -> Commodity -> Variety -> Unit taxonomy."""

GHANA_REGIONS = [
    "Ahafo",
    "Ashanti",
    "Bono",
    "Bono East",
    "Central",
    "Eastern",
    "Greater Accra",
    "North East",
    "Northern",
    "Oti",
    "Savannah",
    "Upper East",
    "Upper West",
    "Volta",
    "Western",
    "Western North",
]

_REGION_BY_LOWER = {r.lower(): r for r in GHANA_REGIONS}

COMMODITY_TAXONOMY = {
    "Tubers": [
        {
            "name": "Yam",
            "varieties": ["Pona", "Lariboko", "Water Yam", "Dente", "Other / Mixed"],
            "units": ["Single Tuber", "3-Tuber Bundle", "100 Tubers (Wholesale)"],
        },
        {
            "name": "Cassava",
            "varieties": ["Standard"],
            "units": ["50kg Bag", "Maxi Sack", "kg"],
        },
        {
            "name": "Cocoyam",
            "varieties": ["Standard"],
            "units": ["50kg Bag", "Paint Bucket (Olonka)", "kg"],
        },
        {
            "name": "Sweet Potato",
            "varieties": ["Orange-Fleshed", "White / Cream", "Other / Mixed"],
            "units": ["50kg Bag", "Paint Bucket (Olonka)", "kg"],
        },
        {
            "name": "Other",
            "varieties": ["Standard"],
            "units": ["kg", "50kg Bag", "Units"],
        },
    ],
    "Grains": [
        {
            "name": "Maize",
            "varieties": ["White Maize", "Yellow Maize", "Other / Mixed"],
            "units": ["50kg Bag", "100kg Maxi Bag", "Olonka (~2.5kg)", "kg"],
        },
        {
            "name": "Rice",
            "varieties": ["Local Parboiled Brown", "Perfumed Local White", "Imported Long Grain", "Other / Mixed"],
            "units": ["25kg Bag", "50kg Bag", "Olonka (~2.5kg)", "kg"],
        },
        {
            "name": "Beans / Cowpea",
            "varieties": ["White Cowpea", "Red / Brown Beans", "Black-Eyed Peas", "Other / Mixed"],
            "units": ["50kg Bag", "100kg Maxi Bag", "Olonka (~2.5kg)", "kg"],
        },
        {
            "name": "Groundnuts",
            "varieties": ["Shelled", "Unshelled", "Other / Mixed"],
            "units": ["50kg Bag", "100kg Maxi Bag", "Olonka (~2.5kg)", "kg"],
        },
        {
            "name": "Soybeans",
            "varieties": ["Standard"],
            "units": ["50kg Bag", "100kg Maxi Bag", "kg"],
        },
        {
            "name": "Millet",
            "varieties": ["Standard"],
            "units": ["50kg Bag", "100kg Maxi Bag", "Olonka (~2.5kg)", "kg"],
        },
        {
            "name": "Sorghum",
            "varieties": ["Standard"],
            "units": ["50kg Bag", "100kg Maxi Bag", "kg"],
        },
        {
            "name": "Other",
            "varieties": ["Standard"],
            "units": ["50kg Bag", "kg", "Units"],
        },
    ],
    "Vegetables": [
        {
            "name": "Onions",
            "varieties": ["Red / Purple Onions", "Shallots", "White Onions", "Other / Mixed"],
            "units": ["Small Crate", "Large Wooden Crate", "Paint Bucket (Olonka)", "50kg Sack", "kg"],
        },
        {
            "name": "Tomatoes",
            "varieties": ["Roma / Local Fresh", "Burkina / Navrongo", "Cherry / Salad", "Other / Mixed"],
            "units": ["Small Crate", "Large Wooden Crate", "Paint Bucket (Olonka)", "kg"],
        },
        {
            "name": "Pepper",
            "varieties": ["Kpakpo Shito", "Scotch Bonnet / Habanero", "Long Red Chili", "Green Bell Pepper", "Other / Mixed"],
            "units": ["Paint Bucket (Olonka)", "Small Crate", "50kg Sack", "kg"],
        },
        {
            "name": "Garden Eggs",
            "varieties": ["Standard"],
            "units": ["Paint Bucket (Olonka)", "50kg Sack", "kg"],
        },
        {
            "name": "Okro",
            "varieties": ["Standard"],
            "units": ["Paint Bucket (Olonka)", "Small Crate", "kg"],
        },
        {
            "name": "Cabbage",
            "varieties": ["Standard"],
            "units": ["50kg Sack", "Per Head", "kg"],
        },
        {
            "name": "Other",
            "varieties": ["Standard"],
            "units": ["Small Crate", "kg", "Units"],
        },
    ],
    "Fruits": [
        {
            "name": "Plantain",
            "varieties": ["Apem", "Apantu", "Asamienu", "Other / Mixed"],
            "units": ["Bunch", "Dozen Fingers", "100 Bunches (Wholesale)"],
        },
        {
            "name": "Pineapple",
            "varieties": ["Sugarloaf", "Smooth Cayenne", "MD2", "Other / Mixed"],
            "units": ["Farm Gate Crate", "Single Fruit", "Dozen Fruits"],
        },
        {
            "name": "Mango",
            "varieties": ["Keitt", "Kent", "Local Jaffna", "Other / Mixed"],
            "units": ["Small Crate", "Large Wooden Crate", "kg"],
        },
        {
            "name": "Orange",
            "varieties": ["Standard"],
            "units": ["50kg Sack", "Dozen Fruits", "100 Fruits (Wholesale)"],
        },
        {
            "name": "Banana",
            "varieties": ["Standard"],
            "units": ["Bunch", "Hand"],
        },
        {
            "name": "Watermelon",
            "varieties": ["Standard"],
            "units": ["Single Fruit", "Dozen Fruits", "Pickup Load"],
        },
        {
            "name": "Pawpaw",
            "varieties": ["Standard"],
            "units": ["Single Fruit", "Farm Gate Crate"],
        },
        {
            "name": "Other",
            "varieties": ["Standard"],
            "units": ["Farm Gate Crate", "kg", "Units"],
        },
    ],
    "Livestock": [
        {
            "name": "Goat",
            "varieties": ["West African Dwarf", "Sahelian", "Other / Mixed"],
            "units": ["Per Head"],
        },
        {
            "name": "Sheep",
            "varieties": ["Djallonke", "Sahelian", "Other / Mixed"],
            "units": ["Per Head"],
        },
        {
            "name": "Cattle",
            "varieties": ["Standard"],
            "units": ["Per Head"],
        },
        {
            "name": "Pig",
            "varieties": ["Standard"],
            "units": ["Per Head", "kg (Live Weight)"],
        },
        {
            "name": "Other",
            "varieties": ["Standard"],
            "units": ["Per Head", "Units"],
        },
    ],
    "Poultry": [
        {
            "name": "Chicken",
            "varieties": ["Broiler", "Layer", "Local / Free-Range", "Day-Old Chicks", "Other / Mixed"],
            "units": ["Per Bird", "Box of 50 Chicks"],
        },
        {
            "name": "Eggs",
            "varieties": ["Standard"],
            "units": ["Crate of 30 Eggs"],
        },
        {
            "name": "Guinea Fowl",
            "varieties": ["Standard"],
            "units": ["Per Bird"],
        },
        {
            "name": "Turkey",
            "varieties": ["Standard"],
            "units": ["Per Bird"],
        },
        {
            "name": "Other",
            "varieties": ["Standard"],
            "units": ["Per Bird", "Units"],
        },
    ],
    "Fertilizers": [
        {
            "name": "NPK Fertilizer",
            "varieties": ["NPK 15-15-15", "NPK 23-10-5", "NPK 20-10-10", "Other / Mixed"],
            "units": ["50kg Bag", "25kg Bag"],
        },
        {
            "name": "Urea",
            "varieties": ["Standard"],
            "units": ["50kg Bag", "25kg Bag"],
        },
        {
            "name": "Ammonium Sulphate",
            "varieties": ["Standard"],
            "units": ["50kg Bag", "25kg Bag"],
        },
        {
            "name": "Organic Manure / Compost",
            "varieties": ["Standard"],
            "units": ["50kg Bag", "Truck Load"],
        },
        {
            "name": "Liquid Foliar / Agro-Input",
            "varieties": ["Standard"],
            "units": ["Litre", "5-Litre Jerrycan"],
        },
        {
            "name": "Other",
            "varieties": ["Standard"],
            "units": ["50kg Bag", "Litre", "Units"],
        },
    ],
}


def normalize_region(val):
    """Return canonical Ghana region from GHANA_REGIONS (case-insensitive) or None."""
    if not val:
        return None
    cleaned = " ".join(str(val).strip().split()).lower()
    if cleaned.endswith(" region"):
        cleaned = cleaned[:-7].strip()
    return _REGION_BY_LOWER.get(cleaned)


def _find_commodity_spec(category_name, commodity):
    cat_key = (category_name or "").strip()
    specs = COMMODITY_TAXONOMY.get(cat_key)
    if not specs:
        for k, v in COMMODITY_TAXONOMY.items():
            if k.lower() == cat_key.lower():
                specs = v
                break
    if not specs:
        return None
    target = " ".join(str(commodity or "").strip().split()).lower()
    for item in specs:
        if item["name"].lower() == target:
            return item
    return None


def validate_taxonomy(category_name, commodity, variety, unit_label, require_indexable=False):
    """Validate and canonicalize (commodity, variety, unit_label) against a Category.

    Returns (commodity_norm, variety_norm, unit_norm, error_str).
    """
    spec = _find_commodity_spec(category_name, commodity)
    if not spec:
        return (
            None,
            None,
            None,
            f"Please choose a valid standardized commodity under {category_name or 'this category'} (free-text typos are not allowed).",
        )

    comm_norm = spec["name"]
    if require_indexable and comm_norm == "Other":
        return None, None, None, "'Other' cannot be used for official Regional Price alerts; pick a specific commodity."

    varieties = spec.get("varieties") or ["Standard"]
    if len(varieties) == 1 and varieties[0] == "Standard":
        var_norm = "Standard"
    else:
        raw_var = " ".join(str(variety or "").strip().split()).lower()
        matched_var = next((v for v in varieties if v.lower() == raw_var), None)
        if not matched_var:
            return (
                None,
                None,
                None,
                f"Please select a valid variety for {comm_norm} ({', '.join(varieties)}).",
            )
        var_norm = matched_var

    if require_indexable and var_norm == "Other / Mixed":
        return None, None, None, "'Other / Mixed' variety cannot be used for Regional Price alerts; choose a specific variety."

    units = spec.get("units") or ["Units"]
    raw_unit = " ".join(str(unit_label or "").strip().split()).lower()
    matched_unit = next((u for u in units if u.lower() == raw_unit), None)
    if not matched_unit:
        return (
            None,
            None,
            None,
            f"Invalid unit '{unit_label or ''}' for {comm_norm}. Allowed units: {', '.join(units)}.",
        )

    return comm_norm, var_norm, matched_unit, None


def is_indexable_commodity(commodity, variety):
    """True when (commodity, variety) belongs to the official Price Index taxonomy."""
    if not commodity:
        return False
    comm_l = str(commodity).strip().lower()
    var_l = str(variety or "").strip().lower()
    if comm_l == "other" or var_l == "other / mixed":
        return False
    for specs in COMMODITY_TAXONOMY.values():
        for spec in specs:
            if spec["name"].lower() == comm_l:
                if len(spec["varieties"]) == 1 and spec["varieties"][0] == "Standard":
                    return True
                return any(
                    v.lower() == var_l and v != "Other / Mixed"
                    for v in spec["varieties"]
                )
    return False
