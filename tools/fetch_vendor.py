#!/usr/bin/env python3
"""Скачивает библиотеки страницы и шрифты в static/vendor, чтобы сайт не загружал код со сторонних CDN.

  python tools/fetch_vendor.py                 — скачать (нужен интернет один раз)
  python tools/fetch_vendor.py --from DIR      — установить из папки (скачали на другом компьютере)
  python tools/fetch_vendor.py --check         — только проверить, что файлы на месте и хеши совпадают

Хеши SHA-384 скриптов записываются в static/vendor/SHA384SUMS. Если файл уже есть, скачанное сверяется с ним,
и при расхождении ничего не заменяется: это значит, что на CDN лежит не тот файл, который вы проверили раньше.
Добавьте SHA384SUMS в репозиторий, чтобы все установки получали одни и те же байты.
"""
import argparse
import base64
import hashlib
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR = os.path.join(ROOT, "static", "vendor")
SUMS = os.path.join(VENDOR, "SHA384SUMS")

# Версии закреплены. SheetJS 0.18.5 с npm/cdnjs содержит CVE-2023-30533 и CVE-2024-22363, поэтому 0.20.3 с cdn.sheetjs.com.
SCRIPTS = {
    "jsbarcode.min.js": "https://cdnjs.cloudflare.com/ajax/libs/jsbarcode/3.11.6/JsBarcode.all.min.js",
    "qrcode.min.js": "https://cdnjs.cloudflare.com/ajax/libs/qrcode-generator/1.4.4/qrcode.min.js",
    "xlsx.full.min.js": "https://cdn.sheetjs.com/xlsx-0.20.3/package/dist/xlsx.full.min.js",
}
FONTS_CSS = "https://fonts.googleapis.com/css2?family=Rubik:wght@400;500;600;700;800&family=JetBrains+Mono:wght@500;700&display=swap"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
MAX_FILE = 5 * 1024 * 1024


def sri(data):
    return "sha384-" + base64.b64encode(hashlib.sha384(data).digest()).decode()


def read_sums():
    if not os.path.exists(SUMS):
        return {}
    out = {}
    for line in open(SUMS, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#"):
            h, name = line.split(None, 1)
            out[name] = h
    return out


def get(url, mirror=None):
    if mirror:                                  # для проверки скрипта без интернета: https://host/path → mirror/host/path
        url = mirror.rstrip("/") + "/" + url.split("://", 1)[1]
    elif not url.startswith("https://"):
        raise SystemExit(f"Только HTTPS: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": UA})  # noqa: S310 — только https и адреса из списка
    try:
        with urllib.request.urlopen(req, timeout=60) as r:   # noqa: S310 — адреса из списка выше
            data = r.read(MAX_FILE + 1)
    except (ssl.SSLError, urllib.error.URLError) as e:
        # Python с python.org на macOS не видит системные сертификаты, пока не запущен «Install Certificates.command».
        # Тогда скачиваем системным curl: он проверяет сертификаты по связке ключей macOS. Проверка не отключается.
        if mirror or not (isinstance(e, ssl.SSLError) or isinstance(getattr(e, "reason", None), ssl.SSLError)) or not shutil.which("curl"):
            raise
        r = subprocess.run(["curl", "-fsSL",  # noqa: S603, S607 — фиксированные аргументы, адрес из списка "--proto", "=https", "--max-time", "60", "--max-filesize", str(MAX_FILE),
                            "-A", UA, url], capture_output=True, timeout=90)
        if r.returncode != 0:
            raise SystemExit(f"Не удалось скачать {url}: {r.stderr.decode(errors='replace').strip()}") from None
        data = r.stdout
    if len(data) > MAX_FILE:
        raise SystemExit(f"Слишком большой файл: {url}")
    return data


def write_atomic(path, data):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="src", help="папка с уже скачанными файлами")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--mirror", help=argparse.SUPPRESS)
    ap.add_argument("--no-fonts", action="store_true", help="без шрифтов (будут системные)")
    a = ap.parse_args()
    os.makedirs(VENDOR, exist_ok=True)
    known = read_sums()

    if a.check:
        bad = 0
        for name in SCRIPTS:
            p = os.path.join(VENDOR, name)
            if not os.path.exists(p):
                print("нет файла:", name)
                bad = 1
            elif known.get(name) and sri(open(p, "rb").read()) != known[name]:
                print("ХЕШ НЕ СОВПАДАЕТ:", name)
                bad = 1
        print("Всё на месте." if not bad else "Есть проблемы.")
        return bad

    got = {}
    for name, url in SCRIPTS.items():
        data = open(os.path.join(a.src, name), "rb").read() if a.src else get(url, a.mirror)
        if not data.strip() or b"<html" in data[:200].lower():
            raise SystemExit(f"Похоже, скачалась не библиотека, а страница: {name}")
        h = sri(data)
        if known.get(name) and known[name] != h:
            raise SystemExit(f"ХЕШ НЕ СОВПАДАЕТ для {name}: ожидался {known[name]}, получен {h}. Ничего не заменено.")
        got[name] = (data, h)
    for name, (data, _) in got.items():
        write_atomic(os.path.join(VENDOR, name), data)
        print("ok", name)
    lines = ["# SHA-384 библиотек страницы. Меняйте только вместе с осознанным обновлением версии."]
    lines += [f"{h} {name}" for name, (_, h) in sorted(got.items())]
    write_atomic(SUMS, ("\n".join(lines) + "\n").encode())
    if not known:
        print("Хеши записаны впервые (static/vendor/SHA384SUMS). Сверьте их с опубликованными на cdnjs.com / sheetjs.com и сохраните файл в репозитории.")

    if a.no_fonts:
        return 0
    try:
        css = (open(os.path.join(a.src, "fonts.css"), "rb").read() if a.src else get(FONTS_CSS, a.mirror)).decode("utf-8")
        def local(m):
            url = m.group(1)
            if a.src:
                data = open(os.path.join(a.src, os.path.basename(url)), "rb").read()
            elif not url.startswith("https://fonts.gstatic.com/"):
                raise ValueError("неожиданный адрес шрифта")
            else:
                data = get(url, a.mirror)
            fname = "font-" + hashlib.sha256(data).hexdigest()[:16] + ".woff2"
            write_atomic(os.path.join(VENDOR, fname), data)
            return f"url(/vendor/{fname})"
        css = re.sub(r"url\((https://[^)]+\.woff2|[^)]+\.woff2)\)", local, css)
        if "url(http" in css or "@import" in css:
            raise ValueError("в CSS шрифтов остались внешние адреса")
        write_atomic(os.path.join(VENDOR, "fonts.css"), css.encode("utf-8"))
        print("ok fonts.css и файлы шрифтов")
    except Exception as e:
        print(f"Шрифты не скачались ({type(e).__name__}: {e}); сайт будет на системных шрифтах.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
