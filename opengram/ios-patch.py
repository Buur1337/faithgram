#!/usr/bin/env python3
# Прошивает чекаут Telegram-iOS на приватный сервер Opengram: подменяет
# seed-адреса дата-центров и серверный RSA-ключ, выключает добывание резервных
# адресов через сторонний DNS. Официальный клиент иначе не подключить — он
# проверяет отпечаток серверного ключа, и это единственная причина пересборки.
#
# Скрипт идемпотентен и падает, если якорь в исходниках не найден: лучше
# уронить CI, чем собрать клиент, который пойдёт на настоящие серверы Telegram.
#
# Использование:
#   python3 opengram/ios-patch.py --root <путь-к-Telegram-iOS> \
#       --key opengram/opengram-rsa-public.pem [--expect-layer 206]

import argparse
import os
import re
import shutil
import sys

HOST = 'telegram.smp.lat'
IP = '178.205.29.208'
# ThisDcId=1, MediaDcId=2 (см. docker/compose/.env на сервере)
ENDPOINTS = {1: [20443], 2: [20543, 20643, 20644]}

NETWORK_SWIFT = 'submodules/TelegramCore/Sources/Network/Network.swift'
AUTH_SERVICE = 'submodules/MtProtoKit/Sources/MTDatacenterAuthMessageService.m'
SERIALIZATION = 'submodules/TelegramCore/Sources/State/Serialization.swift'
BAZEL_LOCATION = 'build-system/Make/BazelLocation.py'
FAKE_SIGNING = 'build-system/fake-codesigning'
# Профили, которые Telegram/BUILD требует через @build_configuration//provisioning.
NEEDED_PROFILES = ('BroadcastUpload', 'Intents', 'NotificationContent',
                   'NotificationService', 'Share', 'Telegram', 'Widget')
MARK = 'Opengram:'


def fail(message):
    print('ОШИБКА: {}'.format(message))
    sys.exit(1)


def read(path):
    if not os.path.isfile(path):
        fail('нет файла {}'.format(path))
    with open(path, 'r') as file:
        return file.read()


def write(path, text):
    with open(path, 'w') as file:
        file.write(text)


SEED_TEMPLATE = '''            // Opengram: единственный сервер вместо шести DC Telegram. Хостнейм
            // работает потому, что GCDAsyncSocket.connectToHost резолвит имя
            // сам, а MTDatacenterAddress адрес не валидирует (isIpv6 только
            // ищет двоеточие). Литеральный IP оставлен резервом на случай
            // проблем с DNS. Порт кодируем в строке через ":", иначе пришлось
            // бы менять тип seedAddressList во всём файле.
            //
            // testingEnvironment ведёт туда же, чтобы случайное переключение в
            // testmode не увело клиента на настоящие серверы Telegram.
            let seedAddressList: [Int: [String]] = [
@BODY@
            ]

            for (id, ips) in seedAddressList {
                context.setSeedAddressSetForDatacenterWithId(id, seedAddressSet: MTDatacenterAddressSet(addressList: ips.map { value -> MTDatacenterAddress in
                    let parts = value.split(separator: ":")
                    let host = String(parts[0])
                    let port: UInt16 = parts.count > 1 ? (UInt16(parts[1]) ?? 443) : 443
                    return MTDatacenterAddress(ip: host, port: port, preferForMedia: false, restrictToTcp: false, cdn: false, preferForProxy: false, secret: nil)
                }))
            }

'''


def seed_block():
    rows = []
    for dc, ports in sorted(ENDPOINTS.items()):
        addresses = ['"{}:{}"'.format(HOST, port) for port in ports]
        addresses += ['"{}:{}"'.format(IP, port) for port in ports]
        rows.append('                {}: [{}]'.format(dc, ', '.join(addresses)))
    body = ',\n'.join(rows)
    return SEED_TEMPLATE.replace('@BODY@', body)


