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
SEEN_FILE = "seen_deals.json"

SEARCH_QUERIES = [
    "gaming pc",
    "pc",
]

# eBay blockt GitHub-Actions-IPs per HTML-Scraping mit 403; bei API-Umstellung wieder aktivieren
ENABLE_EBAY = False

LOCATION_SLUG = "marienberg"
LOCATION_ID = "11546"
RADIUS_KM = 200

EXTRA_QUERY_PARAMS = {
    "sortingField": "SORTING_DATE",
    "radius": str(RADIUS_KM),
}

# Aus Sheet: gpu_preise (2)
GPU_PREISE = {
    "rtx 5090": 3200,
    "rtx 5080": 1450,
    "rtx 5070 ti": 1100,
    "rtx 5070": 720,
    "rtx 5060 ti 16gb": 600,
    "rtx 5060 ti 8gb": 430,
    "rtx 5060 ti": 430,  # vorsichtiger Standardwert bei fehlender VRAM-Angabe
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
    # Standard AM5 (Ryzen 7000/9000) -> 140 EUR
    "7500f": 140,
    "7600x": 140,
    "7600": 140,
    "7700x": 140,
    "7700": 140,
    "9600x": 140,
    "9700x": 140,
    # Standard AM4 (Ryzen 5000) -> 80 EUR
    "5500": 80,
    "5600x": 80,
    "5600": 80,
    "5700x": 80,
    "5800x": 80,
    "5900x": 80,
    "5950x": 80,
    # Aeltere CPU (Ryzen 1000-3000 / alte Intel) -> 30 EUR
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
    "rest_pc_basis": 140,  # Pauschale für Gehäuse, Netzteil, SSD, Mainboard bei Komplett-PCs
}

MIN_PROFIT_EUR = 100.0  # Aus Excel: Mindestgewinn 100 €
UNKNOWN_GPU_MAX_PRICE = 2000.0  # PCs ohne GPU im Titel bis hierhin als Bild-Check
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


def build_ebay_search_url(query: str) -> str:
    params = urllib.parse.urlencode(
        {
            "_nkw": query.strip(),
            "_sop": "10",
            "LH_BIN": "1",
        }
    )
    return f"https://www.ebay.de/sch/i.html?{params}"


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
    if "captcha" in lower or "roboter" in lower or "splashui/captcha" in lower or len(html) < 5000:
        print(f"[WARN] Vermutlich Blockade/Captcha oder Leerseite bei {source_name}: {url}", flush=True)
        return None
    return html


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
        r'data-testid="ad-price"[^>]*>(.*?)</(?:p|span|div|strong)',
        r'class="[^"]*aditem-main--middle--price[^"]*"[^>]*>(.*?)</(?:p|span|div|strong)',
        r'class="[^"]*price[^"]*"[^>]*>(.*?)</(?:p|span|div|strong)',
    ]
    for pat in patterns:
        for m in re.finditer(pat, block, flags=re.S | re.I):
            raw = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip()
            val = parse_price_eur(raw)
            if val is not None and val > 0:
                return val

    plain = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", block)).replace("\xa0", " "))
    m_eur = re.search(r"(\d[\d\.,]*)\s*(?:€|EUR\b|Euro\b)", plain, flags=re.I)
    if m_eur:
        val = parse_price_eur(m_eur.group(1))
        if val is not None and val > 0:
            return val

    if debug_first:
        price_snip = re.search(r".{0,120}(?:price|€|euro|vb).{0,120}", plain, flags=re.I)
        print("[PRICE-DEBUG]", price_snip.group(0) if price_snip else plain[:250], flush=True)
    return None


def parse_ka_listings(html: str) -> list[dict]:
    articles = re.findall(
        r'<article\b[^>]*data-adid="(\d+)"[^>]*>(.*?)</article>',
        html,
        flags=re.S | re.I,
    )
    if not articles:
        ad_ids = sorted(set(re.findall(r'data-adid="(\d+)"', html)))
        title_tag = re.search(r"<title[^>]*>(.*?)</title>", html, flags=re.S | re.I)
        title_txt = (
            re.sub(r"\s+", " ", unescape(title_tag.group(1))).strip()
            if title_tag
            else "?"
        )
        print(
            f"[DEBUG] KA HTML-Länge={len(html)}, Title='{title_txt}', "
            f"data-adid Treffer={len(ad_ids)}",
            flush=True,
        )
        return []

    results = []
    for idx, (ad_id, block) in enumerate(articles):
        title_url = extract_title_and_url(block)
        if not title_url:
            continue
        title, url = title_url
        price = extract_price(block, debug_first=(idx == 0))

        img_match = re.search(
            r'(?:data-src|src)="(https://img\.kleinanzeigen\.de/[^"]+)"',
            block,
            flags=re.I,
        )
        image_url = unescape(img_match.group(1)) if img_match else ""

        results.append(
            {
                "source": "KA",
                "id": f"ka-{ad_id}",
                "title": title,
                "price": price,
                "url": url,
                "image_url": image_url,
            }
        )

    if results:
        print("[SAMPLE][KA]", results[0]["title"], "| price=", results[0]["price"], "|", results[0]["url"], flush=True)
    return results


