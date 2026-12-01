
import json
import os
import hashlib
from datetime import datetime

import requests
from bs4 import BeautifulSoup
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

SEEN_FILE = "data/seen_ids.json"
WEB_DATA_FILE = "data.json"
LEGACY_WEB_DATA_FILE = "docs/data.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    )
}

KEYWORDS = [
    "kpss", "yerleştirme", "tercih", "personel", "memur",
    "alım", "kadro", "kılavuz", "sözleşmeli", "atama", "sınav"
]


def make_id(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def load_seen() -> set:
    if not os.path.exists(SEEN_FILE):
        return set()

    try:
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    except Exception:
        return set()


def save_seen(seen: set):
    os.makedirs(os.path.dirname(SEEN_FILE), exist_ok=True)

    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(list(seen)), f, ensure_ascii=False, indent=2)


def fetch_osym() -> list:
    items = []
    url = "https://www.osym.gov.tr/Duyurular/Index"

    try:
        resp = requests.get(
            url, headers=HEADERS, timeout=25, verify=False
        )
        resp.encoding = "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        for a in soup.select("a[href]"):
            title = " ".join(a.get_text().split())
            href = a.get("href", "")

            if len(title) < 15:
                continue

            if any(k in title.lower() for k in KEYWORDS):
                full_url = (
                    href if href.startswith("http")
                    else f"https://www.osym.gov.tr{href}"
                )

                if "osym.gov.tr" not in full_url:
                    continue

                items.append({
                    "id": make_id("osym_" + title + full_url),
                    "source": "ÖSYM",
                    "domain": "osym.gov.tr",
                    "title": title,
                    "url": full_url,
                    "date": datetime.now().strftime("%d.%m.%Y")
                })

    except Exception as e:
        print(f"ÖSYM tarama hatası: {e}")

    return items[:30]


def fetch_kariyer_kapisi() -> list:
    items = []
    url = "https://kariyerkapisi.gov.tr/isealim"

    try:
        resp = requests.get(
            url, headers=HEADERS, timeout=25, verify=False
        )
        resp.encoding = "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        for el in soup.find_all(["h3", "h4", "h5", "a", "div"]):
            text = " ".join(el.get_text().split())

            if (
                20 < len(text) < 200
                and any(k in text.lower() for k in [
                    "alım", "personel", "memur",
                    "ilan", "uzman", "sözleşmeli"
                ])
            ):
                items.append({
                    "id": make_id("kk_" + text),
                    "source": "Kariyer Kapısı",
                    "domain": "kariyerkapisi.gov.tr",
                    "title": text,
                    "url": url,
                    "date": datetime.now().strftime("%d.%m.%Y")
                })

    except Exception as e:
        print(f"Kariyer Kapısı tarama hatası: {e}")

    unique = {x["id"]: x for x in items}
    return list(unique.values())[:30]


def fetch_resmi_gazete() -> list:
    items = []
    url = "https://www.resmigazete.gov.tr"

    try:
        resp = requests.get(
            url, headers=HEADERS, timeout=25, verify=False
        )
        resp.encoding = "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        for a in soup.select("a[href]"):
            title = " ".join(a.get_text().split())
            href = a.get("href", "")

            if len(title) < 15:
                continue

            if any(k in title.lower() for k in [
                "personel", "memur", "kadro",
                "alım", "atama", "sınav", "uzman"
            ]):
                full_url = (
                    href if href.startswith("http")
                    else f"https://www.resmigazete.gov.tr/{href.lstrip('/')}"
                )

                if "resmigazete.gov.tr" not in full_url:
                    continue

                items.append({
                    "id": make_id("rg_" + title + full_url),
                    "source": "Resmî Gazete",
                    "domain": "resmigazete.gov.tr",
                    "title": title,
                    "url": full_url,
                    "date": datetime.now().strftime("%d.%m.%Y")
                })

    except Exception as e:
        print(f"Resmî Gazete tarama hatası: {e}")

    unique = {x["id"]: x for x in items}
    return list(unique.values())[:25]


def load_existing_items() -> list:
    # Önce yeni konumu, sonra eski konumu kontrol et.
    for path in [WEB_DATA_FILE, LEGACY_WEB_DATA_FILE]:
        if not os.path.exists(path):
            continue

        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)

            items = data.get("items", [])

            if items:
                print(f"Mevcut kayıtlar yüklendi: {path}")
                return items

        except Exception as e:
            print(f"Veri dosyası okunamadı ({path}): {e}")

    return []


def update_web_dashboard(all_items: list):
    payload = {
        "updated_at": datetime.now().strftime("%d.%m.%Y %H:%M"),
        "count": len(all_items),
        "items": all_items[:120]
    }

    with open(WEB_DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def main():
    seen = load_seen()
    existing_items = load_existing_items()

    fetched = (
        fetch_osym()
        + fetch_kariyer_kapisi()
        + fetch_resmi_gazete()
    )

    new_items = []

    for item in fetched:
        if item["id"] not in seen:
            item["is_new"] = True
            new_items.append(item)
            seen.add(item["id"])

    for old in existing_items:
        old["is_new"] = False

    new_ids = {item["id"] for item in new_items}

    merged = new_items + [
        item for item in existing_items
        if item["id"] not in new_ids
    ]

    if fetched:
        save_seen(seen)

    update_web_dashboard(merged)

    print(
        f"Taranan: {len(fetched)} | "
        f"Yeni resmî kayıt: {len(new_items)} | "
        f"Toplam gösterilecek kayıt: {len(merged)}"
    )


if __name__ == "__main__":
    main()
