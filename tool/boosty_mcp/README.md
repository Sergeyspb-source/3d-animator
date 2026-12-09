# Boosty MCP — свой сервер для блога boosty.to/neuropoligon

Небольшой MCP-сервер, через который Claude Code ведёт **только ваш** блог на Boosty: читает блог и посты,
готовит черновик поста с видео и картинками, публикует его после вашего «да», меняет обложку, аватар и «Об авторе».
Готовые серверы (например krasnovmv/boosty-mcp) умеют больше — удалять посты, писать сообщения, смотреть доходы
и подписчиков. Здесь этого нет нарочно.

## Что умеет и чего нет

| Инструмент | Что делает | Публично? |
|---|---|---|
| `boosty_status` | настройки, где лежит токен и до какого времени он действует (сам токен не показывает) | нет |
| `boosty_blog_info` | название, «Об авторе», число постов и подписчиков, пометка ИИ, соцсети | нет |
| `boosty_list_posts` | последние посты: заголовок, ссылка, время, доступ, теги | нет |
| `boosty_list_levels` | уровни подписки: название, цена, описание | нет |
| `boosty_get_draft` | черновик из редактора Boosty | нет |
| `boosty_save_draft` | **черновик** поста: заголовок, текст, теги, видео, картинки, доступ, пометка «ИИ-контент» | нет, черновик виден только вам |
| `boosty_publish_draft` | публикует черновик сразу или по времени | **да**: без `confirm_title` только предпросмотр |
| `boosty_update_profile` | название блога и «Об авторе» | **да**: без `confirm=true` только «было → станет» |
| `boosty_set_cover`, `boosty_set_avatar` | новая обложка или аватар | **да**: без `confirm=true` ничего не грузит |

Нет совсем: удаления, денег и выплат, сообщений, комментариев, списка подписчиков, чужих блогов
(имя блога задано в настройках, у инструментов нет параметра «блог»).

Правила, зашитые в код:

- новый пост по умолчанию **открыт для всех** (уровень пустой, цена 0). Сам Boosty по умолчанию ставит
  «Только разовая оплата 100 ₽» — здесь платный доступ только если явно указать `level` или `price`;
- черновик у блога в Boosty **один**. Если в редакторе уже что-то лежит, сервер его не затрёт без `overwrite=true`;
- публикация требует `confirm_title`, равный заголовку черновика слово в слово. Первый вызов без него
  показывает, что увидят читатели;
- файлы грузятся только из `D:\My projects\SF3D\work` (меняется переменной `BOOSTY_MEDIA_ROOTS`), только
  png/jpg/webp/gif и mp4/mov/m4v/webm/mkv, и содержимое файла проверяется по первым байтам — переименованный
  файл с ключом под видом картинки не уйдёт.

## Установка

Окружение уже создано: `D:\conda\envs\boosty-mcp` (Python 3.14, зависимости закреплены по версиям и хешам).
Пересоздать при необходимости (PowerShell):

```powershell
$env:UV_CACHE_DIR = "D:\conda\uv-cache"
uv venv D:\conda\envs\boosty-mcp --python 3.14
uv pip install --python D:\conda\envs\boosty-mcp\Scripts\python.exe --require-hashes -r "D:\My projects\SF3D\tool\boosty_mcp\requirements.txt"
```

Обновить зависимости: поправить `requirements.in`, затем
`uv pip compile requirements.in --generate-hashes -o requirements.txt` и прогнать тесты.

## Токен

Boosty не даёт ключей для API, поэтому сервер работает от вашего входа в браузере (кука `auth` с
`accessToken`/`refreshToken` и кука `_clientId`). Токен хранится в файле
`C:\Users\<вы>\.boosty-mcp\auth.json` (другой путь — переменная `BOOSTY_AUTH_FILE`), вне любого репозитория.
Сервер нигде его не печатает: в ответах, ошибках и логах он заменяется на `[скрыто]`.

Как положить токен:

1. Откройте boosty.to **в отдельном окне инкогнито** (или отдельном профиле браузера) и войдите.
   Почему отдельно: Boosty при каждом обновлении токена выдаёт новый, а старый перестаёт работать.
   Если та же сессия будет и в обычном браузере, браузер и сервер начнут «отбирать» токен друг у друга.
2. В этом окне: F12 → вкладка Console → введите `copy(document.cookie)` и Enter. Chrome может попросить
   сначала напечатать `allow pasting` — это его защита, она про вставку, а не про `copy`.
3. Закройте окно инкогнито **не выходя из аккаунта** («Выйти» убивает токен).
4. В PowerShell:

   ```powershell
   & D:\conda\envs\boosty-mcp\Scripts\python.exe -I "D:\My projects\SF3D\tool\boosty_mcp\run.py" import-token
   ```

   Вставьте (Ctrl+V) и нажмите Enter. Ввод скрыт. Из строки берутся только `auth` и `_clientId`,
   остальные куки отбрасываются.
5. Проверка (ничего не меняет в блоге):

   ```powershell
   & D:\conda\envs\boosty-mcp\Scripts\python.exe -I "D:\My projects\SF3D\tool\boosty_mcp\run.py" check
   ```

   Должно быть `"is_owner": true`. Дальше сервер обновляет токен сам. Если когда-нибудь будет
   «Boosty не принял токен» — повторите шаги 1–4.

Токен не вставляйте в чат с Claude: только в окно `import-token`.

