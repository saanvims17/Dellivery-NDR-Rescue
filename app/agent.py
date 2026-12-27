
"""Rule-based multilingual NDR rescue agent.

No LLM is used. Customer messages are not sent to an external model.
Only message categories are recorded in the conversation timeline.
"""

import hashlib
import hmac
import re
from datetime import datetime, timedelta, timezone

from .intent import classify_intent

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
        "Your {brand} delivery failed. Reply with a day and slot (morning/afternoon/evening), a corrected address, 'pay online', or 'return'. Reply STOP to opt out.",
        "Aapki {brand} delivery nahi ho payi. Din aur time (subah/dopahar/shaam), sahi address, 'online pay' ya 'return' likhein. Band karne ke liye STOP.",
        "आपकी {brand} डिलीवरी नहीं हो पाई। दिन और समय, सही पता, 'ऑनलाइन' या 'वापस' लिखें। बंद करने के लिए STOP।",
        "உங்கள் {brand} டெலிவரி தோல்வியடைந்தது. நாள் மற்றும் நேரம், சரியான முகவரி, 'ஆன்லைன்' அல்லது 'வேண்டாம்' என பதிலளிக்கவும். நிறுத்த STOP.",
    ],
    "confirm": [
        "Please confirm: {x}. (yes/no)",
        "Confirm karein: {x}. (haan/nahi)",
        "कृपया पुष्टि करें: {x} (हाँ/नहीं)",
        "உறுதிப்படுத்தவும்: {x} (ஆம்/இல்லை)",
    ],
    "done": [
        "Done, it is updated.",
        "Ho gaya, update kar diya.",
        "हो गया, अपडेट कर दिया।",
        "பதிவு செய்யப்பட்டது.",
    ],
    "pin": [
        "That pincode is invalid or not serviceable. Please check the 6-digit pincode and send it again.",
        "Yeh pincode galat hai ya serviceable nahi hai. 6-digit pincode dobara bhejein.",
        "यह पिनकोड गलत है या यहाँ डिलीवरी उपलब्ध नहीं है। कृपया 6 अंकों का पिनकोड दोबारा भेजें।",
        "இந்த பின்கோடு தவறானது அல்லது சேவை கிடைக்கவில்லை. 6 இலக்க பின்கோடை மீண்டும் அனுப்பவும்.",
    ],
    "address": [
        "Please send your complete corrected address, including the street, area, city and 6-digit pincode.",
        "Apna poora sahi address bhejein: street, area, city aur 6-digit pincode.",
        "कृपया पूरा सही पता भेजें: सड़क, क्षेत्र, शहर और 6 अंकों का पिनकोड।",
        "சரியான முழு முகவரியை அனுப்பவும்: தெரு, பகுதி, நகரம் மற்றும் 6 இலக்க பின்கோடு.",
    ],
    "promise": [
        "I can't offer refunds or discounts. I can arrange a re-attempt or a return.",
        "Refund ya discount nahi de sakte. Re-attempt ya return kar sakte hain.",
        "रिफंड या छूट नहीं दे सकते। दोबारा डिलीवरी या वापसी हो सकती है।",
        "பணத்திருப்பி அல்லது தள்ளுபடி தர இயலாது. மீண்டும் டெலிவரி அல்லது திருப்பி அனுப்பலாம்.",
    ],
    "bye": [
        "Sorry for the trouble. Our team is available if you need help.",
        "Pareshani ke liye sorry. Zarurat ho toh hamari team se baat karein.",
        "परेशानी के लिए क्षमा करें। ज़रूरत हो तो हमारी टीम से संपर्क करें।",
        "சிரமத்திற்கு வருந்துகிறோம். தேவைப்பட்டால் எங்கள் குழுவை தொடர்பு கொள்ளவும்.",
    ],
    "remind": [
        "Reminder: your delivery is waiting. Please reply if you would like to arrange another attempt.",
        "Reminder: aapki delivery ruki hai. Re-attempt chahiye toh reply karein.",
        "रिमाइंडर: आपकी डिलीवरी रुकी हुई है। दोबारा डिलीवरी चाहिए तो जवाब दें।",
        "நினைவூட்டல்: உங்கள் டெலிவரி காத்திருக்கிறது. மீண்டும் டெலிவரி தேவைப்பட்டால் பதிலளிக்கவும்.",
    ],
    "stop": [
        "You are opted out. We will not message you again.",
        "Aapko ab message nahi aayega.",
        "अब आपको संदेश नहीं भेजा जाएगा।",
        "இனி செய்தி அனுப்பப்படாது.",
    ],
    "date": [
        "That date is unavailable. Choose a date within the next 3 days, excluding Sunday.",
        "Yeh date available nahi hai. Agle 3 din mein Sunday ke alawa koi date chunein.",
        "यह तारीख उपलब्ध नहीं है। अगले 3 दिनों में रविवार के अलावा कोई तारीख चुनें।",
        "அந்த தேதி கிடைக்கவில்லை. ஞாயிற்றுக்கிழமை தவிர அடுத்த 3 நாட்களில் ஒரு தேதியைத் தேர்ந்தெடுக்கவும்.",
    ],
    "retry": [
        "I couldn't complete that update just now. Your request is still pending. Please reply YES to retry or NO to cancel.",
        "Abhi update nahi ho paya. Aapki request pending hai. Dobara try karne ke liye YES ya cancel karne ke liye NO bhejein.",
        "अभी अपडेट पूरा नहीं हो पाया। आपका अनुरोध लंबित है। दोबारा प्रयास के लिए YES या रद्द करने के लिए NO भेजें।",
        "இப்போது புதுப்பிக்க முடியவில்லை. உங்கள் கோரிக்கை நிலுவையில் உள்ளது. மீண்டும் முயற்சிக்க YES அல்லது ரத்து செய்ய NO அனுப்பவும்.",
    ],
    "human": [
        "A team member is handling this delivery. Your message has been shared with them.",
        "Hamari team aapki delivery dekh rahi hai. Aapka message un tak pahucha diya hai.",
        "हमारी टीम आपकी डिलीवरी देख रही है। आपका संदेश उन्हें भेज दिया गया है।",
        "எங்கள் குழு உங்கள் டெலிவரியை கவனித்து வருகிறது. உங்கள் செய்தி அவர்களிடம் பகிரப்பட்டுள்ளது.",
    ],
    "handoff": [
        "Our support team will help with this delivery. Your message has been recorded.",
        "Hamari support team is delivery mein madad karegi. Aapka message note kar liya hai.",
        "हमारी सहायता टीम इस डिलीवरी में मदद करेगी। आपका संदेश दर्ज कर लिया गया है।",
        "எங்கள் ஆதரவு குழு இந்த டெலிவரியில் உதவும். உங்கள் செய்தி பதிவு செய்யப்பட்டது.",
    ],
    "closed": [
        "This delivery conversation is closed. Please contact the seller if you still need help.",
        "Yeh delivery conversation band ho gayi hai. Madad ke liye seller se sampark karein.",
        "यह डिलीवरी बातचीत बंद हो चुकी है। मदद के लिए विक्रेता से संपर्क करें।",
        "இந்த டெலிவரி உரையாடல் முடிக்கப்பட்டது. உதவிக்கு விற்பனையாளரை தொடர்பு கொள்ளவும்.",
    ],
}


