import ctypes as C
import ssl
import unittest
from unittest.mock import Mock, patch

from charis import certificates, keyvault
from charis.errors import StoreError
from charis.openssl_tool import openssl
from charis.relay_files import check


class InertVault(dict):
    put = dict.__setitem__
    get = dict.__getitem__
    delete = dict.__delitem__

    def __bool__(self):
        return False


def handshake(client_context, server_context):
    ci, co, si, so = (ssl.MemoryBIO() for _ in range(4))
    client = client_context.wrap_bio(ci, co, server_hostname="charis-core")
    server = server_context.wrap_bio(si, so, server_side=True)
    for _ in range(10):
        done = True
        for endpoint, outgoing, peer in ((client, co, si), (server, so, ci)):
            try:
                endpoint.do_handshake()
            except ssl.SSLWantReadError:
                done = False
            peer.write(outgoing.read())
        if done:
            return client, server
    raise AssertionError("In-memory TLS handshake did not finish")


class CertificatePolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vault = InertVault()
        cls.enterClassContext(patch.object(certificates, "KeyVault", side_effect=AssertionError("OS vault selected")))

        def stdout_only(*args, **kwargs):
            if "-out" in args or "-keyout" in args:
                raise AssertionError("OpenSSL must not create material files")
            return openssl(*args, **kwargs)

        cls.enterClassContext(patch.object(certificates, "openssl", side_effect=stdout_only))
        with certificates.material({}) as state:
            cls.identity = certificates.initialize(state, cls.vault)

    def issue_relay(self, csr):
        return certificates.issue(self.identity["ca"], self.vault[self.identity["ca_key"]], csr)

    def test_issued_roles_and_ticketless_tls_with_falsey_vault(self):
        relay_key, csr = certificates.request_key()
        self.vault.put("relay", relay_key)
        relay = {"certificate": self.issue_relay(csr), "ca": self.identity["ca"], "key": "relay"}
        core = certificates.context(self.identity, self.vault, server=True)
        paired = certificates.context(relay, self.vault)
        bootstrap = certificates.context({}, self.vault, bootstrap=True)
        for ctx in (core, paired, bootstrap):
            self.assertEqual(ctx.minimum_version, ssl.TLSVersion.TLSv1_3)
            self.assertTrue(ctx.options & ssl.OP_NO_TICKET)
        self.assertEqual(core.num_tickets, 0)
        self.assertEqual(core.verify_mode, ssl.CERT_OPTIONAL)
        self.assertEqual(paired.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(paired.check_hostname)
        self.assertEqual(bootstrap.verify_mode, ssl.CERT_NONE)
        self.assertFalse(bootstrap.check_hostname)

        client, server = handshake(paired, core)
        self.assertEqual(client.version(), "TLSv1.3")
        self.assertIn(client.cipher()[0], {suite["name"] for suite in paired.get_ciphers() if suite["aead"]})
        self.assertFalse(client.session.has_ticket)
        self.assertEqual(client.getpeercert()["subject"], ((("commonName", "charis-core"),),))
        self.assertEqual(client.getpeercert()["subjectAltName"], (("DNS", "charis-core"),))
        self.assertEqual(server.getpeercert()["subject"], ((("commonName", "charis-relay"),),))
        self.assertNotIn("subjectAltName", server.getpeercert())

    def test_only_exact_relay_subject_and_named_p256_are_eligible(self):
        for subject, curve, params, expected in (("/CN=charis-core", "P-256", "named_curve", "subject"),
                                                 ("/O=Example/CN=charis-relay", "P-256", "named_curve", "subject"),
                                                 ("/CN=charis-relay", "P-384", "named_curve", "P-256"),
                                                 ("/CN=charis-relay", "P-256", "explicit", "P-256")):
            with self.subTest(subject=subject, curve=curve, params=params):
                pem = openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:" + curve,
                              "-pkeyopt", "ec_param_enc:" + params, "-aes-256-cbc", "-pass", "stdin", input=b"fixture\n")
                with certificates.material({"key.pem": pem, "req.cnf": "[req]\ndistinguished_name=dn\n[dn]\n"}) as root:
                    csr = openssl("req", "-new", "-key", root / "key.pem", "-subj", subject,
                                  "-config", root / "req.cnf", "-sha256", "-passin", "stdin", input=b"fixture\n")
                with self.assertRaisesRegex(StoreError, expected):
                    self.issue_relay(csr)


class MaterialPolicyTests(unittest.TestCase):
    def test_private_material_removed_on_error(self):
        with self.assertRaisesRegex(RuntimeError, "fixture"):
            with certificates.material({"key.pem": "inert fixture"}) as root:
                check(root, directory=True)
                check(root / "key.pem")
                self.assertEqual((root / "key.pem").read_text(), "inert fixture")
                raise RuntimeError("fixture")
        self.assertFalse(root.exists())

    def test_no_tls12_fallback(self):
        with patch.object(ssl, "HAS_TLSv1_3", False), self.assertRaisesRegex(StoreError, "TLS 1.3"):
            certificates.context({}, InertVault(), bootstrap=True)


class KeychainPolicyTests(unittest.TestCase):
    def test_shared_lock_and_typed_cleanup_across_instances(self):
        security, core = Mock(), Mock()
        find, add = security.SecKeychainFindGenericPassword, security.SecKeychainAddGenericPassword
        delete, free, release = security.SecKeychainItemDelete, security.SecKeychainItemFreeContent, core.CFRelease
        buffer = C.create_string_buffer(b"A\x00B")
        statuses = iter((0, -25300, 0, 0))

        def lookup(_, service_len, service, account_len, account, length, data, item):
            self.assertTrue(keyvault._KEYCHAIN_LOCK.locked())
            for fn, argc, result in ((find, 8, C.c_int32), (add, 8, C.c_int32), (delete, 1, C.c_int32),
                                     (free, 2, C.c_int32), (release, 1, None)):
                self.assertEqual(len(fn.argtypes), argc)
                self.assertIs(fn.restype, result)
            self.assertEqual(free.argtypes, [C.c_void_p, C.c_void_p])
            self.assertEqual(release.argtypes, [C.c_void_p])
            status = next(statuses)
            if status == 0:
                C.cast(length, C.POINTER(C.c_uint32))[0] = 3
                C.cast(data, C.POINTER(C.c_void_p))[0] = C.addressof(buffer)
                C.cast(item, C.POINTER(C.c_void_p))[0] = 123
            return status

        def locked(*args):
            self.assertTrue(keyvault._KEYCHAIN_LOCK.locked())
            return 0

        find.side_effect = lookup
        for fn in (add, delete, free, release):
            fn.side_effect = locked
        with patch.object(keyvault.sys, "platform", "darwin"), \
                patch.object(keyvault.C, "CDLL", side_effect=lambda path: core if "CoreFoundation" in path else security):
            first, second = keyvault.KeyVault(), keyvault.KeyVault()
            with self.assertRaisesRegex(StoreError, "already exists"):
                first.put("test", b"fixture")
            free.assert_called_once()
            self.assertEqual(free.call_args.args[1].value, C.addressof(buffer))
            release.assert_called_once()
            self.assertEqual(release.call_args.args[0].value, 123)
            second.put("test", b"fixture")
            self.assertEqual(first.get("test"), b"A\x00B")
            second.delete("test")
        add.assert_called_once()
        delete.assert_called_once()
        self.assertEqual((free.call_count, release.call_count), (3, 3))
