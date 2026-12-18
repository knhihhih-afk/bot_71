# -*- coding: utf-8 -*-
"""
تسجيل الدخول (الطريقة الجديدة): OAuth guest ← MajorLogin ببصمة جهاز ← GetLoginData
الدالة الأساسية: await do_login(uid, password, region) ← dict بنفس شكل النسخ السابقة، أو None
LAST_ERROR[uid] يحمل مرحلة الفشل الأخيرة (oauth / majorlogin / decrypt / getlogindata / ...)
"""
import asyncio
import json
import logging
import os
import random
import struct
import time
import uuid
from datetime import datetime

import requests
import urllib3
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

try:
    from Pb2 import PorTs_pb2
except Exception:                         # اختياري: للاسم والكلان فقط
    PorTs_pb2 = None

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
log = logging.getLogger("login")

# مفاتيح تشفير MajorLogin وحقول بصمة العميل: OB56 (مأخوذة من بوت شغّال على OB56)
LOGIN_KEY = b'4>!?DMF*4U+:T$.4'
LOGIN_IV = b'tru1*eN!tIC.b}j~'
AES_KEY, AES_IV = LOGIN_KEY, LOGIN_IV
DEFAULT_VER = "1.135.3"
FIELD_57 = '7428b253defc164018c604a1ebbfebdf'
FIELD_74 = '/data/app/com.dts.freefireth-IvlePL3CBy1rVOMJGfd-wA==/lib/arm64'
FIELD_77 = '2005116b63d621a3d42d55a46afff998|/data/app/com.dts.freefireth-IvlePL3CBy1rVOMJGfd-wA==/base.apk'
FIELD_94 = 'KqsHT60SZJ2vbUIUIKXlL1vAhOPCowY+c96F3FQ1xVV6FLAULrqvG8rcurMU2tygUYH9ae+rcUYyH9rNoJ/pdHo7KP0='
FIELD_102_HEX = '42501612005d5e004a570f445e07160e4a6e0f020f5d0f7d5c0f7c0b535d6d0f0262'
FIELD_106 = 'https://dl.ak.freefiremobile.com/live/ABHotUpdates/|https://core-ak.freefiremobile.com/live/ABHotUpdates/|6a424c8e961f5b2ca2bb70259b5a2685'
FIELD_107 = '1.108e74e66cea27d2'
FIELD_108_HEX = '47475245010101007a020000cff8833a5bee5906e5491c638e6fa114a744e3e5e131eac82310a768847fb8358a817489c1945625a1344568c754ead36f88f25313b5749eecaaaa3a81f91d6bf2efab57aec61f459261933d46ac0835f156906845d2bf0a36bc2dcbfaecd52f398451f027a960103c56929296c279bb428a2fb877d51a453853da6dae08a5cf7177ff990b78adcf8e13e4ec37ba9d6573f3fcbb33f24c455cdf062fec3ff9c2f920dbec40bd27f1703dbf258c6a335cfcc6a1da0ea6d8f1398c3c30cb71664fda515b81ea574bd5e9d17e0f4893a1fcbc9ad0397476ae29c6181d6bdaaef5139dda6120f23ba15654edbbf9b656ad8892debe8e2ca14be60c59ef8e02af8521c3fc7b6ca72be69a0124992a6149ce372031053a0de911d0b69fdab5eb3111e7bca4214ec70c770dce025496730de0e0674e3a9574872596193b399aa4ac78a77ba91499bb9eddd50d5bb76b74ed9bb34ffddfad145caa8c627e09b1b9845c71a38bc4b8551d706a8bcb7906a1db46a8e28b93110e64aafe19c65fca22871b347a1bb1274ef34aa3dca5a13538039969970023565968470f021627f84062e8d6a86a527fd61e8bf0e5fe6a76a06bf338f4369ab0ebe1f1968d814ced7504ccc7fe6af86bb1eb3a2e243ededc38d72b41b414c398500d3132147b991c589cd1096b1d3d777c2cfae8076f044e1812cdfc645af4eeacaa57ebc8636ae5390c52b7206754ed5674b94cdf124878f56682cfc10b4c9c2695a74afb63a47b106ad76688cf936554d9dca3bcf20da3c5f52842dc7449c32c4323bb748753eb5839303c482e3b25471ab4f75c507354a478f1f0c6cab601d4e63653c5bc756dd5cd687d47b0825bda0b728faef36a9db60cd2e8e2dfe001a94fc5f7773117c13ca7d97ea3578ef3933ce6db8f5394665aebebd4ea34b7e009744519255da18e0e8c11cd3e54'
CLIENT_FALLBACK = "https://clientbp.ppmainecoonghj.com"
LOGIN_SERVERS = ["https://loginbp.ppmainecoonghj.com/"]

