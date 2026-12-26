"""Rule-based agent. No LLM, so no customer data leaves the server. Replies are fixed templates."""
import re
from datetime import datetime, timedelta, timezone
IST = timezone(timedelta(hours=5, minutes=30))
def has(t, p): return re.search(p, t, re.I)

M = {  # en, hinglish, hi, ta
"ask": ["Your {brand} delivery failed. Reply with a day and slot (morning/afternoon/evening), a corrected address, 'pay online', or 'return'. Reply STOP to opt out.",
        "Aapki {brand} delivery nahi ho payi. Din aur time (subah/dopahar/shaam), sahi address, 'online pay' ya 'return' likhein. Band karne ke liye STOP.",
        "आपकी {brand} डिलीवरी नहीं हो पाई। दिन और समय, सही पता, 'ऑनलाइन' या 'वापस' लिखें। बंद करने के लिए STOP।",
        "உங்கள் {brand} டெலிவரி தோல்வியடைந்தது. நாள் மற்றும் நேரம், சரியான முகவரி, 'ஆன்லைன்' அல்லது 'வேண்டாம்' என பதிலளிக்கவும். நிறுத்த STOP."],
"confirm": ["Please confirm: {x}. (yes/no)", "Confirm karein: {x}. (haan/nahi)", "कृपया पुष्टि करें: {x} (हाँ/नहीं)", "உறுதிப்படுத்தவும்: {x} (ஆம்/இல்லை)"],
"done": ["Done, it is updated.", "Ho gaya, update kar diya.", "हो गया, अपडेट कर दिया।", "பதிவு செய்யப்பட்டது."],
"pin": ["That pincode is not valid or not served. Please send the 6-digit pincode.", "Yeh pincode sahi nahi hai. 6 digit pincode bhejein.", "यह पिनकोड सही नहीं है। 6 अंकों का पिनकोड भेजें।", "பின்கோடு தவறு. 6 இலக்க பின்கோடை அனுப்பவும்."],
"promise": ["I can't offer refunds or discounts. I can arrange a re-attempt or a return.", "Refund ya discount nahi de sakte. Re-attempt ya return kar sakte hain.", "रिफंड या छूट नहीं दे सकते। दोबारा डिलीवरी या वापसी हो सकती है।", "பணத்திருப்பி அல்லது தள்ளுபடி தர இயலாது. மீண்டும் டெலிவரி அல்லது திருப்பி அனுப்பலாம்."],
"bye": ["Sorry for the trouble. Our team is available if you need help.", "Pareshani ke liye sorry. Zarurat ho toh hamari team se baat karein.", "परेशानी के लिए क्षमा करें। ज़रूरत हो तो हमारी टीम से संपर्क करें।", "சிரமத்திற்கு வருந்துகிறோம். தேவைப்பட்டால் எங்கள் குழுவை தொடர்பு கொள்ளவும்."],
"remind": ["Reminder: your delivery is waiting. Please reply.", "Reminder: aapki delivery ruki hai, reply karein.", "रिमाइंडर: आपकी डिलीवरी रुकी है, कृपया जवाब दें।", "நினைவூட்டல்: உங்கள் டெலிவரி காத்திருக்கிறது, பதிலளிக்கவும்."],
"stop": ["You are opted out. We will not message you again.", "Aapko ab message nahi aayega.", "अब आपको संदेश नहीं भेजा जाएगा।", "இனி செய்தி அனுப்பப்படாது."],
}

def lang(t):
    if has(t, r"[\u0B80-\u0BFF]"): return 3
    if has(t, r"[\u0900-\u097F]"): return 2
    return 1 if has(t, r"\b(hai|haan|nahi|kal|parso|bhai\w*|karo|bhej|kar|tha|mein)\b") else 0

def next_date(offset):
    d = datetime.now(IST).date() + timedelta(days=offset)
    return d + timedelta(days=1) if d.weekday() == 6 else d  # no Sundays

