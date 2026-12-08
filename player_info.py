# -*- coding: utf-8 -*-
"""
/info <uid>: معلومات حساب لاعب فري فاير (منقول من info.api وبنفس الحقول).
- يسجل دخول بحسابات "معلومات" لكل منطقة (BD / IND / BR) عن طريق login_engine.do_login
  ويحفظ التوكن 7 ساعات، ثم يرسل GetPlayerPersonalShow ويفك الرد.
- الحسابات من المتغير INFO_ACCOUNTS بصيغة  REGION:uid:pass  مفصولة بفاصلة/سطر،
  مثال: BD:7999843395:PASS,IND:7999845436:PASS
  (الافتراضي = نفس حسابات info.api).
- الدوال الأساسية:  await fetch_info(uid) ← dict  |  format_telegram(d)  |  format_game(d)
"""
import asyncio
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone

import requests
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
from google.protobuf import json_format

import login_engine

log = logging.getLogger("player_info")

MAIN_KEY = b"Yg&tc%DEuh6%Zc^8"
MAIN_IV = b"6oyZDr22E3ychjM%"
USERAGENT = "Dalvik/2.1.0 (Linux; U; Android 14; CPH2095 Build/RKQ1.211119.001)"
TOKEN_TTL = 7 * 3600
LOGIN_GAP = float(os.environ.get("LOGIN_GAP_SECONDS", "3"))
REGION_PRIORITY = ["BD", "IND", "BR"]
FALLBACK_SERVER = {
    "BD": "https://clientbp.ppmainecoonghj.com",
    "IND": "https://client.ind.freefiremobile.com",
    "BR": "https://client.us.freefiremobile.com",
}
_DEFAULT_ACCOUNTS = (
    "BD:7999843395:6BI3YENPWMATR0ZRWJSH575STKX52C9U9464E5SNSSEM33T8U59MH6L5REX03J,"
    "IND:7999845436:N8KQUW5CQ488PC6HDZLC8U9ZGL0RLV7QYJLQBQITVZ1PC0CIAMGMQ7AQEY1O1Y,"
    "BR:7999847020:07AU4AV438F6PL8WTC19NKMYUFWROPOGYZOY1PU3PEZ4GKM73Q2SOXBY7D4NMG"
)


def _load_accounts():
    raw = os.environ.get("INFO_ACCOUNTS") or _DEFAULT_ACCOUNTS
    out = {}
    for chunk in raw.replace(";", ",").replace("\n", ",").split(","):
        parts = chunk.strip().split(":", 2)
        if len(parts) == 3 and parts[1].isdigit() and parts[2]:
            out[parts[0].strip().upper()] = {"uid": parts[1], "password": parts[2].strip()}
    return out


ACCOUNTS = _load_accounts()
REGIONS = [r for r in REGION_PRIORITY if r in ACCOUNTS] + [r for r in ACCOUNTS if r not in REGION_PRIORITY]

_tokens = {}                       # region -> {"token", "server_url", "ob", "exp"}
_login_lock = None
_last_login = 0.0
_name_cache = {}


def _lock():
    global _login_lock
    if _login_lock is None:
        _login_lock = asyncio.Lock()
    return _login_lock


async def _get_token(region, force=False):
    c = _tokens.get(region)
    if c and not force and c["exp"] > time.time():
        return c
    acc = ACCOUNTS.get(region)
    if not acc:
        return None
    global _last_login
    async with _lock():                                 # تسجيلات الدخول وحدة وحدة (تجنب السرعة)
        c = _tokens.get(region)
        if c and not force and c["exp"] > time.time():
            return c
        wait = LOGIN_GAP - (time.time() - _last_login)
        if wait > 0:
            await asyncio.sleep(wait)
        lg = await login_engine.do_login(acc["uid"], acc["password"], region)
        _last_login = time.time()
    if not lg or not lg.get("token"):
        log.warning("info login failed (%s): %s", region, login_engine.LAST_ERROR.get(acc["uid"]))
        return None
    c = {"token": lg["token"], "server_url": lg.get("server_url") or FALLBACK_SERVER.get(region, ""),
         "exp": time.time() + TOKEN_TTL}
    _tokens[region] = c
    return c


