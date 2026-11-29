import os
import json
import re
import wave
import struct
import random
import base64
import urllib.parse
import subprocess
from io import BytesIO
import requests
import feedparser
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton

# Cek ketersediaan rembg untuk Format 2 (Krincing) & Format 5 (Dukono)
try:
    from rembg import remove as rembg_remove
    HAS_REMBG = True
except Exception:
    HAS_REMBG = False

# ==========================================
# 1. KONFIGURASI API & SECRETS
# ==========================================
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
GH_TOKEN = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

if not all([TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID]):
    raise ValueError("TELEGRAM_BOT_TOKEN dan TELEGRAM_CHAT_ID wajib diisi!")

bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)

COVER_STYLES = {
    "1": "1. Gamkonora (Rata Kiri + Foto Kotak Rounded)",
    "2": "2. Krincing (Rata Kiri + Potret Cutout Oval)",
    "3": "3. Gula Merah (Rata Tengah + Highlight Subjudul)",
    "4": "4. Sungai Qolbu (Tanpa Keyword + Tenda Baris 1)",
    "5": "5. Tragedi Dukono (Tanpa Keyword + Tenda Baris 2)"
}

class CustomArticle(dict):
    """Objek artikel kompatibel dengan feedparser untuk teks berita input manual"""
    def __init__(self, title, summary, link=""):
        super().__init__(title=title, summary=summary, link=link)
        self.title = title
        self.summary = summary
        self.link = link

state = {
    "articles": [],
    "current_idx": 0,
    "article": None,
    "full_article_text": "",
    "converter_data": None,
    "selected_title": "",
    "bold_phrase": "",
    "cta_choice": "otomatis",
    "cover_style": "1",
    "cover_source_img": "source_img.jpg",
    "bg_illustration_img": "bg_illus.jpg",
    "final_cover_img": "final_cover.png",
    "has_cover_photo": False,
    "cover_photo_status": "",
    "waiting_for_custom_news": False,
    "waiting_for_cover_upload": False,
    "waiting_for_video_upload": False,
    "waiting_for_audio_upload": False,
    "waiting_for_custom_title": False,
    "waiting_for_custom_bold": False,
    "uploaded_video_path": "user_video.mp4",
    "video_mode": "pan_image",
    "approved_bgm_path": None,
    "last_mp4_path": "final_campersmagz_reel.mp4",
    "last_add_bgm": True,
    "in_last_touch": False,
    "title_changed_in_lt": False,
    "music_gen_count": 0,
    "used_audio_urls": [],
    "custom_source_text": "",
    "custom_cover_source": "",
    "is_ai_art": False
}

def reset_waiting_flags():
    state["waiting_for_custom_news"] = False
    state["waiting_for_cover_upload"] = False
    state["waiting_for_video_upload"] = False
    state["waiting_for_audio_upload"] = False
    state["waiting_for_custom_title"] = False
    state["waiting_for_custom_bold"] = False

def clear_temp_media():
    """Hapus gambar sisa berita sebelumnya agar tidak tertukar saat gagal scrape."""
    for p in [state["cover_source_img"], state["bg_illustration_img"], state["final_cover_img"]]:
        if os.path.exists(p):
            try:
                os.remove(p)
            except Exception:
                pass
    state["has_cover_photo"] = False
    state["cover_photo_status"] = ""
    state["is_ai_art"] = False
    state["custom_cover_source"] = ""
    state["approved_bgm_path"] = None

def safe_send_message(chat_id, text, reply_markup=None, parse_mode="Markdown"):
    try:
        return bot.send_message(chat_id, text, parse_mode=parse_mode, reply_markup=reply_markup)
    except Exception:
        clean_text = text.replace("*", "").replace("`", "").replace("_", "")
        return bot.send_message(chat_id, clean_text, reply_markup=reply_markup)

# ==========================================
# 2. SISTEM FONT NUNITO TERVERIFIKASI
# ==========================================
def to_unicode_bold(text: str) -> str:
    bold_map = {
        'A':'𝐀','B':'𝐁','C':'𝐂','D':'𝐃','E':'𝐄','F':'𝐅','G':'𝐆','H':'𝐇','I':'𝐈','J':'𝐉','K':'𝐊','L':'𝐋','M':'𝐌',
        'N':'𝐍','O':'𝐎','P':'𝐏','Q':'𝐐','R':'𝐑','S':'𝐒','T':'𝐓','U':'𝐔','V':'𝐕','W':'𝐖','X':'𝐗','Y':'𝐘','Z':'𝐙',
        'a':'𝐚','b':'𝐛','c':'𝐜','d':'𝐝','e':'𝐞','f':'𝐟','g':'𝐠','h':'𝐡','i':'𝐢','j':'𝐣','k':'𝐤','l':'𝐥','m':'𝐦',
        'n':'𝐧','o':'𝐨','p':'𝐩','q':'𝐪','r':'𝐫','s':'𝐬','t':'𝐭','u':'𝐮','v':'𝐯','w':'𝐰','x':'𝐱','y':'𝐲','z':'𝐳',
        '0':'𝟎','1':'𝟏','2':'𝟐','3':'𝟑','4':'𝟒','5':'𝟓','6':'𝟔','7':'𝟕','8':'𝟖','9':'𝟗'
    }
    return ''.join(bold_map.get(char, char) for char in text)

def clean_mountain_name(name):
    if not name:
        return "Info Gunung"
    cleaned = re.sub(r"^(?:gunung|gn\.|g\.|bukit)\s+", "", name, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"\b(?:gunung|gn\.|g\.)\s+", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"\s*-\s*", "-", cleaned)
    return cleaned.title() if cleaned else name

def is_valid_ttf(filepath):
    if not os.path.exists(filepath) or os.path.getsize(filepath) < 15000:
        return False
    try:
        ImageFont.truetype(filepath, 20)
        return True
    except Exception:
        return False

def ensure_custom_fonts():
    google_css_fonts = [
        ("Nunito-Regular.ttf", "https://fonts.googleapis.com/css2?family=Nunito:wght@400"),
        ("Nunito-SemiBold.ttf", "https://fonts.googleapis.com/css2?family=Nunito:wght@600"),
        ("Nunito-Bold.ttf", "https://fonts.googleapis.com/css2?family=Nunito:wght@700"),
        ("Roboto-Regular.ttf", "https://fonts.googleapis.com/css2?family=Roboto:wght@400"),
        ("Montserrat-Bold.ttf", "https://fonts.googleapis.com/css2?family=Montserrat:wght@700")
    ]
    for target_file, css_url in google_css_fonts:
        if not is_valid_ttf(target_file):
            try:
                r_css = requests.get(css_url, headers={"User-Agent": "Mozilla/4.0"}, timeout=10)
                if r_css.status_code == 200:
                    m = re.search(r'url\((https://fonts\.gstatic\.com/[^)]+\.ttf)\)', r_css.text)
                    if m:
                        ttf_url = m.group(1)
                        r_ttf = requests.get(ttf_url, timeout=15)
                        if r_ttf.status_code == 200:
                            with open(target_file, "wb") as f:
                                f.write(r_ttf.content)
            except Exception as e:
                print(f"Info Font {target_file}: {e}")

    backup_urls = {
        "Nunito-Bold.ttf": "https://cdn.jsdelivr.net/fontsource/fonts/nunito@latest/latin-700-normal.ttf",
        "Nunito-SemiBold.ttf": "https://cdn.jsdelivr.net/fontsource/fonts/nunito@latest/latin-600-normal.ttf",
        "Nunito-Regular.ttf": "https://cdn.jsdelivr.net/fontsource/fonts/nunito@latest/latin-400-normal.ttf",
        "Roboto-Regular.ttf": "https://cdn.jsdelivr.net/fontsource/fonts/roboto@latest/latin-400-normal.ttf",
        "Montserrat-Bold.ttf": "https://cdn.jsdelivr.net/fontsource/fonts/montserrat@latest/latin-700-normal.ttf"
    }
    for filename, url in backup_urls.items():
        if not is_valid_ttf(filename):
            try:
                r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
                if r.status_code == 200:
                    with open(filename, "wb") as f:
                        f.write(r.content)
            except Exception:
                pass

ensure_custom_fonts()

def get_nunito_font(size, weight="bold"):
    if weight == "bold":
        candidates = ["Nunito-Bold.ttf"]
    elif weight == "semibold":
        candidates = ["Nunito-SemiBold.ttf", "Nunito-Bold.ttf"]
    else:
        candidates = ["Nunito-Regular.ttf"]

    for c in candidates:
        if is_valid_ttf(c):
            return ImageFont.truetype(c, int(size))

    for root, _, files in os.walk("/usr/share/fonts"):
        for f in files:
            if "nunito" in f.lower() and f.lower().endswith((".ttf", ".otf")):
                if weight in ["bold", "semibold"] and "bold" in f.lower():
                    return ImageFont.truetype(os.path.join(root, f), int(size))
                elif weight == "regular" and "regular" in f.lower():
                    return ImageFont.truetype(os.path.join(root, f), int(size))

    ensure_custom_fonts()
    for c in candidates:
        if is_valid_ttf(c):
            return ImageFont.truetype(c, int(size))

    return ImageFont.load_default()

def get_video_title_font(size=42):
    candidates = ["Classic2.ttf", "Classic 2.ttf", "classic2.ttf", "Montserrat-Bold.ttf", "Nunito-Bold.ttf"]
    for cand in candidates:
        if is_valid_ttf(cand):
            return ImageFont.truetype(cand, int(size))
    return get_nunito_font(size, weight="bold")

def get_video_system_font(size=16):
    candidates = ["System.ttf", "system.ttf", "Roboto-Regular.ttf", "Nunito-Regular.ttf"]
    for cand in candidates:
        if is_valid_ttf(cand):
            return ImageFont.truetype(cand, int(size))
    return get_nunito_font(size, weight="regular")

def find_asset_file(exact_names, fallback_keywords):
    for name in exact_names:
        if os.path.exists(name):
            return name
    for f in os.listdir("."):
        if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            f_clean = f.lower().replace("_", " ").replace("-", " ")
            for kw in fallback_keywords:
                if kw.lower() in f_clean:
                    return f
    return None

# ==========================================
# 3. SCRAPER ARTIKEL PENUH & GAMBAR BERITA
# ==========================================
def fetch_articles():
    q = "berita+pendakian+gunung&hl=id&gl=ID&ceid=ID:id"
    rss_url = f"https://news.google.com/rss/search?q={q}"
    feed = feedparser.parse(rss_url)
    state["articles"] = feed.entries
    state["current_idx"] = 0

