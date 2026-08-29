# Telegram-iOS, прошитый на приватный сервер Opengram

Сборка `.ipa` из апстрима `TelegramMessenger/Telegram-iOS` (сюда исходники iOS
не копируются — workflow клонирует их сам) с тем же минимальным патчем, что и в
десктопном клиенте: ходить только на свой сервер и доверять только его
RSA-ключу.

## Почему тег release-11.13

Сервер сериализует layer 206. У Telegram-iOS номер layer лежит в
`submodules/TelegramCore/Sources/State/Serialization.swift` (`currentLayer()`):

| тег | layer |
|---|---|
| release-11.11 | 203 |
| release-11.12 | 204 |
| **release-11.13** | **206** |
| release-11.13.1 / .2 | 207 |
| release-11.14 | 211 |
| release-11.15 / 12.0 | 214 |
| master | 228 |

`ios-patch.py --expect-layer 206` роняет сборку, если взят не тот тег.

## Что патчится (`opengram/ios-patch.py`)

`submodules/TelegramCore/Sources/Network/Network.swift`
- `seedAddressList` — вместо пяти DC Telegram наши эндпоинты: DC1 `:20443`,
  DC2 `:20543` / `:20643` / `:20644`, каждый дважды — сначала
  `telegram.smp.lat`, потом литеральный `178.205.29.208`. Хостнейм работает
  потому, что `GCDAsyncSocket.connectToHost` резолвит имя сам, а
  `MTDatacenterAddress` адрес не валидирует (`isIpv6` лишь ищет двоеточие);
  IP оставлен резервом на случай проблем с DNS. Порт кодируется в строке через
  `:` и разбирается в цикле — иначе пришлось бы менять тип по всему файлу.
  Ветка `testingEnvironment` ведёт туда же, чтобы случайный testmode не увёл
  клиента на настоящие серверы Telegram.
- `setDiscoverBackupAddressListSignal(MTBackupAddressSignals.fetchBackupIps(...))`
  удалён: оригинал тянет TXT-запись через Google/Firebase и расшифровывает её
  ключом Telegram — для приватного сервера это и запрос к третьей стороне, и
  риск подмешать в список реальные адреса Telegram.

`submodules/MtProtoKit/Sources/MTDatacenterAuthMessageService.m`
- `testingPublicKeys` и `productionPublicKeys` — ключ из
  `docker/compose/secrets/mtproto/rsa_public.pem`, сконвертированный в PKCS#1
  (`opengram/opengram-rsa-public.pem`). Формат важен:
  `OpenSSLEncryptionProvider` разбирает ключ через `PEM_read_bio_RSAPublicKey`
  и SPKI (`BEGIN PUBLIC KEY`) не понимает, в отличие от tdesktop.
  Конвертация: `openssl rsa -pubin -in rsa_public.pem -RSAPublicKey_out`.

Скрипт идемпотентен и падает, если якорь не найден или в файле остались
`149.154.*` либо ключи Telegram, — лучше уронить CI, чем собрать клиент,
который пойдёт на настоящие серверы.

Ещё два обхода апстримных багов 11.13, без них сборка не стартует:

`build-system/Make/BazelLocation.py`
- в `locate_bazel()` строка
  `(cache_cas_id, cache_cas_name) = cache_cas_name(...)` делает имя функции
  локальной переменной, поэтому любой запуск с `--cacheDir` падает с
  `UnboundLocalError` ещё до вызова bazel. Цель распаковки переименована в
  `cache_cas_file`.

`build-system/fake-codesigning/profiles/`
- `BroadcastUpload.mobileprovision` лежит в корне `fake-codesigning`, а
  `copy_profiles_from_directory()` смотрит только в `profiles/`, поэтому анализ
  bazel падал на `//Telegram:BroadcastUploadExtension`. Скрипт копирует профиль
  на место и проверяет, что все семь профилей, которые требует `Telegram/BUILD`,
  действительно есть.
- сами профили — настоящие профили Telegram, и на 11.13 они истекли
  2025-10-29: `plisttool` роняет сборку словами «provisioning profile
  ExpirationDate ... is in the past». `opengram/ios-refresh-profiles.py`
  перевыпускает их на три года вперёд (не дальше 2030-10-01: столько живёт
  `certs/SelfSigned.p12`) — раскодировать `security cms -D`, поправить даты и
  `DeveloperCertificates`, подписать `security cms -S` фальшивым сертификатом.
  Ровно так делает и сам Telegram в `build-system/Make/GenerateProfiles.py`,
  поэтому self-signed подпись профиля сборку устраивает. `Entitlements` не
  трогаем: `plisttool` сверяет их с энтайтлментами таргета. Запускать только
  после `ImportCertificates.py` — ключ берётся из `temp.keychain`.

## Сборка

`.github/workflows/opengram-ios.yml`, раннер `macos-15`. Запуск: пуш в ветку
`opengram-ios` или Actions → Opengram iOS client → Run workflow (там же
выбираются тег, ожидаемый layer и номер сборки).

Шаги: чистка диска (лишние Xcode — это десятки гигабайт, сборке нужно ~25 ГБ),
клон Telegram-iOS с сабмодулями, патч, генерация `opengram-configuration.json`,
импорт фальшивых сертификатов, `Make.py build --configuration=release_arm64`.
Bazel скачивается сам — версия и SHA256 прописаны в `versions.json` апстрима.

Кэш bazel (`~/bazel-cache`) сохраняется даже при падении и перед сохранением
подрезается до 7 ГБ по времени доступа: лимит GitHub — 10 ГБ на репозиторий, а
каталог content-addressed, так что выброшенное просто пересоберётся. Ключ
кэша содержит `run_id`, потому что запись в GitHub-кэш неизменяема: с
постоянным ключом второй прогон не смог бы ничего сохранить. Восстановление
идёт по префиксу `macos-bazel-<тег>-`, то есть подхватывается самая свежая
запись.

`--overrideXcodeVersion` — глобальный аргумент `Make.py`, поэтому стоит до
подкоманды `build` (после неё argparse его не примет). Нужен потому, что
`versions.json` требует Xcode 16.2, а на раннере он может быть другим; workflow
выбирает 16.2, если он установлен, иначе самый старый из 16.x.

`api_id`/`api_hash` произвольные — сервер их не проверяет.
`bundle_id` = `ph.telegra.Telegraph` и `team_id` = `C67CF9S4VU` менять нельзя:
по ним `Make.py` ищет профили в `build-system/fake-codesigning`.

## Установка

Подпись фальшивая — той же схемой Telegram проверяет воспроизводимость своих
сборок. Ставить через Sideloadly / AltStore / TrollStore: они переподписывают
`Payload` своим сертификатом. Просто перетащить `.ipa` в устройство не выйдет.

## Если сменится IP сервера

В отличие от tdesktop, файла эндпоинтов у iOS-клиента нет: адреса вкомпилированы.
Пока `update-cloudflare.sh` держит A-запись `telegram.smp.lat` актуальной,
клиент найдёт сервер по хостнейму. Если сменится и домен — правь `IP`/`HOST` в
`opengram/ios-patch.py` и пересобирай.