def parse_ebay_listings(html: str) -> list[dict]:
    items = re.findall(
        r'<li\b[^>]*class="[^"]*s-item[^"]*"[^>]*>(.*?)</li>',
        html,
        flags=re.S | re.I,
    )
    results = []
    for block in items:
        link_match = re.search(
            r'<a\b[^>]*class="[^"]*s-item__link[^"]*"[^>]*href="(https://www\.ebay\.de/itm/[^"?]+(?:\?[^"]*)?)"[^>]*>(.*?)</a>',
            block,
            flags=re.S | re.I,
        )
        if not link_match:
            continue
        url = unescape(link_match.group(1).split("?")[0])
        id_match = re.search(r"/itm/(\d+)", url)
        if not id_match:
            continue
        item_id = id_match.group(1)

        title_match = re.search(
            r'class="[^"]*s-item__title[^"]*"[^>]*>(.*?)</(?:span|div|h\d)',
            block,
            flags=re.S | re.I,
        )
        raw_title = title_match.group(1) if title_match else link_match.group(2)
        title = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", raw_title))).strip()
        title = re.sub(r"^Neues Angebot\s*", "", title, flags=re.I).strip()
        if not title or "shop on ebay" in title.lower():
            continue

        price = None
        price_match = re.search(
            r'class="[^"]*s-item__price[^"]*"[^>]*>(.*?)</(?:span|div)',
            block,
            flags=re.S | re.I,
        )
        if price_match:
            raw_price = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", price_match.group(1)))).strip()
            if "bis" not in raw_price.lower():
                price = parse_price_eur(raw_price)

        img_match = re.search(
            r'(?:data-src|src)="(https://i\.ebayimg\.com/[^"]+)"',
            block,
            flags=re.I,
        )
        image_url = unescape(img_match.group(1)) if img_match else ""

        results.append(
            {
                "source": "EBAY",
                "id": f"eb-{item_id}",
                "title": title,
                "price": price,
                "url": url,
                "image_url": image_url,
            }
        )

    if results:
        print("[SAMPLE][EBAY]", results[0]["title"], "| price=", results[0]["price"], "|", results[0]["url"], flush=True)
    return results


def match_price(text: str, table: dict[str, int]) -> tuple[str | None, int]:
    norm = normalize_text(text)
    best_name = None
    best_price = 0
    for name, price in table.items():
        if name in norm and len(name) > len(best_name or ""):
            best_name = name
            best_price = price
    return best_name, best_price


def match_ram(text: str) -> int:
    norm = normalize_text(text)
    checks = [
        (("64gb ddr5", "ddr5 64gb"), RAM_REST_PC["64gb ddr5"]),
        (("32gb ddr5", "ddr5 32gb"), RAM_REST_PC["32gb ddr5"]),
        (("16gb ddr5", "ddr5 16gb"), RAM_REST_PC["16gb ddr5"]),
        (("32gb ddr4", "ddr4 32gb"), RAM_REST_PC["32gb ddr4"]),
        (("16gb ddr4", "ddr4 16gb"), RAM_REST_PC["16gb ddr4"]),
        (("8gb ram", "8gb ddr4", "8gb ddr5", "ddr4 8gb"), RAM_REST_PC["8gb"]),
    ]
    for patterns, value in checks:
        if any(p in norm for p in patterns):
            return value
    return 0


