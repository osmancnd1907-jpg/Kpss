import hashlib
import json
import os
import re
from datetime import date, datetime, timedelta
from io import BytesIO
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader

SEEN_FILE = "data/seen_ids.json"
WEB_DATA_FILE = "data.json"
TIMEOUT = 25
DAYS_TO_SCAN = 14
MAX_DETAIL_PAGES = 80
MAX_PDFS = 40

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; KPSSRadar/2.0; +https://github.com/)"
}
SESSION = requests.Session()
SESSION.headers.update(HEADERS)

RECRUITMENT_WORDS = (
    "personel", "memur", "işe alım", "ise alim", "sözleşmeli", "sozlesmeli",
    "kadro", "kadroya", "istihdam", "alım ilan", "alim ilan", "atama",
    "yerleştirme", "yerlestirme", "tercih kılavuzu", "tercih kilavuzu"
)
P94_PATTERN = re.compile(
    r"(?:KPSS\s*[- ]?\s*P\s*[- ]?\s*94|KPSSP94|P94\s*puan\s*türü|P94\s*puan)",
    re.IGNORECASE
)
HIGH_SCHOOL_WORDS = (
    "ortaöğretim", "orta ogretim", "lise ve dengi", "lise mezunu",
    "ortaöğretim mezunu", "ortaogretim mezunu", "ortaöğretim kurum",
    "lise öğrenim", "lise ogrenim"
)
NON_RECRUITMENT_WORDS = (
    "sınav başvurularının alınması", "sinav basvurularinin alinmasi",
    "sınav sonuçları", "sinav sonuclari", "sınav takvimi", "sinav takvimi",
    "tercih sonuçları", "tercih sonuclari"
)

def norm(value):
    value = (value or "").lower()
    value = value.replace("İ", "i").replace("I", "ı")
    return re.sub(r"\s+", " ", value)

def make_id(url, title=""):
    raw = (url or "") + "|" + (title or "")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]

def clean_text(value):
    return re.sub(r"\s+", " ", value or "").strip()