def lang(text):
    if has(text, r"[\u0B80-\u0BFF]"):
        return 3
    if has(text, r"[\u0900-\u097F]"):
        return 2
    if has(
        text,
        r"\b(hai|haan|nahi|kal|parso|bhai\w*|karo|bhej|kar|tha|mein)\b",
    ):
        return 1
    return 0


WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


def parse_requested_date(text, today=None):
    """Parse a requested delivery date within the next 3 days."""
    today = today or datetime.now(IST).date()
    text = text.lower()

    offset = None

    if has(text, r"day after tomorrow|day after|parso|परसों|நாளை மறுநாள்"):
        offset = 2
    elif has(text, r"tomorrow|\bkal\b|कल|நாளை"):
        offset = 1
    elif has(text, r"today|\baaj\b|आज|இன்று"):
        offset = 0
    else:
        for weekday, weekday_number in WEEKDAYS.items():
            if has(text, rf"\b{weekday}\b"):
                offset = (weekday_number - today.weekday()) % 7
                break

    if offset is None:
        return None, False

    requested = today + timedelta(days=offset)

    if offset > 3 or requested.weekday() == 6:
        return None, True

    return requested, True


def parse_address(text):
    """Extract address text and an optional landmark from a customer message."""
    text = re.sub(
        r"^.*?(wrong\. it is|galat hai\.|missing tha\.|full address:|"
        r"गलत है[।.]|தவறு\.)\s*",
        "",
        text,
        flags=re.I,
    )

    address_parts = []
    landmark = ""

    for part in (part.strip() for part in text.split(",")):
        if not part:
            continue

        if has(
            part,
            r"pincode|pin code|^pin\b|पिनकोड|பின்கோடு|\b\d{5,6}\b",
        ):
            continue

        if has(
            part,
            r"^near\b|^landmark\b|ke paas|के पास|அருகில்",
        ):
            landmark = re.sub(
                r"^(near|landmark)\s*|ke paas|के पास|அருகில்",
                "",
                part,
                flags=re.I,
            ).strip()
        else:
            address_parts.append(part)

    return {
        "line1": ", ".join(address_parts),
        "landmark": landmark,
    }


