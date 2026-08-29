#!/usr/bin/env python3
"""Проверка патча под приватный сервер Opengram.

Достаёт PEM прямо из mtproto_dc_options.cpp, разбирает его и считает
отпечаток тем же способом, что и tdesktop: SHA1 по TL-сериализации
bytes(n) + bytes(e), последние 8 байт как little-endian int64, причём
модуль берётся сырыми 256 байтами — без ведущего нулевого байта знака,
иначе получится другое (неверное) значение.

Запускать после каждого мержа upstream: если ключ или список DC случайно
вернутся к оригинальным, это поймается здесь, а не после многочасовой сборки.
"""
import hashlib
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
CPP = ROOT / "Telegram/SourceFiles/mtproto/mtproto_dc_options.cpp"
EXPECTED_FINGERPRINT = -1478379432400853175
EXPECTED_HOSTS = ("telegram.smp.lat", "178.205.29.208")
FORBIDDEN = ("149.154.175.50", "149.154.167.51", "2001:0b28", "kBuiltInDcsIPv6")

src = CPP.read_text(encoding="utf-8")
rc = 0


def tl_bytes(value: bytes) -> bytes:
    if len(value) < 254:
        out = bytes([len(value)]) + value
    else:
        out = b"\xfe" + len(value).to_bytes(3, "little") + value
    return out + b"\x00" * (-len(out) % 4)


def fingerprint(pem: str) -> int:
    modulus = subprocess.check_output(
        ["openssl", "rsa", "-pubin", "-noout", "-modulus"],
        input=pem.encode(),
        stderr=subprocess.DEVNULL).decode()
    n = bytes.fromhex(re.search(r"Modulus=([0-9A-Fa-f]+)", modulus).group(1))
    e = (65537).to_bytes(3, "big")
    digest = hashlib.sha1(tl_bytes(n) + tl_bytes(e)).digest()
    return int.from_bytes(digest[-8:], "little", signed=True)


for name in ("kPublicRSAKeys", "kTestPublicRSAKeys"):
    match = re.search(name + r'\[\] = \{ "\\\n(.*?)" \};', src, re.S)
    if not match:
        print(f"FAIL  {name}: массив не найден")
        rc = 1
        continue
    pem = match.group(1).replace("\\n\\\n", "\n").replace("\\n\\", "\n")
    pem = pem.rstrip("\\") + "\n"
    try:
        got = fingerprint(pem)
    except Exception as exc:
        print(f"FAIL  {name}: PEM не разбирается ({exc})")
        rc = 1
        continue
    if got == EXPECTED_FINGERPRINT:
        print(f"OK    {name}: {got} (0x{got & 0xFFFFFFFFFFFFFFFF:016x})")
    else:
        print(f"FAIL  {name}: {got}, ждали {EXPECTED_FINGERPRINT}")
        rc = 1

for host in EXPECTED_HOSTS:
    if host in src:
        print(f"OK    встроенный список DC содержит {host}")
    else:
        print(f"FAIL  в встроенном списке DC нет {host}")
        rc = 1

for token in FORBIDDEN:
    if token in src:
        print(f"FAIL  вернулось из upstream: {token}")
        rc = 1
if not any(token in src for token in FORBIDDEN):
    print("OK    оригинальных адресов Telegram и IPv6-списка нет")

sys.exit(rc)