def _encrypt(data: bytes) -> bytes:
    return AES.new(MAIN_KEY, AES.MODE_CBC, MAIN_IV).encrypt(pad(data, AES.block_size))


def _request_sync(uid_int, token, server_url):
    from Pb2 import main_pb2
    req = main_pb2.GetPlayerPersonalShow()
    json_format.ParseDict({"a": uid_int, "b": "7"}, req)
    headers = {
        "User-Agent": USERAGENT, "Connection": "Keep-Alive", "Accept-Encoding": "gzip",
        "Content-Type": "application/octet-stream", "Authorization": f"Bearer {token}",
        "X-Unity-Version": "2018.4.11f1", "X-GA": "v1 1",
        "ReleaseVersion": getattr(login_engine, "ob", None) or "OB55",
    }
    return requests.post(server_url.rstrip("/") + "/GetPlayerPersonalShow", data=_encrypt(req.SerializeToString()),
                         headers=headers, verify=False, timeout=15)


def parse_account(content: bytes):
    """رد السيرفر ← dict (بنفس مفاتيح info.api)"""
    from Pb2 import AccountPersonalShow_pb2
    info = AccountPersonalShow_pb2.AccountPersonalShowInfo()
    info.ParseFromString(content)
    d = json.loads(json_format.MessageToJson(info))
    banned = d.get("isBanned", False)
    d["ban_status"] = ("🔴 BANNED" if banned else "🟢 UNBANNED") if isinstance(banned, bool) else "❓ UNKNOWN"
    return d


async def _query_region(uid_int, region):
    loop = asyncio.get_running_loop()
    for attempt in (0, 1):
        c = await _get_token(region, force=bool(attempt))
        if not c:
            return None
        try:
            r = await loop.run_in_executor(None, _request_sync, uid_int, c["token"], c["server_url"])
        except Exception as e:
            log.warning("info request (%s): %s", region, type(e).__name__)
            return None
        if r.status_code in (401, 403) and attempt == 0:     # التوكن انتهى: نجدد مرة وحدة
            _tokens.pop(region, None)
            continue
        if r.status_code != 200 or not r.content:
            return None
        try:
            d = await loop.run_in_executor(None, parse_account, r.content)
        except Exception as e:
            log.warning("info parse (%s): %s", region, e)
            return None
        if not d.get("basicInfo"):
            return None
        d["region"] = region
        return d
    return None


async def _item_name(item_id):
    if not item_id or str(item_id) == "0":
        return "N/A"
    key = str(item_id)
    if key in _name_cache:
        return _name_cache[key]

    def _get():
        try:
            r = requests.get(f"https://api.danger.workers.dev/item/{key}", timeout=3)
            if r.status_code == 200:
                return r.json().get("name", key)
        except Exception:
            pass
        return None
    name = await asyncio.get_running_loop().run_in_executor(None, _get)
    if name:
        _name_cache[key] = name
    return name or key


_RANKS = [(100, "Bronze II"), (200, "Bronze III"), (300, "Silver I"), (400, "Silver II"), (500, "Silver III"),
          (600, "Gold I"), (700, "Gold II"), (800, "Gold III"), (900, "Platinum I"), (1000, "Platinum II"),
          (1100, "Platinum III"), (1200, "Diamond I"), (1300, "Diamond II"), (1400, "Diamond III"),
          (1500, "Heroic"), (2000, "Master")]


def rank_name(rp):
    try:
        rp = int(rp)
    except Exception:
        return "N/A"
    if rp == 0:
        return "Bronze I"
    for limit, name in _RANKS:
        if rp < limit:
            return name
    return "Grandmaster"


def ts_str(ts):
    try:
        dt = datetime.fromtimestamp(int(ts), tz=timezone.utc) + timedelta(hours=6)
        return dt.strftime("%d %b %Y at %I:%M:%S %p") + " (BST)"
    except Exception:
        return "N/A"


