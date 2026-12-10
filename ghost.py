# -*- coding: utf-8 -*-
"""ميزة /ghost ‹كود_الفريق›: منقولة من اشباح.zip (xCoRe.GhosTCMD).
تستقبل dict اللوغين (نفس العقد: bot_uid token key iv timestamp chat_ip chat_port)
وتشتغل باتصال شات مستقل، فما تتأثر بحالة SquadBot."""
import asyncio
import logging
import os
import time

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

log = logging.getLogger("ghost")
GHOST_NAME = os.environ.get("GHOST_NAME", "Ghost")
_VER = os.environ.get("LOGIN_VERSION", "1.132.9")
_VER = "1.132.9" if _VER == "auto" else _VER
_SEC = bytes.fromhex("01090a0b121619201d2729")


def _vi(n):
    out = bytearray()
    while True:
        b = n & 127
        n >>= 7
        out.append(b | (128 if n else 0))
        if not n:
            return bytes(out)


def _proto(fields):
    out = bytearray()
    for f, v in fields.items():
        if isinstance(v, dict):
            d = _proto(v)
            out += _vi(f << 3 | 2) + _vi(len(d)) + d
        elif isinstance(v, int):
            out += _vi(f << 3) + _vi(v)
        elif isinstance(v, (str, bytes)):
            d = v.encode() if isinstance(v, str) else v
            out += _vi(f << 3 | 2) + _vi(len(d)) + d
        # القوائم تُتجاهل، مثل CrEaTe_ProTo الأصلية (حقل 20 ما ينرسل)
    return bytes(out)


def _wrap(payload, key, iv, head="0519"):
    enc = AES.new(key, AES.MODE_CBC, iv).encrypt(pad(payload, 16))
    return bytes.fromhex(head) + len(enc).to_bytes(4, "big") + enc


def _auth(login):
    key, iv = login["key"], login["iv"]
    ct = AES.new(key, AES.MODE_CBC, iv).encrypt(pad(login["token"].encode(), 16))
    return (bytes.fromhex("6d19") + int(login["bot_uid"]).to_bytes(8, "big")
            + int(login["timestamp"]).to_bytes(4, "big") + len(ct).to_bytes(4, "big") + ct)


def _join_pkt(code, key, iv):
    info = {1: _SEC, 2: 40, 3: _SEC, 4: "w\\Z]", 6: 12, 7: _SEC, 8: _VER, 9: 6, 10: 2, 11: _SEC}
    f = {1: 4, 2: {4: _SEC, 5: str(code), 6: 6, 8: 1, 9: info,
                   11: {1: "IDC1", 2: 99, 3: "ME"}, 13: "ar", 16: bytes.fromhex("374f521955"),
                   20: [{1: 3, 2: 360}, {1: 4, 2: 391}, {1: 5, 2: 156}, {1: 29, 2: 204}, {1: 22, 2: 118},
                        {1: 14, 2: 139}, {1: 21}], 27: {1: 2, 2: 4}}}
    return _wrap(_proto(f), key, iv)


def _ghost_pkt(team_id, name, sq, key, iv, lang="en", head="0519", player_id=None):
    pid = int(player_id if player_id is not None else team_id)
    f = {1: 61, 2: {1: pid, 2: {1: pid, 2: 1159, 3: name, 5: 12, 6: 9999, 7: 1,
                                          8: {2: 1, 3: 1}, 9: 3, 10: lang}, 3: sq}}
    return _wrap(_proto(f), key, iv, head)


_SKINS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skins.json")


def random_skin_id():
    import json
    import random
    try:
        with open(_SKINS_FILE, "r", encoding="utf-8") as f:
            ids = [int(str(i.get("Id", "")).strip()) for i in json.load(f)
                   if isinstance(i, dict) and str(i.get("Id", "")).strip().isdigit()]
        if ids:
            return random.choice(ids)
    except Exception as e:
        log.warning("skins.json: %s", e)
    return 1011001


def skin_packet(skin_id, key, iv, confirm=False):
    inner = {1: int(skin_id)}
    if confirm:
        inner[2] = 1
    body = {1: inner}
    if confirm:
        body[2] = 2
    return _wrap(_proto({1: 88, 2: body}), key, iv, "0515")


def _exit_pkt(key, iv):
    return _wrap(_proto({1: 7, 2: {1: 0}}), key, iv)


async def send_ghost(login, team_code, name=None, join_timeout=8.0):
    """يرجع (ok, نص). login = dict اللوغين."""
    name = (name or GHOST_NAME)[:20]
    key, iv = login["key"], login["iv"]
    writer = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(login["chat_ip"], int(login["chat_port"])), 10)
        writer.write(_auth(login))
        await writer.drain()
        writer.write(_join_pkt(team_code, key, iv))
        await writer.drain()
        joined, start = False, time.time()
        while time.time() - start < join_timeout:
            try:
                head = await asyncio.wait_for(reader.readexactly(5), 1.0)
                payload = await asyncio.wait_for(reader.readexactly(int.from_bytes(head[2:5], "big")), 2.0)
                try:
                    hx = unpad(AES.new(key, AES.MODE_CBC, iv).decrypt(payload), 16).hex()
                except Exception:
                    hx = ""
                # نفس شرط الأصل: أي رد صالح من الشات بعد طلب الانضمام
                if head[:2] == b"\x05\x00" or str(team_code) in hx or len(payload) > 10:
                    joined = True
                    break
            except asyncio.TimeoutError:
                await asyncio.sleep(0.1)
            except (asyncio.IncompleteReadError, ConnectionError):
                break
        if not joined:
            return False, "ما قدرت أنضم للفريق، تأكد من الكود وإن الفريق مفتوح"
        pkt = _ghost_pkt(int(team_code), name, 9999, key, iv)
        for _ in range(3):
            writer.write(pkt)
            await writer.drain()
            await asyncio.sleep(0.1)
        writer.write(_exit_pkt(key, iv))
        await writer.drain()
        return True, f"تم إرسال الشبح «{name}» للفريق {team_code}"
    except Exception as e:
        log.warning("ghost failed: %s", e)
        return False, f"خطأ: {e}"
    finally:
        if writer:
            try:
                writer.close()
            except Exception:
                pass
