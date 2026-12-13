"""کارآگاه یخچال، نسخه Streamlit."""
import base64
import io
import json
import re
import urllib.error
import urllib.request
from pathlib import Path

import streamlit as st
from google import genai
from google.genai import errors, types
from PIL import Image, ImageOps

MAX_IMAGES = 15
MAX_EDGE = 1280
GEMINI_MODELS = ["gemini-3.8-flash", "gemini-flash-latest",
                 "gemini-3.5-flash-lite", "gemini-flash-lite-latest"]
OPENROUTER = "https://openrouter.ai/api/v1"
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


# کلید فقط در localStorage مرورگر خود کاربر ذخیره می‌شود، نه روی سرور
READ_KEYS = st.components.v2.component("fridet_read_keys", js="""
export default function ({ data, setStateValue }) {
  if (data.ready) return;
  const saved = {};
  for (const name of ["Gemini", "OpenRouter"]) {
    try { saved[name] = localStorage.getItem("fridet-key-" + name) || ""; }
    catch { saved[name] = ""; }
  }
  setStateValue("saved", saved);
}
""")
WRITE_KEYS = st.components.v2.component("fridet_write_keys", js="""
export default function ({ data }) {
  for (const [name, value] of Object.entries(data)) {
    try {
      if (value) localStorage.setItem("fridet-key-" + name, value);
      else localStorage.removeItem("fridet-key-" + name);
    } catch {}
  }
}
""")


def shrink(uploaded):
    img = ImageOps.exif_transpose(Image.open(uploaded)).convert("RGB")
    img.thumbnail((MAX_EDGE, MAX_EDGE))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return buf.getvalue()


def parse_json(text):
    match = re.search(r"\{.*\}", text or "", re.S)
    data = json.loads(match.group(0) if match else "")
    if not isinstance(data, dict):
        raise ValueError("unexpected JSON")
    return data


def analyze_gemini(images, api_key):
    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=120_000))
    parts = [types.Part.from_bytes(data=b, mime_type="image/jpeg") for b in images]
    last = None
    for model in GEMINI_MODELS:
        try:
            res = client.models.generate_content(
                model=model,
                contents=parts + [PROMPT],
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
            return parse_json(res.text)
        except errors.APIError as e:
            last = e
            if e.code not in (404, 429, 500, 503):
                break
        except ValueError as e:
            last = e
    raise last


@st.cache_data(ttl=3600, show_spinner=False)
def openrouter_models():
    """مدل‌های تصویرخوان OpenRouter؛ رایگان‌ها اول. این فهرست کلید لازم ندارد."""
    with urllib.request.urlopen(f"{OPENROUTER}/models", timeout=20) as res:
        catalog = json.load(res)["data"]
    found = {}
    for m in catalog:
        arch = m.get("architecture") or {}
        if "image" in arch.get("input_modalities", []) and "text" in arch.get("output_modalities", []):
            price = m.get("pricing") or {}
            found[m["id"]] = all(str(price.get(k)) == "0" for k in ("prompt", "completion"))
    return dict(sorted(found.items(), key=lambda x: (not x[1], x[0])))


def analyze_openrouter(images, api_key, model):
    content = [{"type": "text", "text": PROMPT}]
    for b in images:
        url = "data:image/jpeg;base64," + base64.b64encode(b).decode()
        content.append({"type": "image_url", "image_url": {"url": url}})
    req = urllib.request.Request(
        f"{OPENROUTER}/chat/completions",
        data=json.dumps({"model": model, "messages": [{"role": "user", "content": content}]}).encode(),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=180) as res:
        body = json.load(res)
    if "choices" not in body:
        raise ValueError("no choices in response")
    return parse_json(body["choices"][0]["message"]["content"])


def error_message(code):
    return {
        400: "درخواست پذیرفته نشد. کلید را بررسی کن یا مدل دیگری انتخاب کن.",
        401: "کلید API معتبر نیست.",
        402: "اعتبار حساب OpenRouter کافی نیست. یک مدل رایگان انتخاب کن یا حساب را شارژ کن.",
        403: "این کلید به مدل انتخاب‌شده دسترسی ندارد.",
        429: "سهمیه کلیدت پر شده. چند دقیقه بعد دوباره امتحان کن.",
    }.get(code, "تحلیل عکس‌ها انجام نشد. دوباره تلاش کن یا مدل دیگری انتخاب کن.")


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

provider = st.radio("سرویس هوش مصنوعی", ["Gemini", "OpenRouter"], horizontal=True)

state = st.session_state
ready = "stored" in state
loaded = READ_KEYS(data={"ready": ready}, key="read-keys", on_saved_change=lambda: None)
if not ready and loaded.saved is not None:
    state.stored = dict(loaded.saved)
    for name, value in state.stored.items():
        if value:
            state[f"key-{name}"], state[f"remember-{name}"] = value, True
    ready = True

help_url = {
    "Gemini": "https://aistudio.google.com/apikey",
    "OpenRouter": "https://openrouter.ai/keys",
}[provider]
key_id, remember_id = f"key-{provider}", f"remember-{provider}"
saved_key = state.get("stored", {}).get(provider, "")
# وقتی سرویس عوض شود Streamlit مقدار ویجت را دور می‌ریزد؛ دوباره پرش می‌کنیم
if key_id not in state:
    state[key_id] = saved_key
if remember_id not in state:
    state[remember_id] = bool(saved_key)
api_key = st.text_input(f"کلید API خودت ({provider})", type="password", key=key_id).strip()
remember = st.checkbox("کلید را در این مرورگر به خاطر بسپار", key=remember_id)
st.caption(
    f"[گرفتن کلید]({help_url}). کلید روی سرور ذخیره نمی‌شود. "
    "روی دستگاه مشترک تیک را نزن؛ برداشتن تیک، کلید ذخیره‌شده را پاک می‌کند."
)
if ready:
    state.stored[provider] = api_key if remember else ""
    WRITE_KEYS(data=dict(state.stored), key="write-keys")

model = None
if provider == "OpenRouter":
    try:
        models = openrouter_models()
    except Exception:
        models = {}
    if models:
        model = st.selectbox("مدل", list(models), format_func=lambda m: f"{m} (رایگان)" if models[m] else m)
    else:
        model = st.text_input("شناسه مدل تصویرخوان").strip()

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
    ready = bool(api_key) and (provider == "Gemini" or bool(model))
    if not ready:
        st.info("برای شروع، کلید API را وارد کن.")
    if st.button("شروع بررسی یخچال", type="primary", disabled=not ready):
        st.session_state.pop("result", None)
        try:
            with st.spinner("کارآگاه دارد سرنخ‌ها را بررسی می‌کند…"):
                images = [shrink(f) for f in files]
                if provider == "Gemini":
                    st.session_state.result = analyze_gemini(images, api_key)
                else:
                    st.session_state.result = analyze_openrouter(images, api_key, model)
        except Exception as e:  # فقط نوع و کد خطا لاگ می‌شود، نه کلید
            code = getattr(e, "code", None)
            print("analyze failed:", type(e).__name__, code)
            st.error(error_message(code))

if "result" in st.session_state:
    show(st.session_state.result)
    if st.button("بررسی عکس‌های جدید"):
        st.session_state.pop("result")
        st.session_state.round += 1
        st.rerun()

st.caption("تشخیص از روی عکس است؛ تاریخ انقضا و سالم بودن مواد را خودت بررسی کن.")