def patch_network(root):
    path = os.path.join(root, NETWORK_SWIFT)
    text = read(path)

    if MARK not in text:
        start = text.find('            let seedAddressList: [Int: [String]]')
        end = text.find('            context.keychain = keychain')
        if start == -1 or end == -1 or end <= start:
            fail('в {} не найден блок seedAddressList — исходники изменились'.format(NETWORK_SWIFT))
        text = text[:start] + seed_block() + text[end:]

        # Оригинал тянет резервные адреса TXT-записью через Google/Firebase и
        # расшифровывает ключом Telegram: для приватного сервера это и запрос к
        # третьей стороне, и риск подмешать в список настоящие DC Telegram.
        pattern = re.compile(
            r'^([ \t]*)context\.setDiscoverBackupAddressListSignal\(MTBackupAddressSignals\.fetchBackupIps\(.*\)\n',
            re.M)
        text, count = pattern.subn(
            lambda m: m.group(1) + '// Opengram: добывание резервных адресов через сторонний DNS выключено.\n',
            text, count=1)
        if count != 1:
            fail('в {} не найден вызов setDiscoverBackupAddressListSignal'.format(NETWORK_SWIFT))

        write(path, text)
        print('пропатчен {}'.format(NETWORK_SWIFT))
    else:
        print('{} уже пропатчен'.format(NETWORK_SWIFT))

    text = read(path)
    if '149.154' in text:
        fail('в {} остались адреса Telegram'.format(NETWORK_SWIFT))
    if 'setDiscoverBackupAddressListSignal' in text:
        fail('в {} остался вызов setDiscoverBackupAddressListSignal'.format(NETWORK_SWIFT))
    for dc, ports in ENDPOINTS.items():
        for port in ports:
            if '{}:{}'.format(IP, port) not in text:
                fail('в {} нет эндпоинта {}:{} (DC{})'.format(NETWORK_SWIFT, IP, port, dc))


def objc_literal(pem):
    # MTDatacenterAuthPublicKey ждёт PKCS#1 ("BEGIN RSA PUBLIC KEY"):
    # OpenSSLEncryptionProvider разбирает ключ через PEM_read_bio_RSAPublicKey,
    # SPKI-формат он не понимает.
    lines = [line for line in pem.strip().split('\n') if line.strip()]
    if lines[0] != '-----BEGIN RSA PUBLIC KEY-----':
        fail('ключ не в формате PKCS#1: сделай '
             'openssl rsa -pubin -in rsa_public.pem -RSAPublicKey_out')
    out = '@"{}\\n"'.format(lines[0])
    for line in lines[1:-1]:
        out += '\n             "{}\\n"'.format(line)
    out += '\n             "{}"'.format(lines[-1])
    return out


def patch_keys(root, key_path):
    path = os.path.join(root, AUTH_SERVICE)
    text = read(path)
    literal = objc_literal(read(key_path))

    for name in ('testingPublicKeys', 'productionPublicKeys'):
        pattern = re.compile(re.escape(name) + r' = @\[.*?\];', re.S)
        block = (name + ' = @[\n            [[MTDatacenterAuthPublicKey alloc] '
                 'initWithPublicKey:' + literal + ']\n        ];')
        text, count = pattern.subn(lambda m: block, text, count=1)
        if count != 1:
            fail('в {} не найден массив {}'.format(AUTH_SERVICE, name))

    write(path, text)
    print('пропатчен {}'.format(AUTH_SERVICE))

    text = read(path)
    # Модули ключей Telegram: production и testing соответственно.
    for fragment in ('6LszBcC1LGzyr', 'yMEdY1aR'):
        if fragment in text:
            fail('в {} остался ключ Telegram ({})'.format(AUTH_SERVICE, fragment))
    if text.count('initWithPublicKey:@"-----BEGIN RSA PUBLIC KEY-----') != 2:
        fail('в {} должно остаться ровно два ключа (test + production)'.format(AUTH_SERVICE))


