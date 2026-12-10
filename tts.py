# -*- coding: utf-8 -*-
"""تحويل نص إلى صوت بنت (مجاني، بدون مفتاح API).
الأساسي: edge-tts (أصوات مايكروسوفت العصبية). الاحتياطي: gTTS.
المتغيرات: TTS_VOICE_AR · TTS_VOICE_EN · TTS_RATE · TTS_PITCH"""
import os
import re
import tempfile

VOICE_AR = os.environ.get("TTS_VOICE_AR", "ar-SA-ZariyahNeural")   # بنت عربي
VOICE_EN = os.environ.get("TTS_VOICE_EN", "en-US-JennyNeural")     # بنت إنجليزي
RATE = os.environ.get("TTS_RATE", "+0%")
PITCH = os.environ.get("TTS_PITCH", "+0Hz")
_AR = re.compile(r"[؀-ۿ]")


def _clean(text):
    text = re.sub(r"\[[0-9A-Fa-f]{6}\]", "", text)      # أكواد ألوان اللعبة
    return re.sub(r"\s+", " ", text).strip()


async def synth_to_file(text):
    """يرجع مسار ملف mp3 فيه الصوت (الحذف على المستدعي). يرفع استثناء لو فشل كل شي."""
    text = _clean(text)
    if not text:
        raise ValueError("empty text")
    is_ar = bool(_AR.search(text))
    path = tempfile.mktemp(suffix=".mp3")
    err = None
    try:
        import edge_tts
        com = edge_tts.Communicate(text, VOICE_AR if is_ar else VOICE_EN, rate=RATE, pitch=PITCH)
        await com.save(path)
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return path
    except Exception as e:
        err = e
    try:
        import asyncio
        from gtts import gTTS
        def _g():
            gTTS(text, lang="ar" if is_ar else "en").save(path)
        await asyncio.get_running_loop().run_in_executor(None, _g)
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return path
    except Exception as e:
        err = err or e
    raise RuntimeError(f"tts failed: {err}")