def evaluate_listing(listing: dict) -> dict | None:
    title = listing["title"]
    price = listing.get("price")

    if price is None or price <= 0:
        return None
    if not has_pc_word(title):
        return None

    gpu_name, gpu_val = match_price(title, GPU_PREISE)
    cpu_name, cpu_val = match_price(title, CPU_PREISE)
    ram_val = match_ram(title)

    rest_val = RAM_REST_PC["rest_pc_basis"] if (gpu_val or cpu_val) else 0
    fair_value = gpu_val + cpu_val + ram_val + rest_val

    if fair_value > 0:
        profit = fair_value - price
        if profit >= MIN_PROFIT_EUR:
            savings_pct = round((profit / fair_value) * 100)
            parts = [p for p in (gpu_name, cpu_name) if p]
            return {
                "source": listing.get("source", "KA"),
                "kind": "DEAL",
                "id": listing["id"],
                "title": title,
                "price": price,
                "fair_value": fair_value,
                "profit": profit,
                "savings_pct": savings_pct,
                "parts": ", ".join(parts) if parts else "Hardware",
                "url": listing["url"],
                "image_url": listing.get("image_url", ""),
            }
        return None

    if price <= UNKNOWN_GPU_MAX_PRICE:
        return {
            "source": listing.get("source", "KA"),
            "kind": "BILD-CHECK",
            "id": listing["id"],
            "title": title,
            "price": price,
            "url": listing["url"],
            "image_url": listing.get("image_url", ""),
        }

    return None


def process_listings(
    query: str,
    source_label: str,
    listings: list[dict],
    seen: set[str],
    seen_ids: set[str],
    alerts: list[dict],
) -> None:
    print(f"[INFO] [{source_label}] '{query}': {len(listings)} Treffer geparst.", flush=True)
    stats = {"seen": 0, "no_price": 0, "no_pc": 0, "filtered": 0, "hit": 0}
    for item in listings:
        if item["id"] in seen:
            stats["seen"] += 1
            continue
        deal = evaluate_listing(item)
        if deal:
            stats["hit"] += 1
            if deal["id"] not in seen_ids:
                alerts.append(deal)
                seen_ids.add(deal["id"])
            seen.add(deal["id"])
        else:
            if not item.get("price") or item["price"] <= 0:
                stats["no_price"] += 1
            elif not has_pc_word(item["title"]):
                stats["no_pc"] += 1
            else:
                stats["filtered"] += 1
    print(f"[STATS] [{source_label}] '{query}': {stats}", flush=True)


def main() -> None:
    seen = load_seen()
    alerts = []
    seen_ids = set()
    fetched_any = False

    for query in SEARCH_QUERIES:
        ka_url = build_ka_search_url(query)
        ka_html = fetch_html(ka_url, source_name="KA")
        if not ka_html and LOCATION_ID:
            print(f"[WARN] Ortsfilter-Abruf fehlgeschlagen, Fallback ohne Ort für '{query}'.", flush=True)
            fallback_params = urllib.parse.urlencode({"sortingField": "SORTING_DATE"})
            slug = urllib.parse.quote(query.strip().lower().replace(" ", "-"))
            ka_html = fetch_html(f"https://www.kleinanzeigen.de/s-{slug}/k0?{fallback_params}", source_name="KA")
        if ka_html:
            fetched_any = True
            ka_listings = parse_ka_listings(ka_html)
            process_listings(query, "KA", ka_listings, seen, seen_ids, alerts)

        if ENABLE_EBAY:
            ebay_url = build_ebay_search_url(query)
            ebay_html = fetch_html(ebay_url, source_name="EBAY")
            if ebay_html:
                fetched_any = True
                ebay_listings = parse_ebay_listings(ebay_html)
                process_listings(query, "EBAY", ebay_listings, seen, seen_ids, alerts)

    if not fetched_any:
        print("[INFO] Keine Suchseite abrufbar (vermutlich Cloud-IP geblockt). Kein Abbruch.", flush=True)
        return

    if alerts:
        blocks = ["DEAL-RADAR TREFFER:"]
        for d in alerts[:20]:
            src = d.get("source", "KA")
            if d["kind"] == "DEAL":
                blocks.append(
                    f"[{src}][DEAL +{d['profit']:.0f}€] {d['title']} | {d['price']:.0f} EUR "
                    f"(~{d['fair_value']} EUR, -{d['savings_pct']}%)\n  {d['url']}"
                )
            else:
                img_line = f"\n  Bild: {d['image_url']}" if d["image_url"] else ""
                blocks.append(
                    f"[{src}][BILD-CHECK / GPU offen] {d['title']} | {d['price']:.0f} EUR\n  {d['url']}{img_line}"
                )
        send_telegram("\n\n".join(blocks))
        save_seen(seen)
        print(f"{len(alerts)} Treffer gesendet.", flush=True)
    else:
        print("Keine neuen Deals oder Bild-Checks.", flush=True)


if __name__ == "__main__":
    main()
