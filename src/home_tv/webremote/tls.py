"""Локальный удостоверяющий центр и сертификат сервера веб-пульта (HTTPS в LAN).

CA создаётся один раз; его сертификат (без ключа) отдаётся по /ca.crt для установки
на iPhone (Настройки → Основные → Об этом устройстве → Доверие сертификатам).
Серверный сертификат перевыпускается, если меняются имена/адреса или срок подходит
к концу. iOS требует для доверенных TLS-сертификатов срок не более 825 дней,
SAN и EKU serverAuth. Закрытые ключи — 0600.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import os
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

SERVER_DAYS = 800


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def _key_pem(key) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def ensure_ca(d: Path) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    cert_p, key_p = d / "ca.crt", d / "ca.key"
    if cert_p.is_file() and key_p.is_file():
        cert = x509.load_pem_x509_certificate(cert_p.read_bytes())
        key = serialization.load_pem_private_key(key_p.read_bytes(), None)
        if cert.not_valid_after_utc > _now() + dt.timedelta(days=60):
            return cert, key
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Home TV Local CA"),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Home TV")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(_now() - dt.timedelta(minutes=5))
            .not_valid_after(_now() + dt.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                         content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False,
                                         encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    _write_private(key_p, _key_pem(key))
    cert_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    os.chmod(cert_p, 0o644)
    return cert, key


def ensure_server(d: Path, names: list[str], ips: list[str]) -> tuple[Path, Path]:
    ca_cert, ca_key = ensure_ca(d)
    cert_p, key_p = d / "server.crt", d / "server.key"
    want_dns = sorted(set(n for n in names if n))
    want_ip = sorted(set(ips))
    if cert_p.is_file() and key_p.is_file():
        cert = x509.load_pem_x509_certificate(cert_p.read_bytes())
        try:
            san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            have_dns = sorted(san.get_values_for_type(x509.DNSName))
            have_ip = sorted(str(i) for i in san.get_values_for_type(x509.IPAddress))
        except x509.ExtensionNotFound:
            have_dns, have_ip = [], []
        if (have_dns == want_dns and have_ip == want_ip and cert.issuer == ca_cert.subject
                and cert.not_valid_after_utc > _now() + dt.timedelta(days=30)):
            return cert_p, key_p
    key = ec.generate_private_key(ec.SECP256R1())
    san = [x509.DNSName(n) for n in want_dns] + [x509.IPAddress(ipaddress.ip_address(i)) for i in want_ip]
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, want_dns[0] if want_dns else "home-tv")]))
            .issuer_name(ca_cert.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(_now() - dt.timedelta(minutes=5))
            .not_valid_after(_now() + dt.timedelta(days=SERVER_DAYS))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    _write_private(key_p, _key_pem(key))
    cert_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + ca_cert.public_bytes(serialization.Encoding.PEM))
    return cert_p, key_p


def ca_der(d: Path) -> bytes:
    cert = x509.load_pem_x509_certificate((d / "ca.crt").read_bytes())
    return cert.public_bytes(serialization.Encoding.DER)
