# Развёртывание FlowCI на Linux

Для установки вместе с Vikunja и BookStack используйте [полный комплект](suite/INSTALL.md). Для готового архива Linux x86_64 используйте [установку в SSH-сессии с uv](bundle/INSTALL.md). Ниже описана ручная установка из исходников.

Нужны Linux с systemd, Python 3.11+ с модулем `venv` и `curl`. Ниже приведены команды для новой установки на одном сервере. Для встроенного режима достаточно службы FlowCI. При необходимости можно подключить отдельную службу Vikunja. SQLite и вложения хранятся в `/var/lib`. Для обработки поручений на естественном языке нужен доступ к RouterAI, для Telegram-бота — к Telegram API.

## 1. Установите файлы FlowCI

Передайте готовый архив релиза на Linux-сервер под именем `flowci-linux.tar.gz`. Если вы собираете архив из Git, выполните команды ниже из корня ветки выпуска. Замените `operator@linux-host` своим SSH-адресом.

```bash
git archive --format=tar.gz --prefix=flowci/ -o flowci-linux.tar.gz HEAD
scp flowci-linux.tar.gz operator@linux-host:~/
```

Выполните на сервере следующие команды. В Debian и Ubuntu модуль `venv` устанавливается пакетом `python3-venv`.

```bash
getent passwd flowci >/dev/null || \
  sudo useradd --system --user-group --home-dir /var/lib/flowci --shell /usr/sbin/nologin flowci
sudo install -d -m 0755 /opt/flowci
sudo tar --no-same-owner --strip-components=1 -xzf ~/flowci-linux.tar.gz -C /opt/flowci
sudo python3 -m venv /opt/flowci/.venv
sudo /opt/flowci/.venv/bin/python -m pip install -r /opt/flowci/requirements.txt
```

## 2. Подготовьте Vikunja

При использовании встроенного хранилища пропустите этот раздел и переходите к шагу 3.

Если у вас уже есть Vikunja с API v1, используйте её URL, перейдите к подразделу «Проект и API-токен» и пропустите команды для `flowci-vikunja.service`.

### Локальный экземпляр

