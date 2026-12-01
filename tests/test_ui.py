"""Проверка сайта в браузере через сервер. Нужен Playwright: python tests/test_ui.py [адрес]"""
import sys
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"
SHOTS = sys.argv[2] if len(sys.argv) > 2 else "/tmp/"
errors, results = [], []


def check(name, cond):
    results.append(bool(cond)); print(("OK   " if cond else "FAIL ") + name)


def ctx(b, w=1366, h=860, mobile=False):
    c = b.new_context(viewport={"width": w, "height": h}, device_scale_factor=2 if mobile else 1, is_mobile=mobile, has_touch=mobile, locale="ru-RU")
    c.route("**/*", lambda r: r.continue_() if r.request.url.startswith(BASE) else r.abort())
    p = c.new_page()
    p.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    p.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" and "net::ERR_FAILED" not in m.text and "Failed to load resource" not in m.text else None)
    p.goto(BASE + "/"); p.wait_for_timeout(600)
    return c, p


def staff_login(p, code="1001", pw="sklad2026"):
    p.fill("#staffCode", code); p.fill("#staffPass", pw); p.click("#loginForm .go"); p.wait_for_timeout(700)


with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])

    # студент оставляет заявку без входа — сотрудник видит её у себя
    c, p = ctx(b, 390, 844, True)
    p.click("#roleStudent"); p.wait_for_timeout(500)
    check("На странице входа нет паролей, кроме демо-подсказки с сервера", p.locator("#studentDemo").is_visible())
    p.click("#reqNoLogin"); p.wait_for_timeout(500)
    p.fill("#rqName", "Захаров Пётр Ильич"); p.select_option("#rqGroup", "ШАД-111"); p.fill("#rqPhone", "9005556677")
    p.select_option("#rqItem", index=3); p.fill("#rqComment", "<img src=x onerror=alert(1)> курсовой"); p.click("#reqForm button[type=submit]"); p.wait_for_timeout(400)
    check("Без согласия на обработку данных заявка не уходит", "согласие" in p.inner_text("#rqErr"))
    p.check("#rqConsent"); p.click("#reqForm button[type=submit]"); p.wait_for_timeout(600)
    check("Заявка без входа отправлена на сервер", "Заявка отправлена" in p.inner_text("#modalCard"))
    p.screenshot(path=SHOTS + "ui_anon_request.png"); c.close()

    # сотрудник
    c, p = ctx(b)
    staff_login(p, "1001", "wrong-pass")
    check("Неверный пароль: понятное сообщение", "Неверный логин или пароль" in p.inner_text("#loginErr"))
    staff_login(p)
    check("Администратор вошёл", not p.locator("#app").is_hidden())
    check("По умолчанию стиль «Кампус»", p.evaluate("document.documentElement.dataset.skin") == "campus")
    p.evaluate("showTab('requests')"); p.wait_for_timeout(200)
    txt = p.inner_text("#reqList")
    check("Заявка с телефона появилась у сотрудника", "Захаров Пётр Ильич" in txt)
    check("Текст из заявки не выполняется как код", p.locator("#reqList img").count() == 0)
    check("Заявка без входа помечена для сверки", "Подана без входа" in txt)
    p.locator("[data-hist^='request:']").first.click(); p.wait_for_timeout(500)
    check("История изменений заявки открывается", "Заявка подана" in p.inner_text("#modalCard"))
    p.click("#closeModal"); p.wait_for_timeout(200)
    p.locator("[data-rq-approve]").first.click(); p.wait_for_timeout(700)
    check("Одобрение заявки сохраняется на сервере", p.evaluate("S.requests.filter(r=>r.status==='new').length") == 3)
    p.screenshot(path=SHOTS + "ui_requests.png")
    p.evaluate("showTab('desk')")
    p.fill("#stuQ", "Иван"); p.wait_for_timeout(200); p.keyboard.press("Enter"); p.wait_for_timeout(200)
    ids = p.evaluate("S.items.filter(x=>x.status==='available').slice(0,2).map(x=>x.id)")
    for i in ids:
        p.fill("#scanInput", i); p.press("#scanInput", "Enter"); p.wait_for_timeout(150)
    p.click("#confirmBtn"); p.wait_for_timeout(900)
    check("Выдача через сервер прошла", "Готово. Выдано 2" in p.inner_text("#statusText"))
    check("Предметы числятся за студентом", p.evaluate(f"S.items.filter(x=>{ids}.includes(x.id)).every(x=>x.holder==='ST-240103')"))
    p.screenshot(path=SHOTS + "ui_desk.png")
    # новый студент получает временный пароль
    p.fill("#stuQ", "Новый"); p.wait_for_timeout(200); p.click("#suggNew"); p.fill("#nsName", "Новикова Анна Сергеевна"); p.select_option("#nsGroup", "ШЦТ-211")
    p.click("#newStu button[type=submit]"); p.wait_for_timeout(900)
    card = p.inner_text("#modalCard")
    check("Новому студенту выдан временный пароль", "Временный пароль" in card)
    new_id = p.evaluate("cur.student"); temp = p.locator("#modalCard .mono").nth(1).inner_text().strip()
    p.screenshot(path=SHOTS + "ui_credentials.png")
    p.click("#credOk")
    p.evaluate("showTab('settings')"); p.wait_for_timeout(400)
    check("Администратор видит управление сотрудниками и журнал безопасности", p.locator("#staffAdd").is_visible() and p.locator("#auditBtn").is_visible())
    p.screenshot(path=SHOTS + "ui_settings.png", full_page=True)
    p.click("#auditBtn"); p.wait_for_timeout(500)
    check("Журнал безопасности открывается", "Неудачный вход" in p.inner_text("#modalCard"))
    p.screenshot(path=SHOTS + "ui_audit.png")
    c.close()

    # ассистент: без админских разделов
    c, p = ctx(b); staff_login(p, "2002", "vish2026")
    p.evaluate("showTab('settings')"); p.wait_for_timeout(300)
    check("Ассистент не видит админские разделы", p.locator("#staffAdd").is_hidden() and p.locator("#auditBtn").is_hidden() and p.locator("#demoPanel").is_hidden())
    c.close()

    # новый студент: вход по временному паролю → обязательная смена
    c, p = ctx(b, 390, 844, True)
    p.click("#roleStudent"); p.wait_for_timeout(500)
    p.fill("#sLogin", new_id); p.fill("#sPass", temp); p.click("#studentForm .go"); p.wait_for_timeout(900)
    check("После входа по временному паролю просят придумать свой", "Придумайте свой пароль" in p.inner_text("#modalCard"))
    p.keyboard.press("Escape"); p.wait_for_timeout(200)
    check("Окно смены пароля нельзя просто закрыть", not p.locator("#modal").is_hidden())
    p.screenshot(path=SHOTS + "ui_force_change.png")
    p.fill("#pwNew", "Anna-Sklad-77"); p.fill("#pwNew2", "Anna-Sklad-77"); p.click("#pwForm button[type=submit]"); p.wait_for_timeout(900)
    check("Пароль сменён, кабинет открыт", p.locator("#modal").is_hidden() and "Новикова Анна" in p.inner_text("#meHead"))
    c.close()

    # демо-студент видит свои предметы, выданные минуту назад на другом устройстве
    c, p = ctx(b, 390, 844, True)
    p.click("#roleStudent"); p.wait_for_timeout(500)
    p.fill("#sLogin", "st-240103"); p.fill("#sPass", "student2026"); p.click("#studentForm .go"); p.wait_for_timeout(900)
    check("Студент видит выданные ему на стойке предметы", all(i in p.inner_text("#meItems") for i in ids))
    p.evaluate("showMeTab('req')"); p.wait_for_timeout(200)
    p.screenshot(path=SHOTS + "ui_student.png")
    p.evaluate("settings().theme='dark';applyTheme()"); p.wait_for_timeout(300)
    p.evaluate("showMeTab('mine')"); p.screenshot(path=SHOTS + "ui_student_dark.png")
    c.close()
    b.close()

csp = [e for e in errors if "Content Security Policy" in e or "Refused" in e]
check("Нет ошибок скриптов и нарушений политики безопасности страницы", not [e for e in errors if "pageerror" in e] and not csp)
for e in errors[:10]:
    print("   ", e[:200])
print(f"\nИтог: {sum(results)} из {len(results)}")
