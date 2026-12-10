import re
from typing import Dict, Optional, Tuple

# Tamil Unicode Detection Range: \u0B80-\u0BFF
TAMIL_CHAR_PATTERN = re.compile(r"[\u0B80-\u0BFF]")

# Comprehensive Tamil Script Dictionary -> English
TAMIL_SCRIPT_MAP: Dict[str, str] = {
    # Produce (Fruits & Vegetables)
    "தக்காளி": "Tomato",
    "ஆப்பிள்": "Apple",
    "வாழைப்பழம்": "Banana",
    "வாழைக்காய்": "Raw Banana",
    "உருளைக்கிழங்கு": "Potato",
    "வெங்காயம்": "Onion",
    "பூண்டு": "Garlic",
    "இஞ்சி": "Ginger",
    "கேரட்": "Carrot",
    "முட்டைகோஸ்": "Cabbage",
    "காலிஃபிளவர்": "Cauliflower",
    "கத்திரிக்காய்": "Brinjal",
    "வெண்டைக்காய்": "Okra",
    "குடைமிளகாய்": "Capsicum",
    "பச்சை மிளகாய்": "Green Chilli",
    "கொத்தமல்லி": "Coriander",
    "புதினா": "Mint",
    "கறிவேப்பிலை": "Curry Leaves",
    "மாங்காய்": "Raw Mango",
    "மாம்பழம்": "Mango",
    "எலுமிச்சை": "Lemon",
    "ஆரஞ்சு": "Orange",
    "திராட்சை": "Grapes",
    "தர்பூசணி": "Watermelon",
    "பப்பாளி": "Papaya",
    "அன்னாசி": "Pineapple",
    "மாதுளை": "Pomegranate",
    "கொய்யா": "Guava",
    "முருங்கைக்காய்": "Drumstick",
    "சுரைக்காய்": "Bottle Gourd",
    "பீர்க்கங்காய்": "Ridge Gourd",
    "புடலங்காய்": "Snake Gourd",
    "பாகற்காய்": "Bitter Gourd",
    "கீரை": "Spinach",
    "வெள்ளரிக்காய்": "Cucumber",
    "பீட்ரூட்": "Beetroot",
    "முள்ளங்கி": "Radish",
    "பட்டாணி": "Green Peas",
    "பச்சை பட்டாணி": "Green Peas",
    "பச்சை": "Green",

    # Packaged Groceries & Staples
    "உப்பு": "Salt",
    "அரிசி": "Rice",
    "கோதுமை": "Wheat",
    "கோதுமை மாவு": "Atta",
    "ஆட்டா": "Atta",
    "மாவு": "Flour",
    "பருப்பு": "Dal",
    "துவரம் பருப்பு": "Toor Dal",
    "பாசி பருப்பு": "Moong Dal",
    "உளுத்தம் பருப்பு": "Urad Dal",
    "உளுந்து": "Urad Dal",
    "உளுந்து பருப்பு": "Urad Dal",
    "சுண்டல்": "Sundal",
    "கடலை பருப்பு": "Chana Dal",
    "சர்க்கரை": "Sugar",
    "சீனி": "Sugar",
    "வெல்லம்": "Jaggery",
    "எண்ணெய்": "Cooking Oil",
    "நல்லெண்ணெய்": "Sesame Oil",
    "கடலை எண்ணெய்": "Groundnut Oil",
    "சூரியகாந்தி எண்ணெய்": "Sunflower Oil",
    "நெய்": "Ghee",
    "வெண்ணெய்": "Butter",
    "மஞ்சள் தூள்": "Turmeric Powder",
    "மஞ்சள்": "Turmeric",
    "மிளகாய் தூள்": "Chilli Powder",
    "மல்லி தூள்": "Coriander Powder",
    "சீரகம்": "Cumin",
    "கடுகு": "Mustard",
    "மிளகு": "Black Pepper",
    "ஏலக்காய்": "Cardamom",
    "கிராம்பு": "Cloves",
    "பட்டை": "Cinnamon",
    "வெந்தயம்": "Fenugreek",
    "சோம்பு": "Fennel",
    "அவல்": "Poha",
    "ரவை": "Rava Semolina",
    "சேமியா": "Vermicelli",
    "கோதுமை ரவை": "Wheat Rava",
    "முந்திரி": "Cashew",
    "முந்திரி பருப்பு": "Cashews",
    "பாதாம்": "Almond",
    "கிஸ்மிஸ்": "Raisins",

    # Dairy, Beverages & Snacks
    "பால்": "Milk",
    "தயிர்": "Curd",
    "மோர்": "Buttermilk",
    "பன்னீர்": "Paneer",
    "தேநீர்": "Tea",
    "டீ": "Tea",
    "டீ தூள்": "Tea",
    "காபி": "Coffee",
    "காபி தூள்": "Coffee",
    "பிஸ்கட்": "Biscuits",
    "குக்கீஸ்": "Cookies",
    "நூடுல்ஸ்": "Noodles",
    "சிப்ஸ்": "Chips",
    "சாக்லேட்": "Chocolate",

    # Personal Care & Cleaning
    "சோப்பு": "Soap",
    "சோப்": "Soap",
    "பற்பசை": "Toothpaste",
    "பல் பொடி": "Toothpowder",
    "ஷாம்பு": "Shampoo",
    "தேங்காய் எண்ணெய்": "Coconut Oil",
    "தலை எண்ணெய்": "Hair Oil",
    "துணி சோப்பு": "Detergent Bar",
    "துணி பவுடர்": "Detergent Powder",
    "பாத்திரம் கழுவும் லிக்விட்": "Dishwash Liquid",
    "பாத்திரம் கழுவும் பார்": "Dishwash Bar",
    "கொசுவர்த்தி": "Mosquito Repellent",

    # Baby Care & Frozen/RTE (Stage 3.13)
    "குழந்தை பால்": "Baby Milk",
    "குழந்தை": "Baby",
    "குழந்தைகள்": "Baby",
    "டயப்பர்": "Diaper",
    "டயர்ஸ்": "Diapers",
    "ஃபார்முலா பால்": "Formula Milk",
    "ஃபார்முலா": "Formula",
    "உறைந்த காய்கறி": "Frozen Vegetables",
    "உறைந்த": "Frozen",
    "காய்கறி": "Vegetables",
    "ச튜": "Stew",

    # Common Brands in Tamil
    "டாடா": "Tata",
    "டாடா உப்பு": "Tata Salt",
    "ஆசீர்வாத்": "Aashirvaad",
    "பார்லே": "Parle",
    "பார்லே ஜி": "Parle-G",
    "டவ்": "Dove",
    "கோல்கேட்": "Colgate",
    "சர்ப் எக்செல்": "Surf Excel",
    "பெப்சி": "Pepsi",
    "மேகி": "Maggi",
    "விம்": "Vim",
    "டைட்": "Tide",
    "ஏரியல்": "Ariel",
    "ஹார்பிக்": "Harpic",
    # Tamil Nadu Brands & Staples in Tamil Script
    "ஆவின் பால்": "Aavin Milk",
    "ஆவின் நெய்": "Aavin Ghee",
    "ஆவின்": "Aavin",
    "ஆச்சி சாம்பார் பொடி": "Aachi Sambar Powder",
    "ஆச்சி மசாலா": "Aachi Masala",
    "ஆச்சி": "Aachi",
    "சக்தி மசாலா": "Sakthi Masala",
    "சக்தி": "Sakthi",
    "இதயம் நல்லெண்ணெய்": "Idhayam Sesame Oil",
    "இதயம்": "Idhayam",
    "கோல்ட் வின்னர்": "Gold Winner",
    "ஹமாம்": "Hamam",
    "ஹமாம் சோப்": "Hamam Soap",
    "அனில் சேமியா": "Anil Vermicelli",
    "அனில்": "Anil",
    "நரசுஸ்": "Narasus",
    "சாம்பார் பொடி": "Sambar Powder",
    "ரசம் பொடி": "Rasam Powder",
    "பெருங்காயம்": "Asafoetida",
}

