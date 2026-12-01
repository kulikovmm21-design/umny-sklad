#!/usr/bin/env python3
"""
Умный склад ВИШ — сервер.

Работает на стандартной библиотеке Python 3.10+ (ничего устанавливать не нужно):
  python server.py --demo          — показ: демо-данные, только на этом компьютере (http://localhost:8000)
  python server.py                 — рабочий режим: пустая база; сначала создайте администратора:
  python server.py --create-admin  — спросит код, имя и пароль
  python server.py --behind-https-proxy           — за nginx/Caddy с HTTPS (рекомендуется)
  python server.py --cert cert.pem --key key.pem   — HTTPS напрямую
  python server.py --backup-now DIR               — согласованная резервная копия базы
  python server.py --verify-backup FILE           — пробное восстановление копии и проверка

Что делает сервер ради безопасности:
  * пароли хранит только как хеш scrypt с солью (сами пароли нигде не лежат);
  * вход создаёт сессию в cookie HttpOnly + SameSite=Strict, токен в базе хранится как хеш;
  * сессия сотрудника закрывается после 30 минут бездействия, студента — после 2 часов;
  * после 5 неверных паролей с одного адреса вход в учётную запись с этого адреса закрывается на 5 минут,
    после 20 неверных паролей к одной учётной записи с любых адресов — на 15 минут,
    после 50 неверных попыток с одного адреса закрывается сам адрес;
  * временный пароль действует ограниченное время и годится только для того, чтобы задать свой;
  * каждое изменение проверяется на сервере: права роли, статус предмета, владелец;
  * студент видит только свои предметы, заявки и историю;
  * запросы на изменение принимаются только со своего сайта (защита от CSRF);
  * журнал безопасности: входы, неудачные попытки, выдача паролей, действия администратора;
  * история изменений заявок, предметов и учётных записей: только добавление, править и удалять нельзя.
"""
import argparse
import datetime as dt
import glob
import ipaddress
import getpass
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import sqlite3
import ssl
import sys
import threading
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(BASE, "static")
STATIC_FILES = {"/": ("index.html", "text/html; charset=utf-8"),
                "/index.html": ("index.html", "text/html; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8")}
VENDOR_RE = re.compile(r"/vendor/([a-z0-9][a-z0-9._-]{0,80}\.(js|css|woff2))")   # библиотеки и шрифты, скачанные tools/fetch_vendor.py
VENDOR_TYPES = {"js": "text/javascript; charset=utf-8", "css": "text/css; charset=utf-8", "woff2": "font/woff2"}
VENDOR_STUBS = {"fonts.css", "jsbarcode.min.js", "qrcode.min.js", "xlsx.full.min.js"}

STAFF_IDLE = 30 * 60          # сотрудник: выход после 30 минут бездействия
STUDENT_IDLE = 2 * 60 * 60    # студент: после 2 часов
SESSION_MAX = 12 * 60 * 60    # любая сессия живёт не дольше 12 часов
LOGIN_FAILS = 5               # неверных паролей к учётной записи с одного адреса
LOGIN_LOCK = 5 * 60
ACCOUNT_FAILS = 20            # неверных паролей к учётной записи со всех адресов вместе
ACCOUNT_LOCK = 15 * 60
IP_FAILS = 50                 # неверных попыток с одного адреса (в вузе много людей за одним адресом)
IP_LOCK = 15 * 60
OLD_PW_FAILS = 5              # неверных «текущих» паролей при смене — сессия закрывается
ANON_REQ_LIMIT = 5            # заявок без входа с одного адреса за 10 минут
TEMP_PW_STAFF = 72 * 3600     # сколько действует временный пароль
TEMP_PW_STUDENT = 7 * 24 * 3600
MAX_BODY = 64 * 1024
MAX_CONNECTIONS = 64          # одновременных соединений; лишние получают 503
SOCKET_TIMEOUT = 15           # секунд на запрос: медленные соединения закрываются
COOKIE = "sklad_sid"
SCHEMA_VERSION = 2

CATS = ["Инструмент", "Электроника", "Измерения", "Макетирование"]
GROUPS = ["ШАД-111", "ШАД-112", "ШАДк-111", "ШЦТ-111", "ШИН-171", "ШМС-111", "ШМС-112", "ШТД-111", "ШТА-171", "ШТС-111",
          "ШАД-211", "ШЦТ-211", "ШИН-271", "ШМС-211", "ШМС-212", "ШТД-211", "ШТА-271", "ШТС-211", "ШЭТ-211",
          "ШАД-311", "ШЦТ-311", "ШМС-311", "ШМС-312", "ШТД-311", "ШТС-311", "ШЭТ-311",
          "ШАД-411", "ШЦТ-411", "ШМС-411", "ШМС-412", "ШТД-411", "ШТС-411"]
ROLES = {"admin": "Администратор склада", "assistant": "Ассистент склада"}
COMMON_PASSWORDS = {"12345678", "123456789", "1234567890", "password", "password1", "qwerty123", "qwertyui",
                    "11111111", "00000000", "йцукенгш", "пароль123", "abc12345", "iloveyou", "sklad123", "student1"}

WRITE_LOCK = threading.Lock()
DB_PATH = os.path.join(BASE, "sklad.db")
TRUST_PROXY = False
TRUSTED_PROXIES = {"127.0.0.1", "::1"}
SECURE_COOKIE = False


class ApiError(Exception):
    def __init__(self, status, message, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


# ---------------------------------------------------------------- пароли

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 17, 8, 1        # OWASP Password Storage Cheat Sheet: N ≥ 2^17, r = 8, p = 1
SCRYPT_MAXMEM = 256 * 1024 * 1024                    # одно вычисление занимает около 128 МБ памяти
HASH_SLOTS = threading.BoundedSemaphore(2)           # не больше двух вычислений сразу: память и процессор не кончатся


def _scrypt(pw, salt, n, r, p, dklen):
    with HASH_SLOTS:
        return hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=dklen, maxmem=SCRYPT_MAXMEM)


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = _scrypt(pw, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P, 32)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${h.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, h = stored.split("$")
        if algo != "scrypt" or not (2 ** 10 <= int(n) <= 2 ** 20 and 1 <= int(r) <= 16 and 1 <= int(p) <= 4):
            return False
        got = _scrypt(pw, bytes.fromhex(salt), int(n), int(r), int(p), len(h) // 2)
        return hmac.compare_digest(got.hex(), h)
    except Exception:
        return False


def needs_rehash(stored: str) -> bool:
    """Хеш, сделанный с прежними, более слабыми параметрами, пересчитывается при следующем входе."""
    try:
        _, n, r, p, _, _ = stored.split("$")
        return (int(n), int(r), int(p)) != (SCRYPT_N, SCRYPT_R, SCRYPT_P)
    except ValueError:
        return True


DUMMY_HASH = hash_password(secrets.token_hex(12))  # чтобы время ответа не выдавало, есть ли такой логин


def password_problem(pw: str, login: str = "") -> str:
    if not isinstance(pw, str) or len(pw) < 8:
        return "Пароль должен быть не короче 8 символов."
    if len(pw) > 128:
        return "Пароль слишком длинный."
    if pw.lower() in COMMON_PASSWORDS or len(set(pw)) < 4:
        return "Этот пароль слишком простой, его легко подобрать."
    if login and login.lower() in pw.lower():
        return "Пароль не должен содержать логин."
    return ""


def temp_password() -> str:
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"   # без похожих символов: l, 1, o, 0, i
    raw = "".join(secrets.choice(alphabet) for _ in range(10))
    return raw[:5] + "-" + raw[5:]


# ---------------------------------------------------------------- база

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS staff(code TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','assistant')),
  pw TEXT NOT NULL, must_change INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1, created TEXT);
CREATE TABLE IF NOT EXISTS students(id TEXT PRIMARY KEY, name TEXT NOT NULL, grp TEXT NOT NULL, phone TEXT,
  pw TEXT, must_change INTEGER NOT NULL DEFAULT 1, active INTEGER NOT NULL DEFAULT 1, created TEXT);
CREATE TABLE IF NOT EXISTS items(id TEXT PRIMARY KEY, name TEXT NOT NULL, cat TEXT NOT NULL, loan INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL CHECK(status IN ('available','issued','repair','lost')), holder TEXT, since TEXT, due TEXT, issues INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS log(id INTEGER PRIMARY KEY AUTOINCREMENT, t TEXT NOT NULL, type TEXT NOT NULL, student TEXT,
  items TEXT NOT NULL, ms INTEGER NOT NULL DEFAULT 0, staff TEXT);
CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, t TEXT NOT NULL, name TEXT NOT NULL, grp TEXT NOT NULL, phone TEXT NOT NULL,
  item TEXT NOT NULL, comment TEXT, status TEXT NOT NULL, reason TEXT, decided_by TEXT, decided_at TEXT, issued_at TEXT, student_id TEXT);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, kind TEXT NOT NULL, uid TEXT NOT NULL,
  created REAL NOT NULL, last_seen REAL NOT NULL, ip TEXT);
CREATE TABLE IF NOT EXISTS attempts(key TEXT PRIMARY KEY, fails INTEGER NOT NULL, first REAL NOT NULL, locked_until REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT, t TEXT NOT NULL, actor TEXT, action TEXT NOT NULL, detail TEXT, ip TEXT);
"""

# Схема 2: история изменений (только добавление), срок временных паролей, согласие на обработку данных.
MIGRATION_2 = """
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY AUTOINCREMENT, t TEXT NOT NULL, actor TEXT NOT NULL, ip TEXT,
  entity TEXT NOT NULL, entity_id TEXT NOT NULL, action TEXT NOT NULL, before TEXT, after TEXT);