# حالة النسخة (تتحدث من سيرفر الإصدارات وتنحفظ 10 دقايق)
login_url = LOGIN_SERVERS[0]
ob = "OB56"
verr = None
host = "loginbp.ppmainecoonghj.com"
_ver_ts = 0.0
LAST_ERROR = {}


def update_version(force=False):
    global login_url, ob, verr, host, _ver_ts
    if not force and time.time() - _ver_ts < 600 and verr:
        return login_url, ob, verr
    try:
        from google_play_scraper import app as gp
        d = gp("com.dts.freefireth", lang="en", country="ME")
        version = d["version"]
    except Exception:
        version = DEFAULT_VER
    try:
        x = requests.get(
            "https://version.ggwhitehawk.com/live/ver.php"
            f"?version={version}&lang=en&device=android&channel=android"
            f"&appsttore=googleplay&region=en&whitelist_version=1.3.0"
            f"&whitelist_sp_version=1.0.0&device_name=google%20G011A"
            f"&device_CPU=ARMv7%20VFPv3%20NEON%20VMH"
            f"&device_GPU=Adreno%20(TM)%20640&device_mem=1993",
            timeout=10,
        ).json()
        login_url = x["server_url"]
        ob = x["latest_release_version"]
        verr = x["remote_version"]
        host = login_url.split("https://", 1)[1].split("/", 1)[0]
    except Exception:
        login_url = LOGIN_SERVERS[0]
        ob = "OB56"
        verr = version
        host = "loginbp.ppmainecoonghj.com"
    _ver_ts = time.time()
    return login_url, ob, verr


# ───────────── دوال الطريقة الجديدة (منقولة كما هي) ─────────────
def EnV_VaRiAnT(n):
	d=[]
	while True:
		b=n&0x7F;n>>=7
		if n:b|=0x80
		d.append(b)
		if not n:break
	return bytes(d)

def ProToBuF(Fields):
	p=bytearray()
	for f,v in Fields.items():
		if isinstance(v,bool):
			p.extend(EnV_VaRiAnT((f<<3)|0));p.extend(EnV_VaRiAnT(1 if v else 0))
		elif isinstance(v,int):
			p.extend(EnV_VaRiAnT((f<<3)|0));p.extend(EnV_VaRiAnT(v))
		elif isinstance(v,str):
			d=v.encode();p.extend(EnV_VaRiAnT((f<<3)|2));p.extend(EnV_VaRiAnT(len(d)));p.extend(d)
		elif isinstance(v,(bytes,bytearray)):
			d=bytes(v);p.extend(EnV_VaRiAnT((f<<3)|2));p.extend(EnV_VaRiAnT(len(d)));p.extend(d)
	return bytes(p)

def Read_VaRiAnT(data,pos):
	result=0;shift=0
	while pos<len(data):
		b=data[pos];pos+=1
		result|=(b&0x7F)<<shift
		if not (b&0x80):break
		shift+=7
	return result,pos

def Parse_ProToBuF(data):
	fields={};pos=0;n=len(data)
	while pos<n:
		try:key,pos=Read_VaRiAnT(data,pos)
		except:break
		fn=key>>3;wt=key&0x07
		try:
			if wt==0:val,pos=Read_VaRiAnT(data,pos)
			elif wt==2:
				ln,pos=Read_VaRiAnT(data,pos);val=data[pos:pos+ln];pos+=ln
			elif wt==5:val=data[pos:pos+4];pos+=4
			elif wt==1:val=data[pos:pos+8];pos+=8
			else:break
		except:break
		fields.setdefault(fn,[]).append(val)
	return fields

def Ua():
	versions=['4.0.18P6','4.0.19P7','4.0.20P1','4.1.0P3','4.1.5P2','4.2.1P8','4.2.3P1','5.0.1B2','5.0.2P4','5.1.0P1','5.2.0B1','5.2.5P3','5.3.0B1','5.3.2P2','5.4.0P1','5.4.3B2','5.5.0P1','5.5.2P3']
	return random.choice(versions)