## Подключение к Claude Code

```powershell
claude mcp add boosty --scope user -- D:\conda\envs\boosty-mcp\Scripts\python.exe -I "D:\My projects\SF3D\tool\boosty_mcp\run.py" serve
```

Загрузка большого видео (200+ МБ) идёт минуты. Если Claude Code обрывает инструмент по времени,
задайте перед запуском `claude` переменную `MCP_TOOL_TIMEOUT` (мс), например `1800000`.

Порядок работы с Claude — в навыке `boosty`: «новый ролик → пост на Boosty». Исходник навыка лежит здесь,
в `skill\boosty\SKILL.md`; чтобы Claude Code его видел, скопируйте папку к своим навыкам:

```powershell
Copy-Item -Recurse -Force "D:\My projects\SF3D\tool\boosty_mcp\skill\boosty" "$env:USERPROFILE\.claude\skills\"
```

## Пробный режим (без сети)

`--dry-run` или переменная `BOOSTY_DRY_RUN=1`: вместо Boosty — фейк в памяти, токен не нужен, в сеть не уходит
ни байта, каждый ответ начинается с «[ПРОБНЫЙ РЕЖИМ…]». Так можно отрепетировать пост целиком.

```powershell
& D:\conda\envs\boosty-mcp\Scripts\python.exe -I "D:\My projects\SF3D\tool\boosty_mcp\run.py" check --dry-run
& D:\conda\envs\boosty-mcp\Scripts\python.exe -I "D:\My projects\SF3D\tool\boosty_mcp\tests\test_boosty_mcp.py"
```

Тесты (18 шт.) проверяют: формат блоков, разбор кук, маскировку токена, список разрешённых хостов, что пост по
умолчанию бесплатный, защиту чужого черновика, загрузку видео частями с докачкой, проверку файлов, что без
подтверждения ничего не публикуется, обновление токена по 401 и что набор инструментов ровно такой, как в таблице.

## Настройки (переменные окружения)

| Переменная | По умолчанию | Что |
|---|---|---|
| `BOOSTY_BLOG` | `neuropoligon` | единственный блог, с которым работает сервер |
| `BOOSTY_AUTH_FILE` | `%USERPROFILE%\.boosty-mcp\auth.json` | файл с токеном |
| `BOOSTY_MEDIA_ROOTS` | `D:\My projects\SF3D\work` | папки, откуда можно грузить файлы, через `;` (пусто — откуда угодно) |
| `BOOSTY_VIDEO_UPLOAD_HOSTS` | `okcdn.ru,mycdn.me,ok.ru` | домены видеохостинга, куда Boosty отправляет видео |
| `BOOSTY_DRY_RUN` | — | `1` — пробный режим |
| `BOOSTY_LOG_LEVEL` | `WARNING` | журнал в stderr (тоже с маскировкой) |

## Как это устроено

Запросы те же, что шлёт веб-приложение Boosty (`X-App: web`, `X-Locale: ru_RU`, `X-Currency: RUB`, `Authorization: Bearer …`):

- чтение: `GET api.boosty.to/v1/blog/<блог>`, `…/post/?limit=`, `…/subscription_level/?show_free_level=true`, `…/post_draft`;
- черновик: `PUT …/post_draft` (поля формы `title`, `data`, `teaser_data`, `subscription_level_id`, `price`, `tags`,
  `has_ai_content`, `deny_comments`, …); публикация: `POST …/post_draft/publish/` (`publish_time` для отложенной);
- картинки, обложка, аватар: `POST upload.boosty.to/<image|cover|avatar>` → `fileId`, части по 5 МБ на
  `upload.boosty.to/upload/<fileId>` с `X-PartNumber`, затем `…/complete`;
- видео: `GET api.boosty.to/v1/media_data/video/upload_url?file_name=` выдаёт адрес на видеохостинге (OK),
  туда части по 10 МБ с `Content-Range` (**без** токена Boosty), затем `POST …/media_data/video/<id>/finish`;
  в пост идёт блок `ok_video`;
- профиль: `PUT api.boosty.to/v1/blog/<блог>` (`title`, `data`);
- токен: `POST api.boosty.to/oauth/token/` (`grant_type=refresh_token`), новый токен сразу пишется в файл.

Откуда известны форматы: ручная работа с блогом 08.12.2026 (обложка, аватар, профиль), публичный JS-бандл
boosty.to (поля черновика, `has_ai_content`, загрузка видео), проект k0te1ch/PodBoxBot (проверенный по живому
трафику порядок «черновик → публикация» и загрузка на upload.boosty.to). Чужой код только читался, не ставился.

Сетевые правила: только `https://api.boosty.to` и `https://upload.boosty.to` (с токеном) и адрес загрузки
видео на доменах из `BOOSTY_VIDEO_UPLOAD_HOSTS` (без токена); редиректы не выполняются; у каждого запроса
таймаут; никаких команд оболочки.

## Ещё не проверено на живом блоге

На 08.12.2026 сервер работал только в пробном режиме. Первый настоящий прогон — черновик (он не публичный):
посмотрите его в редакторе Boosty. Особенно проверить:

- видео: блок `ok_video` собран по коду редактора, а не по записанному трафику;
- теги: отправляются строкой через запятую — проверьте, что в черновике они отдельные;
- обложку видео (превью) сервер пока не ставит — её, как и раньше, выбирать в редакторе.
