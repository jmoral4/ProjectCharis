"""Owner-controlled certificate setup using OpenSSL; no model-selected commands."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import ssl
import tempfile
import uuid
from .errors import StoreError
from .keyvault import KeyVault
from .openssl_tool import openssl
from .relay_files import save_json, write_new


# DER SubjectPublicKeyInfo: id-ecPublicKey, prime256v1, a 65-byte uncompressed point.
_P256_SPKI = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d03010703420004")


def fingerprint(certificate):
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(certificate)).hexdigest()


@contextmanager
def material(files):
    root = Path(tempfile.gettempdir()) / ("charis-tls-" + secrets.token_hex(16))
    if os.name == "nt":
        from .windows_security import create_directory
        create_directory(root)
    else:
        root.mkdir(mode=0o700)
    try:
        for name, value in files.items():
            write_new(root / name, value.encode() if isinstance(value, str) else value)
        yield root
    finally:
        shutil.rmtree(root)


def _new_key():
    password = secrets.token_hex(32)
    pem = openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256",
                  "-pkeyopt", "ec_param_enc:named_curve", "-aes-256-cbc", "-pass", "stdin",
                  input=(password + "\n").encode())
    return {"pem": pem.decode("ascii"), "password": password}


def _subject(server):
    return "CN=charis-core" if server else "CN=charis-relay"


def request_key(*, server=False):
    key = _new_key()
    with material({"req.cnf": "[req]\ndistinguished_name=dn\n[dn]\n", "key.pem": key["pem"]}) as root:
        csr = openssl("req", "-new", "-sha256", "-key", root / "key.pem", "-subj", "/" + _subject(server),
                      "-config", root / "req.cnf", "-passin", "stdin", input=(key["password"] + "\n").encode())
    return json.dumps(key).encode(), csr.decode("ascii")


def _check_request(path, server):
    openssl("req", "-in", path, "-verify", "-noout")
    # Validate the entire DN: older x509 CLIs can sign a CSR but cannot replace its subject.
    subject = openssl("req", "-in", path, "-noout", "-nameopt", "RFC2253", "-subject")
    expected = _subject(server).encode("ascii")
    if subject.rstrip(b"\r\n") not in (b"subject=" + expected, b"subject= " + expected):
        raise StoreError("Certificate request must have the exact subject for its role")
    pem = openssl("req", "-in", path, "-pubkey", "-noout")
    spki = openssl("pkey", "-pubin", "-pubout", "-outform", "DER", input=pem)
    if len(spki) != len(_P256_SPKI) + 64 or not spki.startswith(_P256_SPKI):
        raise StoreError("Certificate request must use a named P-256 public key")


def issue(ca, ca_key, csr, *, server=False):
    key = json.loads(ca_key)
    extensions = ("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                  "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n"
                  + ("extendedKeyUsage=serverAuth\nsubjectAltName=DNS:charis-core\n" if server else "extendedKeyUsage=clientAuth\n"))
    with material({"ca.pem": ca, "key.pem": key["pem"], "request.pem": csr, "ext.cnf": extensions}) as root:
        _check_request(root / "request.pem", server)
        # x509 -req checks proof of possession again while issuing; do not copy CSR extensions.
        return openssl("x509", "-req", "-in", root / "request.pem", "-CA", root / "ca.pem",
                       "-CAkey", root / "key.pem", "-set_serial", "0x" + uuid.uuid4().hex,
                       "-days", "90", "-sha256", "-extfile", root / "ext.cnf",
                       "-passin", "stdin", input=(key["password"] + "\n").encode()).decode("ascii")


def initialize(state, vault=None):
    if vault is None:
        vault = KeyVault()
    if (state / "mesh.json").exists():
        raise StoreError("Mesh identity already exists")
    ca_secret = _new_key()
    ca_key = json.dumps(ca_secret).encode()
    config = ("[req]\ndistinguished_name=dn\nx509_extensions=ca\n[dn]\n[ca]\n"
              "basicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign,cRLSign\n"
              "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n")
    with material({"key.pem": ca_secret["pem"], "ca.cnf": config}) as root:
        ca = openssl("req", "-new", "-x509", "-key", root / "key.pem", "-subj", "/CN=Charis Mesh CA",
                     "-config", root / "ca.cnf", "-days", "365", "-sha256",
                     "-passin", "stdin", input=(ca_secret["password"] + "\n").encode()).decode("ascii")
    key, csr = request_key(server=True)
    cert = issue(ca, ca_key, csr, server=True)
    ids = {"ca_key": uuid.uuid4().hex, "key": uuid.uuid4().hex}
    saved = []
    try:
        for name, secret in (("ca_key", ca_key), ("key", key)):
            vault.put(ids[name], secret); saved.append(ids[name])
        result = {**ids, "ca": ca, "certificate": cert, "fingerprint": fingerprint(cert)}
        save_json(state / "mesh.json", result)
        return result
    except BaseException:
        for identity in saved:
            vault.delete(identity)
        raise


def context(identity, vault=None, *, server=False, bootstrap=False):
    if vault is None:
        vault = KeyVault()
    if not ssl.HAS_TLSv1_3:
        raise StoreError("Mesh TLS requires a Python ssl build with TLS 1.3 support")
    result = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    # No CBC or TLS 1.2 session-ID cache (not configurable via Python's ssl API).
    result.minimum_version = ssl.TLSVersion.TLSv1_3
    result.options |= ssl.OP_NO_TICKET
    if server:
        result.num_tickets = 0
    if bootstrap:
        # Bootstrap has no CA yet. Caller MUST compare the out-of-band leaf pin
        # before writing the invitation or CSR. Only join uses this context.
        result.check_hostname = False
        result.verify_mode = ssl.CERT_NONE
        return result
    result.load_verify_locations(cadata=identity["ca"])
    if server:
        # Non-certificate connections may only join. hello requires a TLS peer cert.
        result.verify_mode = ssl.CERT_OPTIONAL
    key = json.loads(vault.get(identity["key"]))
    with material({"cert.pem": identity["certificate"], "key.pem": key["pem"]}) as root:
        result.load_cert_chain(root / "cert.pem", root / "key.pem", password=key["password"])
    return result
