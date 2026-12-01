"""Проверки исправлений по аудиту безопасности. Каждая проверка помечена номером находки (F01…).
Запуск: python tests/test_hardening.py   (сам поднимает серверы на 127.0.0.1:87xx во временной папке; ~2 минуты)
Необязательно: python tests/test_hardening.py <папка проекта до исправлений> — добавит проверку миграции старой базы."""
import json
import os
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

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(os.path.dirname(HERE), "server.py")
OLD_PROJECT = sys.argv[1] if len(sys.argv) > 1 else None
WORK = tempfile.mkdtemp(prefix="sklad_hard_")
results = []
procs = []


def check(name, cond, info=""):
    results.append((name, bool(cond)))
    print(("OK   " if cond else "FAIL ") + name + (f"  [{info}]" if info and not cond else ""), flush=True)


def start(port, *args, db="t.db", server=SERVER, expect_fail=False):
    log = open(os.path.join(WORK, f"{port}.log"), "w")
    p = subprocess.Popen([sys.executable, server, "--port", str(port), "--db", os.path.join(WORK, db), *args],
                         stdout=log, stderr=subprocess.STDOUT, cwd=WORK)
    procs.append(p)
    for _ in range(150):
        if p.poll() is not None:
            return p
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/public", timeout=1)
            return p
        except Exception:
            time.sleep(0.1)
    raise SystemExit(f"сервер {port} не запустился")


def stop(p):
    p.terminate()
    p.wait(5)


class C:
    """Клиент с ручной cookie: за «HTTPS-прокси» cookie помечена Secure, а тест ходит напрямую по HTTP, как это делает прокси."""
    def __init__(self, base, xff=None):
        self.base, self.xff, self.cookie = base, xff, None

    def req(self, m, path, body=None, headers=None):
        h = {"X-Requested-With": "sklad", "Content-Type": "application/json"} if m == "POST" else {}
        if self.xff:
            h["X-Forwarded-For"] = self.xff
        if self.cookie:
            h["Cookie"] = self.cookie
        h.update(headers or {})
        r = urllib.request.Request(self.base + path, data=json.dumps(body or {}).encode() if m == "POST" else None, headers=h, method=m)
        try:
            resp = urllib.request.urlopen(r, timeout=30)
            status, data, hdrs = resp.status, json.loads(resp.read() or b"{}"), resp.headers
        except urllib.error.HTTPError as e:
            status, data, hdrs = e.code, json.loads(e.read() or b"{}"), e.headers
        sc = hdrs.get("Set-Cookie")
        if sc:
            pair = sc.split(";", 1)[0]
            self.cookie = pair if pair.split("=", 1)[1] else None
        return status, data, hdrs

    def get(self, p):
        return self.req("GET", p)

    def post(self, p, b=None, headers=None):
        return self.req("POST", p, b, headers)

    def login(self, k, u, pw):
        return self.post("/api/login", {"kind": k, "login": u, "password": pw})


def raw(port, payload, wait=5):
    sk = socket.create_connection(("127.0.0.1", port))
    sk.settimeout(wait)
    sk.sendall(payload)
    try:
        return sk.recv(300)
    except socket.timeout:
        return b"<timeout>"
    finally:
        sk.close()


