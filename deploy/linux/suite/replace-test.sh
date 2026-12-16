#!/bin/bash
# Explicitly replace only the standalone 0.3/0.4 test installation.
set -euo pipefail
cd "$(dirname "$0")"
fail() { echo "FlowCI — $*" >&2; exit 1; }
[[ $# == 1 && $1 == --reset-test-data ]] ||
    fail 'Для чистой установки укажите --reset-test-data. Будут удалены все данные и учётные записи старого FlowCI.'
[[ $EUID -eq 0 && $(uname -sm) == 'Linux x86_64' && -d /run/systemd/system ]] ||
    fail 'Нужны root, Linux x86_64 и systemd.'
exec 9>/run/flowci-replace.lock
flock -n 9 || fail 'Замена уже запущена.'
app=/opt/flowci
data=/var/lib/flowci
suite=/opt/flowci-suite
units=/etc/systemd/system
unit=$units/flowci.service
extras=(flowci-suite-{db,php,nginx,vikunja}.service)
echo 'Проверяю архив и версию установленного FlowCI.'
sha256sum --quiet -c SHA256SUMS
(cd flowci && sha256sum --quiet -c SHA256SUMS)
[[ -f $unit && ! -L $unit && -d $app && ! -L $app && -d $data && ! -L $data &&
   -f $data/flowci.db && ! -L $data/flowci.db && -x $app/runtime/bin/python3.12 ]] ||
    fail 'Стандартная установка FlowCI не найдена. Данные не изменены.'
grep -Eqx 'version = "0[.][34][.]0"' "$app/pyproject.toml" ||
    fail 'Заменить можно только тестовый FlowCI 0.3.0 или 0.4.0. Данные не изменены.'
grep -Fxq 'FLOWCI_DATA_DIR=/var/lib/flowci' "$app/.env" &&
    grep -Fxq 'FLOWCI_TASK_BACKEND=sqlite' "$app/.env" &&
    grep -Fq 'ExecStart=/opt/flowci/runtime/bin/python3.12 -m flowci' "$unit" ||
    fail 'Обнаружена нестандартная конфигурация. Данные не изменены.'
[[ ! -e $suite && ! -L $suite ]] || fail 'Дополнительные сервисы уже установлены. Данные не изменены.'
for service in "${extras[@]}"; do
    [[ ! -e $units/$service && ! -L $units/$service ]] &&
        [[ $(systemctl show -p LoadState --value "$service") == not-found ]] ||
        fail "Обнаружена служба $service. Данные не изменены."
done
"$app/runtime/bin/python3.12" -I - <<'PY'
import os, shutil, socket
for root in ("/opt/flowci", "/var/lib/flowci"):
    if os.path.ismount(root):
        raise SystemExit(f"Отдельная точка монтирования {root}. Замена отменена.")
if shutil.disk_usage("/opt").free < 2*1024**3:
    raise SystemExit("После распаковки требуется 2 ГиБ свободного места в /opt.")
for port in (3456,8086):
    with socket.socket() as sock:
        try:
            sock.bind(("0.0.0.0",port))
        except OSError:
            raise SystemExit(f"Освободите порт {port} и повторите установку.")
PY

# Use same-filesystem renames. Never pass an old database or .env to setup.sh.
old=$(mktemp -d /opt/flowci-previous.XXXXXXXX)
state=$(mktemp -d /var/lib/flowci-previous.XXXXXXXX)
active=0
enabled=0
systemctl is-active --quiet flowci.service && active=1
systemctl is-enabled --quiet flowci.service && enabled=1
rollback() {
    trap - EXIT HUP INT TERM
    echo "Замена прервана. Возвращаю предыдущую установку. Рабочие каталоги $old и $state." >&2
    if [[ -f $old/flowci.service ]]; then
        systemctl stop flowci.service || true
        for service in "${extras[@]}"; do
            if [[ -f $units/$service ]]; then
                systemctl disable --now "$service"
                mv "$units/$service" "$old/"
            fi
        done
        if [[ -d $suite ]]; then mv "$suite" "$old/failed-suite"; fi
        if [[ -f $unit ]]; then mv "$unit" "$old/failed.service"; fi
        mv "$old/flowci.service" "$unit"
    fi
    if [[ -d $old/app ]]; then
        if [[ -d $app ]]; then mv "$app" "$old/failed-app"; fi
        mv "$old/app" "$app"
    fi
    if [[ -d $state/data ]]; then
        if [[ -d $data ]]; then mv "$data" "$state/failed-data"; fi
        mv "$state/data" "$data"
    fi
    systemctl daemon-reload
    if (( ! enabled )); then systemctl disable flowci.service; fi
    if (( active )); then systemctl start flowci.service; fi
    echo 'Предыдущая установка восстановлена.' >&2
    exit 1
}
echo 'Останавливаю тестовый FlowCI. После успешной проверки прежние данные и учётные записи будут удалены.'
trap rollback EXIT
trap 'exit 1' HUP INT TERM
systemctl stop flowci.service
mv "$app" "$old/app"
mv "$data" "$state/data"
mv "$unit" "$old/flowci.service"
bash setup.sh
echo 'Проверяю вход, хранилище задач и отсутствие тестовых записей.'
(
    cd "$app"
    runtime/bin/python3.12 -B check.py ready
    runtime/bin/python3.12 -I - <<'PY'
import json, sqlite3, urllib.request
from pathlib import Path
env = dict(line.split("=", 1) for line in Path(".env").read_text().splitlines() if "=" in line)
with sqlite3.connect("file:/var/lib/flowci/flowci.db?mode=ro", uri=True) as db:
    if db.execute("SELECT value FROM meta WHERE key='task_backend'").fetchone() != ("vikunja",):
        raise SystemExit("Основное хранилище задач не переключилось на Vikunja.")
    if db.execute("SELECT 1 FROM worklogs LIMIT 1").fetchone():
        raise SystemExit("В новой базе уже есть записи трудозатрат.")
http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def fetch(url, auth):
    req = urllib.request.Request(url, headers={"Authorization":auth, "Accept":"application/json"})
    with http.open(req, timeout=15) as result:
        return json.load(result)
tasks = fetch(env["VIKUNJA_URL"]+"/api/v1/projects/"+env["VIKUNJA_PROJECT_ID"]+"/tasks",
              "Bearer "+env["VIKUNJA_TOKEN"])
if tasks != []:
    raise SystemExit("В новом проекте Vikunja уже есть задачи.")
book = fetch(env["BOOKSTACK_URL"]+"/api/books/"+env["BOOKSTACK_BOOK_ID"],
             "Token "+env["BOOKSTACK_TOKEN_ID"]+":"+env["BOOKSTACK_TOKEN_SECRET"])
if book.get("id") != int(env["BOOKSTACK_BOOK_ID"]):
    raise SystemExit("Не удалось проверить книгу FlowCI в BookStack.")
PY
)
trap - EXIT HUP INT TERM
rm -rf --one-file-system -- "$old" "$state"
echo 'Замена завершена. В Vikunja нет задач, журнал FlowCI пуст, книга BookStack доступна.'
echo 'Войдите как flowci. Начальный пароль указан в FLOWCI_WEB_PASSWORD в /opt/flowci/.env.'
