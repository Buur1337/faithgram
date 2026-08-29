# Telegram Desktop, прошитый на приватный сервер Opengram

Форк `telegramdesktop/tdesktop` (ветка `dev`, HEAD 087b18b от 2026-08-28) с
минимальным патчем: клиент ходит только на свой сервер и доверяет только его
RSA-ключу. Официальный клиент так подключить нельзя — он проверяет отпечаток
серверного ключа, и это единственная причина, по которой нужна пересборка.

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
`DESKTOP_APP_DISABLE_CRASH_REPORTS=ON`, артефакт `Opengram-Telegram-x64`
живёт 30 дней.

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