async def say(conversation, key, **kwargs):
    """Return one localized reply and record only its template category."""
    language = conversation.get("lang", 0)
    language = language if language in range(4) else 0

    message = M[key][language].format(**kwargs)
    conversation.setdefault("timeline", []).append(("agent", key))
    return [{"text": message}]


async def propose(conversation, action, body, summary):
    """Save an action for explicit customer confirmation."""
    conversation["pending"] = (action, body)
    return await say(conversation, "confirm", x=summary)


def is_stop(text):
    return bool(
        has(
            text.strip(),
            r"^stop\W*$|stop (messag|send|bhej)|message mat bhej",
        )
    )


def is_yes(text):
    return bool(
        has(
            text.strip(),
            r"^\W*(yes|haan|ha|ok|okay|correct|हाँ|हां|ஆம்)(\W+(correct|please|sahi hai|sahi|सही है|சரி))?\W*$",
        )
    )


def is_no(text):
    return bool(
        has(
            text.strip(),
            r"^\W*(no|nahi|नहीं|இல்லை)\W*$",
        )
    )


async def check_pincode(tms, code):
    """Fail closed: an absent or unclear serviceability response is not approval."""
    if not re.fullmatch(r"\d{6}", code or ""):
        return False

    response = await tms.call("GET", f"/v1/pincodes/{code}")
    if not isinstance(response, dict):
        return False

    return response.get("serviceable") is True


