import json
import os
import re
import urllib.parse
import urllib.request

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
SEEN_FILE = "seen_deals.json"

# Referenzpreise (Richtwerte in EUR) – jederzeit an deine Excel-Tabelle anpassen
GPU_PREISE = {
    "rtx 4090": 1450,
    "rtx 4080": 820,
    "rtx 4070 ti super": 650,
    "rtx 4070": 430,
    "rtx 3080": 360,
    "rx 7900 xtx": 740,
    "rx 7800 xt": 390,
}

CPU_PREISE = {
    "ryzen 7 7800x3d": 300,
    "ryzen 7 5800x3d": 220,
    "ryzen 5 7600": 150,
    "i7-14700k": 310,
    "i5-13600k": 190,
}

RAM_REST_PC = {
    "ddr5 32gb": 85,
    "ddr4 32gb": 50,
    "ddr4 16gb": 25,
    "rest_pc_basis": 140,  # Gehäuse, Netzteil, SSD, Mainboard-Pauschale bei Komplett-PCs
}

DEAL_FACTOR = 0.75  # Alarm ab <= 75 % des geschätzten Marktwerts (mind. 25 % Rabatt)


def send_telegram(text: str) -> None:
    url = (
        f"https://api.telegram.org/bot{TOKEN}/sendMessage"
        f"?chat_id={CHAT_ID}&text={urllib.parse.quote(text)}"
    )
    with urllib.request.urlopen(url, timeout=20) as resp:
        resp.read()


def load_seen() -> set[str]:
    if not os.path.exists(SEEN_FILE):
        return set()
    with open(SEEN_FILE, "r", encoding="utf-8") as f:
        return set(json.load(f))


def save_seen(seen: set[str]) -> None:
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f, indent=2)


def match_price(text: str, table: dict[str, int]) -> tuple[str | None, int]:
    lower = text.lower()
    best_name = None
    best_price = 0
    for name, price in table.items():
        if name in lower and len(name) > len(best_name or ""):
            best_name = name
            best_price = price
    return best_name, best_price


def evaluate_listing(listing: dict) -> dict | None:
    title = listing["title"]
    price = float(listing["price"])

    gpu_name, gpu_val = match_price(title, GPU_PREISE)
    cpu_name, cpu_val = match_price(title, CPU_PREISE)

    ram_val = 0
    lower = title.lower()
    for key in ("ddr5 32gb", "ddr4 32gb", "ddr4 16gb"):
        if key in lower:
            ram_val = RAM_REST_PC[key]
            break

    is_complete_pc = any(w in lower for w in ("komplett", "gaming pc", "fertig pc", "tower"))
    rest_val = RAM_REST_PC["rest_pc_basis"] if (is_complete_pc and (gpu_val or cpu_val)) else 0

    fair_value = gpu_val + cpu_val + ram_val + rest_val
    if fair_value <= 0:
        return None

    target_price = fair_value * DEAL_FACTOR
    if price <= target_price:
        savings_pct = round((1 - (price / fair_value)) * 100)
        parts = [p for p in (gpu_name, cpu_name) if p]
        return {
            "id": listing["id"],
            "title": title,
            "price": price,
            "fair_value": fair_value,
            "savings_pct": savings_pct,
            "parts": ", ".join(parts) if parts else "Hardware",
            "url": listing.get("url", ""),
        }
    return None


def main() -> None:
    # Platzhalter-Liste zum Testen – im nächsten Schritt durch den Kleinanzeigen-Abruf ersetzen
    sample_listings = [
        {
            "id": "test-1",
            "title": "Gaming PC RTX 4070 Ryzen 7 7800X3D DDR5 32GB",
            "price": 620,
            "url": "https://www.kleinanzeigen.de/",
        },
        {
            "id": "test-2",
            "title": "RTX 3080 OC 10GB",
            "price": 350,
            "url": "https://www.kleinanzeigen.de/",
        },
    ]

    seen = load_seen()
    alerts = []

    for item in sample_listings:
        deal = evaluate_listing(item)
        if deal and deal["id"] not in seen:
            alerts.append(deal)
            seen.add(deal["id"])

    if alerts:
        lines = ["DEAL-ALARM (Preislogik aktiv):"]
        for d in alerts:
            lines.append(
                f"- {d['title']} | {d['price']:.0f} EUR "
                f"(Marktwert ~{d['fair_value']} EUR, -{d['savings_pct']}%)\n  {d['url']}"
            )
        send_telegram("\n".join(lines))
        save_seen(seen)
        print(f"{len(alerts)} Deal(s) gesendet.")
    else:
        print("Keine neuen Deals unter Schwellenwert.")


if __name__ == "__main__":
    main()