try:
    # ================= F01: безопасный режим по умолчанию
    p = start(8801, db="prod.db")
    B = "http://127.0.0.1:8801"
    s, d, _ = C(B).get("/api/session")
    check("F01 запуск без флагов: пустая рабочая база, страница не отдаёт демо-пароли", s == 200 and "demoHints" not in d and not d["demo"], d)
    check("F01 демо-учётных записей в рабочей базе нет", C(B).login("staff", "1001", "sklad2026")[0] == 401)
    check("F12 файл базы доступен только владельцу (0600)", stat.S_IMODE(os.stat(os.path.join(WORK, "prod.db")).st_mode) == 0o600,
          oct(stat.S_IMODE(os.stat(os.path.join(WORK, "prod.db")).st_mode)))
    stop(p)
    r = subprocess.run([sys.executable, SERVER, "--create-admin", "--db", os.path.join(WORK, "prod.db")], input="5005\nГлавный Админ\nOchen-dlinnyi-parol-9\nOchen-dlinnyi-parol-9\n",
                       capture_output=True, text=True, start_new_session=True, timeout=60)
    check("F01 администратор создаётся командой --create-admin", r.returncode == 0 and "5005" in r.stdout, r.stdout + r.stderr)
    p = start(8801, db="prod.db")
    check("F01 созданный администратор входит", C(B).login("staff", "5005", "Ochen-dlinnyi-parol-9")[0] == 200)
    stop(p)
    p = start(8802, "--demo", "--host", "0.0.0.0", db="demo_net.db")
    p.wait(10)
    check("F01 демо-база не запускается на сетевом адресе без явного разрешения", p.returncode not in (None, 0))

    # ================= основной стенд: демо за «прокси» на 127.0.0.1
    p = start(8803, "--demo", "--behind-https-proxy", db="d.db")
    B = "http://127.0.0.1:8803"
    DB = os.path.join(WORK, "d.db")
    con = sqlite3.connect(DB, isolation_level=None)

    # F03: подмена X-Forwarded-For
    st = []
    for i in range(55):
        st.append(C(B, xff=f"6.6.{i}.6, 10.9.9.9").login("staff", f"7{i:03d}", "bad-password")[0])
    check("F03 подставные адреса в начале X-Forwarded-For не обходят блокировку адреса", 429 in st, sorted(set(st)))
    s, _, _ = C(B, xff="10.9.9.9").login("staff", "1001", "sklad2026")
    check("F03 адрес клиента берётся из последнего значения (его дописал прокси)", s == 429, s)
    con.execute("DELETE FROM attempts")
    rq = [C(B, xff=f"6.6.{i}.6, 10.8.8.8").post("/api/requests", {"name": f"Спамов Спам {chr(1040 + i)}", "group": "ШАД-111",
                                                                     "phone": "+79990000000", "item": "Бокорезы", "consent": True})[0] for i in range(8)]
    check("F03 лимит заявок без входа не обходится подменой адреса", 429 in rq, rq)
    s, _, h = C(B, xff="10.7.7.7").login("staff", "1001", "sklad2026")
    check("F17 за HTTPS-прокси cookie с префиксом __Host- и флагом Secure",
          h.get("Set-Cookie", "").startswith("__Host-sklad_sid=") and "Secure" in h.get("Set-Cookie", ""), h.get("Set-Cookie"))

    # F04: блокировка по паре «учётная запись + адрес» и общий порог учётной записи
    con.execute("DELETE FROM attempts")
    for i in range(6):
        C(B, xff="10.1.1.1").login("staff", "2002", f"x{i}")
    check("F04 посторонний с другого адреса больше не закрывает вход владельцу", C(B, xff="10.2.2.2").login("staff", "2002", "vish2026")[0] == 200)
    check("F04 сам подбирающий адрес заблокирован", C(B, xff="10.1.1.1").login("staff", "2002", "vish2026")[0] == 429)
    con.execute("DELETE FROM attempts")
    for i in range(20):
        C(B, xff=f"10.3.{i}.1").login("staff", "2002", f"y{i}")
    check("F04 подбор с 20 разных адресов закрывает учётную запись на 15 минут", C(B, xff="10.4.4.4").login("staff", "2002", "vish2026")[0] == 429)
    check("F04 подбор пишется в журнал как тревога", con.execute("SELECT count(*) FROM audit WHERE action LIKE 'ТРЕВОГА%'").fetchone()[0] >= 1)
    con.execute("DELETE FROM attempts")

    adm = C(B, xff="10.0.0.1")
    adm.login("staff", "1001", "sklad2026")
    asst = C(B, xff="10.0.0.2")
    asst.login("staff", "2002", "vish2026")
    stu = C(B, xff="10.0.0.3")
    check("вход студента", stu.login("student", "ST-240103", "student2026")[0] == 200)

    # F05: заявки однофамильцев и привязка
    s, d, _ = C(B, xff="10.5.5.5").post("/api/requests", {"name": "Иванов Артём Сергеевич", "group": "ШАД-211", "phone": "+7 999 111 22 33",
                                                         "item": "Arduino Uno R3"})
    check("F16 заявка без входа без согласия на обработку данных не принимается", s == 400 and d.get("field") == "consent", d)
    s, d, _ = C(B, xff="10.5.5.5").post("/api/requests", {"name": "Иванов Артём Сергеевич", "group": "ШАД-211", "phone": "+7 999 111 22 33",
                                                         "item": "Arduino Uno R3", "consent": True})
    fake_id = d["request"]["id"]
    check("F16 время согласия сохраняется", con.execute("SELECT consent_at FROM requests WHERE id=?", (fake_id,)).fetchone()[0] is not None)
    ss = stu.get("/api/state")[1]
    check("F05 чужая заявка «от имени» студента не попадает в его кабинет", all(r["id"] != fake_id for r in ss["requests"]))
    check("F05 чужой телефон студенту не приходит", "111-22-33" not in json.dumps(ss, ensure_ascii=False))
    staff_view = {r["id"]: r for r in adm.get("/api/state")[1]["requests"]}
    check("F05 сотрудник видит, что заявка подана без входа", staff_view[fake_id]["verified"] is False and staff_view["Z-003"]["verified"] is True)
    check("F09 студент не получает коды и имена сотрудников", ss["staff"] == [] and all(lg["staff"] is None for lg in ss["log"]))

    C(B, xff="10.5.5.6").post("/api/requests", {"name": "Новенький Пётр Ильич", "group": "ШАД-111", "phone": "+79990000011", "item": "Бокорезы", "consent": True})
    other = C(B, xff="10.5.5.7").post("/api/requests", {"name": "Новенький Пётр Ильич", "group": "ШАД-111", "phone": "+79990000099",
                                                         "item": "Мультиметр цифровой", "consent": True})[1]["request"]["id"]
    rid = con.execute("SELECT id FROM requests WHERE phone='+7 (999) 000-00-11'").fetchone()[0]
    s, d, _ = adm.post("/api/students", {"name": "Новенький Пётр Ильич", "group": "ШАД-111", "fromRequest": rid})
    new_sid = d["student"]["id"]
    linked = dict(con.execute("SELECT id, student_id FROM requests WHERE id IN (?,?)", (rid, other)).fetchall())
    check("F05 при создании студента привязывается только выбранная сотрудником заявка", linked[rid] == new_sid and linked[other] is None, linked)

    # выдача по заявке: привязка, отметка «выдано», защита от повтора
    adm.post("/api/requests/decide", {"ids": [fake_id], "action": "approve"})
    free = [i for i in adm.get("/api/state")[1]["items"] if i["status"] == "available"]
    ard = [i["id"] for i in free if i["name"] == "Arduino Uno R3"]
    pliers = [i["id"] for i in free if i["name"] == "Бокорезы"]
    s, d, _ = adm.post("/api/issue", {"student": "ST-240110", "items": pliers[:1], "request": fake_id})
    check("Нельзя закрыть заявку выдачей другого предмета", s == 400, (s, d))
    s, d, _ = adm.post("/api/issue", {"student": "ST-240103", "items": ard[:1], "request": fake_id})
    check("Выдача по заявке после сверки: заявка привязана и закрыта", s == 200 and
          con.execute("SELECT status, student_id FROM requests WHERE id=?", (fake_id,)).fetchone() == ("issued", "ST-240103"))
    s, d, _ = adm.post("/api/issue", {"student": "ST-240103", "items": ard[1:2], "request": fake_id})
    check("Повторная выдача по уже закрытой заявке отклоняется", s == 409, s)
    s, d, _ = adm.post("/api/requests/decide", {"ids": [fake_id, "Z-002"], "action": "approve"})
    check("Повторное решение по закрытой или отклонённой заявке ничего не меняет", s == 200 and d["count"] == 0, d)

    # F11: история изменений
    s, d, _ = asst.get(f"/api/history/request/{fake_id}")
    acts = [x["action"] for x in d.get("history", [])]
    check("F11 история заявки: подача, решение, привязка, выдача — с автором и временем",
          acts == ["Заявка подана", "Одобрена", "Привязана к студенту после сверки", "Выдано по заявке"] and d["history"][1]["who"] == "Александр Юрьевич", acts)
    s, d, _ = asst.get(f"/api/history/item/{ard[0]}")
    check("F11 история предмета видна сотруднику", s == 200 and d["history"][-1]["action"] == "Выдан" and d["history"][-1]["after"]["holder"] == "ST-240103", d)
    check("F11 студенту история закрыта", stu.get(f"/api/history/request/{fake_id}")[0] == 403)
    check("F11 историю учётных записей видит только администратор", asst.get("/api/history/student/ST-240103")[0] == 403 and
          adm.get("/api/history/student/ST-240103")[0] == 200)
    check("F11 в истории нет паролей и хешей", "scrypt$" not in json.dumps(con.execute("SELECT * FROM history").fetchall()))
    check("F11 решения по заявкам попадают в журнал безопасности",
          con.execute("SELECT count(*) FROM audit WHERE action='Решение по заявкам'").fetchone()[0] >= 1)

    # F10: отключение студента
    s, _, _ = asst.post("/api/students/ST-240103/disable")
    check("F10 ассистент не может отключать студентов", s == 403, s)
    s, _, _ = adm.post("/api/students/ST-240103/disable")
    check("F10 администратор отключает вход студента", s == 200)
    check("F10 открытая сессия отключённого студента сразу закрыта", stu.get("/api/state")[0] == 401)
    check("F10 отключённый студент не входит", C(B, xff="10.0.0.3").login("student", "ST-240103", "student2026")[0] == 401)
    check("F10 отключённому студенту нельзя выдать предмет", adm.post("/api/issue", {"student": "ST-240103", "items": ard[1:2]})[0] == 404)
    check("F10 пароль отключённому не выдаётся", adm.post("/api/students/ST-240103/reset-password")[0] == 404)
    adm.post("/api/students/ST-240103/enable")
    check("F10 после включения вход снова работает", stu.login("student", "ST-240103", "student2026")[0] == 200)

    # F08: подбор текущего пароля через смену
    codes = [stu.post("/api/password", {"old": f"guess-{i}", "new": "Novyi-parol-77"})[0] for i in range(5)]
    check("F08 5 неверных «текущих» паролей закрывают сессию", codes[:4] == [400] * 4 and codes[4] == 401 and stu.get("/api/state")[0] == 401, codes)

    # F15: временный пароль истекает
    s, d, _ = adm.post("/api/students/ST-240110/reset-password")
    tmp = d["tempPassword"]
    con.execute("UPDATE students SET temp_until=? WHERE id='ST-240110'", (time.time() - 1,))
    s, d, _ = C(B, xff="10.0.0.9").login("student", "ST-240110", tmp)
    check("F15 просроченный временный пароль не пускает", s == 403 and "истёк" in d.get("error", ""), d)
    con.execute("UPDATE students SET temp_until=? WHERE id='ST-240110'", (time.time() + 3600,))
    check("F15 действующий временный пароль пускает (только к смене пароля)", C(B, xff="10.0.0.9").login("student", "ST-240110", tmp)[0] == 200)

    # F07: параметры scrypt и пересчёт старых хешей
    check("F07 новые хеши scrypt N=2^17, r=8, p=1",
          con.execute("SELECT pw FROM students WHERE id='ST-240110'").fetchone()[0].startswith("scrypt$131072$8$1$"))
    sys.path.insert(0, os.path.dirname(SERVER))
    import hashlib
    salt = os.urandom(16)
    weak = f"scrypt$16384$8$1${salt.hex()}${hashlib.scrypt(b'Staryi-parol-1', salt=salt, n=2**14, r=8, p=1, dklen=32).hex()}"
    con.execute("UPDATE staff SET pw=? WHERE code='2002'", (weak,))
    check("F07 вход со старым хешем работает", C(B, xff="10.0.0.8").login("staff", "2002", "Staryi-parol-1")[0] == 200)
    check("F07 и хеш сразу пересчитывается с новыми параметрами",
          con.execute("SELECT pw FROM staff WHERE code='2002'").fetchone()[0].startswith("scrypt$131072$"))

    # F11: история только дописывается
    try:
        con.execute("UPDATE history SET action='подделка'")
        ok = False
    except sqlite3.DatabaseError:
        ok = True
    check("F11 строки истории нельзя изменить даже прямым запросом к базе", ok)
    try:
        con.execute("UPDATE audit SET action='подделка'")
        ok = False
    except sqlite3.DatabaseError:
        ok = True
    check("F11 строки журнала безопасности нельзя изменить", ok)

    # F06: длина тела, тайм-ауты, лимит соединений
    for bad, code in [(b"-1", b" 400 "), (b"abc", b" 400 "), (b"99999999999", b" 400 ")]:
        r = raw(8803, b"POST /api/login HTTP/1.1\r\nHost: 127.0.0.1:8803\r\nX-Requested-With: sklad\r\nContent-Type: application/json\r\nContent-Length: " + bad + b"\r\n\r\n")
        check(f"F06 Content-Length: {bad.decode()} → быстрый ответ 400", code in r[:20], r[:40])
    r = raw(8803, b"POST /api/login HTTP/1.1\r\nHost: x\r\nX-Requested-With: sklad\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n")
    check("F06 Transfer-Encoding отклоняется (411)", b" 411 " in r[:20], r[:40])
    r = raw(8803, b"POST /api/login HTTP/1.1\r\nHost: x\r\nX-Requested-With: sklad\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n[" + b"[" * 1, 3)
    check("F06 кривой JSON → 400", b" 400 " in r[:20], r[:40])
    sk = socket.create_connection(("127.0.0.1", 8803))
    sk.sendall(b"GET /api/public HTTP/1.1\r\nHost: x\r\n")
    sk.settimeout(25)
    t0 = time.time()
    try:
        got = sk.recv(10)
    except socket.timeout:
        got = b"<timeout>"
    check("F06 недописанный запрос закрывается сервером примерно через 15 с", got != b"<timeout>" and 13 < time.time() - t0 < 20, (got, round(time.time() - t0, 1)))
    sk.close()
    socks = []
    for _ in range(80):
        s2 = socket.create_connection(("127.0.0.1", 8803))
        s2.sendall(b"GET /api/public HTTP/1.1\r\nHost: x\r\n")
        socks.append(s2)
    time.sleep(1)
    rejected = 0
    for s2 in socks:
        s2.settimeout(0.2)
        try:
            if b" 503 " in s2.recv(40):
                rejected += 1
        except OSError:
            pass
    check("F06 соединения сверх лимита (64) сразу получают 503, а не копятся", rejected >= 10, rejected)
    for s2 in socks:
        s2.close()
    time.sleep(1)
    check("F06 после наплыва сервер отвечает", C(B).get("/api/public")[0] == 200)

    # F14: занятая база не вешает сервер навсегда
    lk = sqlite3.connect(DB, isolation_level=None, timeout=1)
    lk.execute("BEGIN EXCLUSIVE")
    s, d, _ = adm.post("/api/settings", {"semEnd": time.strftime("%Y-12-20")})
    lk.execute("ROLLBACK")
    lk.close()
    check("F14 пока базу держит другая программа, сервер отвечает 503 «база занята»", s == 503, (s, d))
    s, d, _ = adm.post("/api/settings", {"semEnd": time.strftime("%Y-12-20")})
    check("F14 после освобождения базы изменения снова проходят (замок не утёк)", s == 200, (s, d))

    # контроль: гонка выдачи
    one = [i for i in adm.get("/api/state")[1]["items"] if i["status"] == "available"][0]["id"]
    res = []

    def go(i):
        c = C(B, xff=f"10.6.0.{i}")
        c.login("staff", "1001", "sklad2026")
        res.append(c.post("/api/issue", {"student": "ST-240110", "items": [one]})[0])
    ts = [threading.Thread(target=go, args=(i,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    check("Гонка: из 8 одновременных выдач одного предмета проходит ровно одна", res.count(200) == 1, sorted(res))

    # F02 и заголовки
    _, _, h = C(B).get("/api/public")
    csp = h.get("Content-Security-Policy", "")
    check("F02 CSP разрешает скрипты и шрифты только со своего сервера", "script-src 'self';" in csp and "cdnjs" not in csp and "googleapis" not in csp, csp)
    check("Заголовки: HSTS за прокси, nosniff, запрет фреймов",
          h.get("Strict-Transport-Security") and h.get("X-Content-Type-Options") == "nosniff" and h.get("X-Frame-Options") == "DENY")
    html = urllib.request.urlopen(B + "/").read().decode()
    check("F02 страница не подключает сторонние скрипты и шрифты", "cdnjs" not in html and "googleapis" not in html)
    for path in ["/vendor/../server.py", "/vendor/%2e%2e/server.py", "/vendor/..%2fserver.py", "/static/app.js", "/sklad.db", "/vendor/x.py"]:
        try:
            code = urllib.request.urlopen(B + path).status
        except urllib.error.HTTPError as e:
            code = e.code
        check(f"Файл вне разрешённого списка не отдаётся: {path}", code == 404, code)
    stop(p)
    con.close()

    # ================= F13: резервная копия и пробное восстановление
    bdir = os.path.join(WORK, "backups")
    r = subprocess.run([sys.executable, SERVER, "--db", DB, "--backup-now", bdir], capture_output=True, text=True, timeout=60)
    files = sorted(os.listdir(bdir)) if os.path.isdir(bdir) else []
    check("F13 --backup-now делает проверенную копию", r.returncode == 0 and len(files) == 1, r.stdout + r.stderr)
    bfile = os.path.join(bdir, files[0]) if files else ""
    check("F13 копия доступна только владельцу", files and stat.S_IMODE(os.stat(bfile).st_mode) == 0o600)
    r = subprocess.run([sys.executable, SERVER, "--verify-backup", bfile], capture_output=True, text=True, timeout=60)
    check("F13 пробное восстановление копии проходит", r.returncode == 0 and "Проверка пройдена" in r.stdout, r.stdout)
    broken = os.path.join(WORK, "broken.db")
    data = bytearray(open(bfile, "rb").read())
    data[len(data) // 2: len(data) // 2 + 4096] = b"\x00" * 4096
    open(broken, "wb").write(data)
    r = subprocess.run([sys.executable, SERVER, "--verify-backup", broken], capture_output=True, text=True, timeout=60)
    check("F13 испорченная копия распознаётся", r.returncode != 0, r.stdout + r.stderr)

    # ================= миграция базы прежней версии
    if OLD_PROJECT:
        old = start(8804, "--port", "8804", db="old.db", server=os.path.join(OLD_PROJECT, "server.py"))
        oc = C("http://127.0.0.1:8804")
        oc.login("staff", "1001", "sklad2026")
        oc.post("/api/students", {"name": "Старый Студент Тестович", "group": "ШАД-111"})
        stop(old)
        p = start(8805, db="old.db")
        c2 = sqlite3.connect(os.path.join(WORK, "old.db"))
        ver = c2.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0]
        cols = {r[1] for r in c2.execute("PRAGMA table_info(students)")}
        tu = c2.execute("SELECT temp_until FROM students WHERE name='Старый Студент Тестович'").fetchone()[0]
        check("Миграция: старая база обновлена до схемы 2 без потери данных", ver == "2" and "temp_until" in cols and
              c2.execute("SELECT count(*) FROM items").fetchone()[0] == 121, ver)
        check("Миграция: ранее выданным временным паролям назначен срок", tu is not None and tu > time.time())
        check("Миграция: прежние пароли работают", C("http://127.0.0.1:8805").login("staff", "1001", "sklad2026")[0] == 200)
        c2.close()
        stop(p)
        p = start(8805, db="old.db")
        check("Миграция: повторный запуск ничего не ломает", C("http://127.0.0.1:8805").get("/api/public")[0] == 200)
        stop(p)
finally:
    for pr in procs:
        if pr.poll() is None:
            pr.terminate()

passed = sum(1 for _, ok in results if ok)
print(f"\nИтог: {passed} из {len(results)} проверок пройдено")
sys.exit(0 if passed == len(results) else 1)