async def handle(conversation, text, tms):
    text = (text or "").strip()

    if not text:
        return await say(conversation, "ask", brand=conversation.get("brand", "your"))

    # Record the message category only, never the raw customer message.
    conversation.setdefault("timeline", []).append(("customer", "message"))

    # STOP takes priority over every other state.
    if is_stop(text):
        conversation["status"] = "opted_out"
        conversation["pending"] = None

        try:
            await tms.write(conversation["awb"], "opt-out", {})
        except Exception:
            # Local opt-out remains effective even if TMS is unavailable.
            conversation["timeline"].append(
                ("system", "tms_optout_sync_failed")
            )

        return await say(conversation, "stop")

    # An opted-out customer must never re-enter the conversation flow.
    if conversation.get("status") == "opted_out":
        return []

    # Human takeover is authoritative. Only an operator can release it.
    if conversation.get("status") == "handoff":
        return []

    if conversation.get("status") != "open":
        return []

    # Update language when the customer uses a detectable non-English language.
    if has(text, r"[\u0B80-\u0BFF\u0900-\u097F]") or lang(text) == 1:
        conversation["lang"] = lang(text)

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
            conversation.setdefault("timeline", []).append(("tms", action))
            return await say(conversation, "done")

        # Avoid accidentally replacing a pending action with another one.
        return await say(conversation, "confirm", x="the pending request")

    # Corrected address and pincode.
    pin = re.search(r"(?<!\d)\d{5,6}(?!\d)", text)

    if pin:
        address = (
            parse_address(text)
            if text.count(",") >= 2
            else conversation.get("address")
        )

        if not address or not address.get("line1", "").strip():
            return await say(conversation, "address")

        conversation["address"] = address
        code = pin.group()

        try:
            serviceable = await check_pincode(tms, code)
        except Exception:
            # Do not approve an address when serviceability cannot be checked.
            conversation.setdefault("timeline", []).append(
                ("system", "pincode_check_failed")
            )
            return await say(conversation, "pin")

        if not serviceable:
            return await say(conversation, "pin")

        body = {
            "line1": address["line1"],
            "landmark": address.get("landmark", ""),
            "city": conversation.get("city", ""),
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
        r"online|upi|prepaid|pay online|ऑनलाइन|ஆன்லைன",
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
        r"वापस|வேண்டாம்|ஆர்டர் செய்யவில்லை",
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
                ("morning", r"morning|subah|सुबह|காலை"),
                ("afternoon", r"afternoon|dopahar|दोपहर|மதியம்"),
                ("evening", r"evening|shaam|शाम|மாலை"),
            ]
            if has(text, pattern)
        ),
        None,
    )

    if date_recognized and requested_date is None:
        return await say(conversation, "date")

    if requested_date is not None and slot:
        body = {
            "date": str(requested_date),
            "slot": slot,
            "note": "customer request",
        }

        return await propose(
            conversation,
            "reattempt",
            body,
            f"{body['date']} {slot}",
        )

    # AI is a fallback classifier only. All safety checks and deterministic
    # rules above retain priority; the model cannot execute a TMS action.
    try:
        intent = await classify_intent(text)
    except Exception:
        intent = None

    if intent and intent.get("confidence", 0) >= 0.90:
        kind = intent.get("intent")

        if kind == "payment":
            return await propose(
                conversation,
                "payment-mode",
                {"mode": "prepaid"},
                "online / prepaid payment",
            )

        if kind == "return":
            return await propose(
                conversation,
                "rto",
                {"reason": "customer declined"},
                "return / cancel",
            )

        if kind == "reattempt":
            date_text = intent.get("date_expression") or text
            requested, recognized = parse_requested_date(date_text)
            ai_slot = intent.get("slot")
            selected_slot = (
                ai_slot if ai_slot in ("morning", "afternoon", "evening")
                else slot
            )

            if recognized and requested is None:
                return await say(conversation, "date")

            if requested is not None and selected_slot:
                body = {
                    "date": str(requested),
                    "slot": selected_slot,
                    "note": "customer request",
                }
                return await propose(
                    conversation,
                    "reattempt",
                    body,
                    f"{body['date']} {selected_slot}",
                )

    return await say(
        conversation,
        "ask",
        brand=conversation.get("brand", "your"),
    )


