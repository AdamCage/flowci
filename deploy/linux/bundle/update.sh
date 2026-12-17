#!/usr/bin/env bash
# Upgrade the bundled 0.3.0, 0.4.0, 0.5.0, 0.6.0 or 0.6.1 service. No network or new dependencies.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
base=$PWD
dest=/opt/flowci
error() { echo "FlowCI — $*" >&2; exit 1; }
[[ $EUID -eq 0 ]] || error 'Запустите обновление от root.'
sha256sum --check --quiet SHA256SUMS
[[ -x $dest/runtime/bin/python3.12 && -f $dest/.env && -f /var/lib/flowci/flowci.db ]] ||
    error 'Не найдена стандартная установка FlowCI. Изменений нет.'
grep -Eqx 'version = "0[.]([345][.]0|6[.][01])"' "$dest/pyproject.toml" || error 'Этот пакет обновляет версии 0.3.0, 0.4.0, 0.5.0, 0.6.0 и 0.6.1.'
cmp -s requirements.lock "$dest/requirements.lock" || error 'Состав пакетов отличается. Проверьте версию установки.'
systemctl is-active --quiet flowci.service || error 'Сначала запустите службу FlowCI.'
export PYTHONPATH="$base/src:$dest/vendor"
"$dest/runtime/bin/python3.12" -B - <<'PY'
from dotenv import dotenv_values
from flowci import __main__, __version__
from pathlib import Path
assert __version__ == '0.6.2'
if dotenv_values('/opt/flowci/.env').get('FLOWCI_DATA_DIR') != '/var/lib/flowci':
    raise SystemExit('Нестандартный каталог данных. Обновление отменено.')
if Path('/opt/flowci/src').is_symlink():
    raise SystemExit('Проверьте каталог исходного кода. Обновление отменено.')
PY
backup=$(mktemp -d /var/lib/flowci-backup.XXXXXXXX)
echo "Резервная копия — $backup"
staging=$(mktemp -d "$dest/.update.XXXXXXXX")
cp -a src pyproject.toml README.md check.py "$staging/"
chown -R root:flowci "$staging"
chmod -R u=rwX,g=rX,o= "$staging"
cp -a "$dest"/{.env,src,pyproject.toml,README.md,check.py} "$backup/"
cd "$dest"
export PYTHONPATH="$dest/src:$dest/vendor"
rollback() {
    trap - EXIT
    echo 'Не удалось обновить службу. Возвращаю прежний код.' >&2
    systemctl stop flowci.service
    if [[ -d "$staging/previous" ]]; then
        if [[ -e src ]]; then mv src "$staging/failed"; fi
        mv "$staging/previous" src
        cp -a "$backup"/{pyproject.toml,README.md,check.py} .
    fi
    systemctl start flowci.service
    exit 1
}
echo 'Останавливаю службу и сохраняю данные'
systemctl stop flowci.service
trap rollback EXIT
cp -a /var/lib/flowci "$backup/data"
mv src "$staging/previous"
mv "$staging"/{src,pyproject.toml,README.md,check.py} .
systemctl start flowci.service
runtime/bin/python3.12 -B check.py updated
systemctl is-active --quiet flowci.service
trap - EXIT
rm -rf -- "$staging"
echo 'FlowCI обновлён до 0.6.2. Служба запущена.'