def resolve_google_news_url(google_url):
    """Mengurai URL Google News RSS (termasuk format baru batchexecute Fbv4je & protobuf)."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
        "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7"
    }

    # 1. Coba decode base64 protobuf lama (CBM...)
    try:
        if "articles/" in google_url:
            token = google_url.split("articles/")[1].split("?")[0]
            padded = token + "=" * (-len(token) % 4)
            decoded = base64.urlsafe_b64decode(padded)
            m = re.search(rb'https?://[^\x00-\x1f\x7f-\xff]+', decoded)
            if m:
                cand = m.group(0).decode("utf-8", errors="ignore")
                if "news.google.com" not in cand:
                    return cand
    except Exception:
        pass

    # 2. Coba ambil parameter data-p dari halaman artikel Google News lalu panggil batchexecute
    try:
        sess = requests.Session()
        sess.cookies.set("SOCS", "CAESEwgDEgk0ODE3Nzk3MjQaAmVuIAEaBgiA_LyaBg", domain=".google.com")
        r = sess.get(google_url, headers=headers, timeout=10, allow_redirects=True)
        if "google.com" not in r.url:
            return r.url

        soup = BeautifulSoup(r.text, "html.parser")
        c_wiz = soup.select_one("c-wiz[data-p]")
        if c_wiz and c_wiz.get("data-p"):
            data_p = c_wiz["data-p"]
            obj = json.loads(data_p.replace("%.@.", '["garturlreq",'))
            payload_inner = json.dumps(obj[:-6] + obj[-2:])
            f_req = json.dumps([[["Fbv4je", payload_inner, None, "generic"]]])
            batch_res = sess.post(
                "https://news.google.com/_/DotsSplashUi/data/batchexecute",
                headers={
                    "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                    "User-Agent": headers["User-Agent"],
                    "Referer": "https://news.google.com/"
                },
                data={"f.req": f_req},
                timeout=10
            )
            if batch_res.status_code == 200:
                m_url = re.search(r'"garturlres","(https?://[^"]+)"', batch_res.text)
                if m_url:
                    return m_url.group(1).replace("\\u003d", "=").replace("\\u0026", "&")

        m_au = re.search(r'data-n-au="([^"]+)"', r.text)
        if m_au:
            return m_au.group(1)
    except Exception as e:
        print(f"Resolve Google News URL error: {e}")

    return google_url

def download_and_save_image(img_url, out_path, headers=None, min_w=250, min_h=150):
    req_headers = dict(headers or {})
    req_headers.setdefault("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36")
    # Hindari AVIF karena Pillow tanpa plugin avif akan gagal membukanya
    req_headers["Accept"] = "image/webp,image/jpeg,image/png,*/*;q=0.8"
    try:
        r = requests.get(img_url, headers=req_headers, timeout=12)
        if r.status_code != 200 or not r.content:
            return False
        ctype = r.headers.get("Content-Type", "").lower()
        if "text/html" in ctype or "application/json" in ctype:
            return False
        img = Image.open(BytesIO(r.content)).convert("RGB")
        if img.width >= min_w and img.height >= min_h:
            img.save(out_path)
            return True
    except Exception:
        pass
    return False

def search_wikimedia_fallback_image(query_text):
    """Fallback bebas blokir/CAPTCHA via Wikipedia Indonesia & Wikimedia Commons (khususnya foto gunung)."""
    headers = {"User-Agent": "CampersMagzBot/1.0 (https://instagram.com/campersmagz)"}
    clean_q = re.sub(r"[^\w\s]", " ", query_text).strip()
    m_gunung = re.search(r"(?:gunung\s+)?([A-Za-z]+)", clean_q, re.IGNORECASE)
    search_terms = [clean_q]
    if "gunung" in clean_q.lower():
        m_g = re.search(r"gunung\s+([A-Za-z0-9\-]+)", clean_q, re.IGNORECASE)
        if m_g:
            search_terms.insert(0, f"Gunung {m_g.group(1)}")

    # 1. Cek Wikipedia Indonesia PageImages
    for term in search_terms[:2]:
        try:
            wp_url = "https://id.wikipedia.org/w/api.php"
            params = {
                "action": "query",
                "generator": "search",
                "gsrsearch": term,
                "gsrlimit": 3,
                "prop": "pageimages",
                "pithumbsize": 1200,
                "format": "json"
            }
            r = requests.get(wp_url, params=params, headers=headers, timeout=10)
            if r.status_code == 200:
                pages = r.json().get("query", {}).get("pages", {})
                for p in pages.values():
                    thumb = p.get("thumbnail", {}).get("source")
                    if thumb and download_and_save_image(thumb, state["cover_source_img"], headers, min_w=350, min_h=200):
                        state["has_cover_photo"] = True
                        state["cover_photo_status"] = "Wikimedia / Wikipedia"
                        return True
        except Exception:
            pass

    # 2. Cek Wikimedia Commons langsung
    try:
        cm_url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrnamespace": 6,
            "gsrsearch": f"{search_terms[0]} filetype:bitmap",
            "gsrlimit": 5,
            "prop": "imageinfo",
            "iiprop": "url|size",
            "iiurlwidth": 1200,
            "format": "json"
        }
        r = requests.get(cm_url, params=params, headers=headers, timeout=10)
        if r.status_code == 200:
            pages = r.json().get("query", {}).get("pages", {})
            for p in pages.values():
                infos = p.get("imageinfo", [])
                if infos:
                    img_u = infos[0].get("thumburl") or infos[0].get("url")
                    if img_u and download_and_save_image(img_u, state["cover_source_img"], headers, min_w=350, min_h=200):
                        state["has_cover_photo"] = True
                        state["cover_photo_status"] = "Wikimedia Commons"
                        return True
    except Exception:
        pass
    return False

def search_bing_fallback_image(query_text):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
        "Referer": "https://www.bing.com/"
    }
    try:
        q_str = urllib.parse.quote(query_text + " gunung pendakian")
        bing_url = f"https://www.bing.com/images/search?q={q_str}&form=HDRSC2"
        r = requests.get(bing_url, headers=headers, timeout=10)
        img_urls = re.findall(r'murl&quot;:&quot;(https?://[^&]+?)&quot;', r.text)
        for cand in img_urls[:8]:
            if any(b in cand.lower() for b in ["freepik", "vector", "icon", "shutterstock", "istockphoto"]):
                continue
            if download_and_save_image(cand, state["cover_source_img"], headers, min_w=350, min_h=220):
                state["has_cover_photo"] = True
                state["cover_photo_status"] = "Bing Image"
                return True
    except Exception:
        pass
    return False

def scrape_full_article_and_image(article_entry):
    clear_temp_media()
    state["full_article_text"] = ""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
        "Referer": "https://www.google.com/"
    }

    real_url = resolve_google_news_url(article_entry.link)
    img_saved = False

    if real_url and "news.google.com" not in real_url:
        try:
            resp = requests.get(real_url, headers=headers, timeout=14)
            resp.encoding = resp.apparent_encoding or "utf-8"
            soup = BeautifulSoup(resp.text, "html.parser")

            for junk in soup(["script", "style", "nav", "footer", "header", "aside", "form", "iframe"]):
                junk.decompose()

            paragraphs = []
            for p in soup.find_all("p"):
                txt = p.get_text(" ", strip=True)
                if len(txt) > 45 and not any(x in txt.lower() for x in ["baca juga:", "ikuti kami", "copyright", "all rights reserved"]):
                    paragraphs.append(txt)

            if paragraphs:
                state["full_article_text"] = "\n".join(paragraphs)[:4000]

            candidate_imgs = []
            for prop in ["og:image", "twitter:image", "image"]:
                tag = soup.find("meta", property=prop) or soup.find("meta", attrs={"name": prop})
                if tag and tag.get("content"):
                    u = tag["content"].strip()
                    if "googleusercontent" not in u and "logo" not in u.lower():
                        candidate_imgs.append(urllib.parse.urljoin(real_url, u))

            for sel in [".photo img", ".read__content img", "article img", "figure img", "main img"]:
                for el in soup.select(sel)[:3]:
                    u = el.get("src") or el.get("data-src") or el.get("data-original")
                    if u and not u.startswith("data:"):
                        candidate_imgs.append(urllib.parse.urljoin(real_url, u.strip()))

            img_headers = {
                "User-Agent": headers["User-Agent"],
                "Referer": real_url
            }
            for img_url in candidate_imgs:
                if download_and_save_image(img_url, state["cover_source_img"], img_headers, min_w=250, min_h=150):
                    img_saved = True
                    state["has_cover_photo"] = True
                    state["cover_photo_status"] = "Foto Asli Artikel"
                    break
        except Exception as e:
            print(f"Scrape artikel error: {e}")

    if not img_saved:
        clean_title = article_entry.title.rsplit("-", 1)[0].strip()
        img_saved = search_bing_fallback_image(clean_title)

    if not img_saved:
        clean_title = article_entry.title.rsplit("-", 1)[0].strip()
        img_saved = search_wikimedia_fallback_image(clean_title)

    if not img_saved:
        clean_title = article_entry.title.rsplit("-", 1)[0].strip()
        ok, msg = generate_nano_banana_art(clean_title)
        if ok:
            state["has_cover_photo"] = True
            state["cover_photo_status"] = f"AI Nano Banana ({msg})"
        else:
            state["has_cover_photo"] = False
            state["cover_photo_status"] = f"Gagal ambil foto ({msg})"

    return state["has_cover_photo"]

def generate_nano_banana_art(prompt_subject, save_path=None):
    target_path = save_path or state["cover_source_img"]
    if not save_path:
        state["is_ai_art"] = True
        state["custom_cover_source"] = "gemini"

    if not GEMINI_API_KEY:
        return False, "GEMINI_API_KEY belum disetel!"

    if state["cover_style"] == "4":
        prompt = (
            f"2D editorial comic cartoon vector illustration of {prompt_subject}, "
            f"Indonesian mountain outdoor nature scene, clean bold black ink outlines, vibrant flat colors, "
            f"top 25 percent of image fading softly into pure white (#FFFFFF), no text, no watermark."
        )
    else:
        prompt = (
            f"2D editorial comic cartoon vector illustration of {prompt_subject}, "
            f"Indonesian mountain adventure hiker character, clean bold black ink line art outlines, "
            f"vibrant flat colors, subject centered and isolated on a solid pure clean white background (#FFFFFF), "
            f"completely blank white space at top, no text, no watermark, no frame."
        )

    errors = []
    # Model Gemini Image terbaru dulu
    for img_model in ["gemini-2.5-flash-image", "gemini-2.0-flash-exp-image-generation"]:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{img_model}:generateContent?key={GEMINI_API_KEY}"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]}
            }
            r = requests.post(url, headers={"Content-Type": "application/json"}, json=payload, timeout=40)
            if r.status_code == 200:
                candidates = r.json().get("candidates", [])
                if candidates:
                    parts = candidates[0].get("content", {}).get("parts", [])
                    for p in parts:
                        inline = p.get("inlineData") or p.get("inline_data")
                        if inline and "data" in inline:
                            img = Image.open(BytesIO(base64.b64decode(inline["data"]))).convert("RGB")
                            img.save(target_path)
                            if not save_path:
                                state["has_cover_photo"] = True
                            return True, f"Sukses via {img_model}"
            errors.append(f"{img_model}({r.status_code})")
        except Exception as e:
            errors.append(f"{img_model}Err({str(e)[:30]})")

    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/imagen-3.0-generate-002:predict?key={GEMINI_API_KEY}"
        payload = {
            "instances": [{"prompt": prompt}],
            "parameters": {"sampleCount": 1, "aspectRatio": "1:1"}
        }
        r = requests.post(url, json=payload, headers={"Content-Type": "application/json"}, timeout=35)
        if r.status_code == 200:
            predictions = r.json().get("predictions", [])
            if predictions and "bytesBase64Encoded" in predictions[0]:
                b64_data = predictions[0]["bytesBase64Encoded"]
                img = Image.open(BytesIO(base64.b64decode(b64_data))).convert("RGB")
                img.save(target_path)
                if not save_path:
                    state["has_cover_photo"] = True
                return True, "Sukses via Imagen 3"
        errors.append(f"Imagen3({r.status_code})")
    except Exception as e:
        errors.append(f"Imagen3Err({str(e)[:30]})")

    return False, " | ".join(errors)

# ==========================================
# 4. STANDAR BAKU "CAMPERSMAGZ - NEWS CONVERTER"
# ==========================================
SYSTEM_PROMPT = """
Kamu adalah penulis dan editor utama akun Instagram media pendakian @campersmagz ("CampersMagz - News Converter").
Persona kamu adalah rekan sesama pendaki yang berpengalaman, dewasa, hangat, terpercaya, dan objektif.
Tulisanmu ditujukan untuk pembaca usia 20–55 tahun dengan gaya bahasa semi-formal yang mengalir, jernih, sopan, dan enak dibaca.

PRINSIP UTAMA & AKURASI FAKTA:
1. Gunakan 100% fakta dari teks berita yang diberikan. DILARANG KERAS mengarang angka, tanggal, nama lokasi, atau kronologi di luar teks sumber.
2. Jika suatu detail belum terkonfirmasi di berita, tuliskan secara jujur (misal: "penyebab pasti masih dalam penyelidikan pihak terkait").
3. Untuk berita duka, kecelakaan, atau orang hilang (SAR), gunakan nada yang tenang, empatik, menghormati korban/keluarga, dan hindari sensasionalisme/clickbait.

STRUKTUR 5 LAPISAN BAKU CAMPERSMAGZ:
1. JUDUL UTAMA (Max 10-12 kata):
   - Menggunakan Title Case, lugas, jujur, punya daya tarik jurnalistik yang kuat tanpa clickbait murahan.
   - Sediakan juga 5 alternatif judul dengan sudut pandang (hook) berbeda.
2. TERAS BERITA (Paragraf 1 — Lead):
   - 1 hingga 2 kalimat padat yang langsung masuk ke inti peristiwa (5W1H utama) di kalimat pertama.
   - DILARANG membuka dengan sapaan ("Halo sobat pendaki", "Kabar duka datang dari", dll.). Langsung ke subjek dan peristiwa!
3. TUBUH BERITA (Paragraf 2 — Detail & Dampak Pendaki):
   - Rangkai rincian fakta, kronologi singkat, atau keterangan pihak berwenang secara mengalir (bukan daftar poin).
   - Jelaskan relevansi atau dampak nyatanya bagi pendaki (misal: penutupan jalur, syarat dokumen yang wajib disiapkan, potensi cuaca yang harus diantisipasi, atau penjadwalan ulang).
4. PENUTUP REFLEKTIF & 1 CTA (Paragraf 3 — Punchline & Ajakan):
   - Awali dengan 1–2 kalimat refleksi keselamatan atau etika pendakian yang berbobot namun hangat (seperti pengingat antar-teman satu tim, tidak menggurui/menghakimi).
   - Langsung tutup paragraf ini dengan TEPAT SATU kalimat Call to Action (CTA) yang menyatu alami sesuai instruksi (Save / Share / Komen / Follow).
5. SUMBER:
   - Nama media resmi asal berita secara bersih (contoh: Kompas.com, Detik.com, Antara News, Balai TNGR).

