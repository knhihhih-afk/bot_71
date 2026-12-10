# -*- coding: utf-8 -*-
"""رد ذكي قصير ينطقه البوت. يدعم عدة مزودين مجانيين وعدة مفاتيح لكل مزود:
إذا فشل مفتاح (حد الاستخدام أو خطأ) ينتقل للي بعده تلقائياً، ويرتاح المفتاح الفاشل دقيقة.

الإعداد: ملف Keys.json جنب الملف، كل سطر:   رقم:مفتاح   (1:gsk_xxx)   والمزود يتعرف عليه من بداية المفتاح
أو متغيرات بيئة: GROQ_API_KEY / CEREBRAS_API_KEY / GEMINI_API_KEY / OPENROUTER_API_KEY / ANTHROPIC_API_KEY (عدة مفاتيح بفاصلة).
بدون أي مفتاح: يستخدم خدمة مجانية بلا مفتاح (أبطأ وأقل ثباتاً)، وآخر شي رد جاهز."""
import asyncio
import os
import random
import re
import time
import urllib.parse

import requests

BASE = os.path.dirname(os.path.abspath(__file__))
TIMEOUT = float(os.environ.get("AI_TIMEOUT", "8"))
COOLDOWN = 60
SYSTEM = ("انت صديق لطيف تتكلم داخل لعبة. رد على كلام اللاعب بجملة وحدة أو جملتين قصار (اقل من 25 كلمة) "
          "بنفس لهجته ولغته، بدون ايموجي ولا رموز ولا قوائم، لا تكرر كلامه ولا تذكر انك ذكاء اصطناعي.")
FALLBACK = ["تمام الحمد لله، وانت كيفك؟", "هلا والله، اخبارك؟", "ابشر، امرني", "الله يحييك، وش عندك؟"]

# مزود: (رابط, الموديل الافتراضي)  كلها متوافقة مع OpenAI ماعدا gemini و anthropic
OPENAI_STYLE = {
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "llama-3.1-8b-instant"),
    "cerebras": ("https://api.cerebras.ai/v1/chat/completions", "llama3.1-8b"),
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "meta-llama/llama-3.3-70b-instruct:free"),
}
ORDER = ["groq", "cerebras", "gemini", "openrouter", "anthropic"]
_bad_until = {}          # (provider, key) -> وقت رجوعه
_rr = {}                 # تدوير المفاتيح


def _model(p, default):
    return os.environ.get("AI_MODEL_" + p.upper(), default)


_PREFIX = (("gsk_", "groq"), ("csk-", "cerebras"), ("AIza", "gemini"), ("sk-or-", "openrouter"), ("sk-ant-", "anthropic"))


def _guess(key):
    for pre, p in _PREFIX:
        if key.startswith(pre):
            return p
    if key.startswith("gsk_"):
        return "groq"
    return "gemini"          # أي مفتاح بصيغة ثانية (مثلاً مفاتيح Gemini الجديدة) نجربه كـ Gemini


def _parse_text(raw, keys):
    """يقبل:  1:gsk_xxx  |  gsk_xxx  |  groq:gsk_xxx  | JSON (قائمة أو قاموس)"""
    import json
    try:
        d = json.loads(raw)
        items = list(d.values()) if isinstance(d, dict) else list(d)
        lines = [str(x) for x in items]
    except Exception:
        lines = raw.splitlines()
    for line in lines:
        line = line.strip().strip(",").strip('"').strip()
        if not line or line.startswith("#"):
            continue
        parts = [x.strip().strip('"') for x in line.split(":")]
        parts = [x for x in parts if x]
        if not parts:
            continue
        prov, key = None, parts[-1]
        if len(parts) >= 2 and parts[0].lower() in keys:
            prov = parts[0].lower()
        if len(key) < 12 or key.isdigit():        # سطر فاضي مثل  "1:"  أو رقم بس
            continue
        prov = prov or _guess(key)
        if key not in keys[prov]:
            keys[prov].append(key)


def load_keys():
    keys = {p: [] for p in ORDER}
    for fn in os.listdir(BASE):                   # Keys.json (أو Keys.josn أو ai_keys.txt)
        if fn.lower() in ("keys.json", "keys.josn", "keys.txt", "ai_keys.txt"):
            try:
                _parse_text(open(os.path.join(BASE, fn), encoding="utf-8-sig").read(), keys)
            except Exception:
                pass
    for p in ORDER:
        for k in os.environ.get(p.upper() + "_API_KEY", "").split(","):
            if k.strip() and k.strip() not in keys[p]:
                keys[p].append(k.strip())
    return keys


