# Установка Lean MCP на одном компьютере

Выберите Docker Compose или нативную установку на Ubuntu 24.04 LTS. Обе схемы используют Vikunja 2.8.0, BookStack 26.09.3 и адаптер `bookstack-mcp@5.7.3`. Серверы и MCP-клиент работают на одном компьютере. Установка, вход в веб-интерфейсы и проверка MCP не требуют ключей к внешним моделям. Доступ к реестрам пакетов и зеркалам нужен для скачивания компонентов. Для работы из чата используйте уже настроенный MCP-клиент с его собственным доступом к модели.

По умолчанию Vikunja доступна на `http://127.0.0.1:3458`, BookStack на `http://127.0.0.1:6877`. Если порт уже занят, выберите свободный и используйте его также в публичном URL соответствующего сервиса и в профиле клиента. Оба URL рассчитаны на локальный клиент. Удалённая среда агента не увидит loopback вашего компьютера.

## Вариант 1. Docker Compose

На Linux установите Docker Engine с плагином Compose v2. На Windows или macOS запустите Docker Desktop с Linux-контейнерами, а MCP-клиент и Node.js установите на хосте. В `lean-mcp` выполните `docker compose version`. [Установка Docker Compose](https://docs.docker.com/compose/install/)

1. Скопируйте [`.env.example`](../.env.example) в `.env` и заполните четыре пустых поля. Для каждого пароля БД и `VIKUNJA_SERVICE_SECRET` отдельно выполните `openssl rand -hex 32`. Для `BOOKSTACK_APP_KEY` запишите `base64:` сразу перед результатом `openssl rand -base64 32`. На Windows, если OpenSSL отсутствует, выполните эти команды в Git Bash. В PowerShell 7 их заменяют две команды ниже.

   ```powershell
   [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
   'base64:' + [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
   ```

   Сохраняйте `.env` локально. На Linux или macOS задайте `chmod 600 .env`. Проверка `config -q` ниже валидирует конфигурацию без вывода её значений. [Руководство LinuxServer.io по BookStack](https://docs.linuxserver.io/images/docker-bookstack/#environment-variables-e)

2. В каталоге `lean-mcp` запустите сервисы и проверьте состояние.

   ```sh
   docker compose config -q
   docker compose up -d --wait
   docker compose ps
   ```

   Vikunja использует SQLite, BookStack использует MariaDB 11.4. Оба интерфейса опубликованы только на `127.0.0.1`. Именованные тома хранят базу, пользовательские файлы и настройки между запусками. Одноразовый `vikunja-volume-init` подготавливает права томов и при штатном запуске завершается с кодом `0`. Для остановки с сохранением данных используйте `docker compose stop`. [Установка Vikunja в Docker](https://vikunja.io/docs/installing/#docker) · [Требования BookStack к БД](https://www.bookstackapp.com/docs/admin/installation/#requirements)

3. Создайте обычные учётные записи Vikunja через CLI. Оставьте запросы паролей интерактивными. Вход `pilot-owner` нужен для создания проекта и настройки доступа к нему. Регистрация отключена в Compose.

   ```sh
   docker compose exec vikunja /app/vikunja/vikunja user create --username pilot-owner --email owner@example.test
   docker compose exec vikunja /app/vikunja/vikunja user create --username pilot-employee --email employee@example.test
   docker compose exec vikunja /app/vikunja/vikunja user create --username pilot-manager --email manager@example.test
   ```

   Откройте `http://127.0.0.1:3458` и войдите с созданной учётной записью. [CLI Vikunja](https://vikunja.io/docs/cli/#user-create)

4. Откройте `http://127.0.0.1:6877` и войдите в BookStack с первоначальными `admin@admin.com` и `password`. Сразу смените email и пароль этого аккаунта и оставьте его для администрирования. В настройках проверьте, что публичный доступ и саморегистрация выключены. Далее настройте [два профиля](#два-профиля-и-права) и [MCP-клиент](#подключение-mcp-клиента). [Первый вход BookStack](https://www.bookstackapp.com/docs/admin/installation/#manual-installation) · [Настройки безопасности BookStack](https://www.bookstackapp.com/docs/admin/security/)

## Вариант 2. Нативная установка на Ubuntu 24.04 LTS без Docker

Команды ниже рассчитаны на Ubuntu 24.04 LTS на одном компьютере с `sudo`. Они используют пакет Vikunja, Apache и MariaDB из Ubuntu, а также исходники закреплённого релиза BookStack. Выполняйте весь нативный сценарий внутри Ubuntu, включая запуск харнесса. Ubuntu может работать на том же компьютере в локальной виртуальной машине.

На Windows можно установить Ubuntu 24.04 в WSL2. Выполните `wsl --install -d Ubuntu-24.04` из PowerShell, перезагрузите компьютер, если это потребуется, и откройте Ubuntu. Перед установкой проверьте внутри Ubuntu командой `ps -p 1 -o comm=`, что используется `systemd`. При необходимости настройте его по руководству Microsoft. [Установка WSL](https://learn.microsoft.com/windows/wsl/install) · [Systemd в WSL](https://learn.microsoft.com/windows/wsl/systemd/)

### Vikunja

1. Скачайте `.deb` для своей архитектуры со страницы релиза v2.8.0 и сверьте SHA-256 в списке файлов релиза. Ниже команды для x86-64.

   ```sh
   sudo apt update
   sudo apt install curl ca-certificates openssl
   curl -fLO https://github.com/go-vikunja/vikunja/releases/download/v2.8.0/vikunja-v2.8.0-x86_64.deb
   printf '%s\n' 'f00abfe8f88b3b606b1d61eb8afaeb6b28d47a26dddba138a2b1daf31eaa146f  vikunja-v2.8.0-x86_64.deb' | sha256sum -c
   sudo apt install ./vikunja-v2.8.0-x86_64.deb
   ```

   Для arm64 берите файл `vikunja-v2.8.0-aarch64.deb`. [Файлы и контрольные суммы Vikunja 2.8.0](https://github.com/go-vikunja/vikunja/releases/expanded_assets/v2.8.0) · [Нативная установка Vikunja](https://vikunja.io/docs/installing/)

2. Откройте `sudoedit /etc/vikunja/config.yml` и добавьте параметры в существующие разделы файла. Сохраните уникальный `secret`, если его уже сгенерировал установщик. Иначе используйте `openssl rand -hex 32`.

   ```yaml
   service:
     interface: "127.0.0.1:3458"
     publicurl: "http://127.0.0.1:3458/"
     rootpath: /var/lib/vikunja
     secret: "PASTE_GENERATED_SECRET"
     enableregistration: false
     enablelinksharing: false
   database:
     type: sqlite
     path: /var/lib/vikunja/vikunja.db
   ```

   [Параметры конфигурации Vikunja](https://vikunja.io/docs/config-options/)

3. Настройте отдельного пользователя службы и каталог данных.

   ```sh
   id -u vikunja >/dev/null 2>&1 || sudo useradd --system --user-group \
     --home-dir /var/lib/vikunja --shell /usr/sbin/nologin vikunja
   sudo install -d -m 0750 -o vikunja -g vikunja /var/lib/vikunja
   sudo chown root:vikunja /etc/vikunja/config.yml
   sudo chmod 640 /etc/vikunja/config.yml
   sudo systemctl edit vikunja
   ```

   Добавьте в открывшийся systemd drop-in следующие параметры.

   ```ini
   [Service]
   User=vikunja
   Group=vikunja
   WorkingDirectory=/var/lib/vikunja
   ```

4. Запустите службу и создайте те же три учётные записи. При наличии уже запущенной службы `restart` применяет настройки.

   ```sh
   sudo systemctl daemon-reload
   sudo systemctl enable vikunja
   sudo systemctl restart vikunja
   systemctl is-active vikunja
   sudo -u vikunja /usr/local/bin/vikunja user create --username pilot-owner --email owner@example.test
   sudo -u vikunja /usr/local/bin/vikunja user create --username pilot-employee --email employee@example.test
   sudo -u vikunja /usr/local/bin/vikunja user create --username pilot-manager --email manager@example.test
   curl -fsS http://127.0.0.1:3458/api/v1/info
   ```

   Vikunja не поставляется с учётными данными по умолчанию. Для управления доступом к пилотному проекту достаточно его владельца. [CLI Vikunja](https://vikunja.io/docs/cli/#user-create) · [Пользователь службы](https://vikunja.io/docs/systemd-hardening/)

### BookStack

1. Установите зависимости и запустите MariaDB. Apache будет обслуживать `public` через PHP 8.3 FPM. Установочный скрипт BookStack для Ubuntu следует ветке `release`. Команда Git ниже выбирает тег `v26.09.3`.

   ```sh
   sudo apt update
   sudo apt install git unzip curl composer mariadb-server apache2 \
     php8.3-cli php8.3-fpm php8.3-curl php8.3-gd php8.3-mbstring \
     php8.3-mysql php8.3-xml php8.3-zip
   sudo systemctl enable --now mariadb php8.3-fpm apache2
   sudo install -d -m 0755 -o "$(id -un)" -g www-data /var/www/bookstack
   git clone --branch v26.09.3 --single-branch \
     https://github.com/BookStackApp/BookStack.git /var/www/bookstack
   cd /var/www/bookstack
   composer install --no-dev --no-interaction
   ```

   [Ручная установка BookStack](https://www.bookstackapp.com/docs/admin/installation/#manual-installation) · [Исходники v26.09.3](https://github.com/BookStackApp/BookStack/releases/tag/v26.09.3)

2. Сгенерируйте пароль отдельной БД через `openssl rand -hex 32`. Откройте `sudo env MYSQL_HISTFILE=/dev/null mariadb` и подставьте пароль в SQL. Выдайте приложению права только на его базу.

   ```sql
   CREATE DATABASE bookstack CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
   CREATE USER 'bookstack'@'localhost' IDENTIFIED BY 'PASTE_GENERATED_DB_PASSWORD';
   GRANT ALL PRIVILEGES ON bookstack.* TO 'bookstack'@'localhost';
   EXIT
   ```

3. Для новой установки в `/var/www/bookstack` скопируйте `.env.example` и задайте значения через редактор, например `nano .env`. Для `DB_PASSWORD` подставьте пароль из предыдущего шага.

   ```sh
   install -m 0600 .env.example .env
   ```

   ```dotenv
   APP_URL=http://127.0.0.1:6877
   DB_HOST=localhost
   DB_PORT=3306
   DB_DATABASE=bookstack
   DB_USERNAME=bookstack
   DB_PASSWORD=PASTE_GENERATED_DB_PASSWORD
   ```

   ```sh
   php artisan key:generate --force
   sudo chgrp www-data .env
   chmod 640 .env
   sudo mkdir -p public/uploads
   sudo chown -R www-data:www-data storage bootstrap/cache public/uploads
   sudo -u www-data php artisan migrate --force
   ```

   Сохраните сгенерированный APP_KEY для этой установки. При настройке существующего экземпляра используйте его текущий ключ.

   [Права файлов BookStack](https://www.bookstackapp.com/docs/admin/filesystem-permissions/)

4. Добавьте `Listen 127.0.0.1:6877` в `/etc/apache2/ports.conf`. Создайте `/etc/apache2/sites-available/bookstack.conf` с настройками ниже.

   ```apacheconf
   <VirtualHost 127.0.0.1:6877>
       ServerName 127.0.0.1
       DocumentRoot /var/www/bookstack/public
       <Directory /var/www/bookstack/public>
           AllowOverride All
           CGIPassAuth On
           Require local
       </Directory>
   </VirtualHost>
   ```

   ```sh
   sudo a2enmod rewrite proxy_fcgi setenvif
   sudo a2enconf php8.3-fpm
   sudo a2ensite bookstack
   sudo apache2ctl configtest
   sudo systemctl reload apache2
   curl -fsS -o /dev/null http://127.0.0.1:6877/login
   ```

   Откройте BookStack, войдите как `admin@admin.com` с паролем `password`, сразу смените оба значения и проверьте настройки публичного доступа и регистрации. Продолжите общей настройкой профилей. [Установка BookStack и конфигурация веб-сервера](https://www.bookstackapp.com/docs/admin/installation/#webserver-configuration) · [Передача Authorization в Apache](https://httpd.apache.org/docs/2.4/mod/core.html#cgipassauth)

## Два профиля и права

Создайте один пилотный проект Vikunja и одну пилотную книгу BookStack. Для проверки границы создайте ещё одну задачу в отдельном проекте и ещё одну страницу в отдельной книге, доступных владельцу. Проверьте каждый профиль по разрешённому и контрольному объектам, используя заведомо существующие ID. Роль руководителя — чтение в обоих сервисах.

| Сервис | Сотрудник | Руководитель |
| --- | --- | --- |
| Vikunja | Поделитесь только пилотным проектом с правом **Read & Write**. В **Settings → MCP** создайте токен с **Access MCP** и правами на чтение проекта, задач и комментариев и добавление комментария. | Поделитесь только пилотным проектом с правом **Read**. Создайте отдельный MCP-токен с правами чтения проекта, задач и комментариев. |
| BookStack | Создайте отдельного пользователя и роль с **Access system API**. На пилотной книге дайте **View**. Если сотрудник будет создавать и обновлять страницы через MCP, дайте **Create** на нужном контенте и добавьте **Update**, если сотруднику нужно редактировать страницы, затем включите `BOOKSTACK_ENABLE_WRITE=true` только для этого профиля. | Создайте отдельного пользователя и роль с **Access system API**. Дайте **View** на пилотной книге и установите `BOOKSTACK_ENABLE_WRITE=false`. |

- В Vikunja можно начать с пресета **Read only**, а для сотрудника добавить **Tasks Comments → Create**. У обоих токенов должен быть доступ к MCP. Проектные роли ограничивают данные даже при наличии разрешений токена. Создавайте токены после входа под соответствующим пользователем, задавайте срок действия и отзывайте их в **Settings → MCP**. [Токены Vikunja MCP](https://vikunja.io/help/mcp/) · [Уровни доступа к проектам](https://vikunja.io/help/sharing-and-teams/)

Если сотрудник будет переносить карточки, дополнительно включите в его токене **Projects → Views Buckets Tasks Update** (`projects.views_buckets_tasks_update`). Для проверки доступности колонки перед записью включите **Projects → Views Buckets** (`projects.views_buckets`). Для поиска досок через MCP добавьте **Projects Views → Read All** (`projects_views.read_all`). Права переноса не нужны руководителю.

- В открытой доске Vikunja URL вида `/projects/<project_id>/<view_id>` содержит `view_id`. Через MCP его можно найти действием `project_views_list` с аргументом `{project: <ID>}`. Для доступа к действию сначала вызовите `find_action`, затем `do_action`.
- Для ID колонки используйте результат действия `buckets_list` с аргументами `{project: <ID>, view: <ID>}`. Сопоставьте `title` с нужной колонкой, затем возьмите её `id`. При одинаковых названиях уточните назначение. Вызов `find_action` с `{action: "task_bucket_update"}` должен вернуть одноимённое действие у сотрудника и пустой список у руководителя.

- В BookStack создайте две отдельные роли в **Settings → Roles** и два аккаунта в **Settings → Users**. В установке без почты задайте каждому пароль вручную и отключите отправку приглашения. Назначьте каждому только его пилотную роль. Выдавайте права на пилотной книге через **Permissions** и проверьте наследование на страницах. Убедитесь, что другие роли пользователя не расширяют доступ. Войдите отдельно под каждым пользователем и в профиле откройте **API Tokens**. Сохраните его **Token ID** и **Token Secret**. Для `get_page` с `format: "html"` разрешение **Export Content** не нужно. [Роли и права BookStack](https://www.bookstackapp.com/docs/user/roles-and-permissions/) · [REST API BookStack](https://www.bookstackapp.com/docs/admin/hacking-bookstack/#bookstack-api) · [Форматы чтения MCP-адаптера](https://github.com/ttpears/bookstack-mcp/blob/main/docs/TOOLS.md#read-a-large-page)

## Подключение MCP-клиента

Установите Node.js 24 LTS для BookStack MCP на компьютере с MCP-клиентом. Node.js 22 LTS также подходит. Проверьте `node --version` и `npm --version` в среде запуска клиента. Чтобы установить адаптер и его зависимости из lock-файла, выполните `npm ci --ignore-scripts` из каталога `lean-mcp`. [Загрузки Node.js](https://nodejs.org/en/download) · [Требования bookstack-mcp](https://github.com/ttpears/bookstack-mcp#2-choose-an-installation)

Задайте переменные отдельно для каждого профиля в приватных настройках запуска клиента. При хранении в каталоге `lean-mcp` используйте игнорируемые файлы `.env.employee` и `.env.manager`. Передавайте в процесс каждого клиента только его собственные токены. При использовании `node --env-file` запускайте его из среды без оставшихся переменных другого профиля. На Linux и macOS задайте этим файлам `chmod 600`. Ниже пример переменных профиля руководителя.

```dotenv
VIKUNJA_URL=http://127.0.0.1:3458
VIKUNJA_TOKEN=PASTE_MANAGER_VIKUNJA_TOKEN
BOOKSTACK_BASE_URL=http://127.0.0.1:6877
BOOKSTACK_TOKEN_ID=PASTE_MANAGER_BOOKSTACK_TOKEN_ID
BOOKSTACK_TOKEN_SECRET=PASTE_MANAGER_BOOKSTACK_TOKEN_SECRET
BOOKSTACK_ENABLE_WRITE=false
FLOWCI_PROJECT_ID=12
FLOWCI_BOOK_ID=5
```

Замените числа 12 и 5 на ID пилотного проекта и книги в обоих профилях. Номер проекта виден в URL проекта, номер книги можно получить через инструмент BookStack MCP `get_books`. Для сотрудника подставьте его токены. Используйте `BOOKSTACK_ENABLE_WRITE=false` для чтения справочника или `true`, если настраивали редакторские права в пилотной книге и сценарий требует записи. Эти переменные предназначены для запуска клиента и адаптера. Они не заменяют серверный `.env` для Compose.

| MCP-сервер | Настройка клиента |
| --- | --- |
| Vikunja | **Streamable HTTP**. URL `http://127.0.0.1:3458/api/v2/mcp` (добавьте `/api/v2/mcp` к `VIKUNJA_URL`). Передайте `VIKUNJA_TOKEN` через поле bearer token или заголовок `Authorization: Bearer …`. |
| BookStack | **Stdio**. Команда `node`, единственный аргумент — абсолютный путь к `lean-mcp/node_modules/bookstack-mcp/dist/index.js` после `npm ci --ignore-scripts`. В отдельном MCP-клиенте также можно использовать `npx -y bookstack-mcp@5.7.3` (`npx.cmd` на Windows). Передайте четыре `BOOKSTACK_*` переменные в окружение дочернего процесса. `BOOKSTACK_BASE_URL` указывается без `/api`. |

Для включённой в Lean MCP проверки запустите из каталога `lean-mcp` две команды.

```sh
node --env-file=.env.employee scripts/flowci-mcp.mjs check
node --env-file=.env.manager scripts/flowci-mcp.mjs check
```

Для синхронизации добавьте в `.env.employee` числовой `FLOWCI_PROJECT_ID` пилотного проекта. Для включённой записи BookStack требуется также числовой `FLOWCI_BOOK_ID` пилотной книги. Перед запуском скопируйте `examples/session.json` в `session.local.json` и подставьте ID пилотной задачи и разрешённые сведения. Git игнорирует файлы `*.local.json` в каталоге `lean-mcp`.

```sh
node --env-file=.env.employee scripts/flowci-mcp.mjs sync session.local.json
```

Если вы подключаете собственный MCP-клиент, загрузите нужный профиль согласно его настройкам. Если клиент спрашивает разрешения на инструменты, разрешите чтение руководителю и операции, описанные для сотрудника, в соответствующем профиле. Сам BookStack MCP читает окружение процесса. Запуск команды в терминале без MCP-клиента ожидает сообщения на stdin. Vikunja обслуживает свой MCP через тот же локальный порт, что и её веб-интерфейс. [Подключение Vikunja MCP](https://vikunja.io/help/mcp/#connect-your-ai-client) · [Конфигурация адаптера BookStack](https://github.com/ttpears/bookstack-mcp/blob/main/docs/CONFIGURATION.md)

Проверьте доступность инструментов через `tools/list`. Прочитайте известную пилотную задачу через Vikunja `tasks_read` и страницу через BookStack `get_page` с её числовым `id` и `format: "html"`. На разрешённой странице проверьте текст заранее внесённого маркера. На контрольных объектах проверьте отказ штатных API и отсутствие закрытого текста. У профиля руководителя инструменты записи BookStack должны отсутствовать, а токен Vikunja и проектная роль должны выдавать только чтение. [MCP Vikunja 2.8.0](https://github.com/go-vikunja/vikunja/blob/6e788bf87cebe50e2b8d034b213fcf94ae5449ee/pkg/modules/mcp/mcp.go) · [Реализация `get_page` в bookstack-mcp 5.7.3](https://github.com/ttpears/bookstack-mcp/blob/52c18d75bdf2d8b18b64de9e062505adaa8e888f/src/index.ts#L310-L331)
