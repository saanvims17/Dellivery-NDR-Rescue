"""Send one test WhatsApp and report whether it was really delivered."""
import os
import time

import httpx
from dotenv import load_dotenv

load_dotenv()
names = ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "DEMO_CUSTOMER_PHONE")
missing = [n for n in names if not os.getenv(n, "").strip()]
if missing:
    raise SystemExit("Set in .env: " + ", ".join(missing))

sid, token, phone = (os.environ[n].strip() for n in names)
sender = os.getenv("TWILIO_WHATSAPP_FROM", "+14155238886").strip()
url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages"
r = httpx.post(url + ".json", auth=(sid, token), data={
    "From": f"whatsapp:{sender}", "To": f"whatsapp:{phone}", "Body": "Dellivery test message"})
if r.is_error:
    raise SystemExit(f"Rejected by Twilio: {r.status_code} code {r.json().get('code')}: {r.json().get('message')}")

time.sleep(10)
m = httpx.get(f"{url}/{r.json()['sid']}.json", auth=(sid, token)).json()
print("status:", m.get("status"), "error:", m.get("error_code"))
hints = {63015: "Send 'join <code>' from your phone to the sandbox number.",
         63016: "24-hour window closed: send any message to the sandbox number first."}
print(hints.get(m.get("error_code"), ""))
