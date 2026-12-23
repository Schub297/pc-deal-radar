import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from html import unescape

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
EBAY_CLIENT_ID = os.environ.get("EBAY_CLIENT_ID", "").strip()
EBAY_CLIENT_SECRET = os.environ.get("EBAY_CLIENT_SECRET", "").strip()
SEEN_FILE = "seen_deals.json"

SEARCH_QUERIES = [
    "gaming pc",
    "pc",
]

ENABLE_EBAY = True

LOCATION_SLUG = "marienberg"
LOCATION_ID = "11546"
RADIUS_KM = 200

EXTRA_QUERY_PARAMS = {
    "sortingField": "SORTING_DATE",
    "radius": str(RADIUS_KM),
}

# Mindestpreis fuer Inserate (alles darunter wird ignoriert)
MIN_PRICE_EUR = 100.0

# Aus Sheet: gpu_preise (2)
GPU_PREISE = {
    "rtx 5090": 3200,
    "rtx 5080": 1450,
    "rtx 5070 ti": 1100,
    "rtx 5070": 720,
    "rtx 5060 ti 16gb": 600,
    "rtx 5060 ti 8gb": 430,
    "rtx 5060 ti": 430,
    "rtx 5060": 390,
    "rtx 5050": 280,
    "rtx 4070 super": 460,
    "rtx 4070": 420,
    "rtx 4060 ti": 300,
    "rtx 4060": 230,
    "rtx 3080": 320,
    "rtx 3070 ti": 260,
    "rtx 3070": 240,
    "rtx 3060 ti": 200,
    "rtx 3060 12gb": 170,
    "rtx 3060": 170,
    "rtx 2080 ti": 230,
    "rtx 2080 super": 180,
    "rtx 2080": 160,
    "rtx 2070 super": 150,
    "rtx 2070": 130,
    "rtx 2060 super": 120,
    "rtx 2060": 95,
    "rx 7900 xt": 550,
    "rx 7900 gre": 460,
    "rx 7800 xt": 380,
    "rx 7700 xt": 310,
    "rx 7600 xt": 230,
    "rx 7600": 190,
    "rx 6950 xt": 360,
    "rx 6900 xt": 330,
    "rx 6800 xt": 290,
    "rx 6800": 260,
    "rx 6750 xt": 230,
    "rx 6700 xt": 210,
    "rx 6650 xt": 160,
    "rx 6600 xt": 150,
    "rx 6600": 130,
}

# Aus Sheet: ryzen
CPU_PREISE = {
    "ryzen 7 9800x3d": 300,
    "9800x3d": 300,
    "ryzen 9 9950x3d": 500,
    "9950x3d": 500,
    "ryzen 9 9900x3d": 350,
    "9900x3d": 350,
    "ryzen 7 7800x3d": 220,
    "7800x3d": 220,
    "ryzen 9 7950x3d": 290,
    "7950x3d": 290,
    "ryzen 9 7900x3d": 300,
    "7900x3d": 300,
    "ryzen 7 5800x3d": 270,
    "5800x3d": 270,
    "ryzen 7 5700x3d": 270,
    "5700x3d": 270,
    "7500f": 140,
    "7600x": 140,
    "7600": 140,
    "7700x": 140,
    "7700": 140,
    "9600x": 140,
    "9700x": 140,
    "5500": 80,
    "5600x": 80,
    "5600": 80,
    "5700x": 80,
    "5800x": 80,
    "5900x": 80,
    "5950x": 80,
    "2600": 30,
    "3600": 30,
    "3700x": 30,
    "i5-9400": 30,
    "i5 9400": 30,
}

# Aus Sheet: ram
RAM_REST_PC = {
    "64gb ddr5": 750,
    "32gb ddr5": 380,
    "16gb ddr5": 170,
    "32gb ddr4": 150,
    "16gb ddr4": 70,
    "8gb": -50,
    "rest_pc_basis": 140,
}