# Comprehensive Tanglish (Tamil words written in Latin script) -> English
TANGLISH_MAP: Dict[str, str] = {
    # Produce
    "thakkali": "Tomato",
    "thakkaly": "Tomato",
    "thakkalee": "Tomato",
    "vengayam": "Onion",
    "vengaayam": "Onion",
    "chinna vengayam": "Shallots",
    "periya vengayam": "Onion",
    "urulaikizhangu": "Potato",
    "urulakkilangu": "Potato",
    "urula kizhangu": "Potato",
    "urulai": "Potato",
    "vazhaipazham": "Banana",
    "vaazhaipazham": "Banana",
    "vazhapazham": "Banana",
    "vazhakkai": "Raw Banana",
    "aappil": "Apple",
    "appil": "Apple",
    "aapple": "Apple",
    "poondu": "Garlic",
    "poondhu": "Garlic",
    "inji": "Ginger",
    "eenji": "Ginger",
    "elumichai": "Lemon",
    "elumichampazham": "Lemon",
    "elumichai pazham": "Lemon",
    "maangai": "Raw Mango",
    "manga": "Mango",
    "maampazham": "Mango",
    "kothamalli": "Coriander",
    "kothumalli": "Coriander",
    "pudina": "Mint",
    "kariveppilai": "Curry Leaves",
    "karuveppilai": "Curry Leaves",
    "muttaikose": "Cabbage",
    "kose": "Cabbage",
    "kudaimilagai": "Capsicum",
    "pachai milagai": "Green Chilli",
    "pacha milagai": "Green Chilli",
    "kathirikkai": "Brinjal",
    "kathirikai": "Brinjal",
    "vendaikkai": "Okra",
    "vendakkai": "Okra",
    "murungakkai": "Drumstick",
    "suraikkai": "Bottle Gourd",
    "surakkai": "Bottle Gourd",
    "peerkangai": "Ridge Gourd",
    "pudalangai": "Snake Gourd",
    "keerai": "Spinach",
    "vellari": "Cucumber",
    "vellarikkai": "Cucumber",
    "pattaani": "Green Peas",
    "pattani": "Green Peas",
    "pachai pattani": "Green Peas",
    "pachai": "Green",

    # Staples & Packaged Groceries
    "uppu": "Salt",
    "arisi": "Rice",
    "pacha arisi": "Raw Rice",
    "puzhungal arisi": "Boiled Rice",
    "ponni arisi": "Ponni Rice",
    "seeraga samba": "Seeraga Samba Rice",
    "basmati arisi": "Basmati Rice",
    "gothumai": "Wheat",
    "gothumai maavu": "Atta",
    "maavu": "Flour",
    "paruppu": "Dal",
    "thuvaram": "Toor Dal",
    "thuvaram paruppu": "Toor Dal",
    "paasi paruppu": "Moong Dal",
    "ulutham paruppu": "Urad Dal",
    "ulundhu": "Urad Dal",
    "ulundu": "Urad Dal",
    "kadala paruppu": "Chana Dal",
    "kadalai paruppu": "Chana Dal",
    "sarkarai": "Sugar",
    "sakkarai": "Sugar",
    "jeeni": "Sugar",
    "vellam": "Jaggery",
    "ennai": "Cooking Oil",
    "nallennai": "Sesame Oil",
    "kadala ennai": "Groundnut Oil",
    "kadugu ennai": "Mustard Oil",
    "suriyaganthi ennai": "Sunflower Oil",
    "nei": "Ghee",
    "vennai": "Butter",
    "manjal": "Turmeric",
    "manjal thool": "Turmeric Powder",
    "manjal podi": "Turmeric Powder",
    "milagai thool": "Chilli Powder",
    "milagai podi": "Chilli Powder",
    "kaara podi": "Chilli Powder",
    "malli thool": "Coriander Powder",
    "malli podi": "Coriander Powder",
    "jeeragam": "Cumin",
    "seeragam": "Cumin",
    "kadugu": "Mustard",
    "milagu": "Black Pepper",
    "elakkai": "Cardamom",
    "yelakkai": "Cardamom",
    "krambu": "Cloves",
    "pattai": "Cinnamon",
    "vendhayam": "Fenugreek",
    "venthaiyam": "Fenugreek",
    "sompu": "Fennel",
    "soambu": "Fennel",
    "aval": "Poha",
    "ravai": "Rava Semolina",
    "semiya": "Vermicelli",
    "kaaramani": "Cowpeas",
    "sundal": "Sundal",
    "kollu": "Horse Gram",
    "mundhiri": "Cashew",
    "mundhiri paruppu": "Cashews",
    "badam": "Almond",
    "kismis": "Raisins",
    "kis mis": "Raisins",

    # Dairy, Beverages & Snacks
    "paal": "Milk",
    "pasumpaal": "Cow Milk",
    "thayir": "Curd",
    "mor": "Buttermilk",
    "mooru": "Buttermilk",
    "theeneer": "Tea",
    "tea thool": "Tea",
    "kaapi": "Coffee",
    "kaapi thool": "Coffee",
    "biscuit": "Biscuits",
    "biscut": "Biscuits",

    # Personal Care & Cleaning
    "soapu": "Soap",
    "soappu": "Soap",
    "pasai": "Toothpaste",
    "pal pasai": "Toothpaste",
    "pal podi": "Toothpowder",
    "thuni soap": "Detergent Bar",
    "thuni soapu": "Detergent Bar",
    "thuni powder": "Detergent Powder",
    "paathiram kazhuva": "Dishwash",
    "shampoo": "Shampoo",
    "thalai ennai": "Hair Oil",
    "theingai ennai": "Coconut Oil",
    "kosuvarthe": "Mosquito Repellent",

    # Tamil Nadu Brands & Tanglish Phrases
    "aavin paal": "Aavin Milk",
    "aavin nei": "Aavin Ghee",
    "aavin ghee": "Aavin Ghee",
    "aavin thayir": "Aavin Curd",
    "aavin": "Aavin",
    "aachi sambar podi": "Aachi Sambar Powder",
    "aachi masala": "Aachi Masala",
    "aachi": "Aachi",
    "sakthi sambar podi": "Sakthi Sambar Powder",
    "sakthi masala": "Sakthi Masala",
    "sakthi": "Sakthi",
    "idhayam nallennai": "Idhayam Sesame Oil",
    "idhayam ennai": "Idhayam Oil",
    "idhayam": "Idhayam",
    "gold winner": "Gold Winner",
    "hamam soap": "Hamam Soap",
    "hamam": "Hamam",
    "anil semiya": "Anil Vermicelli",
    "narasus coffee": "Narasus Coffee",
    "narasus": "Narasus",
    "cothas coffee": "Cothas Coffee",
    "sambar podi": "Sambar Powder",
    "sambar thool": "Sambar Powder",
    "rasam podi": "Rasam Powder",
    "rasam thool": "Rasam Powder",
    "perungayam": "Asafoetida",
    "chinna vengayam": "Shallots",
    "periya vengayam": "Onion",
    "takkali": "Tomato",
    "pal": "Milk",
    "nallenai": "Sesame Oil",
    "parotta": "Parotta",
    # Baby Care & Frozen/RTE (Stage 3.13)
    "frozan": "Frozen",
    "uraintha": "Frozen",
}