def _clean(t):
    t = re.sub(r"[*#`_>\[\]]", "", t or "")
    return re.sub(r"\s+", " ", t).strip()[:300]


_models_cache = {}      # provider -> [model ids] مكتشفة من حساب المزود نفسه


def _discover(p, key):
    """يسأل المزود وش الموديلات المتاحة الحين (الأسماء القديمة تنحذف مع الوقت)"""
    if p in OPENAI_STYLE:
        base = OPENAI_STYLE[p][0].rsplit("/chat/completions", 1)[0]
        r = requests.get(base + "/models", headers={"Authorization": "Bearer " + key}, timeout=TIMEOUT)
        r.raise_for_status()
        ids = [m["id"] for m in r.json().get("data", [])]
        bad = ("whisper", "guard", "tts", "playai", "embed", "orpheus", "safeguard", "moderation", "image")
        ids = [i for i in ids if not any(b in i.lower() for b in bad)]
        if p == "openrouter":
            ids = [i for i in ids if i.endswith(":free")]
        pref = ("llama-3.1-8b", "8b", "gpt-oss-20b", "llama-3.3", "gpt-oss", "llama", "qwen", "gemma")
        ids.sort(key=lambda i: next((n for n, k in enumerate(pref) if k in i.lower()), 99))
        return ids
    if p == "gemini":
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
                         headers={"x-goog-api-key": key}, timeout=TIMEOUT)
        r.raise_for_status()
        ids = []
        for m in r.json().get("models", []):
            n = m.get("name", "").replace("models/", "")
            if "gemini" in n and "generateContent" in m.get("supportedGenerationMethods", []):
                if not any(b in n for b in ("embedding", "image", "tts", "live", "audio", "robotics", "computer")):
                    ids.append(n)
        def rank(n):
            stable = 0 if "preview" not in n and "exp" not in n else 10
            kind = 0 if "flash-lite" in n else (1 if "flash" in n else 2)
            return stable + kind
        ids.sort(key=rank)
        return ids
    return []


def _models_for(p, key, force=False):
    env = os.environ.get("AI_MODEL_" + p.upper())
    if env:
        return [env]
    if force or p not in _models_cache:
        try:
            _models_cache[p] = _discover(p, key)[:3]
            print(f"[AI] {p} models: {_models_cache[p]}", flush=True)
        except Exception as e:
            print(f"[AI] {p} model discovery failed: {e}", flush=True)
            _models_cache.setdefault(p, [])
    return _models_cache.get(p) or ([OPENAI_STYLE[p][1]] if p in OPENAI_STYLE else ["gemini-2.5-flash"])


def _call(p, key, text):
    if p in OPENAI_STYLE:
        url = OPENAI_STYLE[p][0]
        last = None
        for force in (False, True):
            for m in _models_for(p, key, force):
                r = requests.post(url, timeout=TIMEOUT, headers={"Authorization": "Bearer " + key},
                                  json={"model": m, "max_tokens": 100, "temperature": 0.8,
                                        "messages": [{"role": "system", "content": SYSTEM},
                                                     {"role": "user", "content": text}]})
                if r.status_code in (404, 400, 410):      # موديل محذوف أو مرفوض: جرب اللي بعده
                    last = RuntimeError(f"{m}: HTTP {r.status_code} {r.text[:80]}")
                    continue
                r.raise_for_status()
                return r.json()["choices"][0]["message"]["content"]
        raise last or RuntimeError(p + ": no model")
    if p == "gemini":
        last = None
        for force in (False, True):
            for m in _models_for(p, key, force):
                for with_think in (True, False):
                    cfg = {"maxOutputTokens": 300, "temperature": 0.7}
                    if with_think:
                        cfg["thinkingConfig"] = {"thinkingBudget": 0}
                    try:
                        r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                                          timeout=TIMEOUT, headers={"x-goog-api-key": key},
                                          json={"systemInstruction": {"parts": [{"text": SYSTEM}]},
                                                "contents": [{"role": "user", "parts": [{"text": text}]}],
                                                "generationConfig": cfg})
                    except requests.exceptions.RequestException as e:     # بطء/انقطاع: جرب موديل ثاني
                        last = e
                        break
                    if r.status_code == 400 and with_think:               # الموديل ما يدعم thinkingConfig
                        continue
                    if r.status_code in (404, 429, 500, 503):
                        last = RuntimeError(f"{m}: HTTP {r.status_code}")
                        break
                    r.raise_for_status()
                    parts = r.json()["candidates"][0]["content"]["parts"]
                    out = "".join(x.get("text", "") for x in parts).strip()
                    if out:
                        return out
                    break
            if not (last and "404" in str(last)):
                break                                                     # إعادة الاكتشاف فقط لو الموديل محذوف
        raise last or RuntimeError("gemini: empty")
    if p == "anthropic":
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=TIMEOUT,
                          headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                          json={"model": _model(p, "claude-haiku-4-5"), "max_tokens": 100, "system": SYSTEM,
                                "messages": [{"role": "user", "content": text}]})
        r.raise_for_status()
        return r.json()["content"][0]["text"]
    raise ValueError(p)