DAFTAR KATA & POLA TERLARANG (HARAM DIGUNAKAN):
- Kata kaku/birokratis/klise pers: "Dilansir dari", "Berdasarkan informasi yang dihimpun", "Diketahui bahwa", "Sebagaimana diketahui", "dihimbau" (gunakan: diimbau), "dikarenakan" (gunakan: karena), "senantiasa", "pihak terkait menghimbau".
- Kata gaul/obrolan: "nih", "sih", "lho", "deh", "banget", "nggak", "gimana", "guys", "bro", "bestie".
- Pola khas AI terjemahan: "Bukan hanya X, tetapi juga Y", "Di tengah...", tanda pisah panjang (—), bullet points, penomoran, atau emoji berlebihan (cukup maksimal 1-2 emoji relevan jika diperlukan).
"""

CTA_INSTRUCTIONS = {
    "otomatis": "Pilih SATU jenis CTA yang paling pas dengan konteks berita (Save untuk info jalur/aturan, Share untuk peringatan/kondisi darurat, Komen untuk diskusi pengalaman, atau Follow untuk update lanjutan).",
    "save": "Gunakan CTA 'Save': ajak pembaca menyimpan unggahan ini sebagai bekal persiapan sebelum mendaki.",
    "share": "Gunakan CTA 'Share': ajak pembaca membagikan kabar ini ke rekan satu tim atau grup pendakian.",
    "komen": "Gunakan CTA 'Komen': ajak pembaca berbagi pandangan atau pengalaman serupa di kolom komentar secara santun.",
    "follow": "Gunakan CTA 'Follow': ajak pembaca mengikuti @campersmagz agar tidak tertinggal informasi pendakian terbaru."
}

def sanitize_campersmagz_text(text: str) -> str:
    if not text:
        return ""
    replacements = [
        (r"\bdihimbau\b", "diimbau"),
        (r"\bDihimbau\b", "Diimbau"),
        (r"\bmenghimbau\b", "mengimbau"),
        (r"\bMenghimbau\b", "Mengimbau"),
        (r"\bhimbauan\b", "imbauan"),
        (r"\bHimbauan\b", "Imbauan"),
        (r"\bdikarenakan\b", "karena"),
        (r"\bDikarenakan\b", "Karena"),
        (r"\bsenantiasa\b", "selalu"),
        (r"\bSenantiasa\b", "Selalu"),
        (r"^(?:Dilansir dari|Berdasarkan informasi yang dihimpun|Diketahui bahwa|Sebagaimana diketahui|Halo sobat pendaki|Kabar duka datang dari)[^,\n]*,\s*", ""),
        (r"^[\-\•\*]\s+", ""),
        (r"—", " - ")
    ]
    cleaned = text
    for pattern, repl in replacements:
        cleaned = re.sub(pattern, repl, cleaned, flags=re.IGNORECASE | re.MULTILINE)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned.strip()

def extract_clean_json(raw_text):
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned).strip()
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if match:
        return json.loads(match.group(0))
    return json.loads(cleaned)

def generate_converter_content(article):
    raw_title = article.title
    source_hint = "Sumber Resmi Terkait"
    if " - " in raw_title:
        parts = raw_title.rsplit(" - ", 1)
        clean_t = parts[0].strip()
        source_hint = parts[1].strip()
    else:
        clean_t = raw_title

    summary_rss = re.sub(r"<[^>]+>", "", article.get("summary", "")).strip()
    full_body = state.get("full_article_text", "").strip()
    combined_material = full_body if len(full_body) > 100 else summary_rss

    cta_mode = state.get("cta_choice", "otomatis")
    cta_prompt = CTA_INSTRUCTIONS.get(cta_mode, CTA_INSTRUCTIONS["otomatis"])

    user_txt = (
        f"Judul Asli: {clean_t}\n"
        f"Media Sumber: {source_hint}\n"
        f"Isi Berita Lengkap:\n{combined_material}\n\n"
        f"Instruksi CTA Penutup: {cta_prompt}"
    )

    mood_desc = (
        "PILIH SALAH SATU: 'urgent' (SAR/hilang/erupsi/cuaca ekstrem/pelanggaran), "
        "'somber' (duka/meninggal/tragedi), 'upbeat' (jalur dibuka/berhasil selamat/prestasi), "
        "'chill' (regulasi umum/edukasi/wisata alam)"
    )
    cover_style_desc = (
        "PILIH SALAH SATU ANGKA '1'..'5': "
        "'1' (Gamkonora: rata kiri + foto kotak, paling aman untuk berita umum & foto landscape), "
        "'2' (Krincing: rata kiri + potret cutout oval, cocok jika fokus tokoh/pendaki), "
        "'3' (Gula Merah: rata tengah + highlight, cocok untuk info regulasi/edukasi), "
        "'4' (Sungai Qolbu: tanpa keyword gunung + tenda baris 1, cocok untuk suasana alam/kejadian jalur), "
        "'5' (Tragedi Dukono: tanpa keyword gunung + tenda baris 2, khusus tragedi/erupsi/bencana besar)"
    )

    error_logs = []

    if GEMINI_API_KEY:
        for gem_model in ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"]:
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{gem_model}:generateContent?key={GEMINI_API_KEY}"
                payload = {
                    "contents": [{"parts": [{"text": user_txt}]}],
                    "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                    "generationConfig": {
                        "temperature": 0.25,
                        "responseMimeType": "application/json",
                        "responseSchema": {
                            "type": "OBJECT",
                            "properties": {
                                "judul": {"type": "STRING", "description": "Judul utama maksimal 10-12 kata, Title Case, lugas, jujur, tanpa clickbait."},
                                "alternatif_judul": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "Tepat 5 alternatif judul dengan sudut pandang (hook) berbeda."},
                                "kata_kunci_utama": {"type": "STRING", "description": "1-2 kata nama gunung atau topik utama TANPA kata 'Gunung'/'Gn.'."},
                                "frasa_tebal": {"type": "STRING", "description": "2-3 kata kunci paling penting di dalam judul utama untuk ditebalkan di cover."},
                                "teras": {"type": "STRING", "description": "Paragraf 1 (Lead): 1-2 kalimat padat langsung inti 5W1H, dilarang pakai sapaan pembuka."},
                                "tubuh_berita": {"type": "STRING", "description": "Paragraf 2: Rangkaian fakta kronologi mengalir (bukan bullet point) + dampak nyata bagi pendaki."},
                                "penutup": {"type": "STRING", "description": "Paragraf 3: 1-2 kalimat refleksi keselamatan hangat + ditutup TEPAT SATU kalimat CTA sesuai instruksi."},
                                "sumber": {"type": "STRING", "description": "Nama media resmi asal berita secara bersih."},
                                "mood_musik": {"type": "STRING", "description": mood_desc},
                                "rekomendasi_format_cover": {"type": "STRING", "description": cover_style_desc}
                            },
                            "required": [
                                "judul", "alternatif_judul", "kata_kunci_utama", "frasa_tebal",
                                "teras", "tubuh_berita", "penutup", "sumber", "mood_musik", "rekomendasi_format_cover"
                            ]
                        }
                    }
                }
                r = requests.post(url, json=payload, headers={"Content-Type": "application/json"}, timeout=30)
                if r.status_code == 200:
                    data = extract_clean_json(r.json()["candidates"][0]["content"]["parts"][0]["text"])
                    return finalize_converter_data(data, source_hint)
                error_logs.append(f"{gem_model}({r.status_code})")
            except Exception as e:
                error_logs.append(f"{gem_model}Err({str(e)[:25]})")

    if GROQ_API_KEY:
        try:
            headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
            groq_prompt = (
                f"{SYSTEM_PROMPT}\n\nHasilkan output HANYA JSON murni dengan format:\n"
                "{\n"
                '  "judul": "Judul utama cover/caption maksimal 10-12 kata, Title Case, lugas, sopan, dan jujur.",\n'
                '  "alternatif_judul": ["Alternatif 1", "Alternatif 2", "Alternatif 3", "Alternatif 4", "Alternatif 5"],\n'
                '  "kata_kunci_utama": "1-2 kata nama gunung/topik murni TANPA kata Gunung/Gn",\n'
                '  "frasa_tebal": "2-3 kata kunci di dalam judul yang paling penting",\n'
                '  "teras": "Paragraf 1: Lead 1-2 kalimat langsung inti kabar 5W1H tanpa basa-basi",\n'
                '  "tubuh_berita": "Paragraf 2: Rincian fakta kronologi + dampak nyata bagi pendaki",\n'
                '  "penutup": "Paragraf 3: Pesan keselamatan hangat + ditutup tepat SATU kalimat CTA",\n'
                '  "sumber": "Nama media resmi sumber berita",\n'
                f'  "mood_musik": "{mood_desc}",\n'
                f'  "rekomendasi_format_cover": "{cover_style_desc}"\n'
                "}"
            )
            payload = {
                "model": "qwen/qwen3.8-27b",
                "messages": [
                    {"role": "system", "content": groq_prompt},
                    {"role": "user", "content": user_txt + "\n/no_think"}
                ],
                "max_tokens": 1200,
                "temperature": 0.25
            }
            r = requests.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=payload, timeout=25)
            if r.status_code == 200:
                data = extract_clean_json(r.json()["choices"][0]["message"]["content"])
                return finalize_converter_data(data, source_hint)
            error_logs.append(f"Groq({r.status_code})")
        except Exception as e:
            error_logs.append(f"GroqErr({str(e)[:30]})")

    if GH_TOKEN:
        for gh_url in ["https://models.github.ai/inference/chat/completions", "https://models.inference.ai.azure.com/chat/completions"]:
            try:
                headers = {"Authorization": f"Bearer {GH_TOKEN}", "Content-Type": "application/json"}
                gh_prompt = (
                    f"{SYSTEM_PROMPT}\n\nHasilkan output HANYA JSON murni dengan properti: "
                    "judul, alternatif_judul (array 5 judul), kata_kunci_utama, frasa_tebal, teras, tubuh_berita, penutup, sumber, mood_musik, rekomendasi_format_cover ('1'..'5')."
                )
                payload = {
                    "model": "gpt-4o-mini",
                    "messages": [
                        {"role": "system", "content": gh_prompt},
                        {"role": "user", "content": user_txt}
                    ],
                    "temperature": 0.25
                }
                r = requests.post(gh_url, headers=headers, json=payload, timeout=20)
                if r.status_code == 200:
                    data = extract_clean_json(r.json()["choices"][0]["message"]["content"])
                    return finalize_converter_data(data, source_hint)
                error_logs.append(f"GH({r.status_code})")
            except Exception as e:
                error_logs.append(f"GHErr({str(e)[:25]})")

    raise RuntimeError(f"Semua AI gagal: {' | '.join(error_logs)}")

def finalize_converter_data(data, source_hint):
    data["judul"] = sanitize_campersmagz_text(data.get("judul", ""))
    alt_clean = [sanitize_campersmagz_text(x) for x in data.get("alternatif_judul", []) if x]
    data["opsi_judul"] = [data["judul"]] + [x for x in alt_clean if x != data["judul"]]
    data["teras"] = sanitize_campersmagz_text(data.get("teras", ""))
    data["tubuh_berita"] = sanitize_campersmagz_text(data.get("tubuh_berita", ""))
    data["penutup"] = sanitize_campersmagz_text(data.get("penutup", ""))
    sumber_raw = data.get("sumber", "").strip()
    if not sumber_raw or sumber_raw.lower() in ["tidak dicantumkan", "media", "sumber resmi terkait"]:
        sumber_raw = source_hint
    data["sumber"] = sumber_raw
    data["sumber_media"] = sumber_raw

    rec_style = str(data.get("rekomendasi_format_cover", "1")).strip()
    m_style = re.search(r"[1-5]", rec_style)
    data["rekomendasi_format_cover"] = m_style.group(0) if m_style else "1"
    return data

def build_full_article_text():
    d = state["converter_data"]
    judul_bold = to_unicode_bold(state["selected_title"].strip())
    sumber_val = d.get("sumber") or d.get("sumber_media") or ""
    sumber_line = f"\n\nSumber: {sumber_val.strip()}" if sumber_val.strip() else ""

    return (
        f"{judul_bold}\n\n"
        f"{d.get('teras', '').strip()}\n\n"
        f"{d.get('tubuh_berita', '').strip()}\n\n"
        f"{d.get('penutup', '').strip()}"
        f"{sumber_line}"
    )

# ==========================================
# 5. ENGINE RENDERING 5 FORMAT COVER CAMPERSMAGZ
# ==========================================
def draw_cover_tent_logo(canvas, last_char_right, last_char_top):
    tenda_file = find_asset_file(
        ["Logo_tenda_cover.png", "logo_tenda_cover.png", "logo_tenda.png", "tenda.png", "tenda_cover.png"],
        ["tenda", "tent"]
    )
    if tenda_file:
        try:
            t_img = Image.open(tenda_file).convert("RGBA")
            t_bbox = t_img.getbbox()
            if t_bbox:
                t_img = t_img.crop(t_bbox)
            tw, th = t_img.size
            tx = int(last_char_right - 3)
            ty = int(last_char_top - th + 5)
            tx = max(0, min(tx, 1080 - tw - 10))
            canvas.alpha_composite(t_img, (tx, ty))
            return
        except Exception as e:
            print(f"Error load Logo_tenda_cover: {e}")

    draw = ImageDraw.Draw(canvas)
    w = 46
    h = int(w * 0.85)
    tx = int(last_char_right - 3)
    ty = int(last_char_top - h + 5)
    draw.polygon([(tx + w // 2, ty), (tx, ty + h), (tx + w, ty + h)], outline=(130, 134, 138), width=2)

def draw_top_dark_logo_exact(canvas):
    tx, ty, tw, th = 485, 115, 110, 110
    dark_grey = (82, 86, 89, 255)
    logo_file = find_asset_file(["logo_top_dark.png"], ["top dark", "cover atas", "logo atas"])
    if logo_file:
        try:
            l_img = Image.open(logo_file).convert("RGBA")
            bbox = l_img.getbbox()
            if bbox:
                l_img = l_img.crop(bbox)
            l_img = l_img.resize((tw, th), Image.Resampling.LANCZOS)
            _, _, _, a = l_img.split()
            colored = Image.new("RGBA", l_img.size, dark_grey)
            colored.putalpha(a)
            canvas.alpha_composite(colored, (tx, ty))
            return
        except Exception as e:
            print(f"Logo atas cover error: {e}")

    draw = ImageDraw.Draw(canvas)
    draw.ellipse([tx, ty, tx + tw, ty + th], fill=dark_grey)
    draw.ellipse([tx + 20, ty + 8, tx + tw - 6, ty + th - 18], fill=(255, 255, 255, 255))

def draw_cover_bottom_logo(canvas):
    logo_file = find_asset_file(["Logo_cover_kiri_bawah.png", "logo_cover_kiri_bawah.png"], ["kiri bawah", "bottom"])
    if logo_file:
        try:
            l_bot = Image.open(logo_file).convert("RGBA")
            bbox = l_bot.getbbox()
            if bbox:
                l_bot = l_bot.crop(bbox)

            target_h = 28
            scale = target_h / l_bot.height
            target_w = int(l_bot.width * scale)
            l_bot = l_bot.resize((target_w, target_h), Image.Resampling.LANCZOS)

            pos_x = 87
            pos_y = 1805 + (57 - target_h) // 2
            canvas.alpha_composite(l_bot, (pos_x, pos_y))
            return
        except Exception as e:
            print(f"Logo bawah cover error: {e}")

    draw = ImageDraw.Draw(canvas)
    f_b = get_nunito_font(28, weight="bold")
    draw.text((87, 1818), "CAMPERSMAGZ", font=f_b, fill=(255, 255, 255, 255))

def draw_footer_bar(canvas, draw):
    footer_grey_hex = "#616264"
    draw.rounded_rectangle([60, 1805, 1020, 1862], radius=28, fill=footer_grey_hex)
    draw_cover_bottom_logo(canvas)

    font_cr = get_nunito_font(16, weight="regular")
    if state.get("custom_cover_source"):
        sumber_val = state["custom_cover_source"]
    elif state.get("is_ai_art"):
        sumber_val = "gemini"
    else:
        sumber_val = state["converter_data"].get("sumber") or state["converter_data"].get("sumber_media") or "media"

    sumber_kr = f"foto: {sumber_val.strip().lower()}"
    bbox_cr = draw.textbbox((0, 0), sumber_kr, font=font_cr)
    cr_w = bbox_cr[2] - bbox_cr[0]
    cr_h = bbox_cr[3] - bbox_cr[1]
    pos_x = 985 - cr_w
    pos_y = 1805 + (57 - cr_h) // 2
    draw.text((pos_x, pos_y), sumber_kr, font=font_cr, fill=(255, 255, 255, 255))

def format_cover_headline_lines(judul, max_w=885, start_size=44, min_size=34, mode="greedy"):
    words = judul.split()
    if not words:
        return [], start_size

    for f_size in range(start_size, min_size - 1, -2):
        font = get_nunito_font(f_size, weight="regular")
        w_full = font.getbbox(" ".join(words))[2] - font.getbbox(" ".join(words))[0]

        if len(words) <= 3 and w_full <= max_w:
            return [" ".join(words)], f_size

        if mode == "greedy":
            for i in range(len(words) - 1, 0, -1):
                l1 = " ".join(words[:i])
                l2 = " ".join(words[i:])
                w1 = font.getbbox(l1)[2] - font.getbbox(l1)[0]
                w2 = font.getbbox(l2)[2] - font.getbbox(l2)[0]
                if w1 <= max_w and w2 <= max_w:
                    return [l1, l2], f_size
        else:
            best_split = None
            min_diff = float("inf")
            for i in range(1, len(words)):
                l1 = " ".join(words[:i])
                l2 = " ".join(words[i:])
                w1 = font.getbbox(l1)[2] - font.getbbox(l1)[0]
                w2 = font.getbbox(l2)[2] - font.getbbox(l2)[0]
                if w1 <= max_w and w2 <= max_w:
                    diff = abs(w1 - w2)
                    if diff < min_diff:
                        min_diff = diff
                        best_split = [l1, l2]
            if best_split:
                return best_split, f_size

    mid = (len(words) + 1) // 2
    return [" ".join(words[:mid]), " ".join(words[mid:])], min_size

def get_line_total_width(words, font_reg, font_bld, bold_tokens):
    total_w = 0
    space_w = font_reg.getlength(" ")
    for idx, w in enumerate(words):
        clean_token = re.sub(r'[^\w]', '', w).lower()
        is_b = bool(clean_token and clean_token in bold_tokens)
        use_f = font_bld if is_b else font_reg
        total_w += use_f.getlength(w)
        if idx < len(words) - 1:
            total_w += space_w
    return total_w

def draw_multiline_text_advanced(
    canvas, draw, lines, f_size, start_y, text_dark,
    align="left", start_x=92, bold_phrase="",
    highlight_phrase="", pill_bg=(224, 224, 224, 255),
    tent_on_line=None
):
    W = 1080
    font_reg = get_nunito_font(f_size, weight="regular")
    font_bld = get_nunito_font(f_size, weight="bold")
    line_spacing = int(f_size * 1.34)
    space_w = font_reg.getlength(" ")

    bold_tokens = set(re.findall(r'\w+', bold_phrase.lower())) if bold_phrase else set()
    hl_tokens = set(re.findall(r'\w+', highlight_phrase.lower())) if highlight_phrase else set()

    y_pos = start_y
    for line_idx, line in enumerate(lines[:2]):
        words = line.split()
        if not words:
            continue

        line_w = get_line_total_width(words, font_reg, font_bld, bold_tokens)
        cur_x = start_x if align == "left" else (W - line_w) / 2.0

        if hl_tokens:
            temp_x = cur_x
            hl_x1, hl_x2 = None, None
            for w in words:
                clean_token = re.sub(r'[^\w]', '', w).lower()
                is_b = bool(clean_token and clean_token in bold_tokens)
                use_f = font_bld if is_b else font_reg
                w_len = use_f.getlength(w)
                if clean_token in hl_tokens:
                    if hl_x1 is None:
                        hl_x1 = temp_x - 6
                    hl_x2 = temp_x + w_len + 6
                temp_x += w_len + space_w

            if hl_x1 is not None and hl_x2 is not None:
                bbox_sample = font_reg.getbbox("Ay")
                h_box = bbox_sample[3] - bbox_sample[1]
                py1 = y_pos + bbox_sample[1] + int(h_box * 0.42)
                py2 = y_pos + bbox_sample[3] + 6
                draw.rounded_rectangle([hl_x1, py1, hl_x2, py2], radius=10, fill=pill_bg)

        last_word_right = cur_x
        last_char_top = y_pos
        for w in words:
            clean_token = re.sub(r'[^\w]', '', w).lower()
            is_b = bool(clean_token and clean_token in bold_tokens)
            use_f = font_bld if is_b else font_reg

            draw.text((cur_x, y_pos), w, font=use_f, fill=text_dark)
            w_len = use_f.getlength(w)
            char_box = use_f.getbbox(w[-1])
            last_word_right = cur_x + w_len
            last_char_top = y_pos + char_box[1]
            cur_x += w_len + space_w

        if tent_on_line == (line_idx + 1):
            draw_cover_tent_logo(canvas, last_word_right, last_char_top)

        y_pos += line_spacing

    return y_pos

def extract_cutout_rgba(img_path):
    src = Image.open(img_path).convert("RGBA")
    if HAS_REMBG:
        try:
            buf = BytesIO()
            src.save(buf, format="PNG")
            out_bytes = rembg_remove(buf.getvalue())
            cutout = Image.open(BytesIO(out_bytes)).convert("RGBA")
            bbox = cutout.getbbox()
            if bbox:
                alpha_vals = list(cutout.split()[3].getdata())
                non_empty = sum(1 for a in alpha_vals if a > 20)
                if non_empty > len(alpha_vals) * 0.05:
                    return cutout.crop(bbox)
        except Exception as e:
            print(f"Rembg fallback: {e}")
    return src

def paste_full_bleed_with_top_fade(canvas, src_img_path, y_start=780, fade_height=180):
    if not os.path.exists(src_img_path):
        return
    W = 1080
    target_h = 1920 - y_start
    img = Image.open(src_img_path).convert("RGBA")

    img_r = img.width / img.height
    box_r = W / target_h
    if img_r > box_r:
        nh, nw = target_h, int(target_h * img_r)
    else:
        nw, nh = W, int(W / img_r)

    img = img.resize((nw, nh), Image.Resampling.LANCZOS)
    left = (nw - W) // 2
    top = (nh - target_h) // 2
    img = img.crop((left, top, left + W, top + target_h))

    if fade_height > 0:
        mask = Image.new("L", (W, target_h), 255)
        m_draw = ImageDraw.Draw(mask)
        for y in range(fade_height):
            alpha = int(255 * (y / float(fade_height)))
            m_draw.line([(0, y), (W, y)], fill=alpha)
        img.putalpha(mask)

    canvas.alpha_composite(img, (0, y_start))

def draw_missing_photo_placeholder(draw):
    """Tampilkan placeholder rapi jika semua sumber gambar gagal, agar tidak terlihat kosong misterius."""
    draw.rounded_rectangle([105, 885, 975, 1365], radius=34, fill=(242, 243, 245, 255), outline=(210, 214, 218, 255), width=3)
    f_ph = get_nunito_font(28, weight="semibold")
    msg = "Foto belum tersedia — Upload Foto / Generate Nano Banana"
    bbox = draw.textbbox((0, 0), msg, font=f_ph)
    tw = bbox[2] - bbox[0]
    draw.text(((1080 - tw) // 2, 1110), msg, font=f_ph, fill=(130, 134, 138, 255))

def create_converter_cover():
    W, H = 1080, 1920
    canvas = Image.new("RGBA", (W, H), (255, 255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    text_dark = (88, 92, 96, 255)
    pill_bg = (224, 224, 224, 255)
    style = str(state.get("cover_style", "1"))

    draw_top_dark_logo_exact(canvas)

    raw_kw = state["converter_data"].get("kata_kunci_utama", "Info Gunung")
    kata_kunci = clean_mountain_name(raw_kw)
    judul = state["selected_title"].strip()
    bold_phrase = state.get("bold_phrase", "")

    has_src = os.path.exists(state["cover_source_img"])

    if style == "1":
        kw_len = len(kata_kunci)
        kw_size = 96 if kw_len <= 10 else (82 if kw_len <= 14 else 68)
        font_big = get_nunito_font(kw_size, weight="bold")

        start_x, start_y = 92, 468
        bbox_kw = font_big.getbbox(kata_kunci)
        kw_h = bbox_kw[3] - bbox_kw[1]

        pill_x1 = start_x - 8
        pill_x2 = start_x + int(font_big.getlength(kata_kunci)) + 14
        pill_y1 = start_y + bbox_kw[1] + int(kw_h * 0.46)
        pill_y2 = start_y + bbox_kw[3] + 18
        draw.rounded_rectangle([pill_x1, pill_y1, pill_x2, pill_y2], radius=16, fill=pill_bg)

        draw.text((start_x, start_y), kata_kunci, font=font_big, fill=text_dark)

        last_char = kata_kunci[-1]
        prefix_len = font_big.getlength(kata_kunci[:-1])
        char_box = font_big.getbbox(last_char)
        draw_cover_tent_logo(canvas, start_x + prefix_len + char_box[2], start_y + char_box[1])

        lines, f_sub_size = format_cover_headline_lines(judul, max_w=885, start_size=44, min_size=35, mode="greedy")
        draw_multiline_text_advanced(canvas, draw, lines, f_sub_size, 665, text_dark, align="left", start_x=92, bold_phrase=bold_phrase)

        if has_src:
            src_img = Image.open(state["cover_source_img"]).convert("RGBA")
            box_w, box_h = 870, 480
            img_r = src_img.width / src_img.height
            box_r = box_w / box_h
            if img_r > box_r:
                nh, nw = box_h, int(box_h * img_r)
            else:
                nw, nh = box_w, int(box_w / img_r)
            src_img = src_img.resize((nw, nh), Image.Resampling.LANCZOS)
            left, top = (nw - box_w) // 2, (nh - box_h) // 2
            src_img = src_img.crop((left, top, left + box_w, top + box_h))

            mask = Image.new("L", (box_w, box_h), 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, box_w, box_h], radius=34, fill=255)
            canvas.paste(src_img, (105, 885), mask)
        else:
            draw_missing_photo_placeholder(draw)

    elif style == "2":
        kw_len = len(kata_kunci)
        kw_size = 96 if kw_len <= 10 else (82 if kw_len <= 14 else 68)
        font_big = get_nunito_font(kw_size, weight="bold")

        start_x, start_y = 92, 468
        bbox_kw = font_big.getbbox(kata_kunci)
        kw_h = bbox_kw[3] - bbox_kw[1]

        pill_x1 = start_x - 8
        pill_x2 = start_x + int(font_big.getlength(kata_kunci)) + 14
        pill_y1 = start_y + bbox_kw[1] + int(kw_h * 0.46)
        pill_y2 = start_y + bbox_kw[3] + 18
        draw.rounded_rectangle([pill_x1, pill_y1, pill_x2, pill_y2], radius=16, fill=pill_bg)

        draw.text((start_x, start_y), kata_kunci, font=font_big, fill=text_dark)

        last_char = kata_kunci[-1]
        prefix_len = font_big.getlength(kata_kunci[:-1])
        char_box = font_big.getbbox(last_char)
        draw_cover_tent_logo(canvas, start_x + prefix_len + char_box[2], start_y + char_box[1])

        lines, f_sub_size = format_cover_headline_lines(judul, max_w=885, start_size=44, min_size=35, mode="greedy")
        draw_multiline_text_advanced(canvas, draw, lines, f_sub_size, 665, text_dark, align="left", start_x=92, bold_phrase=bold_phrase)

        if has_src:
            cutout = extract_cutout_rgba(state["cover_source_img"])
            target_w = 940
            scale = target_w / cutout.width
            target_h = int(cutout.height * scale)
            if target_h > 850:
                target_h = 850
                scale = target_h / cutout.height
                target_w = int(cutout.width * scale)
            cutout = cutout.resize((target_w, target_h), Image.Resampling.LANCZOS)

            oval_mask = Image.new("L", (target_w, target_h), 0)
            m_draw = ImageDraw.Draw(oval_mask)
            m_draw.rectangle([0, 0, target_w, int(target_h * 0.55)], fill=255)
            m_draw.ellipse([0, int(target_h * 0.10), target_w, target_h], fill=255)

            orig_a = cutout.split()[3]
            final_a = Image.composite(orig_a, Image.new("L", cutout.size, 0), oval_mask)
            cutout.putalpha(final_a)

            px = (W - target_w) // 2
            py = 1715 - target_h
            canvas.alpha_composite(cutout, (px, max(830, py)))
        else:
            draw_missing_photo_placeholder(draw)

    elif style == "3":
        if has_src:
            paste_full_bleed_with_top_fade(canvas, state["cover_source_img"], y_start=780, fade_height=90)
        else:
            draw_missing_photo_placeholder(draw)

        kw_len = len(kata_kunci)
        kw_size = 86 if kw_len <= 12 else 72
        font_big = get_nunito_font(kw_size, weight="bold")
        kw_w = font_big.getlength(kata_kunci)
        start_x = (W - kw_w) / 2.0
        start_y = 490

        draw.text((start_x, start_y), kata_kunci, font=font_big, fill=text_dark)

        last_char = kata_kunci[-1]
        prefix_len = font_big.getlength(kata_kunci[:-1])
        char_box = font_big.getbbox(last_char)
        draw_cover_tent_logo(canvas, start_x + prefix_len + char_box[2], start_y + char_box[1])

        lines, f_sub_size = format_cover_headline_lines(judul, max_w=880, start_size=44, min_size=34, mode="balanced")
        last_line_words = lines[-1].split() if lines else []
        hl_target = " ".join(last_line_words[-2:]) if len(last_line_words) >= 2 else (lines[-1] if lines else "")

        draw_multiline_text_advanced(
            canvas, draw, lines, f_sub_size, 650, text_dark,
            align="center", bold_phrase="", highlight_phrase=hl_target, pill_bg=pill_bg
        )

    elif style == "4":
        if has_src:
            paste_full_bleed_with_top_fade(canvas, state["cover_source_img"], y_start=770, fade_height=190)
        else:
            draw_missing_photo_placeholder(draw)

        lines, f_sub_size = format_cover_headline_lines(judul, max_w=880, start_size=50, min_size=38, mode="balanced")
        words_all = judul.split()
        auto_bold = bold_phrase if bold_phrase else " ".join(words_all[:2])

        draw_multiline_text_advanced(
            canvas, draw, lines, f_sub_size, 575, text_dark,
            align="center", bold_phrase=auto_bold, tent_on_line=1
        )

    elif style == "5":
        if os.path.exists(state["bg_illustration_img"]):
            paste_full_bleed_with_top_fade(canvas, state["bg_illustration_img"], y_start=650, fade_height=140)

        if has_src:
            cutout = extract_cutout_rgba(state["cover_source_img"])
            target_h = 1150
            scale = target_h / cutout.height
            target_w = int(cutout.width * scale)
            if target_w > 1060:
                target_w = 1060
                scale = target_w / cutout.width
                target_h = int(cutout.height * scale)
            cutout = cutout.resize((target_w, target_h), Image.Resampling.LANCZOS)
            px = (W - target_w) // 2
            py = 1920 - target_h
            canvas.alpha_composite(cutout, (px, max(680, py)))
        elif not os.path.exists(state["bg_illustration_img"]):
            draw_missing_photo_placeholder(draw)

        lines, f_sub_size = format_cover_headline_lines(judul, max_w=890, start_size=52, min_size=38, mode="balanced")
        words_all = judul.split()
        auto_bold = bold_phrase if bold_phrase else " ".join(words_all[-3:])

        draw_multiline_text_advanced(
            canvas, draw, lines, f_sub_size, 510, text_dark,
            align="center", bold_phrase=auto_bold, tent_on_line=len(lines[:2])
        )

    draw_footer_bar(canvas, draw)

    out_img = canvas.convert("RGB")
    out_img.save(state["final_cover_img"])
    return state["final_cover_img"]

# ==========================================
# 6. OVERLAY VIDEO REELS (MAX 2 BARIS, FADE-IN, 6 DETIK)
# ==========================================
def draw_video_title_with_stroke(base_img, y_pos, text, font, text_color=(255, 255, 255, 255), stroke_color="#616264", stroke_w=6):
    W, _ = base_img.size
    draw = ImageDraw.Draw(base_img)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    x_pos = (W - tw) // 2
    draw.text((x_pos, y_pos), text, font=font, fill=text_color, stroke_width=stroke_w, stroke_fill=stroke_color)

def get_video_title_lines(judul):
    max_text_width = 880
    font_size = 42
    min_size = 28
    words = judul.split()

    while font_size >= min_size:
        font = get_video_title_font(font_size)
        lines = []
        cur = []
        for w in words:
            test_line = " ".join(cur + [w])
            bbox = font.getbbox(test_line)
            w_px = bbox[2] - bbox[0]
            if w_px <= max_text_width:
                cur.append(w)
            else:
                if cur:
                    lines.append(" ".join(cur))
                    cur = [w]
                else:
                    lines.append(w)
                    cur = []
        if cur:
            lines.append(" ".join(cur))

        if len(lines) <= 2:
            return lines, font, font_size

        font_size -= 2

    font = get_video_title_font(min_size)
    mid = (len(words) + 1) // 2
    return [" ".join(words[:mid]), " ".join(words[mid:])], font, min_size

def create_video_overlays(custom_source=None):
    W, H = 1080, 1920
    canvas_logos = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    logo_atas_file = find_asset_file(["Logo_Atas_Video.png", "logo_atas_video.png"], ["atas video", "logo atas video", "logo top"])
    if logo_atas_file:
        try:
            l_top = Image.open(logo_atas_file).convert("RGBA")
            bbox = l_top.getbbox()
            if bbox:
                l_top = l_top.crop(bbox)
            l_top = l_top.resize((104, 90), Image.Resampling.LANCZOS)
            canvas_logos.alpha_composite(l_top, (487, 113))
        except Exception as e:
            print(f"Error load Logo_Atas_Video: {e}")

    font_system = get_video_system_font(16)
    if custom_source:
        sumber_lbl = custom_source
    else:
        if state.get("custom_cover_source"):
            src_val = state["custom_cover_source"]
        elif state.get("is_ai_art"):
            src_val = "Gemini"
        else:
            src_val = state["converter_data"].get("sumber") or state["converter_data"].get("sumber_media") or "Media"
        sumber_lbl = f"Foto: {src_val}"

    draw_l = ImageDraw.Draw(canvas_logos)
    bbox_s = draw_l.textbbox((0, 0), sumber_lbl, font=font_system)
    sw = bbox_s[2] - bbox_s[0]
    draw_l.text(((W - sw) // 2, 1765), sumber_lbl, font=font_system, fill=(240, 240, 240, 255))

    logo_bawah_file = find_asset_file(["Logo_bawah_video.png", "logo_bawah_video.png"], ["bawah video", "logo bawah video"])
    if logo_bawah_file:
        try:
            l_bot = Image.open(logo_bawah_file).convert("RGBA")
            bbox = l_bot.getbbox()
            if bbox:
                l_bot = l_bot.crop(bbox)

            target_h = 42
            scale = target_h / l_bot.height
            target_w = int(l_bot.width * scale)
            l_bot = l_bot.resize((target_w, target_h), Image.Resampling.LANCZOS)

            pos_x = (1080 - target_w) // 2
            canvas_logos.alpha_composite(l_bot, (pos_x, 1799))
        except Exception as e:
            print(f"Error load Logo_bawah_video: {e}")

    path_logos = "overlay_logos.png"
    canvas_logos.save(path_logos)

    canvas_title = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    judul = state["selected_title"].strip()
    lines, font_title, f_size = get_video_title_lines(judul)
    y_title = 285 if len(lines) == 2 else 315
    line_spacing = int(f_size * 1.35)

    for line in lines:
        draw_video_title_with_stroke(
            canvas_title, y_title, line, font_title,
            text_color=(255, 255, 255, 255),
            stroke_color="#616264",
            stroke_w=6
        )
        y_title += line_spacing

    path_title = "overlay_title.png"
    canvas_title.save(path_title)

    return path_logos, path_title

# ==========================================
# 7. SISTEM MUSIK INSTRUMENTAL STUDIO ASLI
# ==========================================
def fetch_real_studio_instrumental(mood="chill", out_raw="downloaded_studio.mp3"):
    search_queries = {
        "urgent": [
            "cinematic+tension+instrumental",
            "dramatic+soundtrack+orchestra+instrumental",
            "suspense+cinematic+background+music"
        ],
        "somber": [
            "sad+solo+piano+instrumental",
            "melancholic+cello+piano+instrumental",
            "emotional+acoustic+piano+soundtrack"
        ],
        "upbeat": [
            "acoustic+folk+guitar+instrumental",
            "inspiring+acoustic+travel+instrumental",
            "warm+indie+folk+instrumental"
        ],
        "chill": [
            "fingerstyle+acoustic+guitar+nature",
            "calm+acoustic+mountain+instrumental",
            "peaceful+acoustic+guitar+solo"
        ]
    }

    q_list = search_queries.get(mood, search_queries["chill"])
    q_choice = random.choice(q_list)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

    try:
        api_url = (
            f"https://archive.org/advancedsearch.php?q=({q_choice})+AND+mediatype:(audio)"
            f"&fl[]=identifier&rows=20&output=json"
        )
        r = requests.get(api_url, headers=headers, timeout=12)
        if r.status_code == 200:
            docs = r.json().get("response", {}).get("docs", [])
            random.shuffle(docs)
            for doc in docs[:8]:
                ident = doc.get("identifier")
                if not ident:
                    continue
                meta_r = requests.get(f"https://archive.org/metadata/{ident}", headers=headers, timeout=10)
                if meta_r.status_code == 200:
                    files = meta_r.json().get("files", [])
                    mp3_files = [
                        f for f in files
                        if f.get("name", "").lower().endswith(".mp3")
                        and 80000 < int(f.get("size", 0) or 0) < 12000000
                    ]
                    random.shuffle(mp3_files)
                    for mf in mp3_files[:3]:
                        dl_url = f"https://archive.org/download/{ident}/{urllib.parse.quote(mf['name'])}"
                        if dl_url in state["used_audio_urls"]:
                            continue
                        aud_r = requests.get(dl_url, headers=headers, timeout=18)
                        if aud_r.status_code == 200 and len(aud_r.content) > 60000:
                            with open(out_raw, "wb") as f:
                                f.write(aud_r.content)
                            state["used_audio_urls"].append(dl_url)
                            return True
    except Exception as e:
        print(f"Archive Audio API info: {e}")

    return False

def karplus_strong_pluck(freq, duration_sec, sample_rate=44100, brightness=0.992):
    n_samples = int(sample_rate * duration_sec)
    N = max(2, int(sample_rate / float(freq)))
    ring_buf = [random.uniform(-0.6, 0.6) for _ in range(N)]
    for i in range(1, N):
        ring_buf[i] = 0.5 * (ring_buf[i] + ring_buf[i - 1])

    samples = [0.0] * n_samples
    for i in range(n_samples):
        samples[i] = ring_buf[i % N]
        avg = brightness * 0.5 * (ring_buf[i % N] + ring_buf[(i + 1) % N])
        ring_buf[i % N] = avg
    return samples

def generate_acoustic_plucked_score_wav(mood="chill", duration=6, out_wav="acoustic_score.wav"):
    sample_rate = 44100
    total_samples = int(sample_rate * duration)
    mix_left = [0.0] * total_samples
    mix_right = [0.0] * total_samples

    if mood == "urgent":
        note_pool = [
            [146.83, 220.00, 293.66, 349.23, 440.00],
            [164.81, 246.94, 329.63, 392.00, 493.88],
            [130.81, 196.00, 261.63, 311.13, 392.00]
        ]
        step_sec = random.choice([0.22, 0.25, 0.28])
        bright = 0.994
    elif mood == "somber":
        note_pool = [
            [110.00, 164.81, 220.00, 261.63, 329.63],
            [146.83, 220.00, 261.63, 349.23, 440.00],
            [130.81, 196.00, 246.94, 311.13, 392.00]
        ]
        step_sec = random.choice([0.55, 0.65, 0.75])
        bright = 0.988
    elif mood == "upbeat":
        note_pool = [
            [196.00, 246.94, 293.66, 392.00, 493.88],
            [261.63, 329.63, 392.00, 523.25, 659.25],
            [220.00, 277.18, 329.63, 440.00, 554.37]
        ]
        step_sec = random.choice([0.28, 0.32, 0.36])
        bright = 0.995
    else:
        note_pool = [
            [174.61, 220.00, 261.63, 349.23, 440.00],
            [196.00, 246.94, 293.66, 392.00, 493.88],
            [146.83, 220.00, 293.66, 369.99, 440.00]
        ]
        step_sec = random.choice([0.38, 0.42, 0.48])
        bright = 0.991

    scale = random.choice(note_pool)
    pattern = random.choice([
        [0, 2, 3, 4, 3, 2, 1, 2],
        [0, 1, 2, 4, 2, 1, 0, 3],
        [0, 3, 2, 4, 1, 3, 2, 0]
    ])

    t_cursor = 0.0
    step_idx = 0
    while t_cursor < duration - 0.2:
        start_idx = int(t_cursor * sample_rate)
        note_f = scale[pattern[step_idx % len(pattern)]]

        if t_cursor < 1.5:
            vel = 0.50 + 0.50 * (t_cursor / 1.5)
        elif t_cursor <= 4.5:
            vel = 1.15
        else:
            vel = max(0.20, 1.15 - 0.95 * ((t_cursor - 4.5) / 1.5))

        pluck_samples = karplus_strong_pluck(note_f, duration_sec=1.4, sample_rate=sample_rate, brightness=bright)
        pan_l = 0.85 if (step_idx % 2 == 0) else 0.55
        pan_r = 0.55 if (step_idx % 2 == 0) else 0.85

        for j, s_val in enumerate(pluck_samples):
            if start_idx + j >= total_samples:
                break
            mix_left[start_idx + j] += s_val * vel * pan_l
            mix_right[start_idx + j] += s_val * vel * pan_r

        if step_idx % 4 == 0:
            bass_samples = karplus_strong_pluck(scale[0] * 0.5, duration_sec=1.8, sample_rate=sample_rate, brightness=0.985)
            for j, b_val in enumerate(bass_samples):
                if start_idx + j >= total_samples:
                    break
                mix_left[start_idx + j] += b_val * vel * 0.65
                mix_right[start_idx + j] += b_val * vel * 0.65

        t_cursor += step_sec
        step_idx += 1

    with wave.open(out_wav, "w") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(total_samples):
            l_val = max(-0.95, min(0.95, mix_left[i]))
            r_val = max(-0.95, min(0.95, mix_right[i]))
            frames.extend(struct.pack("<hh", int(l_val * 32767), int(r_val * 32767)))
        wf.writeframes(frames)

    return out_wav

def get_audio_duration(filepath):
    try:
        cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", filepath]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
        return float(res.stdout.strip())
    except Exception:
        return 0.0

def prepare_mood_audio(mood="chill", duration=6, force_new=False):
    mood = str(mood).lower().strip() if mood else "chill"
    if mood not in ["urgent", "somber", "upbeat", "chill"]:
        mood = "chill"

    state["music_gen_count"] = state.get("music_gen_count", 0) + 1
    gen_idx = state["music_gen_count"]
    raw_audio = f"raw_studio_{mood}_{gen_idx}.mp3"
    processed_audio = f"ready_{mood}_{gen_idx}.mp3"

    af_cinematic = "afade=t=in:st=0:d=1.2,afade=t=out:st=4.7:d=1.3,loudnorm=I=-14:TP=-1.0:LRA=11"

    local_candidates = [f for f in os.listdir(".") if f.lower().startswith(f"bgm_{mood}") and f.lower().endswith(".mp3")]
    if local_candidates and not force_new:
        chosen_local = random.choice(local_candidates)
        res = subprocess.run(["ffmpeg", "-y", "-ss", "0", "-t", str(duration), "-i", chosen_local, "-af", af_cinematic, processed_audio])
        if res.returncode == 0 and os.path.exists(processed_audio):
            state["approved_bgm_path"] = processed_audio
            return processed_audio

    if fetch_real_studio_instrumental(mood=mood, out_raw=raw_audio):
        total_dur = get_audio_duration(raw_audio)
        max_start = max(0, int(total_dur - duration - 3))
        start_sec = random.randint(10, min(45, max_start)) if max_start > 12 else 0

        res = subprocess.run([
            "ffmpeg", "-y", "-ss", str(start_sec), "-t", str(duration), "-i", raw_audio,
            "-af", af_cinematic,
            processed_audio
        ])
        if res.returncode == 0 and os.path.exists(processed_audio):
            state["approved_bgm_path"] = processed_audio
            return processed_audio

    wav_file = f"plucked_{mood}_{gen_idx}.wav"
    generate_acoustic_plucked_score_wav(mood=mood, duration=duration, out_wav=wav_file)
    subprocess.run([
        "ffmpeg", "-y", "-i", wav_file,
        "-af", af_cinematic,
        processed_audio
    ], check=True)
    state["approved_bgm_path"] = processed_audio
    return processed_audio

def render_final_video(mode="pan_image", add_instrumental=True, bgm_override_path=None):
    c_src = state["custom_source_text"] if mode == "user_video" else None
    overlay_logos, overlay_title = create_video_overlays(custom_source=c_src)
    output_mp4 = "final_campersmagz_reel.mp4"
    mood_b = state["converter_data"].get("mood_musik") or "chill"
    state["last_add_bgm"] = add_instrumental

    if add_instrumental:
        if bgm_override_path and os.path.exists(bgm_override_path):
            bgm_p = bgm_override_path
        elif state.get("approved_bgm_path") and os.path.exists(state["approved_bgm_path"]):
            bgm_p = state["approved_bgm_path"]
        else:
            bgm_p = prepare_mood_audio(mood=mood_b, duration=6)
    else:
        bgm_p = None

    has_bgm = (bgm_p is not None and os.path.exists(bgm_p))
    filter_fade_title = "[2:v]format=rgba,fade=t=in:st=0:d=0.8:alpha=1[title_faded]"

    if mode == "pan_image":
        vid_bg = state["cover_source_img"] if os.path.exists(state["cover_source_img"]) else state["final_cover_img"]

        vf = (
            "[0:v]scale=1350:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920:(iw-ow)*t/6:(ih-oh)/2[bg];"
            f"[bg][1:v]overlay=0:0[with_logos];{filter_fade_title};"
            "[with_logos][title_faded]overlay=0:0[outv]"
        )
        cmd = [
            "ffmpeg", "-y", "-loop", "1", "-t", "6", "-i", vid_bg,
            "-loop", "1", "-t", "6", "-i", overlay_logos,
            "-loop", "1", "-t", "6", "-i", overlay_title
        ]
        if has_bgm:
            fc = vf + ";[3:a]volume=1.0[outa]"
            cmd += ["-i", bgm_p, "-filter_complex", fc, "-map", "[outv]", "-map", "[outa]"]
        else:
            cmd += ["-filter_complex", vf, "-map", "[outv]"]
        cmd += ["-t", "6", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-shortest", output_mp4]

    else:
        pa_cmd = ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", state["uploaded_video_path"]]
        probe_a = subprocess.run(pa_cmd, capture_output=True, text=True)
        vid_has_a = bool(probe_a.stdout.strip())

        vf = (
            "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920[bg];"
            f"[bg][1:v]overlay=0:0[with_logos];{filter_fade_title};"
            "[with_logos][title_faded]overlay=0:0[outv]"
        )
        cmd = [
            "ffmpeg", "-y",
            "-ss", "0", "-t", "6", "-i", state["uploaded_video_path"],
            "-loop", "1", "-t", "6", "-i", overlay_logos,
            "-loop", "1", "-t", "6", "-i", overlay_title
        ]
        if has_bgm:
            cmd += ["-i", bgm_p]
            if vid_has_a:
                fc = (
                    f"{vf};"
                    "[0:a]volume=0.65,afade=t=out:st=4.8:d=1.2[orig_a];"
                    "[3:a]volume=1.0[bgm];"
                    "[orig_a][bgm]amix=inputs=2:duration=first:dropout_transition=0,volume=1.4[outa]"
                )
            else:
                fc = f"{vf};[3:a]volume=1.0[outa]"
            cmd += ["-filter_complex", fc, "-map", "[outv]", "-map", "[outa]"]
        else:
            if vid_has_a:
                fc = f"{vf};[0:a]loudnorm=I=-14:TP=-1.0:LRA=11,afade=t=out:st=4.8:d=1.2[outa]"
                cmd += ["-filter_complex", fc, "-map", "[outv]", "-map", "[outa]"]
            else:
                cmd += ["-filter_complex", vf, "-map", "[outv]"]

        cmd += ["-t", "6", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-shortest", output_mp4]

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in proc.stdout:
        print(line, end="")
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError("FFmpeg gagal merender video 6 detik.")
    state["last_mp4_path"] = output_mp4
    return output_mp4

# ==========================================
# 8. PIPELINE OTOMATISASI PENUH AI -> LAST TOUCH
# ==========================================
def finalize_auto_pipeline():
    """Setelah teks & gambar siap, AI otomatis pilih format cover, bold, musik, render cover + video, lalu kirim Paket Final."""
    data = state["converter_data"]
    state["selected_title"] = data["opsi_judul"][0]
    state["cover_style"] = data.get("rekomendasi_format_cover", "1")
    state["bold_phrase"] = data.get("frasa_tebal", "") if state["cover_style"] in ["4", "5"] else ""
    state["video_mode"] = "pan_image"
    state["in_last_touch"] = True
    state["title_changed_in_lt"] = False
    state["music_gen_count"] = 0

    if state["cover_style"] == "5" and not os.path.exists(state["bg_illustration_img"]) and GEMINI_API_KEY:
        kw = data.get("kata_kunci_utama", "gunung berapi")
        generate_nano_banana_art(f"erupting volcano mountain smoke illustration {kw}", save_path=state["bg_illustration_img"])

    create_converter_cover()
    mood_b = data.get("mood_musik") or "chill"
    prepare_mood_audio(mood=mood_b, duration=6, force_new=False)
    mp4_path = render_final_video(mode="pan_image", add_instrumental=True, bgm_override_path=state.get("approved_bgm_path"))
    send_final_package(mp4_path)

def send_news_candidate():
    markup = InlineKeyboardMarkup()
    if state["current_idx"] < len(state["articles"]):
        art = state["articles"][state["current_idx"]]
        state["article"] = art
        markup.add(InlineKeyboardButton("⚡ Auto-Convert Paket Lengkap (Rekomendasi)", callback_data="news_auto"))
        markup.row(
            InlineKeyboardButton("🛠️ Mode Manual Step-by-Step", callback_data="news_accept"),
            InlineKeyboardButton("🔄 Berita Lain", callback_data="news_next")
        )
        markup.add(InlineKeyboardButton("✍️ Input / Upload Teks Berita Sendiri", callback_data="news_custom_text"))
        idx_num = state["current_idx"] + 1
        msg = f"📰 *KANDIDAT BERITA #{idx_num}*\n\n*{art.title}*\n\n🔗 {art.link}"
        safe_send_message(TELEGRAM_CHAT_ID, msg, reply_markup=markup)
    else:
        markup.add(InlineKeyboardButton("✍️ Input / Upload Teks Berita Sendiri", callback_data="news_custom_text"))
        markup.add(InlineKeyboardButton("❌ Tutup Sesi", callback_data="lt_finish"))
        safe_send_message(TELEGRAM_CHAT_ID, "⚠️ Semua kandidat berita otomatis sudah ditampilkan. Anda bisa memasukkan teks berita sendiri atau menutup sesi.", reply_markup=markup)

def process_custom_news_text(raw_text, auto_mode=True):
    """Memproses teks berita yang diinput/diupload manual oleh user."""
    clear_temp_media()
    clean_raw = raw_text.strip()
    first_line = clean_raw.splitlines()[0].strip()[:120]
    state["article"] = CustomArticle(title=first_line, summary=clean_raw[:500], link="")
    state["full_article_text"] = clean_raw[:4000]
    state["cta_choice"] = "otomatis"
    state["in_last_touch"] = False
    state["title_changed_in_lt"] = False
    state["music_gen_count"] = 0

    state["converter_data"] = generate_converter_content(state["article"])

    kw_search = state["converter_data"].get("judul") or state["converter_data"].get("kata_kunci_utama", "pendakian gunung")
    if not search_bing_fallback_image(kw_search):
        if not search_wikimedia_fallback_image(kw_search):
            ok, msg = generate_nano_banana_art(state["converter_data"].get("kata_kunci_utama", "pendaki gunung"))
            state["cover_photo_status"] = f"AI Nano Banana ({msg})" if ok else f"Gagal ambil foto ({msg})"

    if auto_mode:
        finalize_auto_pipeline()
    else:
        state["selected_title"] = state["converter_data"]["opsi_judul"][0]
        state["bold_phrase"] = ""
        state["cover_style"] = state["converter_data"].get("rekomendasi_format_cover", "1")
        cover_path = create_converter_cover()
        send_cover_preview(cover_path)

def send_cover_preview(cover_path):
    mood_raw = state["converter_data"].get("mood_musik") or "chill"
    mood_t = str(mood_raw).upper()
    cur_style_name = COVER_STYLES.get(str(state.get("cover_style", "1")), "Format 1")

    markup = InlineKeyboardMarkup()
    btn_keep_label = "✅ Terapkan & Kembali ke Paket Final" if state["in_last_touch"] else "✅ Kunci Cover Ini & Lanjut"
    markup.add(InlineKeyboardButton(btn_keep_label, callback_data="cover_keep"))
    markup.add(InlineKeyboardButton("🎨 Ganti Format Tata Letak Cover (5 Desain)", callback_data="cover_style_menu"))
    markup.add(InlineKeyboardButton("🍌 Generate Ilustrasi dengan Nano Banana", callback_data="cover_nano"))
    markup.add(InlineKeyboardButton("📤 Upload Foto Cover Sendiri", callback_data="cover_upload"))

    cap_txt = (
        f"📌 *Preview Cover CampersMagz*\n"
        f"📐 Format Aktif: `{cur_style_name}`\n"
        f"🖼️ Sumber Foto: `{state.get('cover_photo_status') or 'Tersedia'}`\n"
        f"🎵 Suasana Musik Berita: `{mood_t}`"
    )
    with open(cover_path, "rb") as ph:
        bot.send_photo(TELEGRAM_CHAT_ID, ph, caption=cap_txt, parse_mode="Markdown", reply_markup=markup)

def send_cover_style_options():
    markup = InlineKeyboardMarkup()
    for code, label in COVER_STYLES.items():
        prefix = "🔘 " if str(state.get("cover_style")) == code else "⚪ "
        markup.add(InlineKeyboardButton(f"{prefix}{label}", callback_data=f"setstyle_{code}"))

    txt = (
        "🎨 *PILIH FORMAT TATA LETAK COVER:*\n\n"
        "1️⃣ *Gamkonora*: Rata kiri, highlight nama gunung, foto kotak rounded.\n"
        "2️⃣ *Krincing*: Rata kiri, subjek foto di-cutout dengan lengkungan oval di bawah.\n"
        "3️⃣ *Gula Merah*: Rata tengah, highlight pada ujung sub-judul, gambar full ke bawah.\n"
        "4️⃣ *Sungai Qolbu*: Tanpa nama gunung besar, judul 2 baris tengah, tenda di baris 1, gambar memudar di atas.\n"
        "5️⃣ *Tragedi Dukono*: Tanpa nama gunung besar, judul 2 baris tengah, tenda di baris 2, subjek cutout komposit."
    )
    safe_send_message(TELEGRAM_CHAT_ID, txt, reply_markup=markup)

def send_title_options():
    markup = InlineKeyboardMarkup()
    opsi = state["converter_data"]["opsi_judul"]
    txt = "📌 *PILIH OPSI JUDUL VIDEO & COVER:*\n\n"
    for i, j in enumerate(opsi):
        txt += f"{i+1}. {j}\n"
        markup.add(InlineKeyboardButton(f"Pilih Judul #{i+1}", callback_data=f"title_{i}"))
    markup.add(InlineKeyboardButton("✍️ Buat Judul Sendiri", callback_data="title_custom"))
    safe_send_message(TELEGRAM_CHAT_ID, txt, reply_markup=markup)

def send_bold_options():
    frasa_ai = state["converter_data"].get("frasa_tebal", "").strip()
    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("⚪ Semua Reguler (Persis Gamkonora)", callback_data="bold_none"))
    if frasa_ai:
        markup.add(InlineKeyboardButton(f"✨ Rekomendasi AI ('{frasa_ai}')", callback_data="bold_ai"))
    markup.add(InlineKeyboardButton("📝 2 Kata Awal Ditebalkan (Gaya Sungai Qolbu)", callback_data="bold_first2"))
    markup.add(InlineKeyboardButton("📝 Baris Ke-2 Ditebalkan (Gaya Dukono)", callback_data="bold_line2"))
    markup.add(InlineKeyboardButton("✍️ Tulis Kata yang Mau Ditebalkan", callback_data="bold_custom"))

    txt = (
        f"🎨 *PILIH GAYA PENEGASAN (BOLD) SUB-JUDUL COVER:*\n\n"
        f"Judul Terpilih:\n*{state['selected_title']}*\n\n"
        f"Pilih gaya penebalan huruf pada judul cover:"
    )
    safe_send_message(TELEGRAM_CHAT_ID, txt, reply_markup=markup)

def send_caption_review():
    cap = build_full_article_text()
    markup = InlineKeyboardMarkup()
    btn_keep_label = "✅ Terapkan & Kembali ke Paket Final" if state["in_last_touch"] else "✅ Kunci Caption Ini"
    markup.row(
        InlineKeyboardButton(btn_keep_label, callback_data="cap_keep"),
        InlineKeyboardButton("🔄 Tulis Ulang Caption", callback_data="cap_regen")
    )
    markup.row(
        InlineKeyboardButton("📌 CTA: Save", callback_data="setcta_save"),
        InlineKeyboardButton("📤 CTA: Share", callback_data="setcta_share"),
        InlineKeyboardButton("💬 CTA: Komen", callback_data="setcta_komen"),
        InlineKeyboardButton("➕ CTA: Follow", callback_data="setcta_follow")
    )
    bot.send_message(TELEGRAM_CHAT_ID, f"📝 REVIEW CAPTION (STANDAR CAMPERSMAGZ - NEWS CONVERTER):\n\n{cap}", reply_markup=markup)

def send_music_preview_menu(bgm_file, custom_label=None):
    mood_raw = state["converter_data"].get("mood_musik") or "chill"
    mood_str = custom_label or str(mood_raw).upper()

    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("✅ Setuju & Render Video Sekarang", callback_data="music_approve"))
    markup.add(InlineKeyboardButton("🔄 Generate Musik Lain (Cari Lagu Baru)", callback_data="music_regen"))
    markup.row(
        InlineKeyboardButton("🚨 Urgent", callback_data="setmood_urgent"),
        InlineKeyboardButton("🕯️ Somber", callback_data="setmood_somber"),
        InlineKeyboardButton("🌤️ Upbeat", callback_data="setmood_upbeat"),
        InlineKeyboardButton("🌲 Chill", callback_data="setmood_chill")
    )
    markup.add(InlineKeyboardButton("📤 Upload Musik / Ekstrak dari Reels Sendiri", callback_data="music_upload_custom"))
    if state.get("video_mode") == "user_video":
        markup.add(InlineKeyboardButton("🔊 Batal & Gunakan Audio Asli Video", callback_data="bgm_no"))
    else:
        markup.add(InlineKeyboardButton("🔇 Render Video Tanpa Musik", callback_data="music_mute"))

    gen_no = state.get("music_gen_count", 1)
    mode_lbl = "Video Pan 6 Detik" if state.get("video_mode") == "pan_image" else "Video Unggahan Anda"
    cap = (
        f"🎧 *PREVIEW MUSIK INSTRUMENTAL #{gen_no}*\n"
        f"🎵 Suasana: `{mood_str}`\n"
        f"🎬 Target: `{mode_lbl}`\n\n"
        f"Silakan dengarkan terlebih dahulu. Jika belum cocok, klik *Generate Musik Lain* atau *Upload Musik Sendiri*:"
    )
    with open(bgm_file, "rb") as aud:
        bot.send_audio(
            TELEGRAM_CHAT_ID,
            aud,
            caption=cap,
            parse_mode="Markdown",
            title=f"CampersMagz {mood_str} #{gen_no}",
            performer="CampersMagz Studio Instrumental",
            reply_markup=markup
        )

def generate_and_send_music_preview(force_new=False):
    mood_raw = state["converter_data"].get("mood_musik") or "chill"
    mood_str = str(mood_raw).lower().strip()
    bgm_file = prepare_mood_audio(mood=mood_str, duration=6, force_new=force_new)
    send_music_preview_menu(bgm_file)

def finish_bold_step_and_route(status_caption):
    new_cov = create_converter_cover()
    if state["in_last_touch"]:
        if state.get("title_changed_in_lt"):
            safe_send_message(TELEGRAM_CHAT_ID, "⚙️ *Judul diperbarui! Merender ulang video agar teks overlay ikut sinkron...*")
            state["title_changed_in_lt"] = False
            mp4 = render_final_video(
                mode=state["video_mode"],
                add_instrumental=state["last_add_bgm"],
                bgm_override_path=state.get("approved_bgm_path")
            )
            send_final_package(mp4)
        else:
            send_final_package(state["last_mp4_path"])
    else:
        with open(new_cov, "rb") as ph:
            bot.send_photo(TELEGRAM_CHAT_ID, ph, caption=status_caption, parse_mode="Markdown")
        send_caption_review()

@bot.callback_query_handler(func=lambda call: True)
def handle_callbacks(call):
    try:
        data = call.data
        if data == "news_next":
            state["current_idx"] += 1
            bot.answer_callback_query(call.id, "Mencari berita lain...")
            send_news_candidate()

        elif data == "news_custom_text":
            reset_waiting_flags()
            state["waiting_for_custom_news"] = True
            bot.answer_callback_query(call.id, "Silakan kirim teks berita...")
            safe_send_message(
                TELEGRAM_CHAT_ID,
                "✍️ *INPUT TEKS BERITA SENDIRI (AUTO-CONVERT)*\n\n"
                "Silakan *copy-paste teks berita* langsung ke chat ini (atau kirim file `.txt`).\n"
                "AI akan langsung membuatkan Cover, Video 6s, Musik, & Caption siap finalisasi!"
            )

        elif data == "news_auto":
            bot.answer_callback_query(call.id, "Memproses paket lengkap otomatis...")
            safe_send_message(
                TELEGRAM_CHAT_ID,
                "⚡ *AUTO-CONVERT BERJALAN*\n"
                "Sedang mengekstrak artikel penuh, memilih foto/ilustrasi, menyusun caption CampersMagz, "
                "merender cover terbaik, dan menyiapkan video 6 detik + musik..."
            )
            scrape_full_article_and_image(state["article"])
            state["cta_choice"] = "otomatis"
            state["converter_data"] = generate_converter_content(state["article"])
            finalize_auto_pipeline()

        elif data == "news_accept":
            bot.answer_callback_query(call.id, "Memproses artikel penuh...")
            safe_send_message(TELEGRAM_CHAT_ID, "⏳ Mengekstrak isi artikel berita lengkap & menyusun draf CampersMagz...")
            scrape_full_article_and_image(state["article"])
            state["cta_choice"] = "otomatis"
            state["converter_data"] = generate_converter_content(state["article"])
            state["selected_title"] = state["converter_data"]["opsi_judul"][0]
            state["bold_phrase"] = ""
            state["cover_style"] = state["converter_data"].get("rekomendasi_format_cover", "1")
            state["in_last_touch"] = False
            state["title_changed_in_lt"] = False
            state["music_gen_count"] = 0
            cover_path = create_converter_cover()
            send_cover_preview(cover_path)

        elif data == "cover_style_menu":
            bot.answer_callback_query(call.id, "Pilih tata letak...")
            send_cover_style_options()

        elif data.startswith("setstyle_"):
            chosen = data.split("_")[1]
            state["cover_style"] = chosen
            bot.answer_callback_query(call.id, f"Format {chosen} dipilih!")
            safe_send_message(TELEGRAM_CHAT_ID, f"⏳ Merender ulang cover dengan *{COVER_STYLES[chosen]}*...")

            if chosen == "5" and not os.path.exists(state["bg_illustration_img"]) and GEMINI_API_KEY:
                kw = state["converter_data"].get("kata_kunci_utama", "gunung berapi")
                generate_nano_banana_art(f"erupting volcano mountain smoke illustration {kw}", save_path=state["bg_illustration_img"])

            cover_path = create_converter_cover()
            send_cover_preview(cover_path)

        elif data == "cover_nano":
            bot.answer_callback_query(call.id, "Menjalankan Nano Banana...")
            safe_send_message(TELEGRAM_CHAT_ID, "🎨 Sedang membuat Graphic Art dengan Nano Banana...")
            kw = state["converter_data"].get("kata_kunci_utama", "pendaki gunung")
            success, msg_detail = generate_nano_banana_art(kw)
            if success:
                state["cover_photo_status"] = f"AI Nano Banana ({msg_detail})"
                if state["cover_style"] in ["1", "2"]:
                    state["cover_style"] = "3"
                cover_path = create_converter_cover()
                safe_send_message(TELEGRAM_CHAT_ID, "✅ *Cover Nano Banana berhasil diperbarui!*")
                send_cover_preview(cover_path)
            else:
                safe_send_message(
                    TELEGRAM_CHAT_ID,
                    f"⚠️ *Nano Banana tidak dapat membuat gambar:*\n`{msg_detail}`\n\n"
                    "💡 *Solusi:* Silakan klik tombol *Upload Foto Cover Sendiri* di atas."
                )

        elif data == "cover_upload":
            reset_waiting_flags()
            state["waiting_for_cover_upload"] = True
            bot.answer_callback_query(call.id, "Silakan upload foto...")
            safe_send_message(
                TELEGRAM_CHAT_ID,
                "📤 *Silakan kirim/upload FOTO untuk cover sekarang.*\n\n"
                "💡 *PENTING:* Tuliskan sumber foto pada kolom *Caption* saat mengirim foto (contoh: `instagram/@pendaki_lawu` atau `kompas.com`)."
            )

        elif data == "cover_keep":
            bot.answer_callback_query(call.id, "Cover dikunci!")
            if state["in_last_touch"]:
                if state["video_mode"] == "pan_image":
                    safe_send_message(TELEGRAM_CHAT_ID, "⚙️ *Cover diperbarui! Merender ulang video Pan agar sinkron...*")
                    mp4 = render_final_video(
                        mode="pan_image",
                        add_instrumental=state["last_add_bgm"],
                        bgm_override_path=state.get("approved_bgm_path")
                    )
                    send_final_package(mp4)
                else:
                    send_final_package(state["last_mp4_path"])
            else:
                send_title_options()

        elif data.startswith("title_"):
            if data == "title_custom":
                reset_waiting_flags()
                state["waiting_for_custom_title"] = True
                bot.answer_callback_query(call.id, "Tulis judul Anda...")
                safe_send_message(TELEGRAM_CHAT_ID, "✏️ *Silakan kirimkan teks judul buatan Anda sendiri:*")
            else:
                idx = int(data.split("_")[1])
                state["selected_title"] = state["converter_data"]["opsi_judul"][idx]
                if state["in_last_touch"]:
                    state["title_changed_in_lt"] = True
                bot.answer_callback_query(call.id, "Judul dipilih!")
                send_bold_options()

        elif data == "bold_none":
            state["bold_phrase"] = ""
            bot.answer_callback_query(call.id, "Semua reguler diterapkan!")
            finish_bold_step_and_route("✅ *Tampilan Cover Terbaru (Semua Reguler)*")

        elif data == "bold_ai":
            state["bold_phrase"] = state["converter_data"].get("frasa_tebal", "")
            bot.answer_callback_query(call.id, "Bold AI diterapkan!")
            finish_bold_step_and_route("✅ *Tampilan Cover Terbaru (Bold Rekomendasi AI)*")

        elif data == "bold_first2":
            words_all = state["selected_title"].split()
            state["bold_phrase"] = " ".join(words_all[:2])
            bot.answer_callback_query(call.id, "2 kata awal ditebalkan!")
            finish_bold_step_and_route("✅ *Tampilan Cover Terbaru (2 Kata Awal Tebal)*")

        elif data == "bold_line2":
            lines, _ = format_cover_headline_lines(state["selected_title"], max_w=885)
            state["bold_phrase"] = lines[1] if len(lines) > 1 else lines[0]
            bot.answer_callback_query(call.id, "Baris 2 ditebalkan!")
            finish_bold_step_and_route("✅ *Tampilan Cover Terbaru (Baris ke-2 Tebal)*")

        elif data == "bold_custom":
            reset_waiting_flags()
            state["waiting_for_custom_bold"] = True
            bot.answer_callback_query(call.id, "Ketik kata tebal...")
            safe_send_message(
                TELEGRAM_CHAT_ID,
                "✍️ *Ketikkan kata/frasa dari judul yang ingin Anda buat tebal:*\n"
                f"(Judul saat ini: `{state['selected_title']}`)"
            )

        elif data == "cap_regen":
            bot.answer_callback_query(call.id, "Menulis ulang caption...")
            keep_title = state["selected_title"]
            state["converter_data"] = generate_converter_content(state["article"])
            state["selected_title"] = keep_title
            send_caption_review()

        elif data.startswith("setcta_"):
            chosen_cta = data.split("_")[1]
            state["cta_choice"] = chosen_cta
            bot.answer_callback_query(call.id, f"Mengubah CTA ke {chosen_cta.upper()}...")
            keep_title = state["selected_title"]
            state["converter_data"] = generate_converter_content(state["article"])
            state["selected_title"] = keep_title
            send_caption_review()

        elif data == "cap_keep":
            bot.answer_callback_query(call.id, "Caption dikunci!")
            if state["in_last_touch"]:
                send_final_package(state["last_mp4_path"])
            else:
                markup = InlineKeyboardMarkup()
                markup.row(
                    InlineKeyboardButton("🎞️ Tidak Upload Video (Pan 6s)", callback_data="vid_no_upload"),
                    InlineKeyboardButton("📤 Upload Video (Auto 6s)", callback_data="vid_upload")
                )
                safe_send_message(TELEGRAM_CHAT_ID, "🎬 *PILIH OPSI PEMBUATAN VIDEO:*", reply_markup=markup)

        elif data == "vid_no_upload":
            state["video_mode"] = "pan_image"
            bot.answer_callback_query(call.id, "Menyiapkan preview musik...")
            safe_send_message(TELEGRAM_CHAT_ID, "🎼 *Mencari & menyiapkan preview musik instrumen asli (Gitar Akustik / Piano / Strings)...*")
            generate_and_send_music_preview(force_new=False)

        elif data == "vid_upload":
            reset_waiting_flags()
            state["waiting_for_video_upload"] = True
            state["video_mode"] = "user_video"
            bot.answer_callback_query(call.id, "Silakan upload video...")
            safe_send_message(TELEGRAM_CHAT_ID, "📤 *Silakan upload video Anda (otomatis di-crop 6 detik awal).* Tulis sumber di Caption.")

        elif data == "bgm_yes":
            state["video_mode"] = "user_video"
            bot.answer_callback_query(call.id, "Menyiapkan preview musik...")
            safe_send_message(TELEGRAM_CHAT_ID, "🎼 *Mencari & menyiapkan preview musik instrumen asli untuk video Anda...*")
            generate_and_send_music_preview(force_new=False)

        elif data == "bgm_no":
            bot.answer_callback_query(call.id, "Menggunakan audio asli video...")
            safe_send_message(TELEGRAM_CHAT_ID, "⚙️ *Merender video 6 detik dengan mempertahankan suara/musik asli dari video Anda...*")
            mp4 = render_final_video(mode="user_video", add_instrumental=False)
            send_final_package(mp4)

        elif data == "music_regen":
            bot.answer_callback_query(call.id, "Mencari lagu instrumental baru...")
            safe_send_message(TELEGRAM_CHAT_ID, "🔄 *Mengambil lagu instrumen studio lainnya...*")
            generate_and_send_music_preview(force_new=True)

        elif data.startswith("setmood_"):
            new_mood = data.split("_")[1]
            state["converter_data"]["mood_musik"] = new_mood
            bot.answer_callback_query(call.id, f"Mood diubah ke {new_mood.upper()}!")
            safe_send_message(TELEGRAM_CHAT_ID, f"🎭 *Mengubah suasana ke {new_mood.upper()} & mencari lagu instrumen baru...*")
            generate_and_send_music_preview(force_new=True)

        elif data == "music_upload_custom":
            reset_waiting_flags()
            state["waiting_for_audio_upload"] = True
            bot.answer_callback_query(call.id, "Silakan kirim musik/video...")
            safe_send_message(
                TELEGRAM_CHAT_ID,
                "📤 *Silakan kirim file Audio (.mp3/.m4a) ATAU kirim Video Reels lama @campersmagz yang musiknya ingin Anda pakai!* "
                "(Bot akan otomatis mengekstrak musik 6 detiknya)."
            )

        elif data == "music_approve":
            bot.answer_callback_query(call.id, "Musik disetujui! Merender video...")
            v_mode = state.get("video_mode", "pan_image")
            mood = str(state["converter_data"].get("mood_musik") or "chill").upper()
            safe_send_message(TELEGRAM_CHAT_ID, f"⚙️ *Musik disetujui! Sedang merender video 6 detik dengan musik ({mood})...*")
            mp4 = render_final_video(mode=v_mode, add_instrumental=True, bgm_override_path=state.get("approved_bgm_path"))
            send_final_package(mp4)

        elif data == "music_mute":
            bot.answer_callback_query(call.id, "Merender tanpa musik...")
            v_mode = state.get("video_mode", "pan_image")
            safe_send_message(TELEGRAM_CHAT_ID, "⚙️ *Merender video 6 detik tanpa musik latar...*")
            mp4 = render_final_video(mode=v_mode, add_instrumental=False)
            send_final_package(mp4)

        elif data == "lt_title":
            bot.answer_callback_query(call.id, "Ubah Judul...")
            send_title_options()

        elif data == "lt_bold":
            state["title_changed_in_lt"] = False
            bot.answer_callback_query(call.id, "Ubah Gaya Bold...")
            send_bold_options()

        elif data == "lt_cover_style":
            bot.answer_callback_query(call.id, "Ubah Format Cover...")
            send_cover_style_options()

        elif data == "lt_cover_photo":
            bot.answer_callback_query(call.id, "Ubah Foto Cover...")
            send_cover_preview(state["final_cover_img"])

        elif data == "lt_caption":
            bot.answer_callback_query(call.id, "Edit Caption / CTA...")
            send_caption_review()

        elif data == "lt_music":
            bot.answer_callback_query(call.id, "Ganti Musik...")
            safe_send_message(TELEGRAM_CHAT_ID, "🎼 *Menyiapkan variasi musik instrumental baru...*")
            generate_and_send_music_preview(force_new=True)

        elif data == "lt_video":
            bot.answer_callback_query(call.id, "Ganti Video...")
            markup = InlineKeyboardMarkup()
            markup.row(
                InlineKeyboardButton("🎞️ Tidak Upload Video (Pan 6s)", callback_data="vid_no_upload"),
                InlineKeyboardButton("📤 Upload Video (Auto 6s)", callback_data="vid_upload")
            )
            safe_send_message(TELEGRAM_CHAT_ID, "🎬 *PILIH OPSI VIDEO BARU:*", reply_markup=markup)

        elif data == "lt_skip":
            state["current_idx"] += 1
            state["in_last_touch"] = False
            bot.answer_callback_query(call.id, "Skip ke berita berikutnya...")
            send_news_candidate()

        elif data == "lt_finish":
            bot.answer_callback_query(call.id, "Sesi ditutup!")
            safe_send_message(TELEGRAM_CHAT_ID, "🎉 *Selesai!* Konten siap upload & sesi ditutup dengan aman.")
            bot.stop_polling()

    except Exception as e:
        print(f"Callback error: {e}")
        safe_send_message(TELEGRAM_CHAT_ID, f"⚠️ Terjadi kendala teknis: {e}", parse_mode=None)

@bot.message_handler(content_types=["text"])
def handle_user_text_inputs(message):
    if state.get("waiting_for_custom_news"):
        raw_news = message.text.strip()
        if len(raw_news) < 30:
            safe_send_message(TELEGRAM_CHAT_ID, "⚠️ Teks berita terlalu singkat. Silakan kirimkan isi berita yang lebih lengkap.")
            return
        state["waiting_for_custom_news"] = False
        safe_send_message(TELEGRAM_CHAT_ID, "⚡ *Teks berita diterima!* Sedang auto-convert Cover, Video 6s, Musik, & Caption...")
        try:
            process_custom_news_text(raw_news, auto_mode=True)
        except Exception as e:
            safe_send_message(TELEGRAM_CHAT_ID, f"⚠️ Gagal memproses teks berita: {e}", parse_mode=None)
        return

    if state["waiting_for_custom_title"]:
        user_title = message.text.strip()
        state["selected_title"] = user_title
        state["waiting_for_custom_title"] = False
        if state["in_last_touch"]:
            state["title_changed_in_lt"] = True
        safe_send_message(TELEGRAM_CHAT_ID, f"✅ *Judul ditetapkan:* `{user_title}`")
        send_bold_options()
        return

    if state["waiting_for_custom_bold"]:
        user_bold = message.text.strip()
        state["bold_phrase"] = user_bold
        state["waiting_for_custom_bold"] = False
        finish_bold_step_and_route(f"✅ Cover Diperbarui: Kata '{user_bold}' berhasil ditebalkan!")
        return

@bot.message_handler(content_types=["photo"])
def handle_user_cover_photo(message):
    if not state["waiting_for_cover_upload"]:
        return
    try:
        safe_send_message(TELEGRAM_CHAT_ID, "⏳ Mengunduh foto cover & menyusun ulang...")
        f_info = bot.get_file(message.photo[-1].file_id)
        file_url = f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{f_info.file_path}"
        r = requests.get(file_url, timeout=45)
        with open(state["cover_source_img"], "wb") as f:
            f.write(r.content)

        if message.caption and message.caption.strip():
            raw_cap = message.caption.strip()
            clean_cap = re.sub(r'^(?:foto|photo)\s*:\s*', '', raw_cap, flags=re.IGNORECASE).strip()
            state["custom_cover_source"] = clean_cap
        else:
            state["custom_cover_source"] = ""

        state["has_cover_photo"] = True
        state["cover_photo_status"] = "Upload Manual User"
        state["is_ai_art"] = False
        state["waiting_for_cover_upload"] = False
        new_cov = create_converter_cover()

        src_info = f" (Sumber: {state['custom_cover_source']})" if state["custom_cover_source"] else ""
        safe_send_message(TELEGRAM_CHAT_ID, f"✅ Foto cover berhasil dipasang!{src_info}", parse_mode=None)
        send_cover_preview(new_cov)
    except Exception as e:
        safe_send_message(TELEGRAM_CHAT_ID, f"⚠️ Gagal memproses foto: {e}", parse_mode=None)

@bot.message_handler(content_types=["audio", "voice"])
def handle_user_custom_audio(message):
    if not state.get("waiting_for_audio_upload"):
        return
    try:
        safe_send_message(TELEGRAM_CHAT_ID, "⏳ Mengunduh & memproses musik pilihan Anda...")
        aud_obj = message.audio or message.voice
        f_info = bot.get_file(aud_obj.file_id)
        file_url = f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{f_info.file_path}"
        r = requests.get(file_url, timeout=60)
        raw_custom = "user_custom_raw_audio.mp3"
        with open(raw_custom, "wb") as f:
            f.write(r.content)

        state["music_gen_count"] = state.get("music_gen_count", 0) + 1
        out_custom = f"ready_custom_{state['music_gen_count']}.mp3"
        af_cinematic = "afade=t=in:st=0:d=0.8,afade=t=out:st=4.7:d=1.3,loudnorm=I=-14:TP=-1.0:LRA=11"
        subprocess.run(["ffmpeg", "-y", "-ss", "0", "-t", "6", "-i", raw_custom, "-af", af_cinematic, out_custom], check=True)

        state["waiting_for_audio_upload"] = False
        state["approved_bgm_path"] = out_custom
        send_music_preview_menu(out_custom, custom_label="CUSTOM PILIHAN ANDA")
    except Exception as e:
        safe_send_message(TELEGRAM_CHAT_ID, f"⚠️ Gagal memproses audio: {e}", parse_mode=None)

@bot.message_handler(content_types=["video", "document"])
def handle_user_video(message):
    if state.get("waiting_for_custom_news") and message.document:
        try:
            f_name = (message.document.file_name or "").lower()
            if f_name.endswith(".txt") or (message.document.mime_type or "").startswith("text/"):
                f_info = bot.get_file(message.document.file_id)
                file_url = f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{f_info.file_path}"
                r = requests.get(file_url, timeout=30)
                raw_news = r.content.decode("utf-8", errors="ignore").strip()
                state["waiting_for_custom_news"] = False
                safe_send_message(TELEGRAM_CHAT_ID, "⚡ *File teks berita diterima!* Sedang auto-convert paket lengkap...")
                process_custom_news_text(raw_news, auto_mode=True)
                return
        except Exception as e:
            safe_send_message(TELEGRAM_CHAT_ID, f"⚠️ Gagal membaca file teks: {e}", parse_mode=None)
            return

    if state.get("waiting_for_audio_upload"):
        try:
            vid_obj = message.video or message.document
            safe_send_message(TELEGRAM_CHAT_ID, "⏳ Mengekstrak musik instrumental dari video yang Anda kirim...")
            f_info = bot.get_file(vid_obj.file_id)
            file_url = f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{f_info.file_path}"
            r = requests.get(file_url, timeout=60)
            raw_vid_aud = "temp_vid_for_audio.mp4"
            with open(raw_vid_aud, "wb") as f:
                f.write(r.content)

            state["music_gen_count"] = state.get("music_gen_count", 0) + 1
            out_custom = f"ready_custom_{state['music_gen_count']}.mp3"
            af_cinematic = "afade=t=in:st=0:d=0.6,afade=t=out:st=4.7:d=1.3,loudnorm=I=-14:TP=-1.0:LRA=11"
            subprocess.run(["ffmpeg", "-y", "-ss", "0", "-t", "6", "-i", raw_vid_aud, "-vn", "-af", af_cinematic, out_custom], check=True)

            state["waiting_for_audio_upload"] = False
            state["approved_bgm_path"] = out_custom
            send_music_preview_menu(out_custom, custom_label="EKSTRAK REELS ANDA")
            return
        except Exception as e:
            safe_send_message(TELEGRAM_CHAT_ID, f"⚠️ Gagal mengekstrak audio dari video: {e}", parse_mode=None)
            return

    if not state["waiting_for_video_upload"]:
        return
    try:
        vid_obj = message.video or (message.document if message.document and (message.document.mime_type or "").startswith("video/") else None)
        if not vid_obj:
            safe_send_message(TELEGRAM_CHAT_ID, "⚠️ Berkas yang Anda kirim bukan file video yang valid. Silakan kirim file video (.mp4).")
            return

        safe_send_message(TELEGRAM_CHAT_ID, "⏳ Mengunduh video Anda (otomatis di-crop 6 detik awal)...")
        f_info = bot.get_file(vid_obj.file_id)
        file_url = f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{f_info.file_path}"
        r = requests.get(file_url, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"Gagal mengunduh berkas dari server Telegram (HTTP {r.status_code})")

        with open(state["uploaded_video_path"], "wb") as f:
            f.write(r.content)

        sumber_val = state["converter_data"].get("sumber") or state["converter_data"].get("sumber_media") or "Media"
        s_raw = message.caption.strip() if message.caption else sumber_val
        if not s_raw.lower().startswith(("video:", "foto:")):
            s_raw = f"Video: {s_raw}"
        state["custom_source_text"] = s_raw
        state["waiting_for_video_upload"] = False
        state["video_mode"] = "user_video"

        mood_raw = state["converter_data"].get("mood_musik") or "chill"
        mood = str(mood_raw).upper()

        markup = InlineKeyboardMarkup()
        markup.add(InlineKeyboardButton(f"🎵 Gunakan Generate Musik Instrumental ({mood})", callback_data="bgm_yes"))
        markup.add(InlineKeyboardButton("🔊 Tetap Gunakan Musik/Audio Asli Video", callback_data="bgm_no"))

        safe_send_message(
            TELEGRAM_CHAT_ID,
            "✅ *Video berhasil diterima!*\n\n"
            "🎶 *Pilih pengaturan musik untuk video Anda:*\n"
            "• Jika pilih *Generate Musik Instrumental*, Anda akan mendengarkan preview musiknya terlebih dahulu.\n"
            "• Jika pilih *Tetap Gunakan Musik/Audio Asli Video*, video langsung diedit menggunakan suara bawaan video Anda.",
            reply_markup=markup
        )

    except Exception as e:
        print(f"Error handle_user_video: {e}")
        safe_send_message(
            TELEGRAM_CHAT_ID,
            f"⚠️ Gagal memproses video unggahan: {e}\n\n"
            "💡 Silakan coba kirim ulang videonya atau pilih opsi Tidak Upload Video (Pan 6s).",
            parse_mode=None
        )

def send_final_package(mp4_path):
    state["in_last_touch"] = True
    state["last_mp4_path"] = mp4_path

    full_text = build_full_article_text()
    judul_unicode = to_unicode_bold(state["selected_title"].strip())
    with open(state["final_cover_img"], "rb") as cov:
        bot.send_photo(TELEGRAM_CHAT_ID, cov, caption="✅ COVER FINAL")

    sumber_val = state["converter_data"].get("sumber") or state["converter_data"].get("sumber_media") or "Media"
    v_cap = f"{judul_unicode}\n\nSumber: {sumber_val}"
    with open(mp4_path, "rb") as vid:
        bot.send_video(TELEGRAM_CHAT_ID, vid, caption=v_cap)

    bot.send_message(TELEGRAM_CHAT_ID, f"📝 CAPTION SIAP POSTING (TINGGAL SALIN):\n\n{full_text}")

    cur_style = COVER_STYLES.get(str(state.get("cover_style", "1")), "Format 1")
    mood_str = str(state["converter_data"].get("mood_musik") or "chill").upper()
    photo_info = state.get("cover_photo_status") or "Tersedia"

    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("✅ Siap Up! Selesai & Tutup Sesi", callback_data="lt_finish"))
    markup.add(InlineKeyboardButton("⏭️ Tolak / Skip ke Berita Lain", callback_data="lt_skip"))
    markup.row(
        InlineKeyboardButton("✏️ Ganti Judul", callback_data="lt_title"),
        InlineKeyboardButton("🔠 Ganti Gaya Bold", callback_data="lt_bold")
    )
    markup.row(
        InlineKeyboardButton("📐 Format Cover (5)", callback_data="lt_cover_style"),
        InlineKeyboardButton("🖼️ Ganti Foto Cover", callback_data="lt_cover_photo")
    )
    markup.row(
        InlineKeyboardButton("📝 Edit Caption / CTA", callback_data="lt_caption"),
        InlineKeyboardButton("🎵 Ganti Musik", callback_data="lt_music")
    )
    markup.add(InlineKeyboardButton("🎬 Ganti Video (Pan / Upload Baru)", callback_data="lt_video"))

    safe_send_message(
        TELEGRAM_CHAT_ID,
        "✨ *LAST TOUCH — PAKET BERITA SIAP FINALISASI*\n\n"
        f"📐 Format Cover: `{cur_style}`\n"
        f"🖼️ Foto Cover: `{photo_info}`\n"
        f"🎵 Musik Video: `{mood_str}`\n\n"
        "Tinggal cek Cover, Video, dan Caption di atas. Jika sudah cocok klik *Siap Up!*, atau pilih tombol revisi di bawah:",
        reply_markup=markup
    )

if __name__ == "__main__":
    fetch_articles()
    send_news_candidate()
    bot.infinity_polling(timeout=20, long_polling_timeout=10)