MIN_PROFIT_EUR = 100.0
UNKNOWN_GPU_MAX_PRICE = 2000.0
MAX_TELEGRAM_CHARS = 3000


def _post_telegram_chunk(text: str, retries: int = 3) -> None:
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    payload = urllib.parse.urlencode(
        {
            "chat_id": CHAT_ID,
            "text": text,
            "disable_web_page_preview": "true",
        }
    ).encode("utf-8")
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Connection": "close",
    }

    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                resp.read()
            return
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="ignore")
            print(f"[ERROR] Telegram API {exc.code}: {body}", flush=True)
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 * attempt)
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionResetError, OSError) as exc:
            print(f"[WARN] Telegram-Versuch {attempt}/{retries} fehlgeschlagen: {exc}", flush=True)
            if attempt < retries:
                time.sleep(2 * attempt)
                continue
            raise


def send_telegram(text: str) -> None:
    chunks = []
    current = ""
    for block in text.split("\n\n"):
        candidate = f"{current}\n\n{block}" if current else block
        if len(candidate) <= MAX_TELEGRAM_CHARS:
            current = candidate
        else:
            if current:
                chunks.append(current)
            if len(block) > MAX_TELEGRAM_CHARS:
                for i in range(0, len(block), MAX_TELEGRAM_CHARS):
                    chunks.append(block[i : i + MAX_TELEGRAM_CHARS])
                current = ""
            else:
                current = block
    if current:
        chunks.append(current)

    for idx, chunk in enumerate(chunks):
        if idx > 0:
            time.sleep(0.5)
        _post_telegram_chunk(chunk)


def load_seen() -> set[str]:
    if not os.path.exists(SEEN_FILE):
        return set()
    with open(SEEN_FILE, "r", encoding="utf-8") as f:
        return set(json.load(f))


def save_seen(seen: set[str]) -> None:
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f, indent=2)


def normalize_text(text: str) -> str:
    lower = text.lower()
    lower = re.sub(r"(\d+)\s*gb", r"\1gb", lower)
    lower = re.sub(r"[()/,]", " ", lower)
    lower = re.sub(r"\s+", " ", lower).strip()
    return lower


def has_pc_word(text: str) -> bool:
    return re.search(r"\bpc\b", text.lower()) is not None


def build_ka_search_url(query: str) -> str:
    slug = urllib.parse.quote(query.strip().lower().replace(" ", "-"))
    params = urllib.parse.urlencode(EXTRA_QUERY_PARAMS)
    if LOCATION_ID:
        loc_prefix = f"{urllib.parse.quote(LOCATION_SLUG)}/" if LOCATION_SLUG else ""
        return f"https://www.kleinanzeigen.de/s-{loc_prefix}{slug}/k0l{LOCATION_ID}?{params}"
    return f"https://www.kleinanzeigen.de/s-{slug}/k0?{params}"


def fetch_html(url: str, source_name: str = "HTML") -> str | None:
    print(f"[URL] {url}", flush=True)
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
        print(f"[WARN] {source_name}-Abruf fehlgeschlagen ({url}): {exc}", flush=True)
        return None

    lower = html.lower()
    if "captcha" in lower or "roboter" in lower or len(html) < 5000:
        print(f"[WARN] Vermutlich Blockade/Captcha oder Leerseite bei {source_name}: {url}", flush=True)
        return None
    return html