async def fetch_info(uid):
    """uid (نص أرقام) ← dict بنفس شكل /info في info.api، أو None لو ما لقى اللاعب"""
    uid_int = int(uid)
    tasks = [asyncio.create_task(_query_region(uid_int, r)) for r in REGIONS]
    data = None
    try:
        for fut in asyncio.as_completed(tasks, timeout=40):
            try:
                res = await fut
            except Exception:
                continue
            if res:
                data = res
                break
    except asyncio.TimeoutError:
        pass
    for t in tasks:
        if not t.done():
            t.cancel()
    if not data:
        return None

    basic, clan = data.get("basicInfo", {}), data.get("clanBasicInfo", {})
    social, pet = data.get("socialInfo", {}), data.get("petInfo", {})
    cap, credit = data.get("captainBasicInfo", {}), data.get("creditScoreInfo", {})
    prime = basic.get("primeLevel")
    prime = prime.get("level", "N/A") if isinstance(prime, dict) else ("N/A" if prime is None else str(prime))
    title, cap_title, pet_type, pet_skill, pet_skin = await asyncio.gather(
        _item_name(basic.get("title", "0")), _item_name(cap.get("title", "0")), _item_name(pet.get("id", "0")),
        _item_name(pet.get("selectedSkillId", "0")), _item_name(pet.get("skinId", "0")))
    yes = lambda v: "Yes" if v else "No"
    return {
        "status": "success",
        "server_used": data.get("region", "Unknown"),
        "BanStatus": data.get("ban_status", "❓ UNKNOWN"),
        "BasicInformation": {
            "PrimeLevel": prime, "Name": basic.get("nickname", "N/A"), "UID": str(uid),
            "Level": basic.get("level", "N/A"), "Exp": basic.get("exp", "N/A"),
            "Region": basic.get("region", "N/A"), "Likes": basic.get("liked", "N/A"),
            "HonorScore": credit.get("creditScore", "N/A"), "CelebrityStatus": yes(basic.get("showBrRank")),
            "Title": title, "Signature": social.get("signature", "N/A"),
        },
        "ActivityInformation": {
            "MostRecentOB": basic.get("releaseVersion", "N/A"), "BooyahPass": yes(basic.get("hasElitePass")),
            "CurrentBpBadges": basic.get("badgeCnt", "N/A"), "BRRank": rank_name(basic.get("rankingPoints", 0)),
            "BRPoints": basic.get("rankingPoints", 0),
            "ShowBRRank": "True" if basic.get("showBrRank") else "False",
            "ShowCSRank": "True" if basic.get("showCsRank") else "False",
            "CreatedAt": ts_str(basic.get("createAt", 0)), "LastLogin": ts_str(basic.get("lastLoginAt", 0)),
        },
        "GuildInformation": {
            "GuildName": clan.get("clanName", "No Guild"), "GuildID": clan.get("clanId", "N/A"),
            "GuildLevel": clan.get("clanLevel", "N/A"), "LiveMembers": clan.get("memberNum", "N/A"),
            "MaxMembers": clan.get("capacity", "N/A"),
        },
        "PetDetails": {
            "Equipped": yes(pet.get("isSelected")), "PetNick": pet.get("name", "N/A"), "PetType": pet_type,
            "PetSkill": pet_skill, "PetSkin": pet_skin, "PetExp": pet.get("exp", "N/A"),
            "PetLevel": pet.get("level", "N/A"),
        },
        "LeaderInformation": {
            "Name": cap.get("nickname", "N/A"), "UID": cap.get("accountId", "N/A"), "Level": cap.get("level", "N/A"),
            "Region": cap.get("region", "N/A"), "BooyahPass": yes(cap.get("hasElitePass")),
            "CreatedAt": ts_str(cap.get("createAt", 0)), "LastLogin": ts_str(cap.get("lastLoginAt", 0)),
            "MostRecentOB": cap.get("releaseVersion", "N/A"), "Title": cap_title,
            "BpBadges": cap.get("badgeCnt", "N/A"), "BRRank": rank_name(cap.get("rankingPoints", 0)),
            "BRPoints": cap.get("rankingPoints", 0),
        },
    }


