---
name: FlowCI
description: Светлая рабочая область для задач и базы знаний с графитовой навигацией.
colors:
  primary: "#00a676"
  primary-hover: "#38bf99"
  teal: "#007f6b"
  deep-green: "#005242"
  mint: "#88dcc1"
  gold: "#c8a14a"
  paper: "#f6f7f6"
  surface: "#ffffff"
  ink: "#151a1b"
  muted: "#50615a"
  line: "#d5ded9"
  field-stroke: "#718b7f"
  rail: "#0e1113"
  rail-muted: "#bac8c4"
  rail-line: "#394643"
  rail-hover: "#151c1c"
  rail-current: "#1c2925"
  secondary-hover: "#e0ebe5"
  row-hover: "#e7eee9"
  todo-ink: "#3a5146"
  todo-bg: "#e5ede4"
  doing-ink: "#204a61"
  doing-bg: "#dfeaf1"
  blocked-ink: "#762f23"
  blocked-bg: "#f4e3db"
  done-ink: "#24523b"
  done-bg: "#dbead8"
  error-ink: "#8c2222"
  error-bg: "#f5e0dd"
typography:
  body:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.55
  page-title:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "2.45rem"
    fontWeight: 700
    lineHeight: 1.15
    letterSpacing: "-.035em"
  section-title:
    fontSize: "1.15rem"
    fontWeight: 680
    lineHeight: 1.15
  label:
    fontSize: ".91rem"
    fontWeight: 650
  button:
    fontSize: ".94rem"
    fontWeight: 700
  nav-label:
    fontSize: ".99rem"
    fontWeight: 650
  status:
    fontSize: ".8rem"
    fontWeight: 650
  task-meta:
    fontSize: ".84rem"
    fontWeight: 550
    fontFeature: '"tnum"'
rounded:
  control-radius: "6px"
  panel-radius: "12px"
  status-radius: "1rem"
spacing:
  label-gap: ".35rem"
  action-gap: ".65rem"
  search-gap: ".75rem"
  edit-grid-gap: ".85rem"
  row-gap: "1rem"
  edit-form-gap: "1.15rem"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.rail}"
    typography: "{typography.button}"
    rounded: "{rounded.control-radius}"
    padding: ".6rem .95rem"
  button-primary-hover:
    backgroundColor: "{colors.primary-hover}"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.deep-green}"
    typography: "{typography.button}"
    rounded: "{rounded.control-radius}"
    padding: ".6rem .95rem"
  button-secondary-hover:
    backgroundColor: "{colors.secondary-hover}"
  field:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control-radius}"
    padding: ".5rem .7rem"
    width: "100%"
  nav-current:
    backgroundColor: "{colors.rail-current}"
    textColor: "{colors.paper}"
    typography: "{typography.nav-label}"
    rounded: "{rounded.control-radius}"
    padding: ".7rem .8rem"
  task-row:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.deep-green}"
    padding: ".75rem 1rem"
  status-todo:
    backgroundColor: "{colors.todo-bg}"
    textColor: "{colors.todo-ink}"
    typography: "{typography.status}"
    rounded: "{rounded.status-radius}"
    padding: ".18rem .6rem"
  status-doing:
    backgroundColor: "{colors.doing-bg}"
    textColor: "{colors.doing-ink}"
    typography: "{typography.status}"
    rounded: "{rounded.status-radius}"
    padding: ".18rem .6rem"
  status-blocked:
    backgroundColor: "{colors.blocked-bg}"
    textColor: "{colors.blocked-ink}"
    typography: "{typography.status}"
    rounded: "{rounded.status-radius}"
    padding: ".18rem .6rem"
  status-done:
    backgroundColor: "{colors.done-bg}"
    textColor: "{colors.done-ink}"
    typography: "{typography.status}"
    rounded: "{rounded.status-radius}"
    padding: ".18rem .6rem"
  empty-state:
    backgroundColor: "{colors.row-hover}"
    textColor: "{colors.muted}"
    rounded: "{rounded.panel-radius}"
    padding: "{spacing.row-gap}"
  notice-success:
    backgroundColor: "{colors.done-bg}"
    textColor: "{colors.done-ink}"
    rounded: "{rounded.control-radius}"
    padding: ".7rem .9rem"
  notice-error:
    backgroundColor: "{colors.error-bg}"
    textColor: "{colors.error-ink}"
    rounded: "{rounded.control-radius}"
    padding: ".7rem .9rem"
---

# Design System: FlowCI

## Overview

**Creative North Star: "Рабочая область FlowCI"**

Графитовая навигация обрамляет светлую рабочую область. Названия задач, сроки и результаты поиска выровнены по общим направляющим. Тонкие горизонтальные линии делят списки на строки, а изумрудный выделяет основное действие.

Палитра, сетка и линии опираются на продуктовый слой брендбука ChatCI 2.0. «Грани ИИ» задают характер светлых форм и перехода от графита к бумаге. «Идея на миллион» задаёт ритм навигации и списков материалов, а также подход к локальной загрузке Manrope.

**Key Characteristics:**

- Светлая рабочая область и графитовая навигация.
- Горизонтальные разделители в списках.
- Нативные поля и текстовые подписи состояний.

## Colors

