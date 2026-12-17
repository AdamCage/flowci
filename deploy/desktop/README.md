# Установщики FlowCI 0.6.0

Сборка выполняется на Mac с Xcode Command Line Tools, Python 3.12, Pillow, Go и rsrc 0.10.2. На целевом сервере нужны только готовые файлы из пакета обновления. Команда сборки из корня проекта:

```bash
go install github.com/akavel/rsrc@v0.10.2
export PATH="$(go env GOPATH)/bin:$PATH"
python3 deploy/desktop/build.py data/desktop-runtime
python3 deploy/linux/bundle/build.py
```

В каталоге data/desktop-runtime должны лежать два архива из [python-build-standalone 20261215](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215). Скачайте CPython 3.12.16 для aarch64 и x86_64 с суффиксом apple-darwin-install_only_stripped.tar.gz и дайте им имена mac-arm64.tgz и mac-x86_64.tgz. Сборщик сверяет SHA-256. Для Windows используйте embeddable Python x64 из data/flowci-windows-python.zip, который проверяет сборщик Linux. Для сборки серверного комплекта сохраните кеш зависимостей 0.5.0 в data/linux-build.

В data/desktop будут созданы шаблон образа macOS и графический загрузчик Windows x64. После изменения клиента, стиля, навыка или мастера повторите сборку перед упаковкой Linux. На сервере установка выдаётся через «Агенты ИИ» и персонализируется без запуска сборщиков. В DMG профиль находится рядом с приложением, отдельно от его подписи. Запускать приложение нужно из образа. К EXE добавляется ZIP с клиентом, профилем и Python. Linux сохраняет прежний формат ZIP.

Установщик запускает одноразовый веб-сервер на 127.0.0.1 со случайным адресом на время настройки, максимум на 15 минут. После установки или отмены он завершается. В рабочем режиме мастер проверяет ключ через GET /v1/projects. Приложение Apple подписано локально без нотариального заверения. EXE не подписан сертификатом издателя. Для организаций с обязательной проверкой издателя потребуется отдельная подпись.
