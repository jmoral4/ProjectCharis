"""Owner-controlled certificate setup using OpenSSL; no model-selected commands."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import secrets
import ssl
import subprocess
import tempfile
import uuid
from .errors import StoreError
from .keyvault import KeyVault
from .relay_files import save_json, write_new


def fingerprint(certificate):
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(certificate)).hexdigest()


def openssl(*args, input=None):
    executable = shutil.which("openssl")
    if executable is None:
        raise StoreError("Install OpenSSL and put its executable on PATH")
    environment = {key: os.environ[key] for key in ("PATH", "SystemRoot", "TEMP", "TMP") if key in os.environ}
    try:
        return subprocess.run([executable, *map(str, args)], capture_output=True, check=True,
                              # Never let OpenSSL inherit the owner's live command pipe.
                              timeout=10, env=environment, input=input if input is not None else b"").stdout
    except (subprocess.SubprocessError, OSError):
        raise StoreError("Certificate operation failed; verify OpenSSL and certificate input") from None


@contextmanager
def material(files):
    # OS user temp directory; never repository/shared working-directory key files.
    with tempfile.TemporaryDirectory(prefix="charis-tls-") as directory:
        root = Path(directory)
        for name, value in files.items():
            write_new(root / name, value.encode() if isinstance(value, str) else value)
        yield root


def request_key():
    password = secrets.token_hex(32)
    with material({"req.cnf": "[req]\ndistinguished_name=dn\n[dn]\n"}) as root:
        openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256",
                "-pkeyopt", "ec_param_enc:named_curve", "-aes-256-cbc", "-pass", "stdin",
                "-out", root / "key.pem", input=(password + "\n").encode())
        openssl("req", "-new", "-sha256", "-key", root / "key.pem", "-subj", "/CN=charis-relay",
                "-config", root / "req.cnf", "-out", root / "request.pem", "-passin", "stdin",
                input=(password + "\n").encode())
        secret = json.dumps({"pem": (root / "key.pem").read_text(), "password": password}).encode()
        return secret, (root / "request.pem").read_text()


def issue(ca, ca_key, csr, *, server=False):
    key = json.loads(ca_key)
    extensions = ("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                  "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n"
                  + ("extendedKeyUsage=serverAuth\nsubjectAltName=DNS:charis-core\n" if server else "extendedKeyUsage=clientAuth\n"))
    with material({"ca.pem": ca, "key.pem": key["pem"], "request.pem": csr, "ext.cnf": extensions}) as root:
        openssl("req", "-in", root / "request.pem", "-verify", "-noout")
        openssl("x509", "-req", "-in", root / "request.pem", "-CA", root / "ca.pem",
                "-CAkey", root / "key.pem", "-set_serial", "0x" + uuid.uuid4().hex,
                "-days", "90", "-sha256", "-extfile", root / "ext.cnf", "-out", root / "cert.pem",
                "-passin", "stdin", input=(key["password"] + "\n").encode())
        return (root / "cert.pem").read_text()


def initialize(state, vault=None):
    vault = vault or KeyVault()
    if (state / "mesh.json").exists():
        raise StoreError("Mesh identity already exists")
    ca_key, _ = request_key()
    ca_secret = json.loads(ca_key)
    config = ("[req]\ndistinguished_name=dn\nx509_extensions=ca\n[dn]\n[ca]\n"
              "basicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign,cRLSign\n"
              "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n")
    with material({"key.pem": ca_secret["pem"], "ca.cnf": config}) as root:
        openssl("req", "-new", "-x509", "-key", root / "key.pem", "-subj", "/CN=Charis Mesh CA",
                "-config", root / "ca.cnf", "-days", "365", "-sha256", "-out", root / "ca.pem",
                "-passin", "stdin", input=(ca_secret["password"] + "\n").encode())
        ca = (root / "ca.pem").read_text()
    key, csr = request_key()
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
    vault = vault or KeyVault()
    result = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    result.minimum_version = ssl.TLSVersion.TLSv1_2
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
        result.num_tickets = 0
    key = json.loads(vault.get(identity["key"]))
    with material({"cert.pem": identity["certificate"], "key.pem": key["pem"]}) as root:
        result.load_cert_chain(root / "cert.pem", root / "key.pem", password=key["password"])
    return result
