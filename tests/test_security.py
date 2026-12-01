"""Проверка защиты сервера «Умный склад». Запуск: python tests/test_security.py [адрес]
Сервер должен работать с демо-данными (например, python server.py --demo --port 8765 на чистой базе)."""
import http.cookiejar
import json
import sqlite3
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"
DB = sys.argv[2] if len(sys.argv) > 2 else None
results = []


def check(name, cond, info=""):
    results.append((name, bool(cond)))
    print(("OK   " if cond else "FAIL ") + name + (f"  [{info}]" if info and not cond else ""))


class Client:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def req(self, method, path, body=None, headers=None):
        h = {"X-Requested-With": "sklad", "Content-Type": "application/json"} if method == "POST" else {}
        h.update(headers or {})
        data = json.dumps(body or {}).encode() if method == "POST" else None
        r = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
        try:
            with self.op.open(r) as resp:
                return resp.status, json.loads(resp.read() or b"{}"), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}"), e.headers

    def get(self, path):
        return self.req("GET", path)

    def post(self, path, body=None, headers=None):
        return self.req("POST", path, body, headers)

    def login(self, kind, login, pw):
        return self.post("/api/login", {"kind": kind, "login": login, "password": pw})


anon = Client()
s, d, _ = anon.get("/api/state")
check("Без входа данные склада не отдаются", s == 401, s)
s, d, _ = anon.get("/api/public")
check("Публичный каталог не раскрывает, у кого предметы", s == 200 and all(i["holder"] is None and i["due"] is None for i in d["items"]))
import urllib.request as ur
js = ur.urlopen(BASE + "/app.js").read().decode()
check("app.js не содержит демо-паролей", "sklad2026" not in js and "vish2026" not in js and "student2026" not in js)

# --- подбор пароля
bad = Client()
codes = [bad.login("staff", "2002", f"wrong{i}")[0] for i in range(6)]
check("Неверный пароль → 401", codes[0] == 401, codes)
check("После 5 ошибок учётная запись блокируется (429)", codes[5] == 429, codes)
s, d, _ = bad.login("staff", "2002", "vish2026")
check("Даже верный пароль не пускает во время блокировки", s == 429, s)
s, d, _ = Client().login("staff", "' OR 1=1 --", "x' OR '1'='1")
check("SQL-инъекция в логине не проходит", s == 401, s)
s, d, _ = Client().login("staff", "9999", "whatever1")
check("Несуществующий логин: тот же ответ, что и при неверном пароле", s == 401 and "Неверный логин или пароль" in d.get("error", ""), d)

# --- вход сотрудника и cookie
admin = Client()
s, d, h = admin.login("staff", "1001", "sklad2026")
cookie = h.get("Set-Cookie", "")
check("Администратор входит", s == 200 and d["user"]["role"] == "admin", d)
check("Cookie сессии HttpOnly и SameSite=Strict", "HttpOnly" in cookie and "SameSite=Strict" in cookie, cookie)
check("Токен сессии не похож на логин или пароль", "1001" not in cookie.split(";")[0] and "sklad" not in cookie.split(";")[0].split("=", 1)[1])

# --- CSRF и мусорные запросы
s, d, _ = admin.req("POST", "/api/settings", {"semEnd": "2026-12-20"}, {"X-Requested-With": ""})
check("Запрос без служебного заголовка отклоняется", s == 403, s)
s, d, _ = admin.post("/api/settings", {"semEnd": "2026-12-20"}, {"Origin": "https://evil.example"})
check("Запрос с чужого сайта (Origin) отклоняется", s == 403, s)
s, d, _ = admin.post("/api/settings", {"semEnd": "2026-12-20"}, {"Sec-Fetch-Site": "cross-site"})
check("Запрос с чужого сайта (Sec-Fetch-Site) отклоняется", s == 403, s)
s, d, _ = admin.post("/api/issue", {"student": "ST-240103", "items": ["001"] * 3})
check("Повтор одного предмета в выдаче отклоняется", s == 400, s)