- **Акцент.** `primary` — основная кнопка с графитовым текстом, `primary-hover` — её наведение и нажатие. `deep-green` — текст ссылок и вторичных действий, `teal` — фокус на светлом фоне и наведение на ссылки. `mint` выделяет «CI» в названии, источник активного раздела и выделение текста. `gold` служит контуром фокуса в тёмной навигации.
- **Нейтральные.** `paper` — фон рабочей области, `surface` — списки и поля, `ink` — основной текст, `muted` — метаданные. `line` разделяет строки, `field-stroke` очерчивает поля и вторичные кнопки. `rail`, `rail-muted` и `rail-line` выполняют те же задачи в графитовой навигации.
- **Состояния.** Пары `todo-*`, `doing-*`, `blocked-*` и `done-*` окрашивают текст и фон меток. `done-*` также используется для подтверждения записи, `error-*` — для ошибки операции. В каждом случае выводите название состояния или результат словами.

## Typography

Manrope загружается локально отдельными вариативными файлами для кириллицы и латиницы (400–700). Резервный стек — `system-ui, sans-serif`. Используйте `page-title` для заголовка страницы, `section-title` для подраздела, `body` для содержимого, `label` для подписей полей. Идентификаторы и даты используют `task-meta` с табличными цифрами. Текст страниц базы знаний ограничен 71 знаком по ширине (`71ch`) и сохраняет переносы из источника.

## Layout

Левая навигация и правая рабочая область растягиваются на всю высоту документа, минимум на один экран. Внутри навигации закреплено меню с отдельной прокруткой. При ширине более 77rem навигация занимает 14.5rem, ниже — 12.5rem. Рабочий лист ограничен 82rem, чтобы в списке помещались шесть колонок. Форма редактирования ограничена 44rem.

При ширине до 65rem данные задачи переносятся под заголовок, доска занимает две колонки. До 48rem навигация сворачивается в верхнюю полосу, содержимое занимает остаток экрана. До 35rem метаданные размещаются в два столбца, доска и поля карточки — в один.

Для промежутков используйте шаги 4, 8, 12, 16 и 24 пикселя. Узкие группы полей и метаданные перестраиваются по ширине рабочего листа.

## Elevation & Depth

Поверхности плоские. Графит задаёт границу навигации, белый выделяет списки и поля на молочном фоне. Строки разделяет линия в `1px`, а наведение проявляется сменой фона. Клавиатурный фокус обозначается контуром `3px` с отступом `3px`.

## Shapes

`control-radius` применяется к кнопкам, полям, пунктам навигации и уведомлениям. `panel-radius` оставляйте для блока пустого состояния. `status-radius` образует короткую округлую метку статуса. Списки сохраняют прямые края.

## Components

- **Действия.** `button-primary` ведёт к основному действию. `button-secondary` служит для дополнительных операций, в том числе явного завершения задачи из формы. Кнопки сохраняют высоту от `2.75rem`.
- **Поля.** `field` сохраняет нативное управление типами поиска, выбора и даты. Видимая подпись остаётся над полем. Высота поля начинается с `2.75rem`, значения набираются размером `1rem`.
- **Навигация.** Пункты называют разделы. После основных разделов показывайте быстрые ссылки на проекты. Профиль закреплён внизу меню. Текущий раздел обозначается фоном `rail-current`, рамкой и атрибутом `aria-current="page"`.
- **Списки и обратная связь.** Название задачи ведёт к карточке, название материала — к странице. Статус и срок читаются отдельно. Пустое состояние подсказывает следующий шаг. Сообщение об ошибке или сохранении располагается рядом с формой.
- **Список и доска.** По умолчанию видны задача, статус, ответственный и срок. Колонки приоритета и времени открываются вместе. Браузер запоминает выбор. Переключатель списка и доски сохраняет фильтры. Вложенность раскрывается кнопкой в списке. Доска группирует задачи по статусам, перемещение между открытыми статусами доступно перетаскиванием или командой «Переместить». Фокус с клавиатуры видим в обоих режимах. У просроченного срока есть текстовая подпись.
- **Отчёты и импорт.** Полосы сравнения сопровождаются числовыми значениями времени и переходом к деталям. В журнале оставляйте на виду первую строку результата, детали раскрывайте по запросу. Перед загрузкой показывайте состав файла, количество повторов и сумму новых минут.
- **Агенты ИИ.** Основное действие скачивает персональный ZIP. Папку выбирают в системном окне после распаковки архива. До записи показывайте список файлов, после установки — следующий шаг для запуска редактора. Для ноутбука вне сети доступен автономный установщик.
- **Движение.** Поддерживающие браузеры перемещают видимые строки между представлениями за 460 мс. При первом открытии строки появляются с интервалом 48 мс, полосы отчёта вырастают за 680 мс. По решению команды движение карточек, раскрытие и смена прозрачности сохраняют ту же длительность при обеих системных настройках движения.
- **CLI и Telegram.** Используйте общие названия действий и статусов, короткий текстовый результат и явное подтверждение завершения. В CLI сохраняйте формат `--json`. В Telegram используйте кнопки подтверждения и отмены, а при сбое распознавания предложите повторить голосовое сообщение или написать поручение.

## Do's and Don'ts

### Do

- Выравнивайте строки по общим колонкам и оставляйте разделители видимыми.
- Проверяйте, что задача, статус, срок и результат читаются без цветовых подсказок.
- Сохраняйте видимый фокус и подписи полей при узкой раскладке.

### Don't

- Исключайте логотипы мероприятий, афишную графику и декоративную нумерацию из рабочих экранов.
- Избегайте градиентов, теней и сплошных цветных заливок в списках.
