#!/usr/bin/env python3
# Продлевает фальшивые provisioning-профили Telegram-iOS.
#
# В build-system/fake-codesigning лежат настоящие профили Telegram, и на теге
# release-11.13 они истекли 2025-10-29: plisttool роняет сборку словами
# "provisioning profile ExpirationDate ... is in the past". Профили нужны только
# чтобы bazel собрал расширения — подпись всё равно фальшивая, а Sideloadly /
# AltStore / TrollStore переподписывают Payload своим сертификатом.
#
# Способ ровно тот же, каким это делает сам Telegram в
# build-system/Make/GenerateProfiles.py: раскодировать профиль (security cms -D),
# поправить plist и подписать заново фальшивым сертификатом из
# fake-codesigning/certs/SelfSigned.p12 (его CN совпадает с настоящим). Меняем
# только даты и DeveloperCertificates — Entitlements остаются байт в байт, иначе
# plisttool отвергнет их как несовпадающие с энтайтлментами таргета.
#
# Запускать на macOS после ImportCertificates.py: нужны security и ключ в
# temp.keychain.
#
# Использование: python3 opengram/ios-refresh-profiles.py --root <Telegram-iOS>

import argparse
import base64
import datetime
import os
import plistlib
import subprocess
import sys
import tempfile

IDENTITY = 'Apple Distribution: Telegram FZ-LLC (C67CF9S4VU)'
PROFILES_DIR = 'build-system/fake-codesigning/profiles'
# SelfSigned.p12 действует до 2030-10-29, дальше продлевать профиль бессмысленно.
MAX_EXPIRY = datetime.datetime(2030, 10, 1)
YEARS = 3


def fail(message):
    print('ОШИБКА: {}'.format(message))
    sys.exit(1)


def run(arguments, binary=False):
    result = subprocess.run(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        fail('{} вернул {}: {}'.format(
            arguments[0], result.returncode, result.stderr.decode('utf-8', 'replace').strip()))
    return result.stdout if binary else result.stdout.decode('utf-8')


def decode_profile(path):
    data = run(['security', 'cms', '-D', '-i', path], binary=True)
    try:
        return plistlib.loads(data)
    except Exception as error:
        fail('не разобрать профиль {}: {}'.format(path, error))


def certificate_der():
    pem = run(['security', 'find-certificate', '-c', IDENTITY, '-p'])
    body = ''.join(line for line in pem.split('\n') if 'CERTIFICATE' not in line).strip()
    if not body:
        fail('в связке ключей нет сертификата "{}" — сначала ImportCertificates.py'.format(IDENTITY))
    return base64.b64decode(body)


def utc_now():
    # plistlib пишет наивные даты, поэтому tzinfo убираем; utcnow() не берём —
    # он объявлен устаревшим, а на раннере уже Python 3.14.
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None, microsecond=0)


def expiry_date():
    now = utc_now()
    try:
        wanted = now.replace(year=now.year + YEARS)
    except ValueError:  # 29 февраля
        wanted = now.replace(year=now.year + YEARS, day=28)
    return min(wanted, MAX_EXPIRY)


def resign(path, plist):
    handle, temporary = tempfile.mkstemp(suffix='.plist')
    os.close(handle)
    try:
        with open(temporary, 'wb') as file:
            plistlib.dump(plist, file)
        run(['security', 'cms', '-S', '-N', IDENTITY, '-i', temporary, '-o', path])
    finally:
        os.unlink(temporary)


def refresh(root):
    directory = os.path.join(root, PROFILES_DIR)
    if not os.path.isdir(directory):
        fail('нет каталога {}'.format(PROFILES_DIR))

    names = sorted(name for name in os.listdir(directory) if name.endswith('.mobileprovision'))
    if not names:
        fail('в {} нет ни одного профиля'.format(PROFILES_DIR))

    certificate = certificate_der()
    expiry = expiry_date()
    now = utc_now()

    for name in names:
        path = os.path.join(directory, name)
        plist = decode_profile(path)
        was = plist.get('ExpirationDate')
        entitlements = plist.get('Entitlements')
        if entitlements is None:
            fail('в профиле {} нет секции Entitlements'.format(name))

        plist['ExpirationDate'] = expiry
        plist['CreationDate'] = now
        plist['TimeToLive'] = max((expiry - now).days, 1)
        # Как в GenerateProfiles.py: в профиле должен лежать тот сертификат,
        # которым потом подписывается приложение.
        plist['DeveloperCertificates'] = [certificate]
        plist.pop('DER-Encoded-Profile', None)
        resign(path, plist)

        check = decode_profile(path)
        if check.get('ExpirationDate') != expiry:
            fail('после перевыпуска у {} срок {}'.format(name, check.get('ExpirationDate')))
        if check.get('Entitlements') != entitlements:
            fail('после перевыпуска у {} изменились энтайтлменты'.format(name))
        print('{:<36} {} -> {}'.format(name, was, expiry))

    print('перевыпущено профилей: {}'.format(len(names)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(prog='ios-refresh-profiles')
    parser.add_argument('--root', required=True, help='путь к чекауту Telegram-iOS')
    args = parser.parse_args()

    if not os.path.isdir(args.root):
        fail('нет каталога {}'.format(args.root))
    refresh(args.root)