def build_login_payload(access_token, open_id, gld=False, device_id=None, client_ip=None):
    """حمولة MajorLogin لـ OB56 (القالب مطابق لبوت شغّال). gld=True لنسخة GetLoginData."""
    ver = os.environ.get("LOGIN_VERSION", "").strip()
    if ver.lower() == "auto":
        cv = verr or DEFAULT_VER
    else:
        cv = ver or DEFAULT_VER
    ip = client_ip or "%d.%d.%d.%d" % (random.randint(103, 223), random.randint(10, 250), random.randint(10, 250), random.randint(10, 250))
    f = {3: time.strftime("%Y-%m-%d %H:%M:%S"), 4: "free fire", 5: 1, 7: cv,
         8: "Android OS 9 / API-28 (PQ3A.190605.09022056/3793265)", 9: "Handheld", 10: "Verizon", 11: "WIFI",
         12: 1280, 13: 720, 14: "240", 15: "x86-64 SSE3 SSE4.1 SSE4.2 AVX | 2865 | 4", 16: 7971,
         17: "Adreno (TM) 750", 18: "OpenGL ES 3.1 v1", 19: device_id or ("Google|%s" % uuid.uuid4()),
         20: ip, 21: "en", 22: open_id, 23: "4", 24: "Handheld", 25: "Xiaomi 2210132C", 26: "ME",
         29: access_token, 30: 1, 41: "Verizon", 42: "WIFI", 57: FIELD_57,
         60: 51606, 61: 48000, 62: 2519, 63: 726, 64: 24030, 65: 28234, 66: 50282, 67: 51606,
         73: 2, 74: FIELD_74, 76: 1, 77: FIELD_77, 78: 3, 79: 2, 81: "64", 83: "2019121489", 85: 3,
         86: "OpenGLES2", 87: 4095, 88: 4, 92: 7210, 93: "android", 94: FIELD_94, 95: 21111207,
         96: '{"cur_rate":null,"support_etc2":false}', 97: 1, 99: "0" if gld else "4", 100: "4",
         102: bytes.fromhex(FIELD_102_HEX), 104: 43321, 105: 1, 106: FIELD_106, 107: FIELD_107,
         108: bytes.fromhex(FIELD_108_HEX)}
    if gld:
        f[90] = "Cairo"; f[91] = "C"; f[103] = 1
    return AES.new(LOGIN_KEY, AES.MODE_CBC, LOGIN_IV).encrypt(pad(ProToBuF(f), 16))


xAlInAs_build_login_payload = build_login_payload      # اسم قديم للتوافق


def Strip_MajorLogin_Prefix(body):
	if len(body)<=64:return body
	try:
		if 8 in Parse_ProToBuF(body):return body
	except:pass
	try:
		if 8 in Parse_ProToBuF(body[64:]):return body[64:]
	except:pass
	return body[64:]

def GeT_AccEss(uid,password):
	# الطريقة الحالية (نفس عميل OB56)
	try:
		R=requests.post("https://100067.connect.garena.com/oauth/guest/token/grant",
			headers={"User-Agent":"GarenaMSDK/4.0.42(Redmi 2404ARN45A ;Android 13;en;IN;app 2.132.0 2019118721;)","Accept":"application/json","Accept-Encoding":"gzip","Connection":"Keep-Alive"},
			data={"uid":uid,"password":password,"response_type":"token","client_type":"2","client_secret":"2ee44819e9b4598845141067b281621874d0d5d7af9d8f7e00c1e54715b7d1e3","client_id":"100067"},
			verify=False,timeout=20)
		if R.status_code==200:
			J=R.json();d=J.get("data",J)
			if d.get("access_token") and d.get("open_id"):
				return {"access_token":d["access_token"],"open_id":d["open_id"]}
	except Exception:pass
	# احتياطي: الطريقة القديمة
	url="https://100067.connect.garena.com/api/v2/oauth/guest/token:grant"
	headers={"User-Agent":Ua(),"Content-Type":"application/json; charset=utf-8"}
	R=requests.post(url,headers=headers,json={"client_id":100067,"client_secret":"2ee44819e9b4598845141067b281621874d0d5d7af9d8f7e00c1e54715b7d1e3","client_type":2,"device_id":"","password":password,"response_type":"token","uid":int(uid)},verify=False,timeout=15)
	if R.status_code not in (200,201):return None
	try:J=R.json()
	except:return None
	if J.get("code")!=0:return None
	data=J.get("data",{})
	return {"access_token":data.get("access_token"),"open_id":data.get("open_id")}

