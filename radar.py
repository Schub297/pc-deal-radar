import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from html import unescape

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
SEEN_FILE = "seen_deals.json"

SEARCH_QUERIES = [
    "gaming pc",
    "pc",
]

# Optional: URL-Parameter für Region/Sortierung (z. B. neueste zuerst)
EXTRA_QUERY_PARAMS = {
    "sortingField": "SORTING_DATE",
}

# Referenzpreise (Richtwerte in EUR)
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
    "rest_pc_basis": 140,
}

DEAL_FACTOR = 0.75  # Bekannte Hardware: Alarm ab <= 75 % Marktwert
UNKNOWN_GPU_MAX_PRICE = 3000.0  # PCs ohne GPU im Titel bis hierhin als Bild-Check

BLACKLIST = (
    "tisch",
    "stuhl",
    "monitor",
    "bildschirm",
    "kabel",
    "tastatur",
    "maus",
    "leergehäuse",
    "gehäuse",
    "office",
    "thin client",
    "optiplex",
    "thinkcentre",
    "defekt",
    "bastler",
    "gesucht",
    "tausche",
    "laptop",
    "notebook",
    "macbook",
    "imac",
)

PC_HINT_WORDS = ("pc", "gaming", "tower", "rechner", "komplett", "fertig")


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


def build_search_url(query: str) -> str:
    slug = urllib.parse.quote(query.strip().lower().replace(" ", "-"))
    params = urllib.parse.urlencode(EXTRA_QUERY_PARAMS)
    return f"https://www.kleinanzeigen.de/s-{slug}/k0?{params}"


def fetch_html(url: str) -> str | None:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as exc:
        print(f"[WARN] Abruf fehlgeschlagen ({url}): {exc}")
        return None

    lower = html.lower()
    if "captcha" in lower or "roboter" in lower or len(html) < 5000:
        print(f"[WARN] Vermutlich Blockade/Captcha oder Leerseite bei {url}")
        return None
    return html


def parse_price_eur(raw: str) -> float | None:
    cleaned = raw.replace(".", "").replace(",", ".").strip()
    match = re.search(r"(\d+(?:\.\d+)?)", cleaned)
    if not match:
        return None
    return float(match.group(1))


def parse_listings(html: str) -> list[dict]:
    articles = re.findall(
        r'<article\b[^>]*data-adid="(\d+)"[^>]*>(.*?)</article>',
        html,
        flags=re.S | re.I,
    )
    results = []
    for ad_id, block in articles:
        title_match = re.search(
            r'class="[^"]*ellipsis[^"]*"[^>]*href="([^"]+)"[^>]*>([^<]+)<',
            block,
            flags=re.S | re.I,
        )
        if not title_match:
            continue
        href = unescape(title_match.group(1).strip())
        title = re.sub(r"\s+", " ", unescape(title_match.group(2))).strip()
        url = href if href.startswith("http") else f"https://www.kleinanzeigen.de{href}"

        price_match = re.search(
            r'data-testid="ad-price"[^>]*>([^<]+)<|class="[^"]*aditem-main--middle--price-shipping--price[^"]*"[^>]*>([^<]+)<',
            block,
            flags=re.S | re.I,
        )
        raw_price = (price_match.group(1) or price_match.group(2)) if price_match else ""
        price = parse_price_eur(raw_price) if raw_price else None

        img_match = re.search(
            r'(?:data-src|src)="(https://img\.kleinanzeigen\.de/[^"]+)"',
            block,
            flags=re.I,
        )
        image_url = unescape(img_match.group(1)) if img_match else ""

        results.append(
            {
                "id": f"ka-{ad_id}",
                "title": title,
                "price": price,
                "url": url,
                "image_url": image_url,
            }
        )
    return results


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
    lower = title.lower()
    price = listing.get("price")

    if price is None or price <= 0:
        return None
    if any(bad in lower for bad in BLACKLIST):
        return None

    gpu_name, gpu_val = match_price(title, GPU_PREISE)
    cpu_name, cpu_val = match_price(title, CPU_PREISE)

    ram_val = 0
    for key in ("ddr5 32gb", "ddr4 32gb", "ddr4 16gb"):
        if key in lower:
            ram_val = RAM_REST_PC[key]
            break

    is_pc = any(w in lower for w in PC_HINT_WORDS)
    rest_val = RAM_REST_PC["rest_pc_basis"] if (is_pc and (gpu_val or cpu_val)) else 0
    fair_value = gpu_val + cpu_val + ram_val + rest_val

    # Stufe 1: Bekannte Hardware gegen Marktwert prüfen
    if fair_value > 0:
        if price <= fair_value * DEAL_FACTOR:
            savings_pct = round((1 - (price / fair_value)) * 100)
            parts = [p for p in (gpu_name, cpu_name) if p]
            return {
                "kind": "DEAL",
                "id": listing["id"],
                "title": title,
                "price": price,
                "fair_value": fair_value,
                "savings_pct": savings_pct,
                "parts": ", ".join(parts) if parts else "Hardware",
                "url": listing["url"],
                "image_url": listing.get("image_url", ""),
            }
        return None

    # Stufe 2: Unbekannte GPU -> nicht verwerfen, sondern als Bild-Check melden
    if is_pc and price <= UNKNOWN_GPU_MAX_PRICE:
        return {
            "kind": "BILD-CHECK",
            "id": listing["id"],
            "title": title,
            "price": price,
            "url": listing["url"],
            "image_url": listing.get("image_url", ""),
        }

    return None


def main() -> None:
    seen = load_seen()
    alerts = []
    fetched_any = False

    for query in SEARCH_QUERIES:
        url = build_search_url(query)
        html = fetch_html(url)
        if not html:
            continue
        fetched_any = True

        listings = parse_listings(html)
        print(f"[INFO] '{query}': {len(listings)} Treffer geparst.")

        for item in listings:
            if item["id"] in seen:
                continue
            deal = evaluate_listing(item)
            if deal:
                alerts.append(deal)
                seen.add(deal["id"])

    if not fetched_any:
        print("[INFO] Keine Suchseite abrufbar (vermutlich Cloud-IP geblockt). Kein Abbruch.")
        return

    if alerts:
        lines = ["DEAL-RADAR TREFFER:"]
        for d in alerts[:15]:  # Telegram-Spam begrenzen
            if d["kind"] == "DEAL":
                lines.append(
                    f"[DEAL] {d['title']} | {d['price']:.0f} EUR "
                    f"(~{d['fair_value']} EUR, -{d['savings_pct']}%)\n  {d['url']}"
                )
            else:
                img_line = f"\n  Bild: {d['image_url']}" if d["image_url"] else ""
                lines.append(
                    f"[BILD-CHECK / GPU offen] {d['title']} | {d['price']:.0f} EUR\n  {d['url']}{img_line}"
                )
        send_telegram("\n".join(lines))
        save_seen(seen)
        print(f"{len(alerts)} Treffer gesendet.")
    else:
        print("Keine neuen Deals oder Bild-Checks.")


if __name__ == "__main__":
    main()