def get_ebay_app_token() -> str | None:
    if not EBAY_CLIENT_ID or not EBAY_CLIENT_SECRET:
        print("[WARN] EBAY_CLIENT_ID/EBAY_CLIENT_SECRET fehlen – eBay API wird uebersprungen.", flush=True)
        return None

    basic = base64.b64encode(f"{EBAY_CLIENT_ID}:{EBAY_CLIENT_SECRET}".encode("utf-8")).decode("ascii")
    payload = urllib.parse.urlencode(
        {
            "grant_type": "client_credentials",
            "scope": "https://api.ebay.com/oauth/api_scope",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://api.ebay.com/identity/v1/oauth2/token",
        data=payload,
        headers={
            "Authorization": f"Basic {basic}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("access_token")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"[WARN] eBay OAuth-Token fehlgeschlagen: {exc}", flush=True)
        return None


def fetch_ebay_api_listings(query: str, token: str) -> list[dict]:
    params = urllib.parse.urlencode(
        {
            "q": query,
            "sort": "newlyListed",
            "limit": "30",
            "filter": "buyingOptions:{FIXED_PRICE|BEST_OFFER}",
        }
    )
    url = f"https://api.ebay.com/buy/browse/v1/item_summary/search?{params}"
    print(f"[API] {url}", flush=True)
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "X-EBAY-C-MARKETPLACE-ID": "EBAY_DE",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"[WARN] eBay Browse API fehlgeschlagen ({query}): {exc}", flush=True)
        return []

    listings = []
    for item in data.get("itemSummaries", []):
        title = (item.get("title") or "").strip()
        price_obj = item.get("price") or {}
        currency = price_obj.get("currency", "")
        if currency and currency != "EUR":
            continue
        try:
            price = float(price_obj["value"])
        except (KeyError, TypeError, ValueError):
            price = None

        raw_id = item.get("legacyItemId") or item.get("itemId") or ""
        if not title or not raw_id:
            continue

        image_url = (item.get("image") or {}).get("imageUrl") or ""
        listings.append(
            {
                "source": "EBAY",
                "id": f"eb-{raw_id}",
                "title": title,
                "price": price,
                "url": item.get("itemWebUrl", ""),
                "image_url": image_url,
            }
        )

    if listings:
        print("[SAMPLE][EBAY]", listings[0]["title"], "| price=", listings[0]["price"], "|", listings[0]["url"], flush=True)
    return listings


def parse_price_eur(raw: str) -> float | None:
    cleaned = raw.replace("\xa0", " ").replace(".", "").replace(",", ".").strip()
    match = re.search(r"(\d+(?:\.\d+)?)", cleaned)
    if not match:
        return None
    return float(match.group(1))


def extract_title_and_url(block: str) -> tuple[str, str] | None:
    patterns = [
        r'<a\b[^>]*data-testid="ad-title"[^>]*href="(/s-anzeige/[^"]+)"[^>]*>(.*?)</a>',
        r'<a\b[^>]*class="[^"]*ellipsis[^"]*"[^>]*href="(/s-anzeige/[^"]+)"[^>]*>(.*?)</a>',
        r'<a\b[^>]*href="(/s-anzeige/[^"]+)"[^>]*class="[^"]*ellipsis[^"]*"[^>]*>(.*?)</a>',
    ]
    for pat in patterns:
        m = re.search(pat, block, flags=re.S | re.I)
        if m:
            href = unescape(m.group(1).strip())
            raw_title = re.sub(r"<[^>]+>", " ", m.group(2))
            title = re.sub(r"\s+", " ", unescape(raw_title)).strip()
            if title and not title.isdigit():
                url = href if href.startswith("http") else f"https://www.kleinanzeigen.de{href}"
                return title, url

    candidates = []
    for href, inner in re.findall(
        r'<a\b[^>]*href="(/s-anzeige/[^"]+)"[^>]*>(.*?)</a>',
        block,
        flags=re.S | re.I,
    ):
        text = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", inner))).strip()
        if len(text) >= 4 and not text.isdigit():
            candidates.append((len(text), href, text))
    if not candidates:
        return None
    _, href, title = max(candidates, key=lambda x: x[0])
    url = href if href.startswith("http") else f"https://www.kleinanzeigen.de{href}"
    return title, url


def extract_price(block: str, debug_first: bool = False) -> float | None:
    patterns = [
        r'data-testid="ad-price"[^>
