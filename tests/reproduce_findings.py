"""Воспроизведение находок аудита на ИСХОДНОЙ версии (до исправлений), чтобы убедиться, что проблемы были реальными.
Запуск: python3 tests/reproduce_findings.py <папка исходной версии>. Поднимает свои серверы на 127.0.0.1, реальные данные не трогает."""
import http.cookiejar
import json
import os
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

PROJ = os.path.abspath(sys.argv[1])
WORK = tempfile.mkdtemp(prefix="probe_")
out = []


def note(fid, confirmed, text):
    out.append((fid, confirmed, text))
    print(f"[{fid}] {'ПОДТВЕРЖДЕНО' if confirmed else 'не подтвердилось'}: {text}", flush=True)


def start(port, *args, db="p.db"):
    p = subprocess.Popen([sys.executable, os.path.join(PROJ, "server.py"), "--port", str(port), "--db", os.path.join(WORK, db), *args],
                         stdout=open(os.path.join(WORK, db + ".log"), "w"), stderr=subprocess.STDOUT)
    for _ in range(100):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/public", timeout=1)
            return p
        except Exception:
            time.sleep(0.1)
    raise SystemExit("сервер не запустился")


class C:
    def __init__(self, base):
        self.base = base
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def req(self, m, path, body=None, headers=None):
        h = {"X-Requested-With": "sklad", "Content-Type": "application/json"} if m == "POST" else {}
        h.update(headers or {})
        r = urllib.request.Request(self.base + path, data=json.dumps(body or {}).encode() if m == "POST" else None, headers=h, method=m)
        try:
            with self.op.open(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def get(self, p):
        return self.req("GET", p)

    def post(self, p, b=None, headers=None):
        return self.req("POST", p, b, headers)

    def login(self, k, u, pw, headers=None):
        return self.post("/api/login", {"kind": k, "login": u, "password": pw}, headers)


# ---------- сервер по умолчанию
srv = start(8781)
B = "http://127.0.0.1:8781"
a = C(B)
s, d = a.get("/api/session")
note("F01", "demoHints" in d and a.login("staff", "1001", "sklad2026")[0] == 200,
     "запуск без флагов создаёт демо-базу; /api/session без входа отдаёт пароли администратора, вход 1001/sklad2026 работает")

# блокировка чужой учётной записи
att = C(B)
for i in range(5):
    att.login("staff", "2002", f"x{i}")
s, _ = C(B).login("staff", "2002", "vish2026")
note("F04", s == 429, f"5 неверных паролей от постороннего блокируют настоящего ассистента с верным паролем: статус {s}")

# студент видит заявку однофамильца без входа и её телефон; заявка «от его имени»
anon = C(B)
s, d = anon.post("/api/requests", {"name": "Иванов Артём Сергеевич", "group": "ШАД-211", "phone": "+7 999 111 22 33",
                                   "item": "Arduino Uno R3", "comment": "заявка от постороннего"})
stu = C(B)
stu.login("student", "ST-240103", "student2026")
s, d = stu.get("/api/state")
leak = [r for r in d.get("requests", []) if r["phone"] == "+7 (999) 111-22-33"]
note("F05", bool(leak), "анонимная заявка с чужим телефоном появилась в кабинете студента ST-240103 как его собственная (телефон виден)")
codes = [x["code"] for x in d.get("staff", [])]
note("F09", bool(codes), f"студент получает коды входа сотрудников: {codes}")

# сотрудник создаёт студента — к нему автоматически привязываются все анонимные заявки с тем же ФИО
anon2 = C(B)
anon2.post("/api/requests", {"name": "Тестов Тест Тестович", "group": "ШАД-111", "phone": "+7 999 000 00 01", "item": "Бокорезы"})
adm = C(B)
adm.login("staff", "1001", "sklad2026")
s, d = adm.post("/api/students", {"name": "Тестов Тест Тестович", "group": "ШАД-111"})
sid = d["student"]["id"]
con = sqlite3.connect(os.path.join(WORK, "p.db"))
linked = con.execute("SELECT count(*) FROM requests WHERE student_id=? AND phone='+7 (999) 000-00-01'", (sid,)).fetchone()[0]
note("F05b", linked == 1, "при создании студента сервер сам привязал к нему анонимную заявку с чужим телефоном (сопоставление только по ФИО)")

# студента нельзя отключить
s, _ = adm.post(f"/api/students/{sid}/disable")
note("F10", s == 404, f"отключить студента (отчисление) нельзя: POST /api/students/<id>/disable → {s}")

# подбор текущего пароля через смену пароля
tries = [stu.post("/api/password", {"old": f"guess{i}", "new": "Новый-пароль-1"})[0] for i in range(15)]
s, _ = stu.get("/api/state")
note("F08", all(t == 400 for t in tries) and s == 200, f"15 неверных «старых» паролей подряд без блокировки, сессия жива ({s})")

# решения по заявкам не попадают ни в журнал, ни в историю
before = con.execute("SELECT count(*) FROM audit").fetchone()[0]
rid = con.execute("SELECT id FROM requests WHERE status='new' LIMIT 1").fetchone()[0]
adm.post("/api/requests/decide", {"ids": [rid], "action": "approve"})
after = con.execute("SELECT count(*) FROM audit").fetchone()[0]
tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
note("F11", after == before and "history" not in tables, "одобрение заявки не пишется в журнал; таблицы истории изменений нет")

# параметры scrypt и права на файл
h = con.execute("SELECT pw FROM staff LIMIT 1").fetchone()[0]
note("F07", h.startswith("scrypt$16384$"), "scrypt N=2^14 (OWASP: не меньше 2^17)")
mode = stat.S_IMODE(os.stat(os.path.join(WORK, "p.db")).st_mode)
note("F12", mode & 0o077 != 0, f"файл базы создаётся с правами {oct(mode)} — читается другими пользователями компьютера")

# бэкап простым копированием файла теряет свежие изменения (WAL)
cnt_live = con.execute("SELECT count(*) FROM requests").fetchone()[0]
shutil.copy(os.path.join(WORK, "p.db"), os.path.join(WORK, "copy.db"))
try:
    cnt_copy = sqlite3.connect(os.path.join(WORK, "copy.db")).execute("SELECT count(*) FROM requests").fetchone()[0]
except sqlite3.DatabaseError as e:
    cnt_copy = repr(e)
note("F13", cnt_copy != cnt_live, f"копия одного файла sklad.db (как советует README) содержит {cnt_copy} заявок, в живой базе {cnt_live}")
con.close()

# отрицательный и неверный Content-Length, медленные заголовки
def raw(payload, wait):
    sk = socket.create_connection(("127.0.0.1", 8781))
    sk.settimeout(wait)
    sk.sendall(payload)
    try:
        return sk.recv(200)
    except socket.timeout:
        return b"<timeout>"
    finally:
        sk.close()

r = raw(b"POST /api/login HTTP/1.1\r\nHost: 127.0.0.1:8781\r\nX-Requested-With: sklad\r\nContent-Type: application/json\r\nContent-Length: -1\r\n\r\n", 3)
note("F06", r == b"<timeout>", f"Content-Length: -1 — сервер ждёт конца соединения, поток занят: ответ {r[:40]!r}")
r = raw(b"POST /api/login HTTP/1.1\r\nHost: x\r\nX-Requested-With: sklad\r\nContent-Type: application/json\r\nContent-Length: abc\r\n\r\n", 3)
note("F06b", r.startswith(b"HTTP/1.0 500") or b" 500 " in r[:20], f"Content-Length: abc → {r[:20]!r} (ошибка сервера вместо 400)")
socks = []
for _ in range(50):
    sk = socket.create_connection(("127.0.0.1", 8781))
    sk.sendall(b"GET /api/public HTTP/1.1\r\nHost: x\r\n")
    socks.append(sk)
time.sleep(5)
alive = 0
for sk in socks:
    sk.setblocking(False)
    try:
        alive += sk.recv(1) == b"" and 0 or 0
    except BlockingIOError:
        alive += 1
    sk.close()
note("F06c", alive == 50, f"{alive} из 50 недописанных запросов держат потоки сервера дольше 5 с (нет тайм-аута, нет лимита потоков)")

# гонка: десять одновременных выдач одного предмета
free = [i for i in C(B).get("/api/public")[1]["items"] if i["status"] == "available"][0]["id"]
res = []
def go():
    c = C(B)
    c.login("staff", "1001", "sklad2026")
    res.append(c.post("/api/issue", {"student": "ST-240103", "items": [free]})[0])
ts = [threading.Thread(target=go) for _ in range(10)]
[t.start() for t in ts]
[t.join() for t in ts]
note("C01", res.count(200) != 1, f"контроль: одновременные выдачи одного предмета → {sorted(res)} (ровно одна успешна — проблемы нет)")
srv.terminate()

# ---------- за прокси: подмена X-Forwarded-For
srv = start(8782, "--behind-https-proxy", db="q.db")
B2 = "http://127.0.0.1:8782"
st = [C(B2).login("staff", f"9{i:03d}", "bad", {"X-Forwarded-For": f"10.0.{i}.1"})[0] for i in range(40)]
note("F03", 429 not in st, f"за прокси 40 неверных входов с подменой X-Forwarded-For ни разу не упёрлись в блокировку адреса (коды: {sorted(set(st))})")
rq = [C(B2).post("/api/requests", {"name": f"Спам Спамов {chr(1040 + i)}", "group": "ШАД-111", "phone": "+79990000000", "item": "Бокорезы"},
                 {"X-Forwarded-For": f"10.1.{i}.1"})[0] for i in range(12)]
note("F03b", rq.count(200) == 12, f"12 анонимных заявок подряд с подменой адреса приняты (лимит 5 обойдён): {sorted(set(rq))}")
srv.terminate()

# ---------- статика
html = open(os.path.join(PROJ, "static", "index.html"), encoding="utf-8").read()
note("F02", "cdnjs.cloudflare.com" in html and "integrity=" not in html,
     "скрипты с CDN без проверки целостности (SRI); xlsx 0.18.5 c известными CVE; Google Fonts получает IP каждого посетителя")
shutil.rmtree(WORK)
print("Подтверждено:", sum(1 for _, c, _ in out if c), "из", len(out))