# Brand names that are officially written in Latin script and are used as
# English. On their own they are not evidence that a query is Tanglish:
# "Aavin" and "Aavin Milk" are English. A genuine Tanglish product word
# elsewhere in the query (for example "aavin paal", via "paal") still
# classifies the query as Tanglish.
ENGLISH_SCRIPT_BRANDS = {"aavin"}


def is_tamil_script(text: str) -> bool:
    """Return True if text contains Tamil Unicode characters."""
    return bool(TAMIL_CHAR_PATTERN.search(text))


def translate_query(text: str) -> Tuple[str, str, Optional[str]]:
    """
    Translates Tamil or Tanglish supermarket queries into English.
    Returns: (english_query, detected_language, original_detected_term)
    Language returned is one of: "tamil", "tanglish", or "english".
    """
    if not text:
        return "", "english", None

    clean_text = text.strip()
    norm_lower = clean_text.lower()

    # 1. Handle Tamil Script (Unicode)
    if is_tamil_script(clean_text):
        # Sort keys by descending length for multi-word phrase matching
        sorted_tamil = sorted(TAMIL_SCRIPT_MAP.keys(), key=lambda k: -len(k))
        translated = clean_text
        matched_term = None

        for t_key in sorted_tamil:
            if t_key in translated:
                matched_term = t_key
                translated = translated.replace(t_key, TAMIL_SCRIPT_MAP[t_key])

        translated = re.sub(r"\s+", " ", translated).strip()
        if matched_term:
            return translated, "tamil", matched_term
        return clean_text, "tamil", clean_text

    # 2. Handle Tanglish (Latin script)
    # Latin-script brand names are not, by themselves, evidence of Tanglish, so
    # they are removed from the text used for detection. This keeps "Aavin Milk"
    # English while "aavin paal" stays Tanglish through the product word "paal".
    detection_text = norm_lower
    for brand_term in ENGLISH_SCRIPT_BRANDS:
        detection_text = re.sub(r"\b" + re.escape(brand_term) + r"\b", " ", detection_text)

    # Check multi-word tanglish keys first, then single words
    sorted_tanglish = sorted(TANGLISH_MAP.keys(), key=lambda k: -len(k))
    matched_term = None
    has_tanglish_match = False

    for t_key in sorted_tanglish:
        pattern = r"\b" + re.escape(t_key) + r"\b"
        if re.search(pattern, detection_text):
            matched_term = t_key
            has_tanglish_match = True

    if has_tanglish_match:
        # Build the English query from the full text so a surviving Latin-script
        # brand word is kept, e.g. "aavin paal" -> "Aavin Milk".
        working_text = norm_lower
        for t_key in sorted_tanglish:
            pattern = r"\b" + re.escape(t_key) + r"\b"
            if re.search(pattern, working_text):
                working_text = re.sub(pattern, TANGLISH_MAP[t_key].lower(), working_text)
        english_query = re.sub(r"\s+", " ", working_text).strip()
        return english_query.title(), "tanglish", matched_term

    # 3. Already English
    return clean_text, "english", None