Скачайте архив `vikunja-v2.8.0-linux-amd64-full.zip` для `x86_64` или `vikunja-v2.8.0-linux-arm64-full.zip` для `aarch64`. Сверьте SHA-256 командой `sha256sum` с контрольной суммой файла на странице релиза. Распакуйте архив в пустой каталог. [Релиз Vikunja 2.8.0](https://github.com/go-vikunja/vikunja/releases/tag/v2.8.0)

Из каталога с распакованным архивом выполните следующие команды. В первой строке укажите `arm64` для сервера на `aarch64`.

```bash
vikunja_arch=amd64
getent passwd flowci-vikunja >/dev/null || \
  sudo useradd --system --user-group --home-dir /var/lib/flowci-vikunja --shell /usr/sbin/nologin flowci-vikunja
sudo install -m 0755 "./vikunja-v2.8.0-linux-${vikunja_arch}" /usr/local/bin/vikunja
sudo install -d -o root -g flowci-vikunja -m 0750 /etc/flowci-vikunja
sudo install -d -o flowci-vikunja -g flowci-vikunja -m 0750 \
  /var/lib/flowci-vikunja /var/lib/flowci-vikunja/files
if ! sudo test -e /etc/flowci-vikunja/config.yml; then
  sudo install -o root -g flowci-vikunja -m 0640 \
    /opt/flowci/deploy/linux/vikunja.config.yml /etc/flowci-vikunja/config.yml
fi
sudoedit /etc/flowci-vikunja/config.yml
```

При первой настройке замените `REPLACE_WITH_RANDOM_SECRET` значением, сгенерированным через `openssl rand -hex 32`. При повторной установке используйте уже записанный секрет. Создайте пользователя Vikunja. Команда запросит пароль интерактивно. Замените `you@example.com` своим адресом. [CLI Vikunja](https://vikunja.io/docs/cli/#user-create)

```bash
sudo -u flowci-vikunja /usr/local/bin/vikunja --config /etc/flowci-vikunja/config.yml \
  user create --username flowci --email you@example.com
sudo install -m 0644 /opt/flowci/deploy/linux/flowci-vikunja.service /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/flowci-vikunja.service
sudo systemctl daemon-reload
sudo systemctl enable --now flowci-vikunja.service
curl --fail --silent --show-error http://127.0.0.1:3456/api/v1/info
```

Веб-интерфейс слушает только `127.0.0.1:3456` на сервере. Для доступа с рабочей машины откройте SSH-туннель и перейдите на `http://127.0.0.1:3456` в браузере.

```bash
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:3456:127.0.0.1:3456 operator@linux-host
```

### Проект и API-токен

1. Создайте проект `FlowCI` или предоставьте учётной записи агента право записи в существующем проекте. Если у проекта другое название, укажите его ID в `VIKUNJA_PROJECT_ID`.
2. Убедитесь, что доступны метки `Нужно сделать`, `В работе`, `Заблокировано`, `Завершено`, `Сегодня`, `Завтра`, `Неделя` и `Позже`.
3. В настройках Vikunja создайте API-токен с правами на чтение проектов, чтение и изменение задач, работу с метками, комментариями и исполнителями. Для назначения по имени агент также запрашивает поиск пользователей. Право удаления задачи требуется для подтверждённого удаления. Сохраните токен в `VIKUNJA_TOKEN`. [Создание API-токена](https://vikunja.io/help/settings/#api-tokens)

## 3. Настройте и запустите FlowCI

```bash
if ! sudo test -e /opt/flowci/.env; then
  sudo install -o root -g flowci -m 0640 /opt/flowci/.env.example /opt/flowci/.env
fi
sudoedit /opt/flowci/.env
```

| Переменная | Значение |
| --- | --- |
| `FLOWCI_DATA_DIR` | `/var/lib/flowci`. Systemd создаёт каталог для `flowci.db` и артефактов. |
| `FLOWCI_TASK_BACKEND` | `sqlite` для автономной работы или `vikunja` для внешней службы. |
| `VIKUNJA_URL` | `http://127.0.0.1:3456` для локальной службы или URL существующего экземпляра без `/api/v1`. |
| `VIKUNJA_TOKEN` | API-токен из предыдущего шага. |
| `ROUTERAI_API_KEY` | Ключ RouterAI для поручений на естественном языке. |
| `FLOWCI_WEB_PASSWORD` | Отдельный пароль веб-интерфейса. Имя пользователя `flowci`. Пароль можно сгенерировать через `openssl rand -hex 32`. |
| `TG_BOT_TOKEN` | Оставьте пустым для запуска без Telegram. При переносе бота остановите прежний процесс с тем же токеном перед запуском службы. |
| `TG_ALLOWED_USER_IDS` | Заполняется при использовании Telegram. При пустом значении владельцем становится первый пользователь, отправивший `/start` в личном чате. |
| `FLOWCI_INGEST_TOKEN` | Случайный токен для событий Cursor. Его можно сгенерировать через `openssl rand -hex 32`. |

```bash
sudo install -m 0644 /opt/flowci/deploy/linux/flowci.service /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/flowci.service
sudo systemctl daemon-reload
sudo systemctl enable --now flowci.service
```

## 4. Проверьте запуск

```bash
sudo systemctl status flowci.service --no-pager
curl --fail --silent --show-error http://127.0.0.1:8787/health
sudo journalctl -u flowci.service -n 50 --no-pager
```

`/health` проверяет локальный HTTP-приёмник. Для доступа к интерфейсу с рабочей машины откройте туннель к тому же порту:

```bash
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8787:127.0.0.1:8787 operator@linux-host
```

Перейдите по адресу [http://127.0.0.1:8787/](http://127.0.0.1:8787/) и войдите как `flowci` с паролем `FLOWCI_WEB_PASSWORD`. Создайте тестовую задачу и обновите список, чтобы проверить хранилище.

Для Cursor на другой машине можно использовать тот же SSH-туннель. Задайте локальному хуку те же `FLOWCI_INGEST_PORT` и `FLOWCI_INGEST_TOKEN`, что у службы. Хук отправит события на локальную сторону туннеля.

Перед обновлением остановите FlowCI и локальную Vikunja (если используется) и сделайте резервную копию `/var/lib/flowci`, `/opt/flowci/.env`, а для локальной Vikunja также `/var/lib/flowci-vikunja` и `/etc/flowci-vikunja/config.yml`. Каталоги и конфигурация содержат рабочие данные и секреты.

## BookStack (необязательно)

Встроенная база знаний работает в SQLite. Следующие шаги нужны только для поиска по внешней книге.

Установите BookStack отдельно по [инструкции проекта](https://www.bookstackapp.com/docs/admin/installation/). В `/opt/flowci/.env` задайте [настройки доступа к одной книге](../../README.md#bookstack-необязательно). Перезапустите `flowci.service`, откройте «Базу знаний», найдите известную страницу и проверьте чтение.