def _free_nokey(text):
    url = "https://text.pollinations.ai/" + urllib.parse.quote(text) + "?system=" + urllib.parse.quote(SYSTEM)
    r = requests.get(url, timeout=TIMEOUT + 5)
    r.raise_for_status()
    return r.text


# ───────── مزود مخصص (متوافق مع OpenAI): رابط + موديل + مفتاح ─────────
def _custom_cfg():
    """من متغيرات AI_BASE_URL / AI_MODEL / AI_API_KEY أو من ملف ai_config.json"""
    import json
    cfg = {}
    try:
        cfg = json.load(open(os.path.join(BASE, "ai_config.json"), encoding="utf-8-sig"))
    except Exception:
        pass
    url = os.environ.get("AI_BASE_URL") or cfg.get("base_url") or cfg.get("url") or ""
    model = os.environ.get("AI_MODEL") or cfg.get("model") or ""
    key = os.environ.get("AI_API_KEY") or cfg.get("api_key") or cfg.get("key") or ""
    return url.strip().rstrip("/"), model.strip(), key.strip()


def _call_custom(text):
    url, model, key = _custom_cfg()
    if not (url and model and key):
        return None
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    r = requests.post(url, timeout=max(TIMEOUT, 15), headers={"Authorization": "Bearer " + key},
                      json={"model": model, "max_tokens": 120, "temperature": 0.8,
                            "messages": [{"role": "system", "content": SYSTEM},
                                         {"role": "user", "content": text}]})
    r.raise_for_status()
    return _clean(r.json()["choices"][0]["message"]["content"])


def _ask_sync(text):
    """يجرب 3 مفاتيح بنفس الوقت، وأول رد ناجح يفوز (أسرع وما يتأثر ببطء مفتاح واحد)"""
    import concurrent.futures as cf
    try:
        out = _call_custom(text)
        if out:
            return out
    except Exception as e:
        print(f"[AI] custom provider failed: {type(e).__name__}: {str(e)[:150]}", flush=True)
    keys = load_keys()
    now = time.time()
    cands = []
    for p in ORDER:
        ks = keys[p]
        start = _rr.get(p, 0)
        for i in range(len(ks)):
            k = ks[(start + i) % len(ks)]
            if _bad_until.get((p, k), 0) <= now:
                cands.append((p, k))
    PAR = int(os.environ.get("AI_PARALLEL", "3"))
    for b in range(0, len(cands), PAR):
        batch = cands[b:b + PAR]
        ex = cf.ThreadPoolExecutor(max_workers=len(batch))
        futs = {ex.submit(_call, p, k, text): (p, k) for p, k in batch}
        try:
            for f in cf.as_completed(futs):
                p, k = futs[f]
                try:
                    out = _clean(f.result())
                    if out:
                        _rr[p] = (keys[p].index(k) + 1) % len(keys[p])
                        return out
                except Exception as e:
                    code = getattr(getattr(e, "response", None), "status_code", None)
                    if code in (401, 403, 429):                      # مفتاح مرفوض/محدود: نريّحه
                        _bad_until[(p, k)] = time.time() + (600 if code in (401, 403) else COOLDOWN)
                    print(f"[AI] {p} key ...{k[-4:]} failed: {type(e).__name__}: {str(e)[:150]}", flush=True)
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
    if not any(keys.values()):                    # ما في مفاتيح: نجرب الخدمة المجانية بدون مفتاح
        try:
            out = _clean(_free_nokey(text))
            if out:
                return out
        except Exception as e:
            print(f"[AI] free service failed: {e}", flush=True)
    return None


async def reply(text):
    try:
        return await asyncio.get_running_loop().run_in_executor(None, _ask_sync, text)
    except Exception as e:
        print(f"[AI] error: {e}", flush=True)
        return None