# Opening message per failure reason: English, Hinglish, Hindi, Tamil.
REASON_ASK = {
    "CUSTOMER_NOT_REACHABLE": [
        "We couldn't reach you for your {brand} delivery. Reply with a day and time (morning/afternoon/evening). Reply STOP to opt out.",
        "Aapki {brand} delivery ke liye aapse contact nahi ho paya. Din aur time (subah/dopahar/shaam) likhein. Band karne ke liye STOP.",
        "आपकी {brand} डिलीवरी के लिए आपसे संपर्क नहीं हो पाया। दिन और समय (सुबह/दोपहर/शाम) लिखें। बंद करने के लिए STOP।",
        "உங்கள் {brand} டெலிவரிக்காக உங்களை தொடர்பு கொள்ள முடியவில்லை. நாள் மற்றும் நேரம் (காலை/மதியம்/மாலை) அனுப்பவும். நிறுத்த STOP."],
    "ADDRESS_ISSUE": [
        "We couldn't find the address for your {brand} order. Send house number, street, landmark and 6-digit pincode, separated by commas. Reply STOP to opt out.",
        "Aapke {brand} order ka address nahi mila. House number, street, landmark aur 6-digit pincode comma ke saath bhejein. Band karne ke liye STOP.",
        "आपके {brand} ऑर्डर का पता नहीं मिला। मकान नंबर, गली, लैंडमार्क और 6 अंकों का पिनकोड कॉमा लगाकर भेजें। बंद करने के लिए STOP।",
        "உங்கள் {brand} ஆர்டரின் முகவரி கிடைக்கவில்லை. வீட்டு எண், தெரு, அடையாளம், 6 இலக்க பின்கோடு ஆகியவற்றை காற்புள்ளியுடன் அனுப்பவும். நிறுத்த STOP."],
    "FUTURE_DELIVERY_REQUESTED": [
        "You asked for your {brand} order later. Reply with a day and time (morning/afternoon/evening) within 3 days. Reply STOP to opt out.",
        "Aapne {brand} delivery baad mein maangi thi. 3 din ke andar ka din aur time (subah/dopahar/shaam) likhein. Band karne ke liye STOP.",
        "आपने {brand} डिलीवरी बाद में माँगी थी। 3 दिन के अंदर का दिन और समय लिखें। बंद करने के लिए STOP।",
        "{brand} டெலிவரியை பின்னர் கேட்டீர்கள். 3 நாட்களுக்குள் நாள் மற்றும் நேரம் அனுப்பவும். நிறுத்த STOP."],
    "CUSTOMER_REFUSED": [
        "Your {brand} delivery was marked as refused. If you still want it, reply with a day and time. If not, reply 'return'. Reply STOP to opt out.",
        "Aapki {brand} delivery refused mark hui hai. Chahiye toh din aur time likhein, nahi toh 'return'. Band karne ke liye STOP.",
        "आपकी {brand} डिलीवरी अस्वीकार दर्ज हुई है। चाहिए तो दिन और समय लिखें, नहीं तो 'वापस'। बंद करने के लिए STOP।",
        "உங்கள் {brand} டெலிவரி மறுக்கப்பட்டதாக பதிவாகியுள்ளது. வேண்டுமெனில் நாள் மற்றும் நேரம், இல்லையெனில் 'வேண்டாம்' என அனுப்பவும். நிறுத்த STOP."],
    "COD_NOT_READY": [
        "Cash wasn't ready for your {brand} order. Reply 'pay online', or a day and time when you'll have cash. Reply STOP to opt out.",
        "Aapke {brand} order ke liye cash ready nahi tha. 'online pay' likhein, ya din aur time batayein. Band karne ke liye STOP.",
        "आपके {brand} ऑर्डर के लिए नकद तैयार नहीं था। 'ऑनलाइन' लिखें, या दिन और समय बताएँ। बंद करने के लिए STOP।",
        "உங்கள் {brand} ஆர்டருக்கு பணம் தயாராக இல்லை. 'ஆன்லைன்' அல்லது நாள் மற்றும் நேரம் அனுப்பவும். நிறுத்த STOP."],
}

_say = say

async def say(conversation, key, **kwargs):
    options = REASON_ASK.get(conversation.get("reason_code"))
    if key != "ask" or not options:
        return await _say(conversation, key, **kwargs)
    language = conversation.get("lang", 0)
    language = language if language in range(4) else 0
    conversation.setdefault("timeline", []).append(("agent", key))
    return [{"text": options[language].format(**kwargs)}]