def is_official_url(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "gov.tr" or host.endswith(".gov.tr") or host == "osym.gov.tr" or host.endswith(".osym.gov.tr")

def fetch(url):
    try:
        response = SESSION.get(url, timeout=TIMEOUT)
        response.raise_for_status()
        return response
    except Exception as exc:
        print(f"İndirme hatası: {url} | {exc}")
        return None

def extract_pdf_text(content):
    try:
        reader = PdfReader(BytesIO(content))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as exc:
        print(f"PDF okunamadı: {exc}")
        return ""

def links_from_page(url, html):
    soup = BeautifulSoup(html, "html.parser")
    found = []
    for a in soup.select("a[href]"):
        title = clean_text(a.get_text(" ", strip=True))
        href = urljoin(url, a.get("href", ""))
        if not title or not is_official_url(href):
            continue
        if len(title) > 260:
            title = title[:257] + "..."
        found.append((title, href))
    return found

def recruitment_candidate(title, text=""):
    blob = norm(title + " " + text)
    if not any(word in blob for word in RECRUITMENT_WORDS):
        return False
    if any(word in norm(title) for word in NON_RECRUITMENT_WORDS):
        return False
    return True

def parse_date(text):
    patterns = [
        r"(?:son başvuru|son basvuru|başvuruların son günü|basvurularin son gunu)"
        r"[^0-9]{0,50}(\d{1,2}[./-]\d{1,2}[./-]\d{4})",
        r"(?:başvuru tarihleri|basvuru tarihleri|başvurular|basvurular)"
        r"[^0-9]{0,80}(\d{1,2}[./-]\d{1,2}[./-]\d{4})"
    ]
    for pattern in patterns:
        match = re.search(pattern, text or "", re.IGNORECASE)
        if match:
            return match.group(1).replace("/", ".").replace("-", ".")
    return ""

def parse_deadline(text):
    patterns = [
        r"(?:son başvuru tarihi|son başvuru|son basvuru tarihi|son basvuru)"
        r"[^0-9]{0,60}(\d{1,2})[./-](\d{1,2})[./-](\d{4})"
    ]
    for pattern in patterns:
        match = re.search(pattern, text or "", re.IGNORECASE)
        if match:
            try:
                return date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
            except ValueError:
                pass
    return None

def classify(title, text):
    combined = norm(title + "\n" + text)
    p94_matches = list(P94_PATTERN.finditer(combined))
    has_p94 = bool(p94_matches)
    has_high_school = any(word in combined for word in HIGH_SCHOOL_WORDS)

    # Require recruitment language reasonably close to the P94 passage.
    # This prevents an unrelated P94 mention on another page of the same
    # Resmî Gazete PDF from turning the entire issue into a recruitment ad.
    nearby_recruitment = False
    if has_p94:
        for match in p94_matches:
            start = max(0, match.start() - 1800)
            end = min(len(combined), match.end() + 1800)
            nearby = combined[start:end]
            if any(word in nearby for word in RECRUITMENT_WORDS):
                nearby_recruitment = True
                break

    if has_p94 and nearby_recruitment:
        # Mixed P3/P93/P94 notices are retained because they may contain
        # separate secondary-school positions. Position-level confirmation
        # still needs manual checking in the original notice.
        return "confirmed", "İlan metninde personel alımı bağlamında KPSS P94 ifadesi bulundu."
    if has_p94:
        return "review", "P94 ifadesi bulundu ancak yakınındaki metin personel alımını doğrulamıyor."
    if has_high_school and any(word in combined for word in RECRUITMENT_WORDS):
        return "review", "Ortaöğretim/personel alımı ifadesi var; P94 şartı açıkça doğrulanamadı."
    return None, ""

def make_item(source, title, url, text, published=""):
    status, evidence = classify(title, text)
    if not status:
        return None
    deadline = parse_deadline(text)
    if deadline:
        deadline_text = deadline.strftime("%d.%m.%Y")
        state = "Başvuru süresi dolmuş" if deadline < date.today() else "Başvuru süresi devam ediyor"
    else:
        deadline_text = ""
        state = "Son başvuru tarihi metinden çıkarılamadı"

    snippet = clean_text(text)[:700]
    p94_match = P94_PATTERN.search(text or "")
    if p94_match:
        left = max(0, p94_match.start() - 500)
        right = min(len(text), p94_match.end() + 900)
        snippet = clean_text(text[left:right])
    return {
        "id": make_id(url, title),
        "source": source,
        "domain": urlparse(url).hostname or "",
        "title": clean_text(title)[:260],
        "url": url,
        "date": published or datetime.now().strftime("%d.%m.%Y"),
        "status": status,
        "status_label": "P94 için uygun" if status == "confirmed" else "İncelenmeli",
        "evidence": evidence,
        "deadline": deadline_text,
        "application_status": state,
        "details": snippet,
        "is_new": False
    }

def inspect_page(source, title, url):
    response = fetch(url)
    if not response:
        return None, []
    content_type = response.headers.get("Content-Type", "").lower()
    if "pdf" in content_type or url.lower().endswith(".pdf"):
        text = extract_pdf_text(response.content)
        return make_item(source, title, url, text), []

    response.encoding = response.apparent_encoding or "utf-8"
    soup = BeautifulSoup(response.text, "html.parser")
    page_text = clean_text(soup.get_text(" ", strip=True))
    pdf_links = []
    for a in soup.select("a[href]"):
        href = urljoin(url, a.get("href", ""))
        label = clean_text(a.get_text(" ", strip=True))
        if href.lower().split("?")[0].endswith(".pdf") and is_official_url(href):
            pdf_links.append((label or title, href))
    return make_item(source, title, url, page_text), pdf_links

def scan_osym():
    results = []
    seed_urls = [
        "https://www.osym.gov.tr/Duyurular/Index",
        "https://www.osym.gov.tr/"
    ]
    candidates = []
    for seed in seed_urls:
        response = fetch(seed)
        if not response:
            continue
        response.encoding = response.apparent_encoding or "utf-8"
        for title, url in links_from_page(seed, response.text):
            if recruitment_candidate(title):
                candidates.append(("ÖSYM", title, url))
    return scan_candidates(candidates)

def scan_kariyer_kapisi():
    candidates = []
    seeds = [
        "https://kariyerkapisi.gov.tr/",
        "https://kariyerkapisi.gov.tr/isealim",
        "https://kariyerkapisi.gov.tr/ilanlar",
        "https://isealimkariyerkapisi.cbiko.gov.tr/"
    ]
    for seed in seeds:
        response = fetch(seed)
        if not response:
            continue
        response.encoding = response.apparent_encoding or "utf-8"
        for title, url in links_from_page(seed, response.text):
            if recruitment_candidate(title) or "isealim" in url.lower():
                candidates.append(("Kariyer Kapısı", title, url))
    return scan_candidates(candidates)

def scan_candidates(candidates):
    results = []
    visited = set()
    pdf_count = 0
    for source, title, url in candidates[:MAX_DETAIL_PAGES]:
        if url in visited:
            continue
        visited.add(url)
        item, pdf_links = inspect_page(source, title, url)
        if item:
            results.append(item)
        for pdf_title, pdf_url in pdf_links:
            if pdf_count >= MAX_PDFS:
                break
            pdf_count += 1
            pdf_item, _ = inspect_page(source, pdf_title or title, pdf_url)
            if pdf_item:
                results.append(pdf_item)
    return results

def scan_resmi_gazete():
    candidates = []
    today = date.today()
    for offset in range(DAYS_TO_SCAN):
        day = today - timedelta(days=offset)
        url = f"https://www.resmigazete.gov.tr/eskiler/{day.year}/{day.month:02d}/{day:%Y%m%d}.pdf"
        response = fetch(url)
        if not response or "pdf" not in response.headers.get("Content-Type", "").lower():
            continue
        text = extract_pdf_text(response.content)
        if not text:
            continue
        # A whole daily issue may contain unrelated P94 references. Require both
        # recruitment context and P94 in the same extracted document.
        if not recruitment_candidate("Resmî Gazete personel alım ilanı", text):
            continue
        if not P94_PATTERN.search(text):
            continue
        item = make_item(
            "Resmî Gazete",
            f"Resmî Gazete personel alım ilanı - {day.strftime('%d.%m.%Y')}",
            url,
            text,
            day.strftime("%d.%m.%Y")
        )
        if item:
            item["details"] = "Günlük Resmî Gazete PDF'sinde P94 ve personel alımı ifadeleri bulundu. İlan metnindeki pozisyon şartlarını resmî PDF üzerinden kontrol edin."
            candidates.append(item)
    return candidates

def load_seen():
    try:
        with open(SEEN_FILE, "r", encoding="utf-8") as file:
            return set(json.load(file))
    except Exception:
        return set()

def save_seen(seen):
    os.makedirs(os.path.dirname(SEEN_FILE), exist_ok=True)
    with open(SEEN_FILE, "w", encoding="utf-8") as file:
        json.dump(sorted(seen), file, ensure_ascii=False, indent=2)

def main():
    print("KPSS Radar P94 taraması başladı.")
    found = []
    found.extend(scan_osym())
    found.extend(scan_kariyer_kapisi())
    found.extend(scan_resmi_gazete())

    # Deduplicate by URL and title.
    unique = {}
    for item in found:
        unique[item["id"]] = item

    seen = load_seen()
    items = sorted(
        unique.values(),
        key=lambda x: (x["status"] != "confirmed", x["date"]),
        reverse=False
    )
    for item in items:
        item["is_new"] = item["id"] not in seen
        seen.add(item["id"])

    # Do not merge the old broad 32-record dataset. Each run rebuilds the
    # dashboard from currently discovered P94 candidates.
    payload = {
        "updated_at": datetime.now().strftime("%d.%m.%Y %H:%M"),
        "count": len(items),
        "confirmed_count": sum(x["status"] == "confirmed" for x in items),
        "review_count": sum(x["status"] == "review" for x in items),
        "items": items
    }
    with open(WEB_DATA_FILE, "w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)

    save_seen(seen)
    print(
        f"Bulunan kayıt: {len(items)} | "
        f"P94 doğrulandı: {payload['confirmed_count']} | "
        f"İnceleme gerekli: {payload['review_count']}"
    )
    print("Not: Kaynak sayfaların erişilebilirliği ve ilan eklerinin metin çıkarılabilirliği sonucu etkiler.")

if __name__ == "__main__":
    main()