# ───────────── الشكل ─────────────
def format_telegram(d):
    import ui
    b, a, g, p = d["BasicInformation"], d["ActivityInformation"], d["GuildInformation"], d["PetDetails"]
    lines = [
        f"╭─ 🪪 <b>{ui.esc(b['Name'])}</b>  {ui.esc(d['BanStatus'])}",
        f"│ 🆔 <code>{ui.esc(b['UID'])}</code>  ·  🌍 {ui.esc(b['Region'])}  ·  🖥 {ui.esc(d['server_used'])}",
        "│",
        f"├ 👤 <b>الحساب</b>",
        f"│   المستوى ‹<code>{ui.esc(b['Level'])}</code>›  الخبرة ‹<code>{ui.esc(b['Exp'])}</code>›",
        f"│   الإعجابات ‹<code>{ui.esc(b['Likes'])}</code>›  الشرف ‹<code>{ui.esc(b['HonorScore'])}</code>›",
        f"│   Prime ‹<code>{ui.esc(b['PrimeLevel'])}</code>›  اللقب ‹{ui.esc(b['Title'])}›",
        f"│   التوقيع: {ui.esc(b['Signature'])}",
        "│",
        f"├ 🏆 <b>النشاط</b>",
        f"│   رانك BR ‹{ui.esc(a['BRRank'])}› ({ui.esc(a['BRPoints'])})",
        f"│   Booyah Pass ‹{ui.esc(a['BooyahPass'])}›  البادجات ‹{ui.esc(a['CurrentBpBadges'])}›",
        f"│   آخر إصدار ‹{ui.esc(a['MostRecentOB'])}›",
        f"│   إنشاء: {ui.esc(a['CreatedAt'])}",
        f"│   آخر دخول: {ui.esc(a['LastLogin'])}",
        "│",
        f"├ 🛡 <b>الكلان</b>",
        f"│   {ui.esc(g['GuildName'])}  (<code>{ui.esc(g['GuildID'])}</code>)",
        f"│   مستوى ‹{ui.esc(g['GuildLevel'])}›  أعضاء ‹{ui.esc(g['LiveMembers'])}/{ui.esc(g['MaxMembers'])}›",
    ]
    if p["PetNick"] != "N/A" or p["Equipped"] == "Yes":
        lines += ["│", "├ 🐾 <b>الحيوان</b>",
                  f"│   {ui.esc(p['PetNick'])} ‹{ui.esc(p['PetType'])}› مستوى {ui.esc(p['PetLevel'])}",
                  f"│   مهارة ‹{ui.esc(p['PetSkill'])}›"]
    l = d["LeaderInformation"]
    if l["Name"] != "N/A":
        lines += ["│", "├ 👑 <b>قائد الكلان</b>",
                  f"│   {ui.esc(l['Name'])} (<code>{ui.esc(l['UID'])}</code>) مستوى {ui.esc(l['Level'])}",
                  f"│   {ui.esc(l['BRRank'])}  ·  آخر دخول: {ui.esc(l['LastLogin'])}"]
    lines.append("╰─")
    return "\n".join(lines)


def format_game(d):
    b, a, g = d["BasicInformation"], d["ActivityInformation"], d["GuildInformation"]
    return (f"[FF69B4]🪪 {b['Name']}  {d['BanStatus']}\n"
            f"[FFFFFF]UID: {b['UID']}  |  {b['Region']}\n"
            f"[FFD700]Level {b['Level']}  |  Likes {b['Likes']}\n"
            f"[FFD700]BR: {a['BRRank']} ({a['BRPoints']})\n"
            f"[00FFFF]Guild: {g['GuildName']}\n"
            f"[00FF7F]Last login: {a['LastLogin']}")
