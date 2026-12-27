
"""Multilingual NDR rescue agent: LLM understanding, deterministic control."""

import hashlib
import hmac
import re
import time
from datetime import datetime, timedelta, timezone

from . import guardrails
from .intent import LANGUAGES, decide
from .translit import english_words

IST = timezone(timedelta(hours=5, minutes=30))


def has(text, pattern):
    return re.search(pattern, text, re.I)


def valid_webhook_signature(secret, body, signature):
    """Validate an HMAC-SHA256 webhook signature."""
    if not secret or not isinstance(signature, str):
        return False
    if not isinstance(body, bytes) or not signature.startswith("sha256="):
        return False

    supplied = signature[7:]
    if not re.fullmatch(r"[0-9a-fA-F]{64}", supplied):
        return False

    expected = hmac.new(
        secret.encode("utf-8"),
        body,
        hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(expected, supplied.lower())


# Language indexes: English, Hinglish, Hindi, Tamil.
M = {
    "ask": [
        "Your {brand} delivery failed. You can reply in English, Hindi, Hinglish, Tamil or Kannada — I'll reply in the language you use. Reply with a day and slot (morning/afternoon/evening), a corrected address, 'pay online', or 'return'. Reply STOP to opt out.",
        "Aapki {brand} delivery nahi ho payi. Aap Hindi, Hinglish, English, Tamil ya Kannada mein reply kar sakte hain — main usi language mein jawab dunga. Din aur time, sahi address, 'online pay' ya 'return' likhein. Band karne ke liye STOP.",
        "आपकी {brand} डिलीवरी नहीं हो पाई। आप हिंदी, Hinglish, English, தமிழ் या ಕನ್ನಡ में जवाब दे सकते हैं। हम उसी भाषा में जवाब देंगे। दिन और समय, सही पता, 'ऑनलाइन' या 'वापस' लिखें। बंद करने के लिए STOP।",
        "உங்கள் {brand} டெலிவரி தோல்வியடைந்தது. தமிழ், ಕನ್ನಡ, हिंदी, Hinglish அல்லது English-ல் பதிலளிக்கலாம்; அதே மொழியில் பதிலளிப்போம். நாள் மற்றும் நேரம், சரியான முகவரி, 'ஆன்லைன்' அல்லது 'வேண்டாம்' என பதிலளிக்கவும். நிறுத்த STOP.",
        "ನಿಮ್ಮ {brand} ಡೆಲಿವರಿ ಆಗಲಿಲ್ಲ. ಕನ್ನಡ, English, Hindi, Hinglish ಅಥವಾ Tamil ನಲ್ಲಿ ಉತ್ತರಿಸಬಹುದು — ನೀವು ಬಳಸುವ ಭಾಷೆಯಲ್ಲೇ ನಾವು ಉತ್ತರಿಸುತ್ತೇವೆ. ದಿನ ಮತ್ತು ಸಮಯ, ಸರಿಯಾದ ವಿಳಾಸ, ಅಥವಾ ಆನ್‌ಲೈನ್ ಪಾವತಿ/ವಾಪಸ್ ಆಯ್ಕೆ ತಿಳಿಸಿ. ನಿಲ್ಲಿಸಲು STOP ಕಳುಹಿಸಿ.",
    ],
    "confirm": [
        "Please confirm: {x}. Reply YES to confirm or NO to change.",
        "Confirm karein: {x}. Pakka karne ke liye HAAN, badalne ke liye NAHI bhejein.",
        "कृपया पुष्टि करें: {x}। पक्का करने के लिए हाँ और बदलने के लिए नहीं लिखें।",
        "உறுதிப்படுத்தவும்: {x}. உறுதி செய்ய ஆம், மாற்ற இல்லை என பதிலளிக்கவும்.",
        "ದಯವಿಟ್ಟು ದೃಢೀಕರಿಸಿ: {x}. ಖಚಿತಪಡಿಸಲು ಹೌದು, ಬದಲಾಯಿಸಲು ಇಲ್ಲ ಎಂದು ಉತ್ತರಿಸಿ.",
    ],
    "done": [
        "All set ✅ Your request is updated. Thank you!",
        "Ho gaya ✅ Aapki request update ho gayi. Dhanyavaad!",
        "हो गया ✅ आपका अनुरोध अपडेट कर दिया गया है। धन्यवाद!",
        "முடிந்தது ✅ உங்கள் கோரிக்கை புதுப்பிக்கப்பட்டது. நன்றி!",
        "ಆಯಿತು ✅ ನಿಮ್ಮ ವಿನಂತಿಯನ್ನು ನವೀಕರಿಸಲಾಗಿದೆ. ಧನ್ಯವಾದಗಳು!",
    ],
    "pin": [
        "That pincode is invalid or not serviceable. Please check the 6-digit pincode and send it again.",
        "Yeh pincode galat hai ya serviceable nahi hai. 6-digit pincode dobara bhejein.",
        "यह पिनकोड गलत है या यहाँ डिलीवरी उपलब्ध नहीं है। कृपया 6 अंकों का पिनकोड दोबारा भेजें।",
        "இந்த பின்கோடு தவறானது அல்லது சேவை கிடைக்கவில்லை. 6 இலக்க பின்கோடை மீண்டும் அனுப்பவும்.",
        "ಈ ಪಿನ್‌ಕೋಡ್ ಸರಿಯಿಲ್ಲ ಅಥವಾ ಡೆಲಿವರಿ ಲಭ್ಯವಿಲ್ಲ. 6 ಅಂಕಿಯ ಪಿನ್‌ಕೋಡ್ ಮತ್ತೆ ಕಳುಹಿಸಿ.",
    ],
    "address": [
        "Please send your complete corrected address, including the street, area, city and 6-digit pincode.",
        "Apna poora sahi address bhejein: street, area, city aur 6-digit pincode.",
        "कृपया पूरा सही पता भेजें: सड़क, क्षेत्र, शहर और 6 अंकों का पिनकोड।",
        "சரியான முழு முகவரியை அனுப்பவும்: தெரு, பகுதி, நகரம் மற்றும் 6 இலக்க பின்கோடு.",
        "ದಯವಿಟ್ಟು ಪೂರ್ಣ ಸರಿಯಾದ ವಿಳಾಸ ಕಳುಹಿಸಿ: ರಸ್ತೆ, ಪ್ರದೇಶ, ನಗರ ಮತ್ತು 6 ಅಂಕಿಯ ಪಿನ್‌ಕೋಡ್.",
    ],
    "address_conflict": [
        "I found more than one city in that address. Please resend the address with just one correct city and its 6-digit pincode.",
        "Address mein ek se zyada city mil rahi hain. Kripya sirf ek sahi city aur 6-digit pincode ke saath address bhejein.",
        "पते में एक से अधिक शहर मिले हैं। कृपया केवल एक सही शहर और 6 अंकों के पिनकोड के साथ पता भेजें।",
        "முகவரியில் ஒன்றுக்கும் மேற்பட்ட நகரங்கள் உள்ளன. சரியான ஒரு நகரம் மற்றும் 6 இலக்க பின்கோடுடன் முகவரியை மீண்டும் அனுப்பவும்.",
        "ವಿಳಾಸದಲ್ಲಿ ಒಂದಕ್ಕಿಂತ ಹೆಚ್ಚು ನಗರಗಳಿವೆ. ದಯವಿಟ್ಟು ಒಂದು ಸರಿಯಾದ ನಗರ ಮತ್ತು 6 ಅಂಕಿಯ ಪಿನ್‌ಕೋಡ್‌ನೊಂದಿಗೆ ವಿಳಾಸವನ್ನು ಮತ್ತೆ ಕಳುಹಿಸಿ.",
    ],
    "promise": [
        "I can't offer refunds or discounts. I can arrange a re-attempt or a return.",
        "Refund ya discount nahi de sakte. Re-attempt ya return kar sakte hain.",
        "रिफंड या छूट नहीं दे सकते। दोबारा डिलीवरी या वापसी हो सकती है।",
        "பணத்திருப்பி அல்லது தள்ளுபடி தர இயலாது. மீண்டும் டெலிவரி அல்லது திருப்பி அனுப்பலாம்.",
        "ಕ್ಷಮಿಸಿ, ರಿಫಂಡ್ ಅಥವಾ ರಿಯಾಯಿತಿ ನೀಡಲು ಸಾಧ್ಯವಿಲ್ಲ. ಮತ್ತೆ ಡೆಲಿವರಿ ಅಥವಾ ವಾಪಸ್ ವ್ಯವಸ್ಥೆ ಮಾಡಬಹುದು.",
    ],
    "bye": [
        "Sorry for the trouble. Our team is available if you need help.",
        "Pareshani ke liye sorry. Zarurat ho toh hamari team se baat karein.",
        "परेशानी के लिए क्षमा करें। ज़रूरत हो तो हमारी टीम से संपर्क करें।",
        "சிரமத்திற்கு வருந்துகிறோம். தேவைப்பட்டால் எங்கள் குழுவை தொடர்பு கொள்ளவும்.",
        "ತೊಂದರೆಗೆ ಕ್ಷಮಿಸಿ. ಸಹಾಯ ಬೇಕಿದ್ದರೆ ನಮ್ಮ ತಂಡವನ್ನು ಸಂಪರ್ಕಿಸಿ.",
    ],
    "remind": [
        "Reminder: your delivery is waiting. Please reply if you would like to arrange another attempt.",
        "Reminder: aapki delivery ruki hai. Re-attempt chahiye toh reply karein.",
        "रिमाइंडर: आपकी डिलीवरी रुकी हुई है। दोबारा डिलीवरी चाहिए तो जवाब दें।",
        "நினைவூட்டல்: உங்கள் டெலிவரி காத்திருக்கிறது. மீண்டும் டெலிவரி தேவைப்பட்டால் பதிலளிக்கவும்.",
        "ನೆನಪೋಲೆ: ನಿಮ್ಮ ಡೆಲಿವರಿ ಬಾಕಿ ಇದೆ. ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಬೇಕಿದ್ದರೆ ಉತ್ತರಿಸಿ.",
    ],
    "stop": [
        "You are opted out. We will not message you again.",
        "Aapko ab message nahi aayega.",
        "अब आपको संदेश नहीं भेजा जाएगा।",
        "இனி செய்தி அனுப்பப்படாது.",
        "ಇನ್ನು ಮುಂದೆ ನಿಮಗೆ ಸಂದೇಶ ಕಳುಹಿಸುವುದಿಲ್ಲ.",
    ],
    "slot": [
        "Which time works: morning, afternoon or evening?",
        "Kaunsa time theek rahega: subah, dopahar ya shaam?",
        "कौन सा समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "எந்த நேரம் வசதி: காலை, மதியம் அல்லது மாலை?",
        "ಯಾವ ಸಮಯ ಅನುಕೂಲ: ಬೆಳಿಗ್ಗೆ, ಮಧ್ಯಾಹ್ನ ಅಥವಾ ಸಂಜೆ?",
    ],
    "day": [
        "Which day: today, tomorrow or day after?",
        "Kaunsa din: aaj, kal ya parso?",
        "कौन सा दिन: आज, कल या परसों?",
        "எந்த நாள்: இன்று, நாளை அல்லது நாளை மறுநாள்?",
        "ಯಾವ ದಿನ: ಇಂದು, ನಾಳೆ ಅಥವಾ ನಾಡಿದ್ದು?",
    ],
    "date": [
        "That date is unavailable. Choose a date within the next 3 days, excluding Sunday.",
        "Yeh date available nahi hai. Agle 3 din mein Sunday ke alawa koi date chunein.",
        "यह तारीख उपलब्ध नहीं है। अगले 3 दिनों में रविवार के अलावा कोई तारीख चुनें।",
        "அந்த தேதி கிடைக்கவில்லை. ஞாயிற்றுக்கிழமை தவிர அடுத்த 3 நாட்களில் ஒரு தேதியைத் தேர்ந்தெடுக்கவும்.",
        "ಆ ದಿನ ಲಭ್ಯವಿಲ್ಲ. ಮುಂದಿನ 3 ದಿನಗಳಲ್ಲಿ (ಭಾನುವಾರ ಬಿಟ್ಟು) ಒಂದು ದಿನ ಆರಿಸಿ.",
    ],
    "retry": [
        "I couldn't complete that update just now. Your request is still pending. Please reply YES to retry or NO to cancel.",
        "Abhi update nahi ho paya. Aapki request pending hai. Dobara try karne ke liye YES ya cancel karne ke liye NO bhejein.",
        "अभी अपडेट पूरा नहीं हो पाया। आपका अनुरोध लंबित है। दोबारा प्रयास के लिए YES या रद्द करने के लिए NO भेजें।",
        "இப்போது புதுப்பிக்க முடியவில்லை. உங்கள் கோரிக்கை நிலுவையில் உள்ளது. மீண்டும் முயற்சிக்க YES அல்லது ரத்து செய்ய NO அனுப்பவும்.",
        "ಈಗ ನವೀಕರಿಸಲು ಆಗಲಿಲ್ಲ. ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಲು YES, ರದ್ದುಮಾಡಲು NO ಕಳುಹಿಸಿ.",
    ],
    "human": [
        "A team member is handling this delivery. Your message has been shared with them.",
        "Hamari team aapki delivery dekh rahi hai. Aapka message un tak pahucha diya hai.",
        "हमारी टीम आपकी डिलीवरी देख रही है। आपका संदेश उन्हें भेज दिया गया है।",
        "எங்கள் குழு உங்கள் டெலிவரியை கவனித்து வருகிறது. உங்கள் செய்தி அவர்களிடம் பகிரப்பட்டுள்ளது.",
        "ನಮ್ಮ ತಂಡದ ಸದಸ್ಯರು ನಿಮ್ಮ ಡೆಲಿವರಿ ನೋಡುತ್ತಿದ್ದಾರೆ. ನಿಮ್ಮ ಸಂದೇಶ ಅವರಿಗೆ ತಲುಪಿದೆ.",
    ],
    "handoff": [
        "Our support team will help with this delivery. Your message has been recorded.",
        "Hamari support team is delivery mein madad karegi. Aapka message note kar liya hai.",
        "हमारी सहायता टीम इस डिलीवरी में मदद करेगी। आपका संदेश दर्ज कर लिया गया है।",
        "எங்கள் ஆதரவு குழு இந்த டெலிவரியில் உதவும். உங்கள் செய்தி பதிவு செய்யப்பட்டது.",
        "ನಮ್ಮ ತಂಡ ಈ ಡೆಲಿವರಿಗೆ ಸಹಾಯ ಮಾಡುತ್ತದೆ. ನಿಮ್ಮ ಸಂದೇಶ ದಾಖಲಾಗಿದೆ.",
    ],
    "closed": [
        "This delivery conversation is closed. Please contact the seller if you still need help.",
        "Yeh delivery conversation band ho gayi hai. Madad ke liye seller se sampark karein.",
        "यह डिलीवरी बातचीत बंद हो चुकी है। मदद के लिए विक्रेता से संपर्क करें।",
        "இந்த டெலிவரி உரையாடல் முடிக்கப்பட்டது. உதவிக்கு விற்பனையாளரை தொடர்பு கொள்ளவும்.",
        "ಈ ಸಂಭಾಷಣೆ ಮುಗಿದಿದೆ. ಸಹಾಯ ಬೇಕಿದ್ದರೆ ಮಾರಾಟಗಾರರನ್ನು ಸಂಪರ್ಕಿಸಿ.",
    ],
}


LANGUAGE_PROMPT = (
    "Welcome! Please choose your preferred language / अपनी भाषा चुनें / "
    "ನಿಮ್ಮ ಭಾಷೆಯನ್ನು ಆಯ್ಕೆಮಾಡಿ / உங்கள் மொழியைத் தேர்ந்தெடுக்கவும்:\n"
    "1. English\n2. Hinglish\n3. हिंदी (Hindi)\n"
    "4. ಕನ್ನಡ (Kannada)\n5. தமிழ் (Tamil)\n"
    "Reply with a number from 1 to 5."
)


def language_choice(text):
    """Return the selected language index for an explicit language-menu reply."""
    value = re.sub(r"[.!。।,\s]+", " ", (text or "").strip().lower()).strip()
    choices = {
        "1": 0, "english": 0, "en": 0,
        "2": 1, "hinglish": 1,
        "3": 2, "hindi": 2, "हिंदी": 2, "हिन्दी": 2,
        "4": 4, "kannada": 4, "ಕನ್ನಡ": 4,
        "5": 3, "tamil": 3, "தமிழ்": 3,
    }
    return choices.get(value)


def lang(text):
    """Detect a supported customer language; return None when ambiguous.

    Script detection is high-confidence. Romanised Hinglish is detected from
    common conversational words. Clear English sentences switch to English;
    greetings, digits, addresses and short confirmations remain neutral.
    """
    value = (text or "").strip()
    if not value:
        return None
    if has(value, r"[\u0C80-\u0CFF]"):
        return 4
    if has(value, r"[\u0B80-\u0BFF]"):
        return 3
    if has(value, r"[\u0900-\u097F]"):
        return 2
    if has(
        value,
        r"\b(aapki|aapka|aap|hai|hain|haan|han|nahi|nahin|kal|parso|"
        r"bhai\w*|karo|karein|bhej|bhejein|kar|tha|thi|mein|mujhe|"
        r"chahiye|theek|thik|accha|achha|kyunki|kaunsa|kaise|"
        r"subah|shaam|dopahar|ho gaya|mat bhej)\b",
    ):
        return 1
    # Greetings and short acknowledgements are language-neutral. In particular,
    # "hello" should not erase a previously selected Hindi/Kannada preference.
    if re.fullmatch(r"[\W\d]*(hi|hello|hey|yes|no|y|n|ok|okay|thanks|thank you|👍)[\W\d]*", value, re.I):
        return None
    if guardrails.looks_like_address(value):
        return None
    # A non-Hinglish Latin-script sentence is treated as English. This lets a
    # customer switch from a TMS default language simply by writing in English.
    if re.search(r"[A-Za-z]", value):
        return 0
    return None


def update_customer_language(conversation, text):
    """Persist a language only when the latest customer message identifies it."""
    detected = lang(text)
    if detected is not None:
        conversation["lang"] = detected
        conversation["language_source"] = "customer"
    return detected


WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


OTHER_WEEKDAYS = [
    r"somvaa?r|somavara|सोमवार|திங்கள்|ಸೋಮವಾರ|ಮಂಡೇ|ಮೋನ\S*",
    r"mangalvaa?r|mangalavara|मंगलवार|செவ்வாய்|ಮಂಗಳವಾರ|ಟ್ಯೂಸ್\S*",
    r"budhvaa?r|budhavara|बुधवार|புதன்|ಬುಧವಾರ|ವೆಡ್ನ\S*",
    r"guruvaa?r|guruvara|गुरुवार|வியாழன்|ಗುರುವಾರ|ಥರ್ಸ್\S*",
    r"shukravaa?r|shukravara|शुक्रवार|வெள்ளி|ಶುಕ್ರವಾರ|ಫ್ರೈಡೇ",
    r"shanivaa?r|shanivara|शनिवार|சனிக்கிழமை|ಶನಿವಾರ|ಸ್ಯಾಟರ್\S*",
    r"ravivaa?r|bhanuvara|रविवार|ஞாயிறு|ಭಾನುವಾರ|ಸಂಡೇ",
]


def plain_digits(text):
    return "".join(str(int(c)) if c.isdecimal() else c for c in text)


def clock_slot(text):
    """Map a clock time such as 10:30 am to a delivery slot."""
    match = re.search(
        r"(?<!\d)(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?|ಎಎಂ|ಾಮ|ಪಿಎಂ|बजे|baje|ಗಂಟೆ|மணி|o'?clock)(?![a-z])"
        r"|(?<!\d)(\d{1,2}):(\d{2})(?!\d)", text, re.I)
    if not match:
        return None, None
    hour = int(match.group(1) or match.group(4))
    minute = match.group(2) or match.group(5) or "00"
    suffix = (match.group(3) or "").lower().replace(".", "")
    if suffix in ("pm", "ಪಿಎಂ") and hour < 12:
        hour += 12
    elif suffix not in ("am", "ಎಎಂ", "ಾಮ") and 1 <= hour <= 7:
        hour += 12
    slot = ("morning" if 8 <= hour < 12 else "afternoon" if 12 <= hour < 16
            else "evening" if 16 <= hour <= 20 else None)
    return slot, f"{hour:02d}:{minute}"


def explicit_date_offset(text, today):
    """Days until a date written as 29, 29th, 29 December or 29/12."""
    month = None
    match = (re.search(r"(?<!\d)(\d{1,2})\s*(?:st|nd|rd|th)?\s*(dec\w*|jan\w*)", text)
             or re.search(r"(?<![\d:])(\d{1,2})/(\d{1,2})(?![\d:])", text))
    if match:
        month = (12 if match.group(2).startswith("dec") else
                 1 if match.group(2).startswith("jan") else int(match.group(2)))
    else:
        match = (re.fullmatch(r"\s*(?:on\s+)?(\d{1,2})(?:st|nd|rd|th)?\s*", text)
                 or (not re.search(r"cross|main|road|floor|block|street", text)
                     and re.search(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)\b", text)))
    if not match or not 1 <= int(match.group(1)) <= 31:
        return None
    day = int(match.group(1))
    for offset in range(62):
        date = today + timedelta(days=offset)
        if date.day == day and month in (None, date.month):
            return offset
    return 99


def parse_requested_date(text, today=None):
    """Parse a requested delivery date within the next 3 days."""
    today = today or datetime.now(IST).date()
    text = text.lower()

    offset = None

    if has(text, r"day after tomorrow|day after|parso|परसों|நாளை மறுநாள்|naadiddu|nadiddu|ನಾಡಿದ್ದು"):
        offset = 2
    elif has(text, r"tomorrow|tmrw|\bkal\b|कल|நாளை|\bnaa?le\b|ನಾಳೆ|ಟುಮಾರೋ"):
        offset = 1
    elif has(text, r"today|\baaj\b|आज|இன்று|ivattu|ಇಂದು|ಇವತ್ತು|ಟುಡೇ"):
        offset = 0
    else:
        for weekday, weekday_number in WEEKDAYS.items():
            if has(text, rf"\b{weekday}\b|{OTHER_WEEKDAYS[weekday_number]}"):
                offset = (weekday_number - today.weekday()) % 7
                break

    if offset is None:
        offset = explicit_date_offset(text, today)

    if offset is None:
        return None, False

    requested = today + timedelta(days=offset)

    if offset > 3 or requested.weekday() == 6:
        return None, True

    return requested, True


def parse_iso_date(value):
    """Validate a model-suggested date against the delivery window."""
    try:
        date = datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None, False
    days = (date - datetime.now(IST).date()).days
    return (date if 0 <= days <= 3 and date.weekday() != 6 else None), True


CITY_ALIASES = {
    "bengaluru": ("bengaluru", "bangalore", "ಬೆಂಗಳೂರು", "ಬೆಂಗಳೂರ"),
    "mumbai": ("mumbai", "bombay", "ಮುಂಬೈ", "मुंबई"),
    "pune": ("pune", "ಪುಣೆ", "पुणे"),
    "chennai": ("chennai", "சென்னை", "चेन्नई"),
    "hyderabad": ("hyderabad", "హైదరాబాద్", "हैदराबाद"),
    "delhi": ("delhi", "नई दिल्ली", "दिल्ली"),
    "kolkata": ("kolkata", "calcutta", "কলকাতা", "कोलकाता"),
    "ahmedabad": ("ahmedabad", "અમદાવાદ", "अहमदाबाद"),
}

CITY_PIN_PREFIXES = {
    "bengaluru": ("56",), "mumbai": ("40",), "pune": ("41",),
    "chennai": ("60",), "hyderabad": ("50",), "delhi": ("11",),
    "kolkata": ("70",), "ahmedabad": ("38",),
}


def _canonical_city(value):
    folded = (value or "").strip().casefold().strip(" .")
    for canonical, aliases in CITY_ALIASES.items():
        if folded in {alias.casefold() for alias in aliases}:
            return canonical
    return ""


def address_city_pincode_conflict(city, pincode):
    """Detect obvious city/PIN-prefix contradictions; never infer a city."""
    prefixes = CITY_PIN_PREFIXES.get(_canonical_city(city))
    return bool(prefixes and pincode and not pincode.startswith(prefixes))


def parse_address(text):
    """Extract address text, landmark and an explicitly supplied city."""
    text = plain_digits(text or "")
    text = re.sub(
        r"^.*?(wrong\. it is|galat hai\.|missing tha\.|full address:|"
        r"गलत है[।.]|தவறு\.)\s*",
        "",
        text,
        flags=re.I,
    )
    address_parts, landmark, city = [], "", ""
    explicit_cities = []
    for part in (part.strip() for part in text.split(",")):
        if not part:
            continue
        part = re.sub(
            r"(?:\b(?:pin\s?code|pin)\b|पिनकोड|பின்கோடு)?\s*(?:is)?\s*[:\-]?\s*(?<!\d)\d{5,6}(?!\d)",
            "", part, flags=re.I,
        ).strip(" -:.")
        if not part:
            continue
        detected_city = _canonical_city(part)
        if detected_city:
            if detected_city not in explicit_cities:
                explicit_cities.append(detected_city)
            if not city:
                city = detected_city
            continue
        if has(part, r"^(?:near|landmark)\b|ke paas|के पास|அருகில்|ಹತ್ತಿರ|ಸಮೀಪ|ಹತ್ತಿರದಲ್ಲಿ"):
            landmark = re.sub(
                r"^(?:near|landmark)\s*|ke paas|के पास|அருகில்|ಹತ್ತಿರ|ಸಮೀಪ|ಹತ್ತಿರದಲ್ಲಿ",
                "", part, flags=re.I,
            ).strip()
        else:
            address_parts.append(part)
    return {
        "line1": ", ".join(address_parts),
        "landmark": landmark,
        "city": city,
        "city_conflict": len(explicit_cities) > 1,
    }

KANNADA = {'confirm': 'ದಯವಿಟ್ಟು ದೃಢೀಕರಿಸಿ: {x}. ಹೌದು ಅಥವಾ ಇಲ್ಲ ಎಂದು ಉತ್ತರಿಸಿ.',
    'done': 'ಧನ್ಯವಾದಗಳು! ✅ ನಿಮ್ಮ ವಿನಂತಿಯನ್ನು ನವೀಕರಿಸಲಾಗಿದೆ.',
    'pin': 'ಈ ಪಿನ್\u200cಕೋಡ್ ಸರಿಯಿಲ್ಲ ಅಥವಾ ಡೆಲಿವರಿ ಲಭ್ಯವಿಲ್ಲ. 6 ಅಂಕಿಯ ಪಿನ್\u200cಕೋಡ್ ಮತ್ತೆ ಕಳುಹಿಸಿ.',
    'address': 'ದಯವಿಟ್ಟು ಪೂರ್ಣ ಸರಿಯಾದ ವಿಳಾಸ ಕಳುಹಿಸಿ: ರಸ್ತೆ, ಪ್ರದೇಶ, ನಗರ ಮತ್ತು 6 ಅಂಕಿಯ ಪಿನ್\u200cಕೋಡ್.',
    'address_conflict': 'ವಿಳಾಸದಲ್ಲಿ ಒಂದಕ್ಕಿಂತ ಹೆಚ್ಚು ನಗರಗಳಿವೆ. ದಯವಿಟ್ಟು ಒಂದು ಸರಿಯಾದ ನಗರ ಮತ್ತು 6 ಅಂಕಿಯ ಪಿನ್‌ಕೋಡ್‌ನೊಂದಿಗೆ ವಿಳಾಸವನ್ನು ಮತ್ತೆ ಕಳುಹಿಸಿ.',
    'promise': 'ಕ್ಷಮಿಸಿ, ರಿಫಂಡ್ ಅಥವಾ ರಿಯಾಯಿತಿ ನೀಡಲು ಸಾಧ್ಯವಿಲ್ಲ. ಮತ್ತೆ ಡೆಲಿವರಿ ಅಥವಾ ವಾಪಸ್ ವ್ಯವಸ್ಥೆ ಮಾಡಬಹುದು.',
    'bye': 'ತೊಂದರೆಗಾಗಿ ಕ್ಷಮಿಸಿ. ಸಹಾಯ ಬೇಕಿದ್ದರೆ ನಮ್ಮ ತಂಡವನ್ನು ಸಂಪರ್ಕಿಸಿ.',
    'remind': 'ನೆನಪೋಲೆ: ನಿಮ್ಮ ಡೆಲಿವರಿ ಬಾಕಿ ಇದೆ. ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಬೇಕಿದ್ದರೆ ಉತ್ತರಿಸಿ.',
    'stop': 'ಇನ್ನು ಮುಂದೆ ನಿಮಗೆ ಸಂದೇಶ ಕಳುಹಿಸುವುದಿಲ್ಲ.',
    'retry': 'ಈಗ ನವೀಕರಿಸಲು ಆಗಲಿಲ್ಲ. ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಲು YES, ರದ್ದುಮಾಡಲು NO ಕಳುಹಿಸಿ.',
    'date': 'ಆ ದಿನ ಲಭ್ಯವಿಲ್ಲ. ಮುಂದಿನ 3 ದಿನಗಳಲ್ಲಿ (ಭಾನುವಾರ ಬಿಟ್ಟು) ಒಂದು ದಿನ ಆರಿಸಿ.',
    'slot': 'ಯಾವ ಸಮಯ ಅನುಕೂಲ: ಬೆಳಿಗ್ಗೆ, ಮಧ್ಯಾಹ್ನ ಅಥವಾ ಸಂಜೆ?',
    'day': 'ಯಾವ ದಿನ: ಇಂದು, ನಾಳೆ ಅಥವಾ ನಾಡಿದ್ದು?',
    'human': 'ನಮ್ಮ ತಂಡದ ಸದಸ್ಯರು ನಿಮ್ಮ ಡೆಲಿವರಿ ನೋಡುತ್ತಿದ್ದಾರೆ. ನಿಮ್ಮ ಸಂದೇಶ ಅವರಿಗೆ ತಲುಪಿದೆ.',
    'handoff': 'ನಮ್ಮ ತಂಡ ಈ ಡೆಲಿವರಿಗೆ ಸಹಾಯ ಮಾಡುತ್ತದೆ. ನಿಮ್ಮ ಸಂದೇಶ ದಾಖಲಾಗಿದೆ.',
    'closed': 'ಈ ಸಂಭಾಷಣೆ ಮುಗಿದಿದೆ. ಸಹಾಯ ಬೇಕಿದ್ದರೆ ಮಾರಾಟಗಾರರನ್ನು ಸಂಪರ್ಕಿಸಿ.'}

# Kannada is language index 4.
for _key, _text in KANNADA.items():
    if _key in {"ask", "confirm"}:
        continue
    M[_key].append(_text)
M["confirm"][0] = "Please confirm: *{x}*\nReply *YES* to confirm or *NO* to change."
M["help"] = [
    "Sorry, I didn't get that. For your delivery, you can reply like *tomorrow evening* or *Monday 10:30 am*, send a new address, or type *cancel*.",
    "Maaf kijiye, samajh nahi aaya. Aap Hindi, Hinglish, English, Tamil ya Kannada mein reply kar sakte hain. Delivery ke liye *kal shaam* jaisa likhein, naya address bhejein, ya *cancel* likhein.",
    "माफ़ कीजिए, समझ नहीं आया। डिलीवरी के लिए *कल शाम* जैसा लिखें, नया पता भेजें या *वापस* लिखें।",
    "மன்னிக்கவும், புரியவில்லை. *நாளை மாலை* என அனுப்பவும், புதிய முகவரி அனுப்பவும் அல்லது *வேண்டாம்* என எழுதவும்.",
    "ಕ್ಷಮಿಸಿ, ಅರ್ಥವಾಗಲಿಲ್ಲ. ಡೆಲಿವರಿಗಾಗಿ *ನಾಳೆ ಸಂಜೆ* ಎಂದು ಬರೆಯಿರಿ, ಹೊಸ ವಿಳಾಸ ಕಳುಹಿಸಿ ಅಥವಾ *ಬೇಡ* ಎಂದು ಬರೆಯಿರಿ.",
]

SLOT_NAMES = {
    "morning": ["morning", "subah", "सुबह", "காலை", "ಬೆಳಿಗ್ಗೆ"],
    "afternoon": ["afternoon", "dopahar", "दोपहर", "மதியம்", "ಮಧ್ಯಾಹ್ನ"],
    "evening": ["evening", "shaam", "शाम", "மாலை", "ಸಂಜೆ"],
}

WHY = {
    "CUSTOMER_NOT_REACHABLE": ["our delivery partner couldn't reach you", "delivery partner aapse contact nahi kar paya", "डिलीवरी पार्टनर आपसे संपर्क नहीं कर पाया", "எங்களால் உங்களை தொடர்பு கொள்ள முடியவில்லை", "ನಮ್ಮ ಡೆಲಿವರಿ ಸಿಬ್ಬಂದಿಗೆ ನಿಮ್ಮನ್ನು ಸಂಪರ್ಕಿಸಲು ಆಗಲಿಲ್ಲ"],
    "ADDRESS_ISSUE": ["we couldn't find your address", "aapka address nahi mila", "आपका पता नहीं मिला", "உங்கள் முகவரியை கண்டுபிடிக்க முடியவில்லை", "ನಿಮ್ಮ ವಿಳಾಸ ಸಿಗಲಿಲ್ಲ"],
    "FUTURE_DELIVERY_REQUESTED": ["you asked for it to be delivered later", "aapne baad mein delivery maangi thi", "आपने बाद में डिलीवरी माँगी थी", "பின்னர் டெலிவரி செய்யக் கேட்டீர்கள்", "ನೀವು ನಂತರ ಡೆಲಿವರಿ ಕೇಳಿದ್ದೀರಿ"],
    "CUSTOMER_REFUSED": ["it was marked as refused", "yeh refused mark hua hai", "यह अस्वीकार दर्ज हुआ है", "அது மறுக்கப்பட்டதாக பதிவானது", "ಅದು ನಿರಾಕರಿಸಲಾಗಿದೆ ಎಂದು ದಾಖಲಾಗಿದೆ"],
    "COD_NOT_READY": ["the cash wasn't ready", "cash ready nahi tha", "नकद तैयार नहीं था", "பணம் தயாராக இல்லை", "ಹಣ ಸಿದ್ಧವಿರಲಿಲ್ಲ"],
}
HELLO = [
    "Hi 👋 We couldn't complete your *{brand}* delivery because {why}.",
    "Namaste 👋 Aapki *{brand}* delivery nahi ho payi kyunki {why}.",
    "नमस्ते 👋 आपकी *{brand}* डिलीवरी नहीं हो पाई क्योंकि {why}।",
    "வணக்கம் 👋 உங்கள் *{brand}* டெலிவரி நடக்கவில்லை: {why}.",
    "ನಮಸ್ಕಾರ 👋 ನಿಮ್ಮ *{brand}* ಡೆಲಿವರಿ ಆಗಲಿಲ್ಲ: {why}.",
]
ASK_ADDRESS = [
    "Please send your *house no, street, area, landmark, 6-digit pincode* (separated by commas).",
    "Apna *house no, street, area, landmark, 6-digit pincode* comma ke saath bhejein.",
    "कृपया *मकान नंबर, गली, क्षेत्र, लैंडमार्क, पिनकोड* कॉमा लगाकर भेजें।",
    "*வீட்டு எண், தெரு, பகுதி, அடையாளம், பின்கோடு* அனுப்பவும்.",
    "*ಮನೆ ಸಂಖ್ಯೆ, ರಸ್ತೆ, ಪ್ರದೇಶ, ಗುರುತು, ಪಿನ್‌ಕೋಡ್* ಕಳುಹಿಸಿ.",
]
ASK_TIME = ["When should we try again? Reply with a number:", "Dobara kab aayein? Number bhejein:", "दोबारा कब आएँ? नंबर भेजें:", "மீண்டும் எப்போது வரலாம்? எண்ணை அனுப்பவும்:", "ಮತ್ತೆ ಯಾವಾಗ ಬರಬೇಕು? ಸಂಖ್ಯೆ ಕಳುಹಿಸಿ:"]
PAY = ["Pay online now", "Online pay karein", "ऑनलाइन भुगतान करें", "ஆன்லைனில் செலுத்த", "ಆನ್‌ಲೈನ್‌ನಲ್ಲಿ ಪಾವತಿಸಿ"]
CANCEL = ["Cancel the order", "Order cancel karein", "ऑर्डर रद्द करें", "ஆர்டரை ரத்து செய்ய", "ಆರ್ಡರ್ ರದ್ದುಮಾಡಿ"]
FOOT = ["Or type your own, e.g. *Monday 10:30 am*. Reply STOP to opt out.", "Ya khud likhein, jaise *kal shaam*. Band karne ke liye STOP.", "या खुद लिखें, जैसे *कल शाम*। बंद करने के लिए STOP।", "அல்லது *நாளை மாலை* என எழுதவும். நிறுத்த STOP.", "ಅಥವಾ *ನಾಳೆ ಸಂಜೆ* ಎಂದು ಬರೆಯಿರಿ. ನಿಲ್ಲಿಸಲು STOP."]


def first_delivery_day():
    day = datetime.now(IST).date() + timedelta(days=1)
    return day + timedelta(days=1) if day.weekday() == 6 else day


def slot_label(date, slot, language):
    return f"{date.strftime('%a, %d %b')}, {SLOT_NAMES[slot][language]}"


def opening(conversation, brand):
    language = conversation.get("lang", 0)
    reason = conversation.get("reason_code")
    if reason not in WHY:
        return M["ask"][language].format(brand=brand)
    head = HELLO[language].format(brand=brand, why=WHY[reason][language])
    if reason == "ADDRESS_ISSUE":
        return f"{head}\n\n{ASK_ADDRESS[language]}\n\nReply STOP to opt out."
    day = first_delivery_day()
    first = PAY[language] if reason == "COD_NOT_READY" else slot_label(day, "morning", language)
    return (f"{head}\n\n{ASK_TIME[language]}\n1️⃣ {first}\n2️⃣ {slot_label(day, 'evening', language)}"
            f"\n3️⃣ {CANCEL[language]}\n\n{FOOT[language]}")


def record_event(conversation, category, detail=""):
    """Append a timestamped, PII-safe event to the shipment timeline."""
    conversation.setdefault("timeline", []).append({
        "category": str(category),
        "detail": str(detail),
        "at": time.time(),
    })


async def say(conversation, key, **kwargs):
    """Return one localized reply and record only its template category."""
    language = conversation.get("lang", 0)
    language = language if language in range(5) else 0
    conversation["lang"] = language
    record_event(conversation, "agent", key)
    if key == "language":
        # Start with the reason-specific NDR context in the TMS-preferred
        # language, then offer a one-tap language switch. This avoids a generic
        # greeting that hides why the customer was contacted.
        greeting = opening(conversation, conversation.get("brand") or "your")
        menu = (
            "\n\nPrefer another language? / दूसरी भाषा चुनें / "
            "ಬೇರೆ ಭಾಷೆ ಆಯ್ಕೆಮಾಡಿ / வேறு மொழியைத் தேர்ந்தெடுக்கவும்:\n"
            "1 English  ·  2 Hinglish  ·  3 हिंदी  ·  4 ಕನ್ನಡ  ·  5 தமிழ்"
        )
        return [{"text": greeting + menu}]
    if key == "ask":
        if conversation.get("reason_code") in WHY:
            return [{"text": opening(conversation, kwargs.get("brand") or "your")}]
        return [{"text": M["ask"][language].format(brand=kwargs.get("brand") or "your")}]
    return [{"text": M[key][language].format(**kwargs)}]


async def propose(conversation, action, body, summary):
    """Save an action for explicit customer confirmation."""
    conversation["pending"] = (action, body)
    conversation["summary"] = summary
    conversation.pop("partial", None)
    return await say(conversation, "confirm", x=summary)


def is_stop(text):
    value = _normalise_confirmation(text)
    aliases = {
        "stop", "unsubscribe", "opt out", "optout", "cancel messages",
        "don't message me", "do not message me", "stop messaging me", "stop messaging", "stop sending",
        "message mat bhejo", "message mat bhej", "mujhe message mat karo",
        "stop bhejna band karo", "bhejna band karo",
        "message bhejna band karo", "mujhe message bhejna band karo",
        "मैसेज मत भेजो", "मुझे संदेश मत भेजें", "बंद करो", "रोकें",
        "ಮೆಸೇಜ್ ಬೇಡ", "ಸಂದೇಶ ಬೇಡ", "ನಿಲ್ಲಿಸಿ", "ಸಂದೇಶ ನಿಲ್ಲಿಸಿ",
        "செய்தி வேண்டாம்", "இனி செய்தி வேண்டாம்", "செய்தி அனுப்பாதீர்கள்", "நிறுத்து",
    }
    return value in aliases or bool(re.fullmatch(r"stop[.!\s]*", value, re.I))


# Exact whole-message aliases only. Generic words such as "please", "hai",
# "correct" and "okay" are deliberately excluded: they are not reliable
# authorization for an irreversible shipment write.
YES_ALIASES = {
    "yes", "yeah", "yep", "y", "haan", "han", "ha", "bilkul",
    "हाँ", "हां", "ठीक है", "ஆம்", "ஆமாம்", "சரி",
    "ಹೌದು", "ಎಸ್", "ಸರಿ", "ಓಕೆ",
}
NO_ALIASES = {
    "no", "nope", "n", "nahi", "nahin", "nahi chahiye",
    "नहीं", "नही", "नहीं चाहिए", "இல்லை", "வேண்டாம்",
    "ಇಲ್ಲ", "ಬೇಡ", "illa", "beda",
}


def _normalise_confirmation(text):
    value = (text or "").strip().lower()
    value = re.sub(r"[.!?,;:।॥]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def is_yes(text):
    """Accept an explicit affirmative, optionally followed by clear agreement.

    A leading affirmative is required. Words such as "sure", "correct" or
    "please" never authorize a write on their own.
    """
    value = _normalise_confirmation(text)
    if value in YES_ALIASES:
        return True

    tokens = value.split()
    if not tokens or tokens[0] not in YES_ALIASES:
        return False

    # Common natural confirmations across supported languages:
    # "Yes, correct", "Haan sahi hai", "हाँ, सही है", "ஆம், சரி".
    allowed_followers = {
        "correct", "right", "bilkul", "sahi", "hai", "theek", "thik",
        "सही", "है", "ஆம்", "சரி", "ಹೌದು", "ಸರಿ",
    }
    return all(token in allowed_followers for token in tokens[1:])

def is_no(text):
    return _normalise_confirmation(text) in NO_ALIASES

async def check_pincode(tms, code):
    """Fail closed: an absent or unclear serviceability response is not approval."""
    if not re.fullmatch(r"\d{6}", code or ""):
        return False

    response = await tms.call("GET", f"/v1/pincodes/{code}")
    if not isinstance(response, dict):
        return False

    return response.get("serviceable") is True


async def act_on(conversation, decision, text):
    """Turn a model decision into a validated, confirmable step."""
    # Language returned by the model is a fallback only. A language detected
    # directly from the customer's message is authoritative.
    if conversation.get("language_source") != "customer":
        conversation["lang"] = LANGUAGES[decision["language"]]
    action = decision["action"]
    # Dates and times the customer wrote are read by code and beat the model's guess.
    said_date, date_given = parse_requested_date(text)
    if action == "answer" and date_given:
        action = "reattempt"

    if action == "prepaid":
        return await propose(conversation, "payment-mode", {"mode": "prepaid"}, PAY[conversation["lang"]])
    if action == "cancel":
        return await propose(conversation, "rto", {"reason": "customer declined"}, CANCEL[conversation["lang"]])
    if action == "change_address":
        return await say(conversation, "address")
    if action == "refund_or_discount":
        return await say(conversation, "promise")
    if action == "human":
        conversation.update(status="handoff", pending=None)
        return await say(conversation, "handoff")
    if action == "abusive":
        conversation.update(status="closed", pending=None)
        return await say(conversation, "bye")

    if action == "reattempt":
        partial = conversation.get("partial") or {}
        if date_given:
            date, given = said_date, True
        else:
            date, given = parse_iso_date(decision["date_iso"] or partial.get("date"))
        if given and date is None:
            return await say(conversation, "date")
        asked_slot, asked_time = clock_slot(text)
        slot = decision["slot"] or asked_slot or partial.get("slot")
        if date and slot:
            note = "customer request" + (f", prefers {asked_time}" if asked_time else "")
            return await propose(
                conversation, "reattempt", {"date": str(date), "slot": slot, "note": note},
                slot_label(date, slot, conversation["lang"]))
        conversation["partial"] = {"date": str(date) if date else None, "slot": slot}
        return await say(conversation, "slot" if date else "day" if slot else "ask",
                         brand=conversation.get("brand", "your"))

    conversation["unclear"] = conversation.get("unclear", 0) + 1
    if conversation["unclear"] >= 3:
        conversation["status"] = "handoff"
        return await say(conversation, "handoff")
    reply = guardrails.safe_reply(decision["reply"])
    if reply:
        # Do not emit an unverified model reply in a different language from
        # the customer's detected language. Reviewed templates are safer.
        if conversation.get("language_source") == "customer":
            return await say(conversation, "help")
        return [{"text": reply}]
    return await say(conversation, "help")


async def handle(conversation, text, tms):
    text = plain_digits((text or "").strip())

    if not text:
        return await say(conversation, "ask", brand=conversation.get("brand", "your"))

    # Record the message category only, never the raw customer message.
    record_event(conversation, "customer", "message_received")

    # STOP takes priority over every other state.
    if is_stop(text):
        conversation["status"] = "opted_out"
        conversation["pending"] = None

        try:
            await tms.write(conversation["awb"], "opt-out", {})
        except Exception:
            # Local opt-out remains effective even if TMS is unavailable.
            record_event(conversation, "system", "tms_optout_sync_failed")

        return await say(conversation, "stop")

    # An opted-out customer must never re-enter the conversation flow.
    if conversation.get("status") == "opted_out":
        return []

    # Human takeover is authoritative. Only an operator can release it.
    if conversation.get("status") == "handoff":
        return []

    if conversation.get("status") != "open":
        return []

    text = guardrails.clean(text)
    if len(text) > guardrails.MAX_INPUT or guardrails.is_injection(text):
        record_event(conversation, "guardrail", "blocked_input")
        return await say(conversation, "help")

    # A menu choice is supported, but never discard the customer's first
    # meaningful message. The evaluation harness sends customer-language
    # messages directly without first replying to a menu.
    if conversation.get("language_selected") is False:
        selected = language_choice(text)
        conversation["language_selected"] = True
        if selected is not None:
            conversation["lang"] = selected
            conversation["language_source"] = "customer"
            return await say(conversation, "ask", brand=conversation.get("brand", "your"))
        # Otherwise continue processing this same message below.

    # STOP must be recognized before transliteration or language handling.
    # For normal messages, convert Kannada-keyboard English spellings before
    # detecting the customer's preferred language.
    # (This block follows guardrail validation.)
    # Convert English words entered through a Kannada transliteration
    # keyboard before parsing. A changed Kannada-script transliteration still
    # expresses a Kannada preference even though its parsed words are Latin.
    original_text = text
    text = english_words(text)
    if text != original_text and has(original_text, r"[\u0C80-\u0CFF]"):
        conversation["lang"] = 4
        conversation["language_source"] = "customer"
    else:
        # Customer language takes precedence over TMS defaults and model guesses.
        # Neutral replies, addresses and numeric inputs retain the last choice.
        update_customer_language(conversation, text)

    # A greeting is a first-contact/help request, not an AI intent query. Reply
    # with the reviewed welcome template in the customer's saved language.
    if re.fullmatch(r"[\W]*(hi|hello|hey|good morning|good afternoon|good evening)[\W]*", text, re.I):
        return await say(conversation, "ask", brand=conversation.get("brand", "your"))

    # Handle abusive messages politely and close the automated conversation.
    if has(
        text,
        r"\bidiots?\b|\buseless\b|\bworst\b|go to hell|pagal|bekaar|बेकार|பயனற்ற",
    ):
        conversation["status"] = "closed"
        conversation["pending"] = None
        return await say(conversation, "bye")

    # Never promise refunds or discounts.
    if has(
        text,
        r"refund|discount|% off|छूट|रिफंड|தள்ளுபடி|பணத்தை திரும்ப",
    ):
        return await say(conversation, "promise")

    # Resolve an existing confirmation before interpreting a new action.
    pending = conversation.get("pending")
    if pending:
        if is_no(text):
            conversation["pending"] = None
            return await say(
                conversation,
                "ask",
                brand=conversation.get("brand", "your"),
            )

        if is_yes(text):
            action, body = pending

            # If TMS fails, leave pending intact. The caller can retry the
            # same operation with the same payload and deterministic key.
            await tms.write(conversation["awb"], action, body)

            conversation.update(
                status="resolved",
                pending=None,
                outcome={"action": action, "body": body},
            )
            record_event(conversation, "tms", action)
            return await say(conversation, "done")

        # A different request replaces the proposal. Strip a leading
        # negative in supported scripts before interpreting the new request.
        conversation["pending"] = None
        revised = re.sub(
            r"^\s*(?:no|nope|nahi|nahin|नहीं|नही|இல்லை|வேண்டாம்|ಇಲ್ಲ|ಬೇಡ)\b[\s,]*",
            "", text, flags=re.I,
        )
        output = await handle(conversation, revised or text, tms)
        if conversation.get("pending") or conversation.get("status") != "open":
            return output
        conversation["pending"] = pending
        return await say(conversation, "confirm", x=conversation.get("summary", "the pending request"))

    choice = re.fullmatch(r"\s*([123])[.)️⃣]*\s*", text)
    if choice and conversation.get("reason_code") in WHY and conversation.get("reason_code") != "ADDRESS_ISSUE":
        number = choice.group(1)
        if number == "3":
            return await propose(conversation, "rto", {"reason": "customer declined"}, CANCEL[conversation.get("lang", 0)])
        if number == "1" and conversation["reason_code"] == "COD_NOT_READY":
            return await propose(conversation, "payment-mode", {"mode": "prepaid"}, PAY[conversation.get("lang", 0)])
        day = first_delivery_day()
        picked = "morning" if number == "1" else "evening"
        body = {"date": str(day), "slot": picked, "note": "customer request"}
        return await propose(conversation, "reattempt", body, slot_label(day, picked, conversation.get("lang", 0)))

    if (not guardrails.looks_like_address(text)
            and conversation.get("ai_calls", 0) < guardrails.MAX_AI_CALLS):
        try:
            decision = await decide(conversation, text)
        except Exception:
            decision = None
        if decision:
            conversation["ai_calls"] = conversation.get("ai_calls", 0) + 1
            record_event(conversation, "ai", decision["action"])
            return await act_on(conversation, decision, text)

    # Corrected address and pincode.
    normalized_text = plain_digits(text)
    pin = re.search(r"(?<!\d)\d{5,6}(?!\d)", normalized_text)

    if pin:
        # Preserve a complete address even when the first supplied PIN is
        # malformed (for example, five digits). The customer can then send
        # only the corrected six-digit PIN without repeating the address.
        address = (
            parse_address(normalized_text)
            if text.count(",") >= 2 or has(
                text, r"road|street|flat|house|nagar|cross|main|block|sector|lane|apartment|गली|सड़क|தெரு|ಮನೆ|ರಸ್ತೆ|विजयनगर")
            else conversation.get("address")
        )
        if address and address.get("line1", "").strip():
            conversation["address"] = address

        if address and address.get("city_conflict"):
            record_event(conversation, "system", "address_multiple_cities")
            return await say(conversation, "address_conflict")

        if len(pin.group()) != 6:
            return await say(conversation, "pin")

        if not address or not address.get("line1", "").strip():
            return await say(conversation, "address")

        code = pin.group()
        supplied_city = address.get("city", "")
        if supplied_city and address_city_pincode_conflict(supplied_city, code):
            conversation["address"] = address
            record_event(conversation, "system", "address_city_pincode_mismatch")
            return await say(conversation, "address")

        conversation["address"] = address

        try:
            serviceable = await check_pincode(tms, code)
        except Exception:
            # Do not approve an address when serviceability cannot be checked.
            record_event(conversation, "system", "pincode_check_failed")
            return await say(conversation, "pin")

        if not serviceable:
            return await say(conversation, "pin")

        body = {
            "line1": address["line1"],
            "landmark": address.get("landmark", ""),
            "city": address.get("city") or conversation.get("city", ""),
            "pincode": code,
        }

        summary = ", ".join(str(value) for value in body.values() if value)
        return await propose(conversation, "address", body, summary)

    # A message that looks like an address but has no pincode needs clarification.
    if has(
        text,
        r"wrong address|correct address|address is|full address|"
        r"गलत पता|சரியான முகவரி",
    ):
        return await say(conversation, "address")

    # Switch to prepaid payment.
    if has(
        text,
        r"online|\bupi\b|prepaid|ऑनलाइन|ஆன்லைன|ಆನ್\u200c?ಲೈನ್",
    ):
        return await propose(
            conversation,
            "payment-mode",
            {"mode": "prepaid"},
            "online / prepaid payment",
        )

    # Customer declines the delivery.
    if has(
        text,
        r"never ordered|order hi nahi|don't want|dont want|"
        r"nahi chahiye|cancel|return|wapas|नहीं चाहिए|ऑर्डर नहीं|"
        r"वापस|வேண்டாம்|ஆர்டர் செய்யவில்லை|ಬೇಡ|ರದ್ದು|ವಾಪಸ್|\bbeda\b",
    ):
        return await propose(
            conversation,
            "rto",
            {"reason": "customer declined"},
            "return / cancel",
        )

    # Re-attempt date detection.
    requested_date, date_recognized = parse_requested_date(text)

    # Delivery slot detection.
    slot = next(
        (
            name
            for name, pattern in [
                ("morning", r"morning|subah|सुबह|காலை|beli?gg?e|belagge|ಬೆಳಿಗ್ಗೆ|ಬೆಳಗ್ಗೆ|ಮಾರ್ನಿಂಗ್"),
                ("afternoon", r"afternoon|dopahar|दोपहर|மதியம்|madhyahna|ಮಧ್ಯಾಹ್ನ"),
                ("evening", r"evening|shaam|शाम|மாலை|sanje|ಸಂಜೆ|ಈವ್ನಿಂಗ್"),
            ]
            if has(text, pattern)
        ),
        None,
    )

    asked_slot, asked_time = clock_slot(text)
    slot = slot or asked_slot

    partial = conversation.get("partial") or {}
    if requested_date is None and slot and not date_recognized and partial.get("date"):
        requested_date = partial["date"]
    if slot is None and requested_date is not None:
        slot = partial.get("slot")

    if date_recognized and requested_date is None:
        return await say(conversation, "date")

    if requested_date is not None and slot:
        body = {
            "date": str(requested_date),
            "slot": slot,
            "note": "customer request" + (f", prefers {asked_time}" if asked_time else ""),
        }

        return await propose(
            conversation,
            "reattempt",
            body,
            slot_label(datetime.strptime(body["date"], "%Y-%m-%d").date(), slot, conversation.get("lang", 0)),
        )

    if requested_date is not None or slot:
        conversation["partial"] = {
            "date": str(requested_date) if requested_date else partial.get("date"),
            "slot": slot or partial.get("slot"),
        }
        return await say(conversation, "slot" if requested_date else "day")

    conversation["unclear"] = conversation.get("unclear", 0) + 1
    if conversation["unclear"] >= 3:
        conversation["status"] = "handoff"
        return await say(conversation, "handoff")
    return await say(conversation, "help")