def xAlInAs_decrypt_major_login(resp):
	class A: pass
	a = A()
	body = Strip_MajorLogin_Prefix(resp)
	ld = Parse_ProToBuF(body)
	if not ld: return None
	au = ld.get("8") or ld.get(8)
	if type(au) is list: au = au[0]
	if isinstance(au, bytes):
		try: tok = au.decode("utf-8")
		except: tok = ""
	else: tok = str(au or "")
	if not tok.startswith("eyJ"): return None
	
	ub = ld.get("10") or ld.get(10)
	if type(ub) is list: ub = ub[0]
	url = ub.decode("utf-8") if isinstance(ub, bytes) else str(ub or "")
	if not url: return None
	
	ts_raw = ld.get("21") or ld.get(21)
	if type(ts_raw) is list: ts_raw = ts_raw[0]
	ts = int(ts_raw) if ts_raw else int(time.time())
	
	kb = xAlInAs_get_raw_field(body, 22)
	ib = xAlInAs_get_raw_field(body, 23)
	if not kb or not ib: kb, ib = LOGIN_KEY, LOGIN_IV
	
	acc_uid = ld.get("1") or ld.get(1)
	if type(acc_uid) is list: acc_uid = acc_uid[0]
	if isinstance(acc_uid, bytes):
		try: acc_uid = int(acc_uid.hex(), 16)
		except: acc_uid = 0
	
	a.token = tok
	a.account_uid = acc_uid or 0
	a.key = kb
	a.iv = ib
	a.timestamp = ts
	a.url = url
	return a

def xAlInAs_decrypt_login_data(data, key=None, iv=None):
	"""يرجع كائن فيه عناوين السيرفر + raw (البروتوبف بعد فك التشفير). OB56 قد يرد مشفّر بمفتاح الجلسة."""
	def _ok(f):
		return bool(f) and (14 in f or 32 in f or 4 in f)
	cands = []
	if key and iv:
		for off in range(0, max(0, min(64, len(data) - 16))):
			try:
				dec = unpad(AES.new(key, AES.MODE_CBC, iv).decrypt(data[off:]), 16)
			except Exception:
				continue
			cands.append(dec)
	for off in range(0, max(1, min(64, len(data) - 16))):
		cands.append(data[off:])
	for raw in cands:
		pd = Parse_ProToBuF(raw)
		if not _ok(pd): continue
		def get_val(k):
			v = pd.get(k)
			if not v: return None
			if isinstance(v, list): v = v[0]
			return v.decode("utf-8", errors="ignore") if isinstance(v, bytes) else str(v)
		op = get_val(14); cp_ = get_val(32)
		if not op or not cp_: continue
		class P: pass
		p = P(); p.Online_IP_Port = op; p.AccountIP_Port = cp_; p.raw = raw
		return p
	return None

def xAlInAs_read_varint(d, p):
    v = 0
    s = 0
    while True:
        if p >= len(d):
            raise ValueError("truncated")
        b = d[p]
        p += 1
        v |= (b & 0x7F) << s
        if not b & 0x80:
            return v, p
        s += 7
        if s > 70:
            raise ValueError("too long")

def xAlInAs_get_raw_field(d, tf):
    try:
        p = 0
        while p < len(d):
            tag, p = xAlInAs_read_varint(d, p)
            f = tag >> 3
            w = tag & 7
            if w == 0:
                v, p = xAlInAs_read_varint(d, p)
            elif w == 1:
                if p + 8 > len(d):
                    return None
                v = d[p:p + 8]
                p += 8
            elif w == 2:
                ln, p = xAlInAs_read_varint(d, p)
                if p + ln > len(d):
                    return None
                v = d[p:p + ln]
                p += ln
            elif w == 5:
                if p + 4 > len(d):
                    return None
                v = d[p:p + 4]
                p += 4
            else:
                return None
            if f == tf:
                return v
        return None
    except:
        return None


# ───────────── التجميع ─────────────
def _fail(uid, stage):
    LAST_ERROR[str(uid)] = stage
    log.warning("login failed for ...%s at %s", str(uid)[-4:], stage)
    return None


