#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
dest=/opt/flowci
suite=/opt/flowci-suite
root=$suite/root
units=/etc/systemd/system
host=${FLOWCI_HOST:-$(hostname)}
error() { echo "FlowCI — $*" >&2; exit 1; }
[[ $EUID -eq 0 && $(uname -sm) == 'Linux x86_64' && -d /run/systemd/system ]] || error 'Нужны root, Linux x86_64 и systemd.'
[[ $host =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}$ ]] || error 'Укажите имя сервера или IPv4 в FLOWCI_HOST.'
[[ ! -e $suite && ! -L $suite ]] || error "Уже существует $suite. Установка дополнительных служб отменена."
for name in db php nginx vikunja; do
    [[ ! -e "$units/flowci-suite-$name.service" ]] || error 'Службы уже установлены.'
done
sha256sum --quiet -c SHA256SUMS
if [[ ! -e $dest ]]; then
    bash flowci/install.sh
elif ! grep -Fxq 'version = "0.6.0"' "$dest/pyproject.toml"; then
    bash flowci/update.sh
fi
python=$dest/runtime/bin/python3.12
if grep -Eq '^(BOOKSTACK_TOKEN_SECRET|VIKUNJA_TOKEN)=.+' "$dest/.env"; then
    error 'Для FlowCI уже заданы ключи внешних сервисов. Подключения сохранены.'
fi
"$python" -I - <<'PY'
import socket
for port in (3456,8086):
    with socket.socket() as sock:
        try:
            sock.bind(("0.0.0.0",port))
        except OSError:
            raise SystemExit(f"Порт {port} занят. Освободите порт и повторите установку.")
PY
echo 'Устанавливаю Vikunja, BookStack и MariaDB из локального архива'
install -d -m 700 "$suite"
install -d -m 755 "$root"
tar -xzf rootfs.tgz --numeric-owner -C "$root"
chown -R root:root "$root/bookstack"
install -d "$root"/{proc,dev,sys,run,var/log/nginx}
install -d -m 1777 "$root/tmp"
printf '127.0.0.1 localhost\n' >"$root/etc/hosts"
install -m 755 vikunja "$root/usr/local/bin/vikunja"
install -m 644 VIKUNJA-LICENSE "$suite/"
install -m 644 start init.php "$root/"
install -m 644 bookstack.conf "$root/etc/nginx/sites-available/default"
sed -i 's|^listen = /run/php/php8.4-fpm.sock$|listen = /var/lib/php-ipc/php8.4-fpm.sock|' "$root/etc/php/8.4/fpm/pool.d/www.conf"
install -m 600 connect.py "$suite/"
"$python" -I prepare.py "$root" "$host"
for name in db php nginx vikunja; do
    extra=''
    after=''
    case "$name" in
        php) after='After=flowci-suite-db.service
Requires=flowci-suite-db.service' ;;
        nginx) after='After=flowci-suite-php.service
Wants=flowci-suite-php.service' ;;
        vikunja) extra='User=65534
Group=65534' ;;
    esac
    cat > "$units/flowci-suite-$name.service" <<UNIT
[Unit]
Description=FlowCI $name
After=network.target
$after

[Service]
Type=exec
RootDirectory=$root
MountAPIVFS=yes
PrivateDevices=yes
NoNewPrivileges=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
$extra
ExecStart=/bin/bash /start $name
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
done
systemctl daemon-reload
systemctl enable --now flowci-suite-{db,php,nginx,vikunja}.service
echo 'Создаю книгу документации и проект задач'
cp -p "$dest/.env" "$suite/before.env"
systemctl stop flowci.service
trap 'systemctl start flowci.service' EXIT
"$python" -I "$suite/connect.py"
systemctl enable --now flowci.service
trap - EXIT
(cd "$dest" && "$python" -B check.py updated)
for name in db php nginx vikunja; do systemctl is-active --quiet "flowci-suite-$name.service"; done
echo "FlowCI http://$host:8787/tasks"
echo "Vikunja http://$host:3456/ · flowci"
echo "BookStack http://$host:8086/ · flowci@example.org"
echo "Пароли VIK_PASS и BOOK_PASS хранятся в $suite/credentials. Файл доступен только root."
