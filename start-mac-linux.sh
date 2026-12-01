#!/bin/sh
# Показ на этом компьютере: демо-база, адрес виден только отсюда.
cd "$(dirname "$0")"
[ -f static/vendor/xlsx.full.min.js ] || python3 tools/fetch_vendor.py || echo "Библиотеки не скачались: этикетки и Excel будут недоступны, остальное работает."
echo "Откройте в браузере http://localhost:8000"
python3 server.py --demo "$@"