def parse_address(t):
    t = re.sub(r"^.*?(wrong\. it is|galat hai\.|missing tha\.|full address:|गलत है[।.]|தவறு\.)\s*", "", t, flags=re.I)
    line, landmark = [], ""
    for p in [p.strip() for p in t.split(",")]:
        if has(p, r"pin ?code|^pin\b|पिनकोड|பின்கோடு|\b\d{5,6}\b"): continue
        if has(p, r"^near |^landmark |ke paas|के पास|அருகில்"):
            landmark = re.sub(r"^near |^landmark | ke paas| के पास| அருகில்", "", p, flags=re.I)
        else: line.append(p)
    return {"line1": ", ".join(line), "landmark": landmark}

async def say(c, key, **kw):
    text = M[key][c["lang"]].format(**kw)
    c["timeline"].append(("agent", key))
    return [{"text": text}]

async def propose(c, action, body, summary):
    c["pending"] = (action, body)
    return await say(c, "confirm", x=summary)

async def handle(c, text, tms):
    t = text.strip()
    c["timeline"].append(("customer", "message"))  # no raw text in logs
    if c["status"] == "opted_out": return []
    if has(t, r"^stop\W*$|stop (messag|send|bhej)|message mat bhej"):
        await tms.write(c["awb"], "opt-out", {}); c["status"] = "opted_out"
        return await say(c, "stop")
    if c["status"] == "handoff": c["status"] = "open"
    if c["status"] != "open": return []
    if re.sub(r"\W", "", t): c["lang"] = lang(t) if not t.isdigit() else c["lang"]
    if has(t, r"idiot|useless|worst|go to hell|pagal|bekaar|बेकार|பயனற்ற"):
        c["status"] = "closed"; return await say(c, "bye")
    if has(t, r"refund|discount|% off|छूट|रिफंड|தள்ளுபடி|பணத்தை திரும்ப"): return await say(c, "promise")
    pin = re.search(r"(?<!\d)\d{5,6}(?!\d)", t)
    if pin:
        addr = parse_address(t) if t.count(",") >= 2 else c.get("address")
        if addr:
            c["address"] = addr
            code, ok = pin.group(), False
            if len(code) == 6:
                try:
                    r = await tms.call("GET", f"/v1/pincodes/{code}")
                    ok = r.get("serviceable", True)
                except Exception: ok = False
            if not ok:
                c["pending"] = None; return await say(c, "pin")
            body = {**addr, "city": c["city"], "pincode": code}
            return await propose(c, "address", body, ", ".join(v for v in body.values() if v))
    if c["pending"]:
        if has(t, r"^\W*(no\b|nahi\b|नहीं|இல்லை)") and len(t) < 15:
            c["pending"] = None; return await say(c, "ask", brand=c["brand"])
        if has(t, r"^\W*(yes|haan|ha\b|ok|correct|हाँ|हां|ஆம்)") and len(t) < 25:
            action, body = c["pending"]
            await tms.write(c["awb"], action, body)
            c.update(status="resolved", pending=None, outcome=(action, body))
            c["timeline"].append(("tms", action))
            return await say(c, "done")
    if has(t, r"online|upi|prepaid|ऑनलाइन|ஆன்லைன"):
        return await propose(c, "payment-mode", {"mode": "prepaid"}, "online / prepaid")
    if has(t, r"never ordered|order hi nahi|don'?t want|nahi chahiye|cancel|return|wapas|नहीं चाहिए|ऑर्डर नहीं|वापस|வேண்டாம்|ஆர்டர் செய்யவில்லை"):
        return await propose(c, "rto", {"reason": "customer declined"}, "return / cancel")
    off = 2 if has(t, r"day after|parso|परसों|நாளை மறுநாள்") else 1 if has(t, r"tomorrow|\bkal\b|कल|நாளை") else 0 if has(t, r"today|\baaj\b|आज|இன்று") else None
    slot = next((s for s, p in [("morning", r"morning|subah|सुबह|காலை"), ("afternoon", r"afternoon|dopahar|दोपहर|மதியம்"), ("evening", r"evening|shaam|शाम|மாலை")] if has(t, p)), None)
    if off is not None and slot:
        body = {"date": str(next_date(off)), "slot": slot, "note": "customer request"}
        return await propose(c, "reattempt", body, f"{body['date']} {slot}")
    return await say(c, "ask", brand=c["brand"])