st = admin.get("/api/state")[1]
check("Администратор видит всё: студентов, журнал, заявки", len(st["students"]) >= 14 and st["log"] and st["requests"])
free = [i["id"] for i in st["items"] if i["status"] == "available"][:2]
busy = next(i for i in st["items"] if i["status"] == "issued")

# --- ассистент: нет прав администратора
asst = Client()
s, d, _ = asst.login("staff", "2002", "vish2026")
check("Ассистент не входит с того же адреса, пока он заблокирован", s == 429, s)
con = sqlite3.connect(DB) if DB else None
if con:
    con.execute("DELETE FROM attempts"); con.commit()
s, d, _ = asst.login("staff", "2002", "vish2026")
check("Ассистент входит после снятия блокировки", s == 200, s)
for path, body in [("/api/items", {"name": "Тест", "cat": "Инструмент", "count": 1, "loan": 0}), ("/api/settings", {"semEnd": "2026-12-20"}),
                   ("/api/staff", {"code": "3003", "name": "Взломщик", "role": "admin"}), ("/api/admin/reset-demo", {}),
                   (f"/api/items/{free[0]}/status", {"status": "lost"}), ("/api/staff/1001/reset", {})]:
    s, d, _ = asst.post(path, body)
    check(f"Ассистенту запрещено {path}", s == 403, s)
check("Ассистенту закрыт журнал безопасности", asst.get("/api/audit")[0] == 403)

# --- студент
stu = Client()
s, d, _ = stu.login("student", "ST-240103", "student2026")
check("Студент входит по номеру и паролю", s == 200 and d["user"]["kind"] == "student", d)
ss = stu.get("/api/state")[1]
check("Студент видит только себя", len(ss["students"]) == 1 and ss["students"][0]["id"] == "ST-240103")
check("Студент не видит, у кого чужие предметы", all(i["holder"] in (None, "ST-240103") for i in ss["items"]))
check("Студент видит только свой журнал", all(l["student"] == "ST-240103" for l in ss["log"]))
check("Студент видит только свои заявки (привязанные на сервере, не по ФИО)", all(r["studentId"] == "ST-240103" for r in ss["requests"]))
check("Чужие телефоны студенту не приходят", "+7 (900) 123-45-11" not in json.dumps(ss))
for path, body in [("/api/issue", {"student": "ST-240103", "items": free[:1]}), ("/api/return", {"items": [{"id": busy["id"], "cond": "ok"}]}),
                   ("/api/requests/decide", {"ids": ["Z-003"], "action": "approve"}), ("/api/students", {"name": "Иван Иванов", "group": "ШАД-211"}),
                   ("/api/students/ST-240110/reset-password", {})]:
    s, d, _ = stu.post(path, body)
    check(f"Студенту запрещено {path}", s == 403, s)
s, d, _ = stu.post("/api/requests", {"name": "Смирнова Полина Андреевна", "group": "ШЦТ-211", "phone": "9001112233", "item": "Бокорезы"})
check("Заявка студента всегда от его имени, подменить нельзя", s == 200 and d["request"]["name"] == "Иванов Артём Сергеевич", d)
check("Чужой кабинет по ФИО больше не открыть", Client().login("student", "Смирнова Полина", "x" * 8)[0] == 401)

# --- общие данные: заявка студента видна сотруднику
st2 = admin.get("/api/state")[1]
check("Заявка студента сразу видна сотруднику на другом устройстве", any(r["id"] == d["request"]["id"] for r in st2["requests"]))

