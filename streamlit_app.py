"""کارآگاه یخچال، نسخه Streamlit."""
import hmac
import io
import json
import os
import threading
import time
from pathlib import Path

import streamlit as st
from google import genai
from google.genai import errors, types
from PIL import Image, ImageOps

MAX_IMAGES = 15
MAX_EDGE = 1280
PROMPT = (Path(__file__).parent / "prompt_fa.txt").read_text(encoding="utf-8")
DIFFICULTY = {"easy": "آسان", "medium": "متوسط", "hard": "سخت"}

st.set_page_config(page_title="کارآگاه یخچال", page_icon="🕵️")
st.markdown(
    """<style>
@import url('https://fonts.googleapis.com/css2?family=Vazirmatn:wght@400;700;800&display=swap');
.stApp, .stApp p, .stApp li, .stApp h1, .stApp h2, .stApp h3, .stApp button, .stApp input
  { font-family: Vazirmatn, Tahoma, sans-serif; }
[data-testid="stMainBlockContainer"] { direction: rtl; text-align: right; }
</style>""",
    unsafe_allow_html=True,
)


def setting(name, default=""):
    try:
        if name in st.secrets:
            return str(st.secrets[name]).strip()
    except FileNotFoundError:
        pass
    return os.environ.get(name, default).strip()


@st.cache_resource
def shared_hits():
    # مشترک بین همه بازدیدکننده‌ها (Streamlit آی‌پی قابل اعتماد نمی‌دهد)
    return {"analyze": [], "login": [], "lock": threading.Lock()}


def allow(kind, limit):
    store, now = shared_hits(), time.time()
    with store["lock"]:
        store[kind] = [t for t in store[kind] if now - t < 3600]
        if len(store[kind]) >= limit:
            return False
        store[kind].append(now)
        return True


def shrink(uploaded):
    img = ImageOps.exif_transpose(Image.open(uploaded)).convert("RGB")
    img.thumbnail((MAX_EDGE, MAX_EDGE))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return buf.getvalue()


def analyze(images, api_key):
    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=120_000))
    models = [setting("GEMINI_MODEL"), "gemini-3.8-flash", "gemini-flash-latest",
              "gemini-3.5-flash-lite", "gemini-flash-lite-latest"]
    parts = [types.Part.from_bytes(data=b, mime_type="image/jpeg") for b in images]
    last = None
    for model in dict.fromkeys(m for m in models if m):
        try:
            res = client.models.generate_content(
                model=model,
                contents=parts + [PROMPT],
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
            data = json.loads(res.text or "")
            if not isinstance(data, dict):
                raise ValueError("unexpected JSON")
            return data
        except errors.APIError as e:
            last = e
            if e.code not in (404, 429, 500, 503):
                break
        except ValueError as e:
            last = e
    raise last


def show(data):
    if data.get("useSoon"):
        st.warning("این‌ها را زودتر مصرف کن: " + "، ".join(map(str, data["useSoon"])), icon="⏰")

    st.subheader("مواد شناسایی‌شده")
    items = data.get("ingredients") or []
    if not items:
        st.info("چیزی تشخیص داده نشد. عکس واضح‌تر با نور بهتر بگیر.")
    for ing in items:
        conf = ing.get("confidence")
        conf = f" (اطمینان {round(conf * 100)}٪)" if isinstance(conf, (int, float)) else ""
        note = f": {ing['notes']}" if ing.get("notes") else ""
        st.text(f"• {ing.get('name', 'نامشخص')}{conf}{note}")

    st.subheader("پیشنهاد غذا")
    for r in data.get("recipes") or []:
        with st.expander(str(r.get("name", "غذای بی‌نام"))):
            st.text(str(r.get("description", "")))
            level = DIFFICULTY.get(r.get("difficulty"), "")
            st.text(" | ".join(x for x in (str(r.get("estimatedTime", "")), level) if x))
            st.text("داری: " + ("، ".join(map(str, r.get("availableIngredients") or [])) or "—"))
            st.text("لازم داری: " + ("، ".join(map(str, r.get("missingIngredients") or [])) or "هیچ"))
            for i, step in enumerate(r.get("instructions") or [], 1):
                st.text(f"{i}. {step}")

    if data.get("analysisNotes"):
        st.text("📝 " + str(data["analysisNotes"]))


st.title("🕵️ کارآگاه یخچال")
st.write("از یخچالت عکس بگیر، بفهم امشب چی بپزی.")

api_key = setting("GEMINI_API_KEY")
if not api_key:
    st.error("کلید GEMINI_API_KEY در Secrets تنظیم نشده است.")
    st.stop()

access_code = setting("ACCESS_CODE")
if access_code and not st.session_state.get("unlocked"):
    with st.form("login"):
        code = st.text_input("رمز دسترسی", type="password")
        sent = st.form_submit_button("ورود")
    if sent:
        if not allow("login", 20):
            st.error("تلاش‌های ورود زیاد بوده. یک ساعت دیگر امتحان کن.")
        elif hmac.compare_digest(code.encode(), access_code.encode()):
            st.session_state.unlocked = True
            st.rerun()
        else:
            st.error("رمز درست نیست.")
    st.stop()

round_no = st.session_state.setdefault("round", 0)
files = st.file_uploader(
    f"عکس‌های یخچال یا کابینت (حداکثر {MAX_IMAGES} عکس؛ روی گوشی می‌توانی مستقیم عکس بگیری)",
    type=["jpg", "jpeg", "png", "webp"],
    accept_multiple_files=True,
    key=f"files-{round_no}",
)
if len(files) > MAX_IMAGES:
    st.error(f"حداکثر {MAX_IMAGES} عکس مجاز است.")
elif files:
    st.image(files, width=110)
    if st.button("شروع بررسی یخچال", type="primary"):
        st.session_state.pop("result", None)
        if not allow("analyze", int(setting("RATE_LIMIT_PER_HOUR", "30"))):
            st.error("سقف درخواست در این ساعت پر شده.")
        else:
            try:
                with st.spinner("کارآگاه دارد سرنخ‌ها را بررسی می‌کند…"):
                    st.session_state.result = analyze([shrink(f) for f in files], api_key)
            except Exception as e:  # جزئیات فقط در لاگ سرور
                print("analyze failed:", repr(e))
                if getattr(e, "code", None) == 429:
                    st.error("سهمیه API پر شده. چند دقیقه بعد دوباره امتحان کن.")
                else:
                    st.error("تحلیل عکس‌ها انجام نشد. دوباره تلاش کن.")

if "result" in st.session_state:
    show(st.session_state.result)
    if st.button("بررسی عکس‌های جدید"):
        st.session_state.pop("result")
        st.session_state.round += 1
        st.rerun()

st.caption("تشخیص از روی عکس است؛ تاریخ انقضا و سالم بودن مواد را خودت بررسی کن.")
