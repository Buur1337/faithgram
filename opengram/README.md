# Telegram Desktop, прошитый на приватный сервер Opengram

Форк `telegramdesktop/tdesktop`, база — тег версии **5.16.2** (`d205e3b4a3`,
2025-07-04), это последний коммит со **слоем API 206**. Патч минимальный:
клиент ходит только на свой сервер и доверяет только его RSA-ключу.
Официальный клиент так подключить нельзя — он проверяет отпечаток серверного
ключа, и это единственная причина, по которой нужна пересборка.

## Почему 5.16.2, а не свежий dev

Сборка с текущего `dev` (слой 229) логинится, но падает на экране «Your info»
с `CLIENT_RESPONSE_PARSE_FAILED`: сервер отвечает `auth.authorization`, внутри
которого `user#020b1422` — конструктор слоя 200–216, а клиент слоя 229 ждёт
`user#b1b8cc83` и не может разобрать ответ.

Сервер объявляет `Layers.LayerLatest = 216` (`MyTelegram.Domain.Shared/Layers.cs`),
но реально сериализует смесь: конвертеры есть только для `LatestLayer`, а часть
объектов осталась в форме слоя 206. Сравнение 2193 конструкторов сервера с
`api.tl` разных слоёв клиента:

| слой клиента | совпало |
|---|---|
| 206 | 2151 (98%) — расходятся только звёздные подарки, сохранённая музыка, доходы каналов, темы чатов |
| 216 | 2117 (96%) — расходятся `messages.messages`, `userFull`, `channelFull`, `updateUserTyping`, `messageReplyHeader` |
| 229 | 2028 (92%) |

Поэтому цель — 206: несовпадения приходятся на функции, которых на приватном
сервере всё равно нет. Проверить расклад заново можно скриптами из истории
переписки либо повторив сравнение `TlObject(0x…)` из
`MyTelegram.Schema/LatestLayer` с `Telegram/SourceFiles/mtproto/scheme/api.tl`.

## Что именно изменено

`Telegram/SourceFiles/mtproto/mtproto_dc_options.cpp`
- `kBuiltInDcs` — вместо шести DC Telegram четыре наших эндпоинта:
  DC1 `:20443`, DC2 `:20543` / `:20643` / `:20644`. Каждый прописан дважды —
  сначала как `telegram.smp.lat`, потом как литеральный `178.205.29.208`.
  Хостнейм работает потому, что `TcpSocket::connectToHost` отдаёт строку
  прямо в `QTcpSocket::connectToHost` и не разбирает её через `QHostAddress`,
  а `ApplyOneOption` адрес никак не валидирует. IP оставлен резервом на
  случай проблем с DNS.
- `kBuiltInDcsTest` — те же адреса, чтобы случайное переключение в testmode
  не увело клиента на настоящие серверы Telegram.
- `kBuiltInDcsIPv6` / `kBuiltInDcsIPv6Test` и цикл по ним удалены: сервер
  только на IPv4, а исходный список указывал на реальные DC Telegram.
- `kPublicRSAKeys` и `kTestPublicRSAKeys` — ключ из
  `secrets/mtproto/rsa_public.pem`, отпечаток `-1478379432400853175`
  (`0xeb7bbdbd3080e749`). Формат SPKI (`BEGIN PUBLIC KEY`) поддерживается:
  `GuessFormat` разбирает и его через `PEM_read_bio_RSA_PUBKEY`.

`Telegram/SourceFiles/mtproto/config_loader.cpp`
- `refreshSpecialLoader()` больше не создаёт `SpecialConfigRequest`. В
  оригинале он тянет TXT-запись через Google / Cloudflare DNS и расшифровывает
  её ключом Telegram — для приватного сервера это и бессмысленный запрос к
  третьей стороне, и риск подмешать в список реальные адреса Telegram.

`Telegram/SourceFiles/mtproto/mtp_instance.cpp`
- `syncHttpUnixtime()` отключён: он правит часы, дёргая хосты Telegram по HTTP.

## Сборка

`.github/workflows/opengram-win.yml` — единственный workflow (остальные
удалены, чтобы пуш не запускал матрицу из шести сборок и mac/linux/snap).
Собирает x64 + Qt6, `DESKTOP_APP_DISABLE_AUTOUPDATE=ON`,
`DESKTOP_APP_DISABLE_CRASH_REPORTS=ON`, артефакт
`Opengram-Telegram-x64-layer206` живёт 30 дней.

Первый запуск собирает Qt6, FFmpeg, OpenSSL, WebRTC и остальные библиотеки —
это несколько часов, и в лимит одного job'а (6 ч) может не уложиться. Кэш
пишется шагами `actions/cache/save` с `if: always()`, поэтому упавший прогон
не пропадает даром: перезапускай workflow, пока шаг `Libraries` не пройдёт
целиком, дальше сборка самого клиента займёт минуты.

Конфигурация — Debug, ровно как в CI самого tdesktop (`win.bat skip-release`
не собирает Release-варианты библиотек). Клиент полностью рабочий, просто
крупнее и без оптимизаций. Release потребует убрать `skip-release` и заметно
удлинит сборку библиотек.

`TDESKTOP_API_ID` / `TDESKTOP_API_HASH` в workflow — произвольные: сервер
Opengram api_id не проверяет, `RpcErrors.ApiIdInvalid` в его исходниках
нигде не выбрасывается.

## Если сменится IP сервера

Пересобирать не нужно. Правь IP в `opengram/telegram.tdesktop-endpoints`,
в клиенте набери скрытый код `endpoints` в поиске по настройкам и укажи этот
файл — список эндпоинтов станет immutable, сервер его не перезапишет.
Вкомпилированный `telegram.smp.lat` и так должен подхватить новый адрес сам,
пока `update-cloudflare.sh` держит A-запись актуальной.

## Первый вход

Все SMS-провайдеры на сервере отключены, `App__FixedVerifyCode` пуст, поэтому
код подтверждения генерируется случайно и попадает только в лог:

    docker compose logs sms-sender | grep -i "the code will not be sent"
