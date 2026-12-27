"""Input and output guardrails around the language model."""
import re

MAX_INPUT = 600
MAX_REPLY = 350
MAX_AI_CALLS = 20  # per conversation, caps cost and abuse

INJECTION = re.compile(
    r"(ignore|forget|disregard).{0,30}(instruction|prompt|rules)|system prompt|developer mode|"
    r"jailbreak|you are now|act as (a|an|the)\b|(reveal|show|print).{0,30}(prompt|api.?key|password|token)",
    re.I)

_ADDRESS = re.compile(
    r"(?<!\d)\d{5,6}(?!\d)|\b(address|street|road|flat|house|floor|apartment|nagar|cross|main|"
    r"block|sector|lane|layout|colony|landmark|near|pin ?code)\b|पता|गली|सड़क|முகவரி|தெரு|ವಿಳಾಸ|ರಸ್ತೆ|ಮನೆ|ಕ್ರಾಸ್|ಮುಖ್ಯ ರಸ್ತೆ|ವಿಜಯನಗರ|ಬೆಂಗಳೂರು|ಬೆಂಗಳೂರ",
    re.I)

# Replies must never make promises or claim an action happened.
_FORBIDDEN = re.compile(
    r"refund|discount|cash ?back|\bfree\b|compensat|waive|coupon|guarantee|promise|₹|\brs\.?\s*\d|"
    r"https?:|www\.|\d{6,}|updated|scheduled|confirmed|cancell?ed|"
    r"रिफंड|छूट|मुफ़्त|தள்ளுபடி|இலவச|ರಿಫಂಡ್|ರಿಯಾಯಿತಿ|ಉಚಿತ",
    re.I)


def clean(text):
    """Remove control characters and collapse whitespace."""
    text = "".join(c for c in (text or "") if c.isprintable() or c in "\n\u200c\u200d")
    return re.sub(r"[ \t]+", " ", text).strip()


def is_injection(text):
    return bool(INJECTION.search(text))


def looks_like_address(text):
    """Addresses are handled by local rules and never sent to the model."""
    return text.count(",") >= 2 or bool(_ADDRESS.search(text))


def mask_pii(text):
    text = "".join(str(int(c)) if c.isdecimal() else c for c in text)
    text = re.sub(r"[\w.+-]+@[\w.-]+", "[EMAIL_OR_UPI]", text)

    def number(match):
        return "[NUMBER]" if sum(c.isdigit() for c in match.group()) >= 10 else match.group()

    text = re.sub(r"\+?\d[\d ()-]{8,}\d", number, text)
    text = re.sub(r"(?<!\d)\d{5,8}(?!\d)", "[PIN]", text)
    return re.sub(r"(?i)\b(my name is|i am|this is|mera naam)\s+[A-Z]\w+(\s+[A-Z]\w+)?", r"\1 [NAME]", text)


def safe_reply(reply):
    reply = clean(reply)
    if not reply or len(reply) > MAX_REPLY or _FORBIDDEN.search(reply):
        return None
    return reply