# --- выдача и приём с проверками
s, d, _ = admin.post("/api/issue", {"student": "ST-240103", "items": [busy["id"]]})
check("Нельзя выдать уже выданный предмет", s == 409 and busy["id"] in d.get("gone", []), d)
s, d, _ = admin.post("/api/issue", {"student": "ST-240103", "items": free, "ms": 4200})
check("Выдача свободных предметов проходит", s == 200, d)
s, d, _ = asst.post("/api/issue", {"student": "ST-240117", "items": free[:1]})
check("Вторая стойка не может выдать тот же предмет", s == 409, s)
s, d, _ = asst.post("/api/return", {"items": [{"id": free[0], "cond": "ok"}, {"id": busy["id"], "cond": "ok"}]})
check("Нельзя принять сразу у двух студентов", s == 409 or busy["holder"] == "ST-240103", s)
s, d, _ = asst.post("/api/return", {"items": [{"id": free[0], "cond": "ok"}, {"id": free[1], "cond": "dmg"}]})
check("Приём с отметкой повреждения проходит", s == 200, d)
items_now = {i["id"]: i for i in admin.get("/api/state")[1]["items"]}
check("Повреждённый предмет ушёл в ремонт", items_now[free[1]]["status"] == "repair" and items_now[free[0]]["status"] == "available")

# --- новый студент, временный пароль и обязательная смена
s, d, _ = admin.post("/api/students", {"name": "Тестов Тест Тестович", "group": "ШАД-211"})
check("Сотрудник заводит студента и получает временный пароль", s == 200 and d.get("tempPassword"), d)
new_id, temp = d["student"]["id"], d["tempPassword"]
nw = Client()
check("Студент входит по временному паролю", nw.login("student", new_id, temp)[0] == 200)
s, d, _ = nw.get("/api/state")
check("С временным паролем данные закрыты, пока его не сменят", s == 403 and d.get("mustChange"), d)
s, d, _ = nw.post("/api/password", {"old": temp, "new": "12345678"})
check("Простой пароль не принимается", s == 400, d)
s, d, _ = nw.post("/api/password", {"old": temp, "new": "Moy-parol-2026"})
check("Свой пароль принимается", s == 200, d)
check("После смены пароля кабинет открывается", nw.get("/api/state")[0] == 200)
check("Старый временный пароль больше не работает", Client().login("student", new_id, temp)[0] == 401)

# --- пароли в базе только хешами, истечение сессии
if con:
    rows = con.execute("SELECT pw FROM staff UNION ALL SELECT pw FROM students").fetchall()
    check("В базе нет паролей открытым текстом", all(r[0].startswith("scrypt$") for r in rows) and
          not any(p in json.dumps(rows) for p in ["sklad2026", "vish2026", "student2026", "Moy-parol-2026"]))
    tokens = [r[0] for r in con.execute("SELECT token_hash FROM sessions")]
    check("Токены сессий в базе хранятся как хеш", all(len(t) == 64 for t in tokens))
    con.execute("UPDATE sessions SET last_seen=last_seen-3600 WHERE kind='staff' AND uid='2002'"); con.commit()
    check("Сессия сотрудника закрывается после 30 минут бездействия", asst.get("/api/state")[0] == 401)

# --- без входа: заявки ограничены, выход закрывает сессию
names = ["Петров Пётр", "Сидоров Олег", "Козлов Иван", "Зайцев Марк", "Белкин Лев", "Гусев Яков", "Носов Глеб"]
codes = [Client().post("/api/requests", {"name": nm, "group": "ШАД-111", "phone": "9001112233", "item": "Бокорезы", "consent": True})[0] for nm in names]
check("Спам заявками без входа ограничен", 429 in codes, codes)
s, d, _ = stu.post("/api/logout", {})
check("После выхода сессия не работает", stu.get("/api/state")[0] == 401)
s, d, _ = admin.get("/api/audit")
check("Журнал безопасности пишет входы и неудачные попытки", s == 200 and any(a["action"] == "Неудачный вход" for a in d["audit"]) and any(a["action"] == "Вход" for a in d["audit"]))

passed = sum(1 for _, ok in results if ok)
print(f"\nИтог: {passed} из {len(results)} проверок пройдено")
sys.exit(0 if passed == len(results) else 1)