def patch_bazel_location(root):
    # Апстримный баг в release-11.13: в locate_bazel() распаковка
    # "(cache_cas_id, cache_cas_name) = cache_cas_name(...)" делает имя функции
    # локальной переменной, поэтому любой запуск с --cacheDir падает с
    # UnboundLocalError ещё до вызова bazel. Переименовываем цель распаковки.
    path = os.path.join(root, BAZEL_LOCATION)
    text = read(path)

    pattern = re.compile(
        r'\(cache_cas_id, cache_cas_name\) = cache_cas_name\((.*?)\)\n'
        r'(\s*)cached_path = \'\{\}/cas/\{\}/\{\}\'\.format\(resolved_cache_path, cache_cas_id, cache_cas_name\)')
    text, count = pattern.subn(
        lambda m: '(cache_cas_id, cache_cas_file) = cache_cas_name({})\n{}'
                  'cached_path = \'{{}}/cas/{{}}/{{}}\'.format('
                  'resolved_cache_path, cache_cas_id, cache_cas_file)'.format(m.group(1), m.group(2)),
        text)
    if count == 0:
        if 'cache_cas_file' in text:
            print('{} уже пропатчен'.format(BAZEL_LOCATION))
            return
        fail('в {} не найдена распаковка cache_cas_name — исходники изменились'.format(BAZEL_LOCATION))

    write(path, text)
    print('пропатчен {} (обход UnboundLocalError в locate_bazel)'.format(BAZEL_LOCATION))

    text = read(path)
    if 'cache_cas_name) = cache_cas_name(' in text:
        fail('в {} осталась затеняющая распаковка cache_cas_name'.format(BAZEL_LOCATION))


def fix_fake_codesigning(root):
    # В 11.13 BroadcastUpload.mobileprovision лежит в корне fake-codesigning, а
    # copy_profiles_from_directory() читает только подкаталог profiles/ — из-за
    # этого анализ bazel падает на //Telegram:BroadcastUploadExtension. Профиль
    # валиден для нашей пары team_id/bundle_id, его достаточно положить рядом с
    # остальными.
    base = os.path.join(root, FAKE_SIGNING)
    profiles = os.path.join(base, 'profiles')
    if not os.path.isdir(profiles):
        fail('нет каталога {}/profiles'.format(FAKE_SIGNING))

    for name in NEEDED_PROFILES:
        target = os.path.join(profiles, name + '.mobileprovision')
        if os.path.isfile(target):
            continue
        source = os.path.join(base, name + '.mobileprovision')
        if not os.path.isfile(source):
            fail('нет профиля {}.mobileprovision ни в profiles/, ни в корне {}'.format(name, FAKE_SIGNING))
        shutil.copyfile(source, target)
        print('профиль {}.mobileprovision скопирован в profiles/'.format(name))

    missing = [name for name in NEEDED_PROFILES
               if not os.path.isfile(os.path.join(profiles, name + '.mobileprovision'))]
    if missing:
        fail('в {}/profiles не хватает профилей: {}'.format(FAKE_SIGNING, ', '.join(missing)))


def check_layer(root, expected):
    text = read(os.path.join(root, SERIALIZATION))
    found = re.search(r'currentLayer\(\)[^{]*\{\s*return\s+(\d+)', text)
    if found is None:
        fail('не смог прочитать currentLayer() из {}'.format(SERIALIZATION))
    layer = int(found.group(1))
    print('MTProto layer в исходниках: {}'.format(layer))
    if expected is not None and layer != expected:
        fail('нужен layer {}, а в чекауте {} — возьми другой тег Telegram-iOS'.format(expected, layer))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(prog='ios-patch')
    parser.add_argument('--root', required=True, help='путь к чекауту Telegram-iOS')
    parser.add_argument('--key', required=True, help='серверный RSA-ключ в формате PKCS#1')
    parser.add_argument('--expect-layer', type=int, default=None,
                        help='уронить сборку, если layer в чекауте другой (сервер отдаёт 206)')
    args = parser.parse_args()

    if not os.path.isdir(args.root):
        fail('нет каталога {}'.format(args.root))

    check_layer(args.root, args.expect_layer)
    patch_network(args.root)
    patch_keys(args.root, args.key)
    patch_bazel_location(args.root)
    fix_fake_codesigning(args.root)
    print('готово: клиент ходит только на {} ({})'.format(HOST, IP))
