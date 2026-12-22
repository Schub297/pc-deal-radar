import os
import urllib.parse
import urllib.request

token = os.environ["TELEGRAM_TOKEN"]
chat_id = os.environ["TELEGRAM_CHAT_ID"]

nachricht = "Hallo aus der Cloud! Dein PC Deal Radar läuft auf GitHub Actions."
url = (
    f"https://api.telegram.org/bot{token}/sendMessage"
    f"?chat_id={chat_id}&text={urllib.parse.quote(nachricht)}"
)

urllib.request.urlopen(url)
print("Test-Nachricht erfolgreich gesendet!")
