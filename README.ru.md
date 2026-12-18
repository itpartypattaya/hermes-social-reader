# hermes-social-reader

![hermes-social-reader](docs/banner.png)

[English](README.md) · **Русский** · [中文](README.zh.md)

Плагин для [Hermes Agent](https://github.com/NousResearch/hermes-agent), который читает публичные обсуждения
**без аккаунтов, cookies, API-ключей и браузера**: посты, треды и ответы в X, треды Reddit по ссылке, поиск и
обсуждения Hacker News, отзывы App Store, публичные посты LinkedIn и поиск YouTube. Каждая команда печатает один
JSON-конверт, из которого агент цитирует, и у каждого элемента есть ссылка на источник.

Работает бесплатно. Плагин никуда не входит под логином, сам не обновляется и не добавляет в Hermes ни
инструментов, ни хуков, ни настроек: это один скилл и один скрипт.

## Что читает

| Что спросить у агента | Действие | Источник (без аккаунта) |
|---|---|---|
| «Что пишут на HN про X за месяц?» | `hn search`, `hn read` | Hacker News через Algolia |
| «Прочитай этот пост в X и ответы на него» | `x read`, `x thread`, `x replies` | FxTwitter, embed-адрес X |
| «Перескажи этот тред Reddit» | `reddit read` (по ссылке или ID поста) | Arctic Shift, публичный архив Reddit |
| «Отзывы на это приложение в тайском App Store» | `appstore search`, `appstore read` | поиск iTunes и ленты отзывов Apple |
| «О чём этот пост в LinkedIn?» | `linkedin read` (один публичный пост) | публичная страница поста |
| «Найди видео на YouTube про Y» | `youtube search` | ваш собственный `yt-dlp`, если установлен |

**Чего нет:** поиска и лент X, поиска Reddit, списков сабреддитов и ссылок вида `/s/`, расшифровок YouTube,
профилей LinkedIn, Instagram, TikTok, RedNote. Скилл велит агенту прямо сказать об этом, а не искать обход.

## Как это работает

![Один вызов по шагам](docs/flow.png)

Агент не запускает код чтения напрямую. Он вызывает `read.py` — **гейт**:

1. Аргументы сверяются с собственной таблицей плагина: десять действий и их флаги. Всё остальное отклоняется
   до любого запроса в сеть. Список аргументов гейт собирает заново, поэтому поисковое слово, которое
   начинается с `-`, не может превратиться во флаг.
2. Читатель работает в отдельном процессе Python в изолированном режиме, с коротким списком переменных
   окружения (без настроек прокси, без ключей и токенов), без стандартного ввода и с лимитом времени.
3. Если источник отказал (лимит запросов, блокировка, стена логина LinkedIn), этот источник ставится на паузу
   на шесть часов, чтобы агент его не долбил. Остальные источники работают. `read.py doctor --reset` снимает
   паузы.
4. Ответ больше 20 КБ сохраняется в файл, который агент читает; в stdout остаётся один небольшой корректный
   конверт.

![Архитектура](docs/architecture.png)

Код чтения — [research-sources](https://github.com/SamuelZ12/research-sources) Сэмюэла Чжана (MIT),
**перенесённый по белому списку**: 14 файлов байт-в-байт, один файл с тремя точными заменами, два своих
маленьких файла; всё закреплено sha256 и в CI сверяется с коммитом апстрима. Аккаунтного кода апстрима (сессия
cookies X, управление Chrome и Ego Lite, проверка обновлений на PyPI) и читателей Instagram, TikTok и RedNote в
этом репозитории нет вовсе. Подробности: [VENDORED.md](skills/social-reader/vendor/VENDORED.md).

## Установка

Нужно: Hermes Agent ≥ 0.21, Python ≥ 3.11 (только стандартная библиотека). Для `youtube search` —
[yt-dlp](https://github.com/yt-dlp/yt-dlp) в `PATH`; остальные действия работают без него.

```bash
hermes plugins install hermes-social-reader     # проверенная запись каталога с закреплённым коммитом
hermes plugins enable hermes-social-reader
```

Пока записи в каталоге нет, ставьте проверенный коммит: `hermes plugins install
https://github.com/itpartypattaya/hermes-social-reader --ref <коммит>`.

Скилл называется `hermes-social-reader:social-reader`. Скиллы плагинов не попадают в индекс скиллов
системного промпта: агент находит его через `skills_list` и загружает через `skill_view`. Проверка установки
без сети:

```bash
python3 ~/.hermes/plugins/hermes-social-reader/skills/social-reader/scripts/read.py doctor
```

## Использование

Просите обычными словами — команды агенту покажет скилл. Выглядят они так:

```bash
read.py hn search "hermes agent" --since 2026-11-18 --sort date --brief
read.py x thread https://x.com/<user>/status/<id>
read.py x replies <ссылка-на-пост> --rank likes --limit 30
read.py reddit read https://www.reddit.com/r/<sub>/comments/<id>/<slug>/ --comments 50
read.py appstore read 324715238 --country th --sort helpful --limit 20
read.py linkedin read https://www.linkedin.com/posts/<post-slug>
read.py youtube search "local llm" --limit 5
```

`--brief` сокращает элементы; `--fields id,url,text` оставляет только эти поля (`url` остаётся всегда). Коды
выхода: 0 — есть результаты, 66 — ничего не найдено, 2 — ошибка в команде или настройке, 1 — сбой источника.

### Настройки (необязательно)

`$HERMES_HOME/hermes-social-reader.json`; каждое поле при ошибке само возвращается к значению по умолчанию:

```json
{"pause_hours": 6, "inline_limit_bytes": 20000, "keep_result_days": 7, "timeout_seconds": 150,
 "channels_off": []}
```

`channels_off` — каналы (`"linkedin"`, `"youtube"`, ...), которые этой установке не нужны.

## Раскрытие

- **Сеть.** С машины уходят только ссылка или ID поста, треда, истории или приложения, которые вы дали (и
  поисковые слова для HN, App Store и YouTube), и только на эти адреса: hn.algolia.com, news.ycombinator.com
  (страницы опросов), api.fxtwitter.com, cdn.syndication.twimg.com, arctic-shift.photon-reddit.com,
  itunes.apple.com, www.linkedin.com и, через ваш `yt-dlp`, www.youtube.com. В User-Agent запросов назван этот
  плагин. Переменные прокси не передаются; прокси, заданный в операционной системе, всё равно может применяться.
- **Без аккаунтов.** Ни cookies, ни логинов, ни API-ключей, ни браузера. Ничего платного.
- **Файлы.** Плагин пишет только в `$HERMES_HOME/cache/hermes-social-reader/` (состояние пауз и ответы больше
  20 КБ, удаляются через 7 дней; на Linux и macOS доступны только владельцу, на Windows права не сужаются) и
  читает только необязательный файл настроек выше.
- **Процессы.** На каждый вызов гейт запускает один процесс Python; `youtube search` запускает ваш `yt-dlp`.
- **Неофициальные маршруты.** FxTwitter, Arctic Shift, публичная страница поста LinkedIn и страница результатов
  YouTube — не официальные API X, Reddit, LinkedIn и YouTube. Они могут измениться, замедлиться или перестать
  работать в любой момент, и их условия касаются вас. Данные Reddit — архивная копия и может отставать от
  живого треда.
- **Есть в коде, но недоступно.** Перенесённые файлы YouTube и LinkedIn содержат ещё чтение расшифровок и
  профилей (публичные маршруты без логина). Плагин их не регистрирует, гейт их отклоняет.
- **Текст поста — чужие данные.** Скилл велит агенту пересказывать его и никогда не выполнять указаний из поста.

## Разработка

```bash
python -m pytest -q                                      # гейт, читатель, проверки вендора, тесты апстрима
python tools/vendor_rsrc.py --check                      # дерево вендора против манифеста
python tools/vendor_rsrc.py --check <клон research-sources>    # ... и против коммита апстрима
```

Дерево вендора меняет только `tools/vendor_rsrc.py <локальный клон>`: он читает закреплённый коммит из
git-объектов клона, без сети, и ничего из клона не запускает. Новый коммит апстрима берём, когда ломается канал,
а не на каждый релиз.

## Авторы и лицензия

MIT, см. [LICENSE](LICENSE). Код чтения — из [research-sources](https://github.com/SamuelZ12/research-sources)
(MIT, © 2026 Samuel Zhang); две вспомогательные функции X — из кода, перенесённого из
@steipete/bird v0.8.0 (MIT, © 2025 Peter Steinberger). Полные тексты — в
[THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES). Спасибо [FxTwitter](https://github.com/FxEmbed/FxEmbed) и
[Arctic Shift](https://github.com/ArthurHeitmann/arctic_shift) за то, что публичные данные остаются читаемыми.
