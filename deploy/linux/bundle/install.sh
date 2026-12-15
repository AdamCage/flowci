#!/usr/bin/env bash
# Run as the SSH user. Only system deployment needs sudo.
set -euo pipefail
cd "$(dirname "$0")"
base=$PWD
dest=/opt/flowci
service=/etc/systemd/system/flowci.service
error() { echo "FlowCI — $*" >&2; exit 1; }
[[ $(uname -sm) == 'Linux x86_64' ]] || error 'Нужен Linux x86_64.'
[[ ! -e $dest && ! -L $dest && ! -e $service && ! -e /var/lib/flowci ]] || error 'Установка отменена. Каталог или служба FlowCI уже существует. Данные не изменены.'
[[ -d /run/systemd/system ]] || error 'Для автозапуска нужен сервер с systemd.'
if [[ ${1:-} != --system ]]; then
    [[ $# == 0 || ( $# == 1 && $1 == --nexus ) ]] || error 'Для автономной установки запустите bash install.sh без параметров.'
    echo 'Проверяю файлы установщика'
    sha256sum --check --quiet SHA256SUMS
    tar xzf python.tar.gz
    mv python runtime
    uv=("$base/tools/uv")
    args=()
    if [[ ${1:-} == --nexus ]]; then
        echo 'Использую настройки uv текущего пользователя.'
    else
        echo 'Устанавливаю пакеты из архива без доступа к сети'
        uv=(env -i PATH="$PATH" HOME="$base" "$base/tools/uv" --no-config --offline --no-python-downloads)
        args=(--no-index --find-links "$base/wheels")
    fi
    "${uv[@]}" pip install --no-cache --python "$base/runtime/bin/python3.12" --target "$base/vendor" --only-binary :all: --require-hashes "${args[@]}" -r requirements.lock
    PYTHONPATH="$base/src:$base/vendor" runtime/bin/python3.12 -B check.py preflight
    if [[ $EUID -eq 0 ]]; then
        exec bash "$base/install.sh" --system
    fi
    exec sudo bash "$base/install.sh" --system
fi
[[ $EUID -eq 0 && -d vendor ]] || error 'Запустите bash install.sh от имени SSH-пользователя.'
umask 027
if ! getent passwd flowci >/dev/null; then
    useradd --system --user-group --home-dir /var/lib/flowci --shell /usr/sbin/nologin flowci
fi
[[ $(id -u flowci) != 0 && $(id -gn flowci) == flowci ]] || error 'Проверьте системную учётную запись flowci.'
install -d -o root -g flowci -m 0750 "$dest"
install -d -o flowci -g flowci -m 0700 /var/lib/flowci
cp -a --no-preserve=ownership runtime vendor src data pyproject.toml .env.example README.md requirements.lock check.py "$dest/"
chown -R root:flowci "$dest"
chmod -R u=rwX,g=rX,o= "$dest"
cd "$dest"
export PYTHONPATH="$dest/src:$dest/vendor"
runtime/bin/python3.12 -B check.py configure
chown root:flowci .env
chmod 0640 .env
install -m 0644 "$base/flowci.service" "$service"
systemctl daemon-reload
systemctl enable --now flowci.service
if ! runtime/bin/python3.12 -B check.py ready; then
    echo 'Диагностика запуска' >&2
    journalctl -u flowci.service -n 25 --no-pager >&2 || true
    exit 1
fi
systemctl is-active --quiet flowci.service
echo "Служба FlowCI запущена. Вход по HTTP на порту 8787."
echo "Адрес по имени компьютера http://$(hostname):8787/tasks"
for ip in $(hostname -I); do
    if [[ $ip != *:* ]]; then echo "http://$ip:8787/tasks"; fi
done
echo 'Администратор flowci. Сохраните пароль в защищённом месте.'
grep '^FLOWCI_WEB_PASSWORD=' .env
