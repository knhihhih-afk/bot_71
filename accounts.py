# -*- coding: utf-8 -*-
"""
accounts.py: مخزن حسابات البوت
حسابات الموسيقى في ملف accent.txt (كل سطر  uid:pass). الحساب الأساسي منفصل في acces.txt
وممكن كمان من متغير البيئة ACCOUNTS (أسطر أو فواصل ،  uid:pass).
كل جلسة تاخذ حساب فاضي، وترجعه لما تخلص.
"""
import json
import logging
import os
import random
import time

log = logging.getLogger("accounts")

BASE = os.path.dirname(os.path.abspath(__file__))
ACCOUNTS_FILE = os.environ.get("ACCOUNTS_FILE", os.path.join(BASE, "accent.txt"))
DEFAULT_REGION = os.environ.get("FF_REGION", "ME")
STATE_PATH = os.environ.get("ACCOUNT_STATE_PATH", os.path.join(BASE, "account_state.json"))
MAX_COOLDOWN = 6 * 3600   # أقصى إيقاف لحساب يفشل دايماً (محظور/كلمة سر غلط)
MAX_FAILS = 3          # بعد كم فشل تسجيل دخول متتالي نوقف الحساب مؤقتاً
COOLDOWN = int(os.environ.get("ACCOUNT_COOLDOWN_SECONDS", "300"))   # مدة الإيقاف المؤقت، وبعدها يرجع تلقائياً


def parse_line(line):
    line = line.strip().lstrip("\ufeff")
    if not line or line.startswith("#") or ":" not in line:
        return None
    uid, pw = line.split(":", 1)
    uid, pw = uid.strip(), pw.strip()
    if not uid.isdigit() or not pw:
        return None
    return {"uid": uid, "password": pw, "region": DEFAULT_REGION}


class AccountPool:
    def __init__(self):
        self.accounts = []
        self.in_use = set()
        self.fails = {}
        self.cool_until = {}        # uid -> وقت رجوع الحساب بعد الإيقاف المؤقت
        self.reserved = set()      # حسابات محجوزة (الحساب الأساسي) ما تدخل المخزن
        self.strikes = {}           # uid -> كم مرة انوقف (يكبّر مدة الإيقاف: الحساب الميت ما يبطّئ الدخول)
        self.good = set()           # حسابات سجلت دخول بنجاح (نفضلها عند الاختيار فيدخل البوت أسرع)
        self._next = 0
        self._load_state()
        self.reload()

    def _load_state(self):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                d = json.load(f)
            now = time.time()
            self.strikes = {str(k): int(v) for k, v in d.get("strikes", {}).items()}
            self.good = set(map(str, d.get("good", [])))
            self.cool_until = {str(k): float(v) for k, v in d.get("cool_until", {}).items() if float(v) > now}
        except FileNotFoundError:
            pass
        except Exception as e:
            log.warning("load account state failed: %s", e)

    def _save_state(self):
        try:
            with open(STATE_PATH, "w", encoding="utf-8") as f:
                json.dump({"strikes": self.strikes, "good": sorted(self.good),
                           "cool_until": self.cool_until}, f)
        except Exception as e:
            log.debug("save account state failed: %s", e)

    def reload(self):
        found, seen = [], set()
        try:
            with open(ACCOUNTS_FILE, "r", encoding="utf-8") as f:
                lines = f.read().splitlines()
        except FileNotFoundError:
            lines = []
        except Exception as e:
            log.warning("read accounts file failed: %s", e)
            lines = []
        env = os.environ.get("ACCOUNTS", "")
        for chunk in env.replace(",", "\n").replace(";", "\n").splitlines():
            lines.append(chunk)
        for line in lines:
            acc = parse_line(line)
            if acc and acc["uid"] not in seen:
                seen.add(acc["uid"])
                found.append(acc)
        self.accounts = found
        self.fails = {u: n for u, n in self.fails.items() if u in seen}
        self.in_use &= seen | self.in_use      # لا نفقد حسابات شغالة حالياً
        log.info("accounts loaded: %d", len(found))
        return len(found)

    def _cooling(self, uid):
        t = self.cool_until.get(uid)
        if t is None:
            return False
        if time.time() >= t:                 # انتهى الإيقاف: الحساب يرجع للمخزن
            self.cool_until.pop(uid, None)
            self.fails.pop(uid, None)
            log.info("account ...%s back in pool after cooldown", uid[-4:])
            return False
        return True

    def usable(self):
        return [a for a in self.accounts
                if not self._cooling(a["uid"]) and a["uid"] not in self.reserved]

    def acquire(self):
        """يرجع حساب عشوائي من الحسابات الفاضية (أو None إذا الكل مشغول)"""
        free = [a for a in self.usable() if a["uid"] not in self.in_use]
        if not free:
            return None
        good = [a for a in free if a["uid"] in self.good]
        acc = random.choice(good or free)
        self.in_use.add(acc["uid"])
        return acc

    def release(self, uid):
        self.in_use.discard(str(uid))

    def report_ok(self, uid):
        uid = str(uid)
        self.fails.pop(uid, None)
        self.cool_until.pop(uid, None)
        if uid not in self.good or uid in self.strikes:
            self.good.add(uid)
            self.strikes.pop(uid, None)
            self._save_state()

    def report_fail(self, uid):
        uid = str(uid)
        self.fails[uid] = self.fails.get(uid, 0) + 1
        if self.fails[uid] >= MAX_FAILS:
            n = self.strikes.get(uid, 0)
            wait = min(COOLDOWN * (4 ** n), MAX_COOLDOWN)     # 5د ← 20د ← 80د ← ... ← 6 ساعات
            self.strikes[uid] = n + 1
            self.good.discard(uid)
            self.fails[uid] = 0
            self.cool_until[uid] = time.time() + wait
            self._save_state()
            log.warning("account ...%s paused for %ds (strike %d): login keeps failing, check uid/password or ban",
                        uid[-4:], wait, n + 1)

    def add(self, uid, password):
        acc = parse_line(f"{uid}:{password}")
        if not acc:
            return False
        if any(a["uid"] == acc["uid"] for a in self.accounts):
            return None            # موجود من قبل
        try:
            with open(ACCOUNTS_FILE, "a", encoding="utf-8") as f:
                f.write(f"\n{acc['uid']}:{acc['password']}")
        except Exception as e:
            log.warning("append account failed: %s", e)
        self.accounts.append(acc)
        return True

    def stats(self):
        usable = self.usable()
        bad = len(self.accounts) - len(usable)
        busy = len([a for a in usable if a["uid"] in self.in_use])
        return {"total": len(self.accounts), "usable": len(usable), "busy": busy,
                "free": len(usable) - busy, "bad": bad}


pool = AccountPool()