CREATE INDEX IF NOT EXISTS history_entity ON history(entity, entity_id);
CREATE TRIGGER IF NOT EXISTS history_no_update BEFORE UPDATE ON history
  BEGIN SELECT RAISE(ABORT, 'history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS history_no_delete BEFORE DELETE ON history
  WHEN coalesce((SELECT value FROM meta WHERE key='demo'), '0') <> '1'
  BEGIN SELECT RAISE(ABORT, 'history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
  BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
"""


class DbBusy(Exception):
    pass


def connect():
    conn = sqlite3.connect(DB_PATH, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


class Tx:
    """Транзакция записи: одна на весь сервер, чтобы две стойки не выдали один предмет дважды."""
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        if not WRITE_LOCK.acquire(timeout=20):
            raise DbBusy()
        try:
            self.conn.execute("BEGIN IMMEDIATE")
        except BaseException:        # без этого одна ошибка «база занята» навсегда оставляла замок закрытым
            WRITE_LOCK.release()
            raise
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        try:
            self.conn.execute("ROLLBACK" if exc_type else "COMMIT")
        finally:
            WRITE_LOCK.release()
        return False


def now_iso():
    return dt.datetime.now().replace(microsecond=0).isoformat()


def today():
    return dt.date.today()


def add_days(d: str, n: int) -> str:
    return (dt.date.fromisoformat(d) + dt.timedelta(days=n)).isoformat()


def default_sem_end(d: dt.date) -> str:
    if 2 <= d.month <= 6:
        return dt.date(d.year, 6, 30).isoformat()
    if d.month == 1:
        return dt.date(d.year, 1, 31).isoformat()
    return dt.date(d.year, 12, 26).isoformat()


def meta_get(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def meta_set(conn, key, value):
    conn.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def audit(conn, actor, action, detail="", ip=""):
    conn.execute("INSERT INTO audit(t,actor,action,detail,ip) VALUES(?,?,?,?,?)", (now_iso(), actor, action, detail[:300], ip))


HISTORY_FIELDS = {
    "request": ("requests", "id", ["status", "name", "grp", "phone", "item", "comment", "reason", "decided_by", "decided_at", "issued_at", "student_id"]),
    "item": ("items", "id", ["name", "cat", "loan", "status", "holder", "since", "due"]),
    "student": ("students", "id", ["name", "grp", "phone", "active", "must_change"]),
    "staff": ("staff", "code", ["name", "role", "active", "must_change"]),
}


def snapshot(conn, entity, eid):
    table, key, fields = HISTORY_FIELDS[entity]
    r = conn.execute(f"SELECT {','.join(fields)} FROM {table} WHERE {key}=?", (eid,)).fetchone()
    return {f: r[f] for f in fields} if r else None


def history(conn, actor, ip, entity, eid, action, before):
    """Запись в историю: состояние до и после. Пароли и токены в историю не попадают никогда."""
    after = snapshot(conn, entity, eid)
    if before is not None and after is not None:
        changed = {k for k in after if before.get(k) != after[k]}
        before = {k: before[k] for k in changed}
        after = {k: after[k] for k in changed}
    conn.execute("INSERT INTO history(t,actor,ip,entity,entity_id,action,before,after) VALUES(?,?,?,?,?,?,?,?)",
                 (now_iso(), actor, ip, entity, str(eid), action,
                  json.dumps(before, ensure_ascii=False) if before is not None else None,
                  json.dumps(after, ensure_ascii=False) if after is not None else None))


DEMO_STAFF = [("1001", "Александр Юрьевич", "admin", "sklad2026"), ("2002", "Дежурный ассистент", "assistant", "vish2026")]
DEMO_STUDENT_PASSWORD = "student2026"  # noqa: S105 — только демо-база, вход по нему закрыт из сети
DEMO_HINTS = {"staff": [["1001", "sklad2026", "администратор"], ["2002", "vish2026", "ассистент"]],
              "student": ["ST-240103", DEMO_STUDENT_PASSWORD, "Иванов Артём"]}


def seed_demo(conn):
    """Демо-данные: те же предметы и студенты, что в прототипе, но даты считаются от сегодняшнего дня."""
    rnd = random.Random(20261009)
    td = today()
    sem_end = default_sem_end(td)
    start = td - dt.timedelta(days=37)
    for t in ["staff", "students", "items", "log", "requests", "history", "sessions"]:
        conn.execute(f"DELETE FROM {t}")
    for code, name, role, pw in DEMO_STAFF:
        conn.execute("INSERT INTO staff(code,name,role,pw,must_change,active,created) VALUES(?,?,?,?,0,1,?)",
                     (code, name, role, hash_password(pw), now_iso()))
    types = [("Паяльная станция", "Электроника", 6, 0), ("Мультиметр цифровой", "Измерения", 8, 0), ("Arduino Uno R3", "Электроника", 15, 0),
             ("Макетная плата 830 точек", "Электроника", 20, 0), ("Набор датчиков 37 шт.", "Электроника", 6, 0), ("Raspberry Pi 4", "Электроника", 5, 0),
             ("Набор отвёрток прецизионный", "Инструмент", 10, 0), ("Термоклеевой пистолет", "Макетирование", 8, 0), ("Макетный нож", "Макетирование", 12, 0),
             ("Коврик для резки А3", "Макетирование", 10, 0), ("Штангенциркуль", "Измерения", 6, 0), ("Дрель-шуруповёрт", "Инструмент", 4, 7),
             ("Лобзик электрический", "Инструмент", 3, 7), ("Бокорезы", "Инструмент", 8, 0)]
    items, n = [], 1
    for name, cat, cnt, loan in types:
        for _ in range(cnt):
            items.append({"id": f"{n:03d}", "name": name, "cat": cat, "loan": loan, "status": "available",
                          "holder": None, "since": None, "due": None, "issues": 0})
            n += 1
    people = [("Иванов Артём Сергеевич", "ШАД-211"), ("Смирнова Полина Андреевна", "ШЦТ-211"), ("Кузнецов Даниил Олегович", "ШАД-111"),
              ("Попова Вероника Игоревна", "ШЦТ-311"), ("Васильев Егор Дмитриевич", "ШМС-211"), ("Соколова Алина Максимовна", "ШТД-111"),
              ("Михайлов Тимур Русланович", "ШАД-311"), ("Новикова Дарья Павловна", "ШЦТ-111"), ("Фёдоров Кирилл Алексеевич", "ШИН-271"),
              ("Морозова Ева Николаевна", "ШАД-112"), ("Волков Никита Евгеньевич", "ШТС-211"), ("Лебедева София Романовна", "ШЭТ-311"),
              ("Иванова Мария Викторовна", "ШЦТ-211"), ("Орлов Матвей Ильич", "ШМС-111")]
    students = [{"id": f"ST-{240100 + i * 7 + 3}", "name": nm, "grp": g} for i, (nm, g) in enumerate(people)]
    demo_pw = hash_password(DEMO_STUDENT_PASSWORD)   # в демо у всех студентов один пароль; в работе у каждого свой
    phones = {}
    for i, s in enumerate(students):
        phones[s["id"]] = f"+7 (900) 123-45-{i + 10:02d}"
        conn.execute("INSERT INTO students(id,name,grp,phone,pw,must_change,active,created) VALUES(?,?,?,?,?,0,1,?)",
                     (s["id"], s["name"], s["grp"], phones[s["id"]], demo_pw, now_iso()))
    log = []

    def at(day, h=None, m=None):
        x = dt.datetime.combine(day, dt.time(h if h is not None else 9 + rnd.randrange(8), m if m is not None else rnd.randrange(60)))
        return x.isoformat()

    for _ in range(26):
        it = rnd.choice([x for x in items if x["status"] == "available"])
        st = rnd.choice(students)
        d1 = start + dt.timedelta(days=rnd.randrange(20))
        d2 = d1 + dt.timedelta(days=3 + rnd.randrange(10))
        it["issues"] += 1
        log.append((at(d1), "issue", st["id"], [it["id"]], 5000 + rnd.randrange(9000), rnd.choice(["1001", "2002"])))
        log.append((at(d2), "return", st["id"], [it["id"]], 4000 + rnd.randrange(7000), rnd.choice(["1001", "2002"])))
    for st in students[:12]:
        d = start + dt.timedelta(days=rnd.randrange(36))
        if d >= td:
            d = td - dt.timedelta(days=1)
        got = []
        for _ in range(2 + rnd.randrange(4)):
            it = rnd.choice([x for x in items if x["status"] == "available"])
            it.update(status="issued", holder=st["id"], since=d.isoformat(),
                      due=add_days(d.isoformat(), it["loan"]) if it["loan"] else sem_end)
            it["issues"] += 1
            got.append(it["id"])
        log.append((at(d), "issue", st["id"], got, 6000 + rnd.randrange(10000), rnd.choice(["1001", "2002"])))
    drill = next((x for x in items if x["name"] == "Дрель-шуруповёрт" and x["status"] == "available"), None)
    if drill:
        d = td - dt.timedelta(days=62)
        drill.update(status="issued", holder=students[4]["id"], since=d.isoformat(), due=add_days(d.isoformat(), 7))
        drill["issues"] += 1
        log.append((at(d, 14, 12), "issue", students[4]["id"], [drill["id"]], 7300, "1001"))
    av = [x for x in items if x["status"] == "available"]
    av[3]["status"] = "repair"
    av[17]["status"] = "repair"
    av[40]["status"] = "lost"
    log.append((at(td - dt.timedelta(days=10), 16, 40), "damage", students[2]["id"], [av[17]["id"]], 0, "1001"))
    for it in items:
        conn.execute("INSERT INTO items(id,name,cat,loan,status,holder,since,due,issues) VALUES(?,?,?,?,?,?,?,?,?)",
                     (it["id"], it["name"], it["cat"], it["loan"], it["status"], it["holder"], it["since"], it["due"], it["issues"]))
    for t, typ, st, its, ms, sf in sorted(log):
        conn.execute("INSERT INTO log(t,type,student,items,ms,staff) VALUES(?,?,?,?,?,?)", (t, typ, st, json.dumps(its), ms, sf))
    y1, y2 = td - dt.timedelta(days=2), td - dt.timedelta(days=1)
    reqs = [("Z-001", at(y1, 11, 20), "Новикова Дарья Павловна", "ШЦТ-111", phones["ST-240152"], "Raspberry Pi 4",
             "Проект «Умная теплица», нужен на 2 недели", "approved", None, "1001", at(y1, 15, 2), "ST-240152"),
            ("Z-002", at(y2, 9, 45), "Орлов Матвей Ильич", "ШМС-111", phones["ST-240194"], "Лобзик электрический", "Макет к защите концепции",
             "rejected", "Лобзик выдаётся только после инструктажа по технике безопасности. Запишитесь на инструктаж.", "1001", at(y2, 12, 10), "ST-240194"),
            ("Z-003", at(td, 10, 5), "Иванов Артём Сергеевич", "ШАД-211", phones["ST-240103"], "Набор датчиков 37 шт.", "", "new", None, None, None, "ST-240103"),
            ("Z-004", at(td, 10, 41), "Захарова Ксения Андреевна", "ШАД-112", "+7 (900) 123-45-04", "Arduino Uno R3", "Командный проект, нас трое",
             "new", None, None, None, None),
            ("Z-005", at(td, 11, 30), "Белов Глеб Максимович", "ШТД-211", "+7 (900) 123-45-05", "Паяльная станция", "", "new", None, None, None, None)]
    for r in reqs:
        conn.execute("INSERT INTO requests(id,t,name,grp,phone,item,comment,status,reason,decided_by,decided_at,student_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", r)
    meta_set(conn, "semEnd", sem_end)
    meta_set(conn, "demo", "1")


def secure_file_modes():
    """База и её служебные файлы читаются только владельцем (в них хеши паролей и телефоны)."""
    for f in (DB_PATH, DB_PATH + "-wal", DB_PATH + "-shm"):
        if os.path.exists(f):
            try:
                os.chmod(f, 0o600)
            except OSError:
                pass


def migrate(conn):
    """Обновляет базу прежней версии без потери данных. Повторный запуск ничего не ломает."""
    ver = int(meta_get(conn, "schema", "1"))
    if ver >= SCHEMA_VERSION:
        return
    cols = {t: {r["name"] for r in conn.execute(f"PRAGMA table_info({t})")} for t in ("staff", "students", "requests")}
    conn.executescript(MIGRATION_2)          # только CREATE ... IF NOT EXISTS: безопасно повторять
    with Tx(conn):
        for t in ("staff", "students"):
            if "temp_until" not in cols[t]:
                conn.execute(f"ALTER TABLE {t} ADD COLUMN temp_until REAL")
        if "consent_at" not in cols["requests"]:
            conn.execute("ALTER TABLE requests ADD COLUMN consent_at TEXT")
        # у тех, кому уже выдан временный пароль, отсчёт срока начинается с обновления
        conn.execute("UPDATE staff SET temp_until=? WHERE must_change=1 AND temp_until IS NULL", (time.time() + TEMP_PW_STAFF,))
        conn.execute("UPDATE students SET temp_until=? WHERE must_change=1 AND temp_until IS NULL", (time.time() + TEMP_PW_STUDENT,))
        meta_set(conn, "schema", str(SCHEMA_VERSION))
        audit(conn, "system", "База обновлена", f"схема {ver} → {SCHEMA_VERSION}")


def init_db(demo: bool):
    conn = connect()
    conn.executescript(SCHEMA)
    if meta_get(conn, "schema") is None:
        with Tx(conn):
            meta_set(conn, "schema", "1")
            meta_set(conn, "semEnd", default_sem_end(today()))
            meta_set(conn, "demo", "1" if demo else "0")
            audit(conn, "system", "База создана", "с демо-данными" if demo else "пустая")
    migrate(conn)
    if demo and meta_get(conn, "demo") == "1" and not conn.execute("SELECT 1 FROM staff").fetchone():
        with Tx(conn):
            seed_demo(conn)
    is_demo = meta_get(conn, "demo") == "1"
    admins = conn.execute("SELECT count(*) FROM staff WHERE role='admin' AND active=1").fetchone()[0]
    conn.close()
    secure_file_modes()
    return is_demo, admins


# ---------------------------------------------------------------- проверка ввода

NAME_RE = re.compile(r"^[А-Яа-яЁёA-Za-z][А-Яа-яЁёA-Za-z\- ]{1,99}$")


def clean_name(v):
    v = re.sub(r"\s+", " ", str(v or "")).strip()
    if not NAME_RE.match(v) or len(v.split(" ")) < 2:
        raise ApiError(400, "Введите фамилию и имя буквами, отчество — если есть.", field="name")
    return v


def clean_group(v):
    if v not in GROUPS:
        raise ApiError(400, "Выберите группу из списка.", field="group")
    return v


def clean_phone(v):
    d = re.sub(r"\D", "", str(v or ""))
    if len(d) == 10:
        d = "7" + d
    if d[:1] == "8":
        d = "7" + d[1:]
    if len(d) != 11 or d[0] != "7":
        raise ApiError(400, "Введите номер телефона полностью: +7 и 10 цифр.", field="phone")
    return f"+7 ({d[1:4]}) {d[4:7]}-{d[7:9]}-{d[9:11]}"


def clean_text(v, limit):
    v = str(v or "").strip()
    if len(v) > limit:
        raise ApiError(400, f"Текст длиннее {limit} символов.")
    return v


def need_list(v, limit, what):
    if not isinstance(v, list) or not v or len(v) > limit:
        raise ApiError(400, f"Неверный список: {what}.")
    return v


# ---------------------------------------------------------------- представление данных

def item_dict(r, mask_for=None):
    d = {"id": r["id"], "name": r["name"], "cat": r["cat"], "loan": r["loan"], "status": r["status"],
         "holder": r["holder"], "since": r["since"], "due": r["due"], "issues": r["issues"]}
    if mask_for is not None and r["holder"] != mask_for:
        d.update(holder=None, since=None, due=None, issues=0)   # чужие предметы: студент видит только статус
    return d


def request_dict(r):
    return {"id": r["id"], "t": r["t"], "name": r["name"], "group": r["grp"], "phone": r["phone"], "item": r["item"],
            "comment": r["comment"] or "", "status": r["status"], "reason": r["reason"], "decidedBy": r["decided_by"],
            "decidedAt": r["decided_at"], "issuedAt": r["issued_at"], "studentId": r["student_id"],
            "verified": r["student_id"] is not None}


def log_dict(r):
    return {"t": r["t"], "type": r["type"], "student": r["student"], "items": json.loads(r["items"]), "ms": r["ms"], "staff": r["staff"]}


def student_dict(r, with_phone=True):
    return {"id": r["id"], "name": r["name"], "group": r["grp"], "phone": (r["phone"] or "") if with_phone else "",
            "hasPassword": bool(r["pw"]), "active": bool(r["active"])}


def base_state(conn):
    return {"today": today().isoformat(), "settings": {"semEnd": meta_get(conn, "semEnd")}, "demo": meta_get(conn, "demo") == "1"}


# ---------------------------------------------------------------- HTTP

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=(self)",
    "Cross-Origin-Resource-Policy": "same-origin",
    # Скрипты и шрифты только со своего сервера: сторонние CDN больше не нужны (см. tools/fetch_vendor.py).
    # 'unsafe-inline' для стилей остаётся: разметка использует атрибуты style; скрипты встраивать нельзя.
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
                               "img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                               "form-action 'self'; object-src 'none'",
}


def is_trusted_proxy(addr):
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return addr in TRUSTED_PROXIES or ip.is_loopback


def cookie_name():
    # Префикс __Host- браузер принимает только с Secure, Path=/ и без Domain: cookie нельзя подложить с поддомена.
    return "__Host-" + COOKIE if SECURE_COOKIE else COOKIE


class Handler(BaseHTTPRequestHandler):
    server_version = "Sklad"
    sys_version = ""

    # --- служебное
    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    timeout = SOCKET_TIMEOUT          # StreamRequestHandler закрывает соединение, если клиент молчит дольше

    def client_ip(self):
        peer = self.client_address[0]
        if TRUST_PROXY and is_trusted_proxy(peer):
            # Берём ПОСЛЕДНИЙ адрес: его дописал наш прокси. Первые значения клиент может подставить сам.
            fwd = [x.strip() for x in self.headers.get("X-Forwarded-For", "").split(",") if x.strip()]
            if fwd:
                try:
                    return str(ipaddress.ip_address(fwd[-1]))
                except ValueError:
                    pass
        return peer

    def send(self, status, body: bytes, ctype, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        if SECURE_COOKIE:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, status, data, extra_headers=None):
        hdrs = [("Cache-Control", "no-store")] + (extra_headers or [])
        self.send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", hdrs)

    def cookie_header(self, token, max_age):
        parts = [f"{cookie_name()}={token}", "Path=/", "HttpOnly", "SameSite=Strict", f"Max-Age={max_age}"]
        if SECURE_COOKIE:
            parts.append("Secure")
        return ("Set-Cookie", "; ".join(parts))

    def token(self):
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        c = cookies.SimpleCookie()
        try:
            c.load(raw)
        except cookies.CookieError:
            return None
        m = c.get(cookie_name())
        return m.value if m else None

    # --- сессия
    def session(self, conn):
        tok = self.token()
        if not tok or len(tok) > 100:
            return None
        th = hashlib.sha256(tok.encode()).hexdigest()
        row = conn.execute("SELECT * FROM sessions WHERE token_hash=?", (th,)).fetchone()
        if not row:
            return None
        t = time.time()
        idle = STAFF_IDLE if row["kind"] == "staff" else STUDENT_IDLE
        if t - row["last_seen"] > idle or t - row["created"] > SESSION_MAX:
            with Tx(conn):
                conn.execute("DELETE FROM sessions WHERE token_hash=?", (th,))
            return None
        if row["kind"] == "staff":
            user = conn.execute("SELECT * FROM staff WHERE code=? AND active=1", (row["uid"],)).fetchone()
        else:
            user = conn.execute("SELECT * FROM students WHERE id=? AND active=1", (row["uid"],)).fetchone()
        if not user:
            return None
        if t - row["last_seen"] > 30:
            with Tx(conn):
                conn.execute("UPDATE sessions SET last_seen=? WHERE token_hash=?", (t, th))
        return {"kind": row["kind"], "uid": row["uid"], "user": user, "token_hash": th}

    def need(self, sess, kind=None, admin=False):
        if not sess:
            raise ApiError(401, "Войдите заново: сессия закончилась.")
        if kind and sess["kind"] != kind:
            raise ApiError(403, "Недостаточно прав.")
        if admin and (sess["kind"] != "staff" or sess["user"]["role"] != "admin"):
            raise ApiError(403, "Это может сделать только администратор склада.")
        if sess["user"]["must_change"] and self.path_only not in ("/api/password", "/api/logout", "/api/session"):
            raise ApiError(403, "Сначала смените временный пароль.", mustChange=True)
        return sess

    # --- защита от чужих сайтов и лишнего
    def check_post(self):
        if self.headers.get("X-Requested-With") != "sklad":
            raise ApiError(403, "Запрос отклонён.")
        ctype = self.headers.get("Content-Type", "")
        if not ctype.startswith("application/json"):
            raise ApiError(415, "Нужен JSON.")
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc != self.headers.get("Host"):
            raise ApiError(403, "Запрос с чужого сайта отклонён.")
        site = self.headers.get("Sec-Fetch-Site")
        if site and site not in ("same-origin", "none"):
            raise ApiError(403, "Запрос с чужого сайта отклонён.")
        if self.headers.get("Transfer-Encoding"):
            raise ApiError(411, "Нужна длина запроса.")
        raw_len = (self.headers.get("Content-Length") or "0").strip()
        if not raw_len.isdigit() or len(raw_len) > 9:     # отрицательная или кривая длина раньше вешала поток
            raise ApiError(400, "Неверная длина запроса.")
        length = int(raw_len)
        if length > MAX_BODY:
            raise ApiError(413, "Слишком большой запрос.")
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, RecursionError):
            raise ApiError(400, "Неверный JSON.") from None
        if not isinstance(body, dict):
            raise ApiError(400, "Неверный JSON.")
        return body

    # --- вход: ограничение попыток
    def locked(self, conn, key):
        row = conn.execute("SELECT * FROM attempts WHERE key=?", (key,)).fetchone()
        return row and row["locked_until"] > time.time() and int(row["locked_until"] - time.time()) + 1

    def fail(self, conn, key, limit, lock, window=15 * 60):
        t = time.time()
        row = conn.execute("SELECT * FROM attempts WHERE key=?", (key,)).fetchone()
        if not row or t - row["first"] > window:
            conn.execute("INSERT INTO attempts(key,fails,first,locked_until) VALUES(?,1,?,0) "
                         "ON CONFLICT(key) DO UPDATE SET fails=1, first=excluded.first, locked_until=0", (key, t))
            return 1
        fails = row["fails"] + 1
        conn.execute("UPDATE attempts SET fails=?, locked_until=? WHERE key=?", (fails, t + lock if fails >= limit else 0, key))
        return fails

    # --- маршруты
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self.path_only = urlparse(self.path).path
        if self.path_only in STATIC_FILES:
            fname, ctype = STATIC_FILES[self.path_only]
            with open(os.path.join(STATIC, fname), "rb") as f:
                return self.send(200, f.read(), ctype, [("Cache-Control", "no-cache")])
        mv = VENDOR_RE.fullmatch(self.path_only)
        if mv:
            path = os.path.join(STATIC, "vendor", mv.group(1))   # имя проверено выражением: без «/» и «..»
            if os.path.isfile(path):
                with open(path, "rb") as f:
                    return self.send(200, f.read(), VENDOR_TYPES[mv.group(2)], [("Cache-Control", "max-age=86400")])
            if mv.group(1) in VENDOR_STUBS:   # библиотеки ещё не скачаны: пустая заглушка, страница работает без них
                return self.send(200, b"", VENDOR_TYPES[mv.group(2)], [("Cache-Control", "no-store")])
        if self.path_only.startswith("/api/"):
            return self.api("GET")
        self.send(404, "Не найдено".encode(), "text/plain; charset=utf-8")

    def do_POST(self):
        self.path_only = urlparse(self.path).path
        if self.path_only.startswith("/api/"):
            return self.api("POST")
        self.send(404, "Не найдено".encode(), "text/plain; charset=utf-8")

    def api(self, method):
        conn = connect()
        try:
            body = self.check_post() if method == "POST" else {}
            sess = self.session(conn)
            route = ROUTES.get((method, self.path_only))
            params = []
            if not route:
                for (m, pattern), fn in PATTERN_ROUTES:
                    mt = pattern.fullmatch(self.path_only)
                    if m == method and mt:
                        route, params = fn, list(mt.groups())
                        break
            if not route:
                raise ApiError(404, "Нет такого адреса.")
            result = route(self, conn, sess, body, *params)
            if isinstance(result, tuple):
                data, headers = result
            else:
                data, headers = result, []
            self.send_json(200, data, headers)
        except ApiError as e:
            self.send_json(e.status, dict(error=e.message, **e.extra))
        except (BrokenPipeError, ConnectionResetError):
            pass                                   # клиент ушёл, отвечать некому
        except (DbBusy, sqlite3.OperationalError) as e:
            if isinstance(e, sqlite3.OperationalError) and "locked" not in str(e) and "busy" not in str(e):
                sys.stderr.write(f"Ошибка базы: {type(e).__name__}\n")
                return self.send_json(500, {"error": "Ошибка на сервере. Попробуйте ещё раз."})
            self.send_json(503, {"error": "База данных занята. Повторите через несколько секунд."})
        except Exception as e:  # не показываем внутренности наружу; в журнал — только тип ошибки и место
            tb = e.__traceback__
            while tb and tb.tb_next:
                tb = tb.tb_next
            sys.stderr.write(f"Ошибка: {type(e).__name__} в строке {tb.tb_lineno if tb else '?'}\n")
            try:
                self.send_json(500, {"error": "Ошибка на сервере. Попробуйте ещё раз."})
            except OSError:
                pass
        finally:
            conn.close()


class BoundedServer(ThreadingHTTPServer):
    """Не больше MAX_CONNECTIONS потоков: тысячи медленных соединений не исчерпают память и потоки."""
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            try:
                request.settimeout(2)
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\nRetry-After: 5\r\n\r\n")
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


# ---------------------------------------------------------------- обработчики API

def ip_of(h):
    return h.client_ip()


def api_session(h, conn, sess, body):
    data = base_state(conn)
    if data["demo"]:
        data["demoHints"] = DEMO_HINTS
    if sess:
        u = sess["user"]
        data["user"] = ({"kind": "staff", "id": u["code"], "name": u["name"], "role": u["role"], "roleTitle": ROLES[u["role"]],
                         "mustChange": bool(u["must_change"])} if sess["kind"] == "staff" else
                        {"kind": "student", "id": u["id"], "name": u["name"], "group": u["grp"], "mustChange": bool(u["must_change"])})
    return data


def api_login(h, conn, sess, body):
    kind = body.get("kind")
    login = str(body.get("login") or "").strip().upper()
    pw = str(body.get("password") or "")
    if kind not in ("staff", "student") or not login or not pw or len(login) > 20 or len(pw) > 128:
        raise ApiError(400, "Введите логин и пароль.")
    ip = ip_of(h)
    # Блокировка по паре «учётная запись + адрес»: посторонний со своего адреса не может закрыть вход владельцу.
    # Общий счётчик учётной записи ловит подбор с множества адресов, счётчик адреса — перебор многих учётных записей.
    key_pair, key_acct, key_ip = f"login:{kind}:{login}:{ip}", f"acct:{kind}:{login}", f"ip:{ip}"
    for key in (key_pair, key_acct, key_ip):
        left = h.locked(conn, key)
        if left:
            raise ApiError(429, f"Слишком много неверных попыток. Попробуйте через {max(1, (left + 59) // 60)} мин.")
    if kind == "staff":
        user = conn.execute("SELECT * FROM staff WHERE code=? AND active=1", (login,)).fetchone()
    else:
        user = conn.execute("SELECT * FROM students WHERE id=? AND active=1", (login,)).fetchone()
    stored = user["pw"] if user and user["pw"] else DUMMY_HASH
    ok = check_password(pw, stored) and bool(user and user["pw"])
    if not ok:
        with Tx(conn):  # счётчик ошибок сохраняется до ответа, иначе откат транзакции обнулил бы его
            fails = h.fail(conn, key_pair, LOGIN_FAILS, LOGIN_LOCK)
            acct = h.fail(conn, key_acct, ACCOUNT_FAILS, ACCOUNT_LOCK)
            h.fail(conn, key_ip, IP_FAILS, IP_LOCK)
            audit(conn, f"{kind}:{login}", "Неудачный вход", f"попытка {fails} с адреса, {acct} всего", ip)
            if acct == ACCOUNT_FAILS:
                audit(conn, "system", "ТРЕВОГА: подбор пароля", f"{kind}:{login} закрыт на {ACCOUNT_LOCK // 60} мин.", ip)
        left = LOGIN_FAILS - fails
        msg = "Неверный логин или пароль." + (f" Осталось попыток: {left}." if 0 < left < LOGIN_FAILS else "")
        if left <= 0:
            msg = f"Слишком много неверных попыток. Вход заблокирован на {LOGIN_LOCK // 60} мин."
        raise ApiError(401, msg)
    if user["must_change"] and (user["temp_until"] or 0) < time.time():
        with Tx(conn):
            audit(conn, f"{kind}:{login}", "Вход по просроченному временному паролю отклонён", "", ip)
        raise ApiError(403, "Срок временного пароля истёк. Попросите сотрудника склада выдать новый.")
    new_hash = hash_password(pw) if needs_rehash(user["pw"]) else None
    with Tx(conn):
        conn.execute("DELETE FROM attempts WHERE key=?", (key_pair,))
        if new_hash:
            table, col = ("staff", "code") if kind == "staff" else ("students", "id")
            conn.execute(f"UPDATE {table} SET pw=? WHERE {col}=? AND pw=?", (new_hash, login, user["pw"]))
        tok = secrets.token_urlsafe(32)
        t = time.time()
        conn.execute("DELETE FROM sessions WHERE last_seen < ? OR created < ?", (t - STUDENT_IDLE, t - SESSION_MAX))
        conn.execute("INSERT INTO sessions(token_hash,kind,uid,created,last_seen,ip) VALUES(?,?,?,?,?,?)",
                     (hashlib.sha256(tok.encode()).hexdigest(), kind, login, t, t, ip))
        audit(conn, f"{kind}:{login}", "Вход", "", ip)
    old = h.token()
    if old:  # прежняя сессия на этом устройстве больше не действует
        with Tx(conn):
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(old.encode()).hexdigest(),))
    fake = {"kind": kind, "user": conn.execute(
        "SELECT * FROM staff WHERE code=?" if kind == "staff" else "SELECT * FROM students WHERE id=?", (login,)).fetchone()}
    data = api_session(h, conn, fake, body)
    return data, [h.cookie_header(tok, SESSION_MAX)]


def api_logout(h, conn, sess, body):
    if sess:
        with Tx(conn):
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (sess["token_hash"],))
            audit(conn, f"{sess['kind']}:{sess['uid']}", "Выход", "", ip_of(h))
    return {"ok": True}, [h.cookie_header("", 0)]


def api_password(h, conn, sess, body):
    sess = h.need(sess)
    old, new = str(body.get("old") or ""), str(body.get("new") or "")
    u = sess["user"]
    if len(old) > 128 or len(new) > 128:
        raise ApiError(400, "Пароль слишком длинный.")
    if not check_password(old, u["pw"] or DUMMY_HASH):
        key = f"oldpw:{sess['kind']}:{sess['uid']}"
        with Tx(conn):
            fails = h.fail(conn, key, OLD_PW_FAILS, 0)
            audit(conn, f"{sess['kind']}:{sess['uid']}", "Неверный старый пароль при смене", f"попытка {fails}", ip_of(h))
            if fails >= OLD_PW_FAILS:   # похоже на подбор с чужого открытого сеанса: закрываем все сессии
                conn.execute("DELETE FROM sessions WHERE kind=? AND uid=?", (sess["kind"], sess["uid"]))
                conn.execute("DELETE FROM attempts WHERE key=?", (key,))
                audit(conn, "system", "ТРЕВОГА: подбор текущего пароля", f"{sess['kind']}:{sess['uid']}, сессии закрыты", ip_of(h))
        if fails >= OLD_PW_FAILS:
            raise ApiError(401, "Слишком много неверных паролей. Сессия закрыта, войдите заново.")
        raise ApiError(400, "Текущий пароль введён неверно.", field="old")
    problem = password_problem(new, sess["uid"])
    if problem:
        raise ApiError(400, problem, field="new")
    if check_password(new, u["pw"]):
        raise ApiError(400, "Новый пароль должен отличаться от прежнего.", field="new")
    table, col = ("staff", "code") if sess["kind"] == "staff" else ("students", "id")
    with Tx(conn):
        conn.execute(f"UPDATE {table} SET pw=?, must_change=0, temp_until=NULL WHERE {col}=?", (hash_password(new), sess["uid"]))
        conn.execute("DELETE FROM attempts WHERE key=?", (f"oldpw:{sess['kind']}:{sess['uid']}",))
        conn.execute("DELETE FROM sessions WHERE kind=? AND uid=? AND token_hash<>?", (sess["kind"], sess["uid"], sess["token_hash"]))
        audit(conn, f"{sess['kind']}:{sess['uid']}", "Пароль изменён", "другие сессии закрыты", ip_of(h))
    return {"ok": True}


def api_public(h, conn, sess, body):
    data = base_state(conn)
    data["items"] = [item_dict(r, mask_for="") for r in conn.execute("SELECT * FROM items ORDER BY id")]
    return data


def api_state(h, conn, sess, body):
    sess = h.need(sess)
    data = base_state(conn)
    if sess["kind"] == "staff":
        data["items"] = [item_dict(r) for r in conn.execute("SELECT * FROM items ORDER BY id")]
        data["students"] = [student_dict(r) for r in conn.execute("SELECT * FROM students ORDER BY name")]
        data["log"] = [log_dict(r) for r in conn.execute("SELECT * FROM (SELECT * FROM log ORDER BY id DESC LIMIT 3000) ORDER BY id")]
        data["requests"] = [request_dict(r) for r in conn.execute("SELECT * FROM requests ORDER BY t")]
        data["staff"] = [{"code": r["code"], "name": r["name"], "role": r["role"], "roleTitle": ROLES[r["role"]], "active": bool(r["active"])}
                         for r in conn.execute("SELECT * FROM staff ORDER BY code")]
    else:
        me = sess["user"]
        data["items"] = [item_dict(r, mask_for=me["id"]) for r in conn.execute("SELECT * FROM items ORDER BY id")]
        data["students"] = [student_dict(me)]
        # Только записи, привязанные к студенту на сервере. Совпадение ФИО ничего не доказывает:
        # заявку без входа может оставить кто угодно от любого имени.
        data["log"] = [dict(log_dict(r), staff=None) for r in conn.execute("SELECT * FROM log WHERE student=? ORDER BY id", (me["id"],))]
        data["requests"] = [dict(request_dict(r), decidedBy=None) for r in conn.execute(
            "SELECT * FROM requests WHERE student_id=? ORDER BY t", (me["id"],))]
        data["staff"] = []          # коды сотрудников — это их логины, студенту они не нужны
    return data


def next_request_id(conn):
    n = 0
    for (rid,) in conn.execute("SELECT id FROM requests"):
        try:
            n = max(n, int(rid[2:]))
        except ValueError:
            pass
    return f"Z-{n + 1:03d}"


def api_request_create(h, conn, sess, body):
    item = str(body.get("item") or "")
    comment = clean_text(body.get("comment"), 500)
    if not conn.execute("SELECT 1 FROM items WHERE name=?", (item,)).fetchone():
        raise ApiError(400, "Выберите предмет из списка.", field="item")
    phone = clean_phone(body.get("phone"))
    student_id = None
    if sess and sess["kind"] == "student":
        h.need(sess, "student")
        me = sess["user"]
        name, grp, student_id = me["name"], me["grp"], me["id"]
    else:
        if sess and sess["kind"] == "staff":
            raise ApiError(403, "Сотрудник оформляет выдачу сразу, без заявки.")
        name, grp = clean_name(body.get("name")), clean_group(body.get("group"))
        if body.get("consent") is not True:
            raise ApiError(400, "Нужно согласие на обработку персональных данных.", field="consent")
        key = f"req:{ip_of(h)}"
        row = conn.execute("SELECT * FROM attempts WHERE key=?", (key,)).fetchone()
        if row and time.time() - row["first"] < 600 and row["fails"] >= ANON_REQ_LIMIT:
            raise ApiError(429, "С этого устройства уже отправлено много заявок. Попробуйте через 10 минут или войдите в кабинет.")
    with Tx(conn):
        dup = conn.execute("SELECT id FROM requests WHERE status='new' AND item=? AND lower(name)=lower(?) AND grp=?", (item, name, grp)).fetchone()
        if dup:
            raise ApiError(409, "Заявка на этот предмет уже ждёт решения.", field="item")
        rid = next_request_id(conn)
        conn.execute("INSERT INTO requests(id,t,name,grp,phone,item,comment,status,student_id,consent_at) VALUES(?,?,?,?,?,?,?,'new',?,?)",
                     (rid, now_iso(), name, grp, phone, item, comment, student_id, None if student_id else now_iso()))
        history(conn, f"student:{student_id}" if student_id else "без входа", ip_of(h), "request", rid, "Заявка подана", None)
        if student_id and not sess["user"]["phone"]:
            conn.execute("UPDATE students SET phone=? WHERE id=?", (phone, student_id))
        if not student_id:
            h.fail(conn, f"req:{ip_of(h)}", 10 ** 6, 0, window=600)  # считаем заявки без входа
    return {"request": request_dict(conn.execute("SELECT * FROM requests WHERE id=?", (rid,)).fetchone())}


def api_request_decide(h, conn, sess, body):
    sess = h.need(sess, "staff")
    ids = need_list(body.get("ids"), 200, "заявки")
    action = body.get("action")
    if action not in ("approve", "reject"):
        raise ApiError(400, "Неизвестное действие.")
    reason = clean_text(body.get("reason"), 300)
    if action == "reject" and not reason:
        raise ApiError(400, "Напишите причину отказа: студент увидит её в кабинете.", field="reason")
    count = 0
    with Tx(conn):
        for rid in ids:
            before = snapshot(conn, "request", str(rid))
            cur = conn.execute("UPDATE requests SET status=?, reason=?, decided_by=?, decided_at=? WHERE id=? AND status='new'",
                               ("approved" if action == "approve" else "rejected", reason or None, sess["uid"], now_iso(), str(rid)))
            if cur.rowcount:
                count += 1
                history(conn, f"staff:{sess['uid']}", ip_of(h), "request", str(rid), "Одобрена" if action == "approve" else "Отклонена", before)
        if count:
            audit(conn, f"staff:{sess['uid']}", "Решение по заявкам", f"{'одобрено' if action == 'approve' else 'отклонено'}: {count}", ip_of(h))
    return {"count": count}


def next_student_id(conn):
    n = 240000
    for (sid,) in conn.execute("SELECT id FROM students"):
        try:
            n = max(n, int(sid[3:]))
        except ValueError:
            pass
    return f"ST-{n + 1}"


def api_student_create(h, conn, sess, body):
    sess = h.need(sess, "staff")
    name, grp = clean_name(body.get("name")), clean_group(body.get("group"))
    phone = clean_phone(body["phone"]) if body.get("phone") else None
    pw = temp_password()
    pw_hash = hash_password(pw)          # считаем до транзакции: scrypt долгий, замок базы не держим
    with Tx(conn):
        dup = conn.execute("SELECT id FROM students WHERE lower(name)=lower(?) AND grp=?", (name, grp)).fetchone()
        if dup:
            raise ApiError(409, "Такой студент уже есть в базе.", id=dup["id"])
        sid = next_student_id(conn)
        conn.execute("INSERT INTO students(id,name,grp,phone,pw,must_change,active,created,temp_until) VALUES(?,?,?,?,?,1,1,?,?)",
                     (sid, name, grp, phone, pw_hash, now_iso(), time.time() + TEMP_PW_STUDENT))
        history(conn, f"staff:{sess['uid']}", ip_of(h), "student", sid, "Студент добавлен", None)
        link_request(conn, sess, h, body.get("fromRequest"), sid)
        audit(conn, f"staff:{sess['uid']}", "Студент добавлен, выдан временный пароль", sid, ip_of(h))
    return {"student": student_dict(conn.execute("SELECT * FROM students WHERE id=?", (sid,)).fetchone()), "tempPassword": pw}


def api_student_reset(h, conn, sess, body, sid):
    sess = h.need(sess, "staff")
    pw = temp_password()
    pw_hash = hash_password(pw)
    with Tx(conn):
        before = snapshot(conn, "student", sid)
        cur = conn.execute("UPDATE students SET pw=?, must_change=1, temp_until=? WHERE id=? AND active=1",
                           (pw_hash, time.time() + TEMP_PW_STUDENT, sid))
        if not cur.rowcount:
            raise ApiError(404, "Студент не найден или его вход отключён.")
        conn.execute("DELETE FROM sessions WHERE kind='student' AND uid=?", (sid,))
        history(conn, f"staff:{sess['uid']}", ip_of(h), "student", sid, "Выдан временный пароль", before)
        audit(conn, f"staff:{sess['uid']}", "Студенту выдан новый временный пароль", sid, ip_of(h))
    return {"tempPassword": pw}


def api_student_active(h, conn, sess, body, sid, action):
    """Отчисление, академ, выпуск: вход отключается сразу, открытые сессии закрываются. Данные и история остаются."""
    sess = h.need(sess, "staff", admin=True)
    active = 1 if action == "enable" else 0
    with Tx(conn):
        before = snapshot(conn, "student", sid)
        if before is None:
            raise ApiError(404, "Студент не найден.")
        conn.execute("UPDATE students SET active=? WHERE id=?", (active, sid))
        if not active:
            conn.execute("DELETE FROM sessions WHERE kind='student' AND uid=?", (sid,))
        history(conn, f"staff:{sess['uid']}", ip_of(h), "student", sid, "Вход включён" if active else "Вход отключён", before)
        audit(conn, f"staff:{sess['uid']}", "Студенту включён вход" if active else "Студенту отключён вход", sid, ip_of(h))
    return {"ok": True}


def link_request(conn, sess, h, rid, sid):
    """Сотрудник сверил человека с заявкой без входа и сам привязывает её к студенту. Автоматически по ФИО — никогда."""
    if not rid:
        return
    before = snapshot(conn, "request", str(rid))
    if before is None:
        raise ApiError(404, "Заявка не найдена.")
    if before["student_id"] not in (None, sid):
        raise ApiError(409, "Эта заявка уже привязана к другому студенту.")
    if before["student_id"] is None:
        conn.execute("UPDATE requests SET student_id=? WHERE id=?", (sid, str(rid)))
        history(conn, f"staff:{sess['uid']}", ip_of(h), "request", str(rid), "Привязана к студенту после сверки", before)


def mark_issued_requests(conn, sess, h, st, names):
    for name in set(names):
        rows = conn.execute("SELECT id FROM requests WHERE status='approved' AND item=? AND student_id=?", (name, st["id"])).fetchall()
        for r in rows:
            before = snapshot(conn, "request", r["id"])
            conn.execute("UPDATE requests SET status='issued', issued_at=? WHERE id=? AND status='approved'", (now_iso(), r["id"]))
            history(conn, f"staff:{sess['uid']}", ip_of(h), "request", r["id"], "Выдано по заявке", before)


def clean_ms(v):
    try:
        return max(0, min(int(v), 3600 * 1000))
    except (TypeError, ValueError):
        return 0


def api_issue(h, conn, sess, body):
    sess = h.need(sess, "staff")
    ids = [str(x) for x in need_list(body.get("items"), 50, "предметы")]
    if len(set(ids)) != len(ids):
        raise ApiError(400, "Один предмет указан дважды.")
    with Tx(conn):
        st = conn.execute("SELECT * FROM students WHERE id=? AND active=1", (str(body.get("student") or ""),)).fetchone()
        if not st:
            raise ApiError(404, "Студент не найден.")
        rows = {r["id"]: r for r in conn.execute(f"SELECT * FROM items WHERE id IN ({','.join('?' * len(ids))})", ids)}
        if body.get("request"):
            req = conn.execute("SELECT * FROM requests WHERE id=?", (str(body["request"]),)).fetchone()
            if not req or req["status"] != "approved":
                raise ApiError(409, "Заявка не найдена или уже не ждёт выдачи.")
            if req["item"] not in {r["name"] for r in rows.values()}:
                raise ApiError(400, "В выдаче нет предмета из этой заявки.")
            link_request(conn, sess, h, req["id"], st["id"])
        gone = [i for i in ids if i not in rows or rows[i]["status"] != "available"]
        if gone:
            raise ApiError(409, f"Эти предметы уже нельзя выдать: {', '.join(gone)}. Их убрали из списка.", gone=gone)
        d = today().isoformat()
        sem_end = meta_get(conn, "semEnd")
        for i in ids:
            r = rows[i]
            due = add_days(d, r["loan"]) if r["loan"] else sem_end
            before = snapshot(conn, "item", i)
            conn.execute("UPDATE items SET status='issued', holder=?, since=?, due=?, issues=issues+1 WHERE id=? AND status='available'",
                         (st["id"], d, due, i))
            history(conn, f"staff:{sess['uid']}", ip_of(h), "item", i, "Выдан", before)
        conn.execute("INSERT INTO log(t,type,student,items,ms,staff) VALUES(?,?,?,?,?,?)",
                     (now_iso(), "issue", st["id"], json.dumps(ids), clean_ms(body.get("ms")), sess["uid"]))
        mark_issued_requests(conn, sess, h, st, [rows[i]["name"] for i in ids])
    return {"ok": True}


def api_return(h, conn, sess, body):
    sess = h.need(sess, "staff")
    lst = need_list(body.get("items"), 50, "предметы")
    conds = {}
    for x in lst:
        if not isinstance(x, dict) or x.get("cond") not in ("ok", "dmg"):
            raise ApiError(400, "Неверное состояние предмета.")
        conds[str(x.get("id"))] = x["cond"]
    ids = list(conds)
    with Tx(conn):
        rows = {r["id"]: r for r in conn.execute(f"SELECT * FROM items WHERE id IN ({','.join('?' * len(ids))})", ids)}
        gone = [i for i in ids if i not in rows or rows[i]["status"] != "issued"]
        if gone:
            raise ApiError(409, f"Эти предметы не числятся выданными: {', '.join(gone)}. Их убрали из списка.", gone=gone)
        holders = {rows[i]["holder"] for i in ids}
        if len(holders) != 1:
            raise ApiError(409, "Предметы числятся за разными студентами. Оформите возврат отдельно.")
        holder = holders.pop()
        ok_ids = [i for i in ids if conds[i] == "ok"]
        dmg = [i for i in ids if conds[i] == "dmg"]
        for i in ids:
            before = snapshot(conn, "item", i)
            conn.execute("UPDATE items SET status=?, holder=NULL, since=NULL, due=NULL WHERE id=?", ("repair" if conds[i] == "dmg" else "available", i))
            history(conn, f"staff:{sess['uid']}", ip_of(h), "item", i, "Принят с повреждением" if conds[i] == "dmg" else "Принят", before)
        ms = clean_ms(body.get("ms"))
        if ok_ids:
            conn.execute("INSERT INTO log(t,type,student,items,ms,staff) VALUES(?,?,?,?,?,?)", (now_iso(), "return", holder, json.dumps(ok_ids), ms, sess["uid"]))
        if dmg:
            conn.execute("INSERT INTO log(t,type,student,items,ms,staff) VALUES(?,?,?,?,?,?)",
                         (now_iso(), "damage", holder, json.dumps(dmg), 0 if ok_ids else ms, sess["uid"]))
    return {"ok": True, "student": holder}


def api_item_create(h, conn, sess, body):
    sess = h.need(sess, "staff", admin=True)
    name = clean_text(body.get("name"), 80)
    if len(name) < 2:
        raise ApiError(400, "Введите название.", field="name")
    if body.get("cat") not in CATS:
        raise ApiError(400, "Выберите категорию.")
    try:
        count, loan = int(body.get("count")), int(body.get("loan"))
    except (TypeError, ValueError):
        raise ApiError(400, "Неверное количество или срок.") from None
    if not 1 <= count <= 50 or loan not in (0, 7, 14):
        raise ApiError(400, "Количество от 1 до 50, срок: до конца семестра, 7 или 14 дней.")
    made = []
    with Tx(conn):
        mx = max([int(r["id"]) for r in conn.execute("SELECT id FROM items") if r["id"].isdigit()] or [0])
        for _ in range(count):
            mx += 1
            iid = f"{mx:03d}"
            conn.execute("INSERT INTO items(id,name,cat,loan,status,issues) VALUES(?,?,?,?,'available',0)", (iid, name, body["cat"], loan))
            history(conn, f"staff:{sess['uid']}", ip_of(h), "item", iid, "Добавлен", None)
            made.append(iid)
        audit(conn, f"staff:{sess['uid']}", "Добавлены предметы", f"{name} × {count}", ip_of(h))
    return {"made": made}


def api_item_status(h, conn, sess, body, iid):
    sess = h.need(sess, "staff", admin=True)
    status = body.get("status")
    if status not in ("available", "repair", "lost"):
        raise ApiError(400, "Неизвестный статус.")
    with Tx(conn):
        r = conn.execute("SELECT * FROM items WHERE id=?", (iid,)).fetchone()
        if not r:
            raise ApiError(404, "Предмет не найден.")
        if r["status"] == "issued":
            raise ApiError(409, "Предмет выдан. Сначала оформите возврат.")
        before = snapshot(conn, "item", iid)
        conn.execute("UPDATE items SET status=? WHERE id=?", (status, iid))
        history(conn, f"staff:{sess['uid']}", ip_of(h), "item", iid, "Статус изменён", before)
        audit(conn, f"staff:{sess['uid']}", "Статус предмета изменён", f"{iid}: {r['status']} → {status}", ip_of(h))
    return {"ok": True}


def api_settings(h, conn, sess, body):
    sess = h.need(sess, "staff", admin=True)
    try:
        sem = dt.date.fromisoformat(str(body.get("semEnd")))
    except ValueError:
        raise ApiError(400, "Неверная дата.") from None
    if not today() - dt.timedelta(days=31) <= sem <= today() + dt.timedelta(days=400):
        raise ApiError(400, "Дата конца семестра выглядит неправильной.")
    with Tx(conn):
        meta_set(conn, "semEnd", sem.isoformat())
        audit(conn, f"staff:{sess['uid']}", "Изменён конец семестра", sem.isoformat(), ip_of(h))
    return {"ok": True}


def api_staff_create(h, conn, sess, body):
    sess = h.need(sess, "staff", admin=True)
    code = str(body.get("code") or "").strip()
    if not re.fullmatch(r"\d{4,8}", code):
        raise ApiError(400, "Код сотрудника — от 4 до 8 цифр.", field="code")
    name = clean_text(body.get("name"), 60)
    if len(name) < 2:
        raise ApiError(400, "Введите имя сотрудника.", field="name")
    role = body.get("role")
    if role not in ROLES:
        raise ApiError(400, "Выберите роль.")
    pw = temp_password()
    pw_hash = hash_password(pw)
    with Tx(conn):
        if conn.execute("SELECT 1 FROM staff WHERE code=?", (code,)).fetchone():
            raise ApiError(409, "Этот код уже занят.", field="code")
        conn.execute("INSERT INTO staff(code,name,role,pw,must_change,active,created,temp_until) VALUES(?,?,?,?,1,1,?,?)",
                     (code, name, role, pw_hash, now_iso(), time.time() + TEMP_PW_STAFF))
        history(conn, f"staff:{sess['uid']}", ip_of(h), "staff", code, "Сотрудник добавлен", None)
        audit(conn, f"staff:{sess['uid']}", "Добавлен сотрудник", f"{code} ({ROLES[role]})", ip_of(h))
    return {"tempPassword": pw}


def api_staff_action(h, conn, sess, body, code, action):
    sess = h.need(sess, "staff", admin=True)
    if code == sess["uid"]:
        raise ApiError(400, "Свою учётную запись так изменить нельзя: смените пароль в блоке «Мой пароль».")
    pw = temp_password() if action == "reset" else None
    pw_hash = hash_password(pw) if pw else None
    with Tx(conn):
        r = conn.execute("SELECT * FROM staff WHERE code=?", (code,)).fetchone()
        if not r:
            raise ApiError(404, "Сотрудник не найден.")
        before = snapshot(conn, "staff", code)
        if action == "reset":
            conn.execute("UPDATE staff SET pw=?, must_change=1, temp_until=? WHERE code=?", (pw_hash, time.time() + TEMP_PW_STAFF, code))
            conn.execute("DELETE FROM sessions WHERE kind='staff' AND uid=?", (code,))
            history(conn, f"staff:{sess['uid']}", ip_of(h), "staff", code, "Выдан временный пароль", before)
            audit(conn, f"staff:{sess['uid']}", "Сотруднику выдан новый временный пароль", code, ip_of(h))
            return {"tempPassword": pw}
        active = 0 if action == "disable" else 1
        conn.execute("UPDATE staff SET active=? WHERE code=?", (active, code))
        if not active:   # себя отключить нельзя (проверено выше), поэтому хотя бы один администратор остаётся
            conn.execute("DELETE FROM sessions WHERE kind='staff' AND uid=?", (code,))
        history(conn, f"staff:{sess['uid']}", ip_of(h), "staff", code, "Отключён" if not active else "Включён", before)
        audit(conn, f"staff:{sess['uid']}", "Сотрудник отключён" if not active else "Сотрудник включён", code, ip_of(h))
    return {"ok": True}


def api_audit(h, conn, sess, body):
    h.need(sess, "staff", admin=True)
    return {"audit": [dict(r) for r in conn.execute("SELECT t,actor,action,detail,ip FROM audit ORDER BY id DESC LIMIT 300")]}


def api_history(h, conn, sess, body, entity, eid):
    """История изменений одной записи. Сотрудникам — заявки и предметы; учётные записи — только администратору."""
    sess = h.need(sess, "staff", admin=entity in ("student", "staff"))
    rows = conn.execute("SELECT t,actor,action,before,after FROM history WHERE entity=? AND entity_id=? ORDER BY id", (entity, eid))
    names = {r["code"]: r["name"] for r in conn.execute("SELECT code,name FROM staff")}

    def who(actor):
        kind, _, uid = actor.partition(":")
        return names.get(uid, actor) if kind == "staff" else ("студент" if kind == "student" else actor)
    return {"history": [{"t": r["t"], "who": who(r["actor"]), "action": r["action"],
                         "before": json.loads(r["before"]) if r["before"] else None,
                         "after": json.loads(r["after"]) if r["after"] else None} for r in rows]}


def api_reset_demo(h, conn, sess, body):
    sess = h.need(sess, "staff", admin=True)
    if meta_get(conn, "demo") != "1":
        raise ApiError(403, "Сброс доступен только в демо-режиме.")
    with Tx(conn):
        seed_demo(conn)
        audit(conn, f"staff:{sess['uid']}", "Демо-данные сброшены", "", ip_of(h))
    return {"ok": True}


ROUTES = {
    ("GET", "/api/session"): api_session,
    ("GET", "/api/public"): api_public,
    ("GET", "/api/state"): api_state,
    ("GET", "/api/audit"): api_audit,
    ("POST", "/api/login"): api_login,
    ("POST", "/api/logout"): api_logout,
    ("POST", "/api/password"): api_password,
    ("POST", "/api/requests"): api_request_create,
    ("POST", "/api/requests/decide"): api_request_decide,
    ("POST", "/api/students"): api_student_create,
    ("POST", "/api/issue"): api_issue,
    ("POST", "/api/return"): api_return,
    ("POST", "/api/items"): api_item_create,
    ("POST", "/api/settings"): api_settings,
    ("POST", "/api/staff"): api_staff_create,
    ("POST", "/api/admin/reset-demo"): api_reset_demo,
}
PATTERN_ROUTES = [
    (("POST", re.compile(r"/api/students/(ST-\d{1,9})/reset-password")), api_student_reset),
    (("POST", re.compile(r"/api/items/(\d{1,6})/status")), api_item_status),
    (("POST", re.compile(r"/api/staff/(\d{4,8})/(reset|disable|enable)")), api_staff_action),
    (("POST", re.compile(r"/api/students/(ST-\d{1,9})/(disable|enable)")), api_student_active),
    (("GET", re.compile(r"/api/history/(request|item|student|staff)/([A-Za-z0-9-]{1,20})")), api_history),
]


# ---------------------------------------------------------------- запуск

def create_admin():
    is_demo, _ = init_db(demo=False)
    if is_demo:
        sys.exit("Это демо-база. Для работы запустите сервер с новой базой: --db sklad-work.db")
    conn = connect()
    code = input("Код администратора (4–8 цифр): ").strip()
    if not re.fullmatch(r"\d{4,8}", code):
        sys.exit("Код должен состоять из 4–8 цифр.")
    name = input("Имя и отчество: ").strip() or "Администратор"
    while True:
        pw = getpass.getpass("Пароль (не короче 8 символов): ")
        problem = password_problem(pw, code)
        if problem:
            print(problem)
            continue
        if getpass.getpass("Повторите пароль: ") != pw:
            print("Пароли не совпали.")
            continue
        break
    with Tx(conn):
        conn.execute("INSERT INTO staff(code,name,role,pw,must_change,active,created) VALUES(?,?,'admin',?,0,1,?) "
                     "ON CONFLICT(code) DO UPDATE SET name=excluded.name, role='admin', pw=excluded.pw, active=1, must_change=0, temp_until=NULL",
                     (code, name, hash_password(pw), now_iso()))
        audit(conn, "system", "Создан администратор", code)
    print(f"Готово: администратор {code} может войти.")


def backup_now(target_dir, keep=0):
    """Согласованная копия через механизм резервного копирования SQLite: правильна даже во время работы сервера."""
    os.makedirs(target_dir, mode=0o700, exist_ok=True)
    name = os.path.join(target_dir, "sklad-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S") + ".db")
    src = sqlite3.connect(DB_PATH, timeout=30)
    dst = sqlite3.connect(name)
    with dst:
        src.backup(dst)
    src.close()
    ok = dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    dst.close()
    os.chmod(name, 0o600)
    if not ok:
        raise RuntimeError("копия не прошла проверку целостности")
    if keep > 0:   # ротация только по явному флагу --keep: старые копии удаляются после того, как новая проверена
        olds = sorted(glob.glob(os.path.join(target_dir, "sklad-*.db")))[:-keep]
        for f in olds:
            os.remove(f)
    return name


def verify_backup(path):
    """Пробное восстановление: копия открывается отдельно от рабочей базы и проверяется."""
    tmp = path + ".verify-" + secrets.token_hex(4)
    with open(path, "rb") as fsrc, open(tmp, "wb") as fdst:
        fdst.write(fsrc.read())
    try:
        c = sqlite3.connect(tmp)
        c.row_factory = sqlite3.Row
        problems = []
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            problems.append("целостность нарушена")
        tables = {r["name"] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in ("staff", "students", "items", "log", "requests", "audit", "history"):
            if t not in tables:
                problems.append(f"нет таблицы {t}")
        counts = {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("staff", "students", "items", "requests", "log", "history") if t in tables}
        admins = c.execute("SELECT count(*) FROM staff WHERE role='admin' AND active=1").fetchone()[0] if "staff" in tables else 0
        if not admins:
            problems.append("нет активного администратора")
        triggers = {r["name"] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        if "history_no_update" not in triggers:
            problems.append("нет защиты истории от изменения")
        last = c.execute("SELECT max(t) FROM audit").fetchone()[0] if "audit" in tables else None
        c.close()
    finally:
        os.remove(tmp)
    print("Копия:", path)
    print("Записей:", ", ".join(f"{k} {v}" for k, v in counts.items()), f"; последнее событие журнала: {last}")
    if problems:
        print("ПРОБЛЕМЫ:", "; ".join(problems))
        return 1
    print("Проверка пройдена: копию можно восстановить (остановите сервер и подставьте файл вместо базы).")
    return 0


def backup_loop(target_dir, hours, keep):
    while True:
        time.sleep(hours * 3600)
        try:
            sys.stderr.write(f"Резервная копия: {backup_now(target_dir, keep)}\n")
        except Exception as e:
            sys.stderr.write(f"ТРЕВОГА: резервная копия не сделана: {type(e).__name__}: {e}\n")


def main():
    global DB_PATH, TRUST_PROXY, SECURE_COOKIE
    ap = argparse.ArgumentParser(description="Умный склад ВИШ — сервер")
    ap.add_argument("--host", default="127.0.0.1", help="адрес; 0.0.0.0 — доступ с других устройств в сети")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--db", default=DB_PATH, help="файл базы данных")
    ap.add_argument("--demo", action="store_true", help="создать базу с демо-данными (только для показа)")
    ap.add_argument("--no-demo", action="store_true", help=argparse.SUPPRESS)   # прежний флаг: теперь это поведение по умолчанию
    ap.add_argument("--allow-demo-on-network", action="store_true", help="разрешить демо-базу на адресе, видимом из сети")
    ap.add_argument("--create-admin", action="store_true", help="создать администратора и выйти")
    ap.add_argument("--cert", help="сертификат для HTTPS"), ap.add_argument("--key", help="ключ для HTTPS")
    ap.add_argument("--behind-https-proxy", action="store_true", help="сервер стоит за nginx/Caddy с HTTPS")
    ap.add_argument("--trusted-proxy", action="append", default=[], help="адрес прокси, которому верить в X-Forwarded-For (кроме 127.0.0.1)")
    ap.add_argument("--backup-now", metavar="DIR", help="сделать проверенную резервную копию в папку и выйти")
    ap.add_argument("--verify-backup", metavar="FILE", help="пробно восстановить копию и проверить её")
    ap.add_argument("--backup-dir", metavar="DIR", help="делать резервные копии во время работы")
    ap.add_argument("--backup-every-hours", type=float, default=24)
    ap.add_argument("--keep", type=int, default=0, help="сколько последних копий хранить (0 — не удалять ни одной)")
    args = ap.parse_args()
    os.umask(0o077)                 # всё, что создаёт сервер (база, копии), читает только владелец
    DB_PATH = os.path.abspath(args.db)
    if sys.version_info < (3, 10):
        print("Внимание: Python старше 3.10 больше не получает исправлений безопасности. Обновите Python.")
    if args.verify_backup:
        sys.exit(verify_backup(args.verify_backup))
    if args.backup_now:
        if not os.path.exists(DB_PATH):
            sys.exit("Базы нет: нечего копировать.")
        print("Готово:", backup_now(args.backup_now, args.keep))
        return
    if args.create_admin:
        return create_admin()
    TRUST_PROXY = args.behind_https_proxy
    TRUSTED_PROXIES.update(args.trusted_proxy)
    SECURE_COOKIE = bool(args.cert) or args.behind_https_proxy
    is_demo, admins = init_db(demo=args.demo)
    local = args.host in ("127.0.0.1", "localhost", "::1")
    if is_demo and not local and not args.allow_demo_on_network:
        sys.exit("Это демо-база: пароли в ней известны всем, а страница входа их показывает. В сеть она не выпускается.\n"
                 "Для показа на телефоне в своей сети добавьте --allow-demo-on-network, для работы — новую базу: --db sklad-work.db")
    if not is_demo and not admins:
        print("В базе нет администратора. Остановите сервер и выполните: python server.py --create-admin" + (f" --db {args.db}" if args.db != os.path.join(BASE, "sklad.db") else ""))
    if args.backup_dir:
        threading.Thread(target=backup_loop, args=(args.backup_dir, args.backup_every_hours, args.keep), daemon=True).start()
    httpd = BoundedServer((args.host, args.port), Handler)
    scheme = "http"
    if args.cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(args.cert, args.key)
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        scheme = "https"
    shown = "localhost" if args.host in ("127.0.0.1", "0.0.0.0") else args.host  # noqa: S104 — сравнение, не привязка
    print(f"Умный склад запущен: {scheme}://{shown}:{args.port}  ({'ДЕМО' if is_demo else 'рабочая база'}; остановить: Ctrl+C)")
    if scheme == "http" and not local and not args.behind_https_proxy:
        print("Внимание: сайт открыт в сети без HTTPS. Для работы в вузе поставьте его за HTTPS (см. README).")
    if not os.path.isdir(os.path.join(STATIC, "vendor")):
        print("Нет локальных библиотек (этикетки, Excel). Один раз выполните: python tools/fetch_vendor.py")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлен.")


if __name__ == "__main__":
    main()