def _login_sync(uid, password, region):
    uid = str(uid)
    LAST_ERROR.pop(uid, None)
    update_version()
    try:
        td = GeT_AccEss(uid, password)
    except Exception as e:
        return _fail(uid, f"oauth error: {type(e).__name__}")
    if not td or not td.get("access_token") or not td.get("open_id"):
        return _fail(uid, "oauth (بيانات الحساب غلط أو محظور)")
    try:
        did = "Google|%s" % uuid.uuid4()
        fake_ip = "%d.%d.%d.%d" % (random.randint(103, 223), random.randint(10, 250), random.randint(10, 250), random.randint(10, 250))
        pyl = build_login_payload(td["access_token"], td["open_id"], device_id=did, client_ip=fake_ip)
        pyl_gld = build_login_payload(td["access_token"], td["open_id"], gld=True, device_id=did, client_ip=fake_ip)
        headers_ml = {
            "User-Agent": "UnityPlayer/2018.4.12f1 (UnityWebRequest/1.0, libcurl/8.5.0-DEV)",
            "Accept-Encoding": "identity",
            "X-GA-SV": str(int(time.time())),
            "Authorization": "Bearer",
            "X-GA": "v1 1",
            "ReleaseVersion": ob,
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Unity-Version": "2018.4.12f1",
            "Host": host,
        }
        r_ml = requests.post(f"{login_url.rstrip('/')}/MajorLogin", headers=headers_ml, data=pyl,
                             verify=False, timeout=15)
    except Exception as e:
        return _fail(uid, f"majorlogin error: {type(e).__name__}")
    if r_ml.status_code not in (200, 201) or not r_ml.content:
        return _fail(uid, f"majorlogin http {r_ml.status_code}")
    ad = xAlInAs_decrypt_major_login(r_ml.content)
    if not ad:
        return _fail(uid, "majorlogin رفض الحساب")
    client_url = ad.url.rstrip("/")
    if not client_url.startswith(("http://", "https://")):
        client_url = "https://" + client_url
    try:
        requests.post(f"{login_url.rstrip('/')}/Ping", data=AES.new(LOGIN_KEY, AES.MODE_CBC, LOGIN_IV).encrypt(pad(b"", 16)),
                      headers={"User-Agent": "UnityPlayer/2018.4.12f1 (UnityWebRequest/1.0, libcurl/8.5.0-DEV)",
                               "Content-Type": "application/x-www-form-urlencoded", "X-Unity-Version": "2018.4.12f1",
                               "X-GA-SV": str(int(time.time())), "X-GA": "v1 1", "ReleaseVersion": ob,
                               "Accept": "*/*", "Accept-Encoding": "deflate, gzip", "Authorization": "Bearer", "Host": host},
                      verify=False, timeout=10)
    except Exception:
        pass
    r_gld = None
    ports = None
    bases = [client_url]
    if CLIENT_FALLBACK.rstrip("/") not in bases:
        bases.append(CLIENT_FALLBACK.rstrip("/"))
    last_http = None
    for base in bases:
        try:
            headers_gld = {
                "User-Agent": "UnityPlayer/2018.4.12f1 (UnityWebRequest/1.0, libcurl/8.5.0-DEV)",
                "Accept": "*/*",
                "Accept-Encoding": "deflate, gzip",
                "X-GA-SV": str(int(time.time())),
                "Authorization": f"Bearer {ad.token}",
                "X-GA": "v1 1",
                "ReleaseVersion": ob,
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Unity-Version": "2018.4.12f1",
            }
            rr = requests.post(f"{base}/GetLoginData", headers=headers_gld, data=pyl_gld, verify=False, timeout=15)
        except Exception as e:
            last_http = f"error {type(e).__name__}"
            continue
        last_http = f"http {rr.status_code}"
        if rr.status_code != 200 or not rr.content:
            continue
        pp = xAlInAs_decrypt_login_data(rr.content, ad.key, ad.iv)
        if pp and pp.Online_IP_Port and pp.AccountIP_Port:
            r_gld, ports, client_url = rr, pp, base
            break
    if not ports:
        return _fail(uid, f"getlogindata {last_http or 'بدون عناوين السيرفر'}")
    try:
        oip, oport = ports.Online_IP_Port.split(":")
        cip, cport = ports.AccountIP_Port.split(":")
    except ValueError:
        return _fail(uid, "عناوين السيرفر بصيغة غلط")
    name, clan_id, clan_data = "Unknown", 0, ""
    if PorTs_pb2 is not None:
        try:
            p = PorTs_pb2.GetLoginData()
            p.ParseFromString(ports.raw)
            name = p.AccountName or name
            clan_id = p.Clan_ID or 0
            clan_data = p.Clan_Compiled_Data or ""
        except Exception:
            pass
    return {
        "bot_uid": str(ad.account_uid),
        "token": ad.token,
        "region": region,
        "key": ad.key,
        "iv": ad.iv,
        "timestamp": int(ad.timestamp) or int(time.time()),
        "online_ip": oip, "online_port": oport,
        "chat_ip": cip, "chat_port": cport,
        "account_name": name, "clan_id": clan_id, "clan_data": clan_data,
        "server_url": client_url,
        "login_data_raw": ports.raw,
    }


async def do_login(uid, password, region_pref="ME"):
    """تسجيل دخول. يرجع dict أو None (والسبب في LAST_ERROR[uid])"""
    loop = asyncio.get_running_loop()
    try:
        return await loop.run_in_executor(None, _login_sync, uid, password, region_pref or "ME")
    except Exception as e:
        return _fail(uid, f"unexpected {type(e).__name__}: {e}")
