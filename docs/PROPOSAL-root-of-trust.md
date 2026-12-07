# A post-quantum root of trust for Charis

**Proposal · 6 December 2026 · Apple silicon macOS and AMD/Intel Windows and Linux**

Charis should be able to rewrite its robot adapter without gaining the power to install a new credential broker, approve its own deployment or change who is allowed to sign releases. That is the test for this design.

**Pin an offline post-quantum public root in a trusted installer. Give each installation a separate hardware identity. Require independent owner authorization for changes in authority.** All three platforms can verify the same signed releases using software. They differ in how they protect online signing keys and what they can prove to a remote verifier.

This supports the [project security goals](../goals.md) without changing the first [MVP milestones](MVP-IMPLEMENTATION-PLAN.md). The first CLI still trusts the owner account, OS and installed core. Its database remains plaintext and owner-mutable. Introduce the verifier before privileged installation or updates, and the hardware identity before enabling credentialed brokers.

## What we gain and what we still trust

Assume a hostile document has taken complete control of the model and any code it writes. The worker must have no direct network, credential, key, device, owner-command or installer access. Run privileged services under separate OS identities or equivalent enforced isolation. Protect their executables, dependencies, configuration, IPC endpoints and state against worker writes. A signed Python entry point that imports worker-writable code breaks this boundary.

| Attack | Control | Remaining exposure |
|---|---|---|
| Copy the state directory to a second machine | Require a fresh proof from the enrolled hardware key | Plaintext records can still leak. Disk and backup encryption are separate controls. |
| Replace a release or loosen policy | Verify the role, scope, artifact digest, signatures and version before activation | A replaced verifier can lie. Protect the installer through OS controls and trusted provisioning. |
| Turn a web page or memory into an approval | Accept grants only from the owner channel and bind each to the precise operation | The owner can still be misled. A signature cannot establish that a claim is true. |
| Restore an old database and grant ledger | Compare with an independently retained sequence and digest | A purely local snapshot can roll back both data and local checks. |
| Compromise a running broker | Separate signing roles, cap grants and keep high-value credentials on an independent verifier where warranted | An attacker can invoke keys available to that broker. Boot measurements cannot rule this out. |

A compromised kernel or administrator can subvert local enforcement. To defend a particular secret against that threat, place the secret and the decision to use it outside the host. No claim of end-to-end quantum resistance extends to firmware, vendor attestation chains, WebAuthn or external APIs merely because Charis verifies ML-DSA.

## Authorities and enrollment

1. **Offline root and release delegates.** Provision the initial root fingerprint through a trusted installer and verify it against a separately held copy. Never learn it from the first update server response. The offline root delegates distinct scopes for the core, adapter packages, policy and recovery. The model and online broker hold no release private key. A single-owner installation can use an offline owner-controlled signer for reviewed adapter builds.
2. **Owner.** Pair a separate approval device or isolated owner service during installation. Pin its public key under an offline-authorized enrollment record. A trusted display renders the actual destination, content and consequences from the request. Use [WebAuthn](https://www.w3.org/TR/webauthn/) with user verification and a fresh challenge bound to those bytes for interactive authentication. For durable grants, enrollment and policy changes require a separate owner ML-DSA signature. A normal security-key touch alone provides no assurance about what was displayed.
3. **Device.** Generate a hardware key locally and prove possession over an enrollment challenge. Bind its public key, operational ML-DSA public key, installation ID, allowed roles and protection level in the owner-approved enrollment record. Record whether hardware provenance was independently attested or only checked locally. Possession alone cannot prove where a key lives.

Only the broker exposes typed operations such as approving a particular send or recording a checkpoint. Never expose arbitrary signing, unsealing or shell execution to a worker. Authenticate the IPC peer and enforce policy on every call. Keep the always-on device key separate from interactive owner keys.

## Cryptographic requirements

These are proposed Charis policy choices. The NIST standards define algorithms and parameter sets. They do not mandate these role assignments.

| Purpose | Required profile |
|---|---|
| Offline root, recovery and delegation metadata | [FIPS 204 ML-DSA-87](https://csrc.nist.gov/pubs/fips/204/final). Keep private material offline with a separately secured recovery copy. Evaluate [FIPS 205 SLH-DSA](https://csrc.nist.gov/pubs/fips/205/final) for an independent recovery design before adding another implementation. |
| Release manifests, owner grants, policy and audit checkpoints | ML-DSA-65 minimum under the correct delegated key. Reject classical-only signatures even during recovery. |
| Hardware-bound operational proofs | Require ML-DSA-65. Where the hardware identity is classical, also require its signature over the same canonical request. ECDSA P-256 is permissible only as a companion in this profile. Require both pinned keys. |
| Hashes and encrypted records | SHA-384 by default, SHA-512 where the profile specifies it. For new encrypted storage use AES-256-GCM with unique nonces per key and authenticated record identity and version. Keep encryption and signing keys separate. |
| Confidential exchanges with a future remote broker | Use a reviewed hybrid transport with [FIPS 203 ML-KEM-768](https://csrc.nist.gov/pubs/fips/203/final) or ML-KEM-1024 plus a classical exchange. Require authenticated peers separately. Block sensitive transfers requiring this profile if negotiation fails. |

Use maintained providers and interoperable test vectors. [OpenSSL 3.5 ML-DSA](https://docs.openssl.org/3.5/man7/EVP_SIGNATURE-ML-DSA/) is a portable software path for a small verifier outside the standard-library MVP. Use pure ML-DSA over the canonical envelope, with an explicit artifact digest inside it. Do not interchange pure ML-DSA, HashML-DSA and signing arbitrary precomputed hashes.

Specify a single deterministic encoding such as [RFC 8949 deterministic CBOR](https://www.rfc-editor.org/rfc/rfc8949.html#section-4.2) with a strict schema, bounded integer fields, no floats and no duplicate keys. Sign the purpose, schema version, suite, required key IDs, authority epoch, audience, payload and freshness fields. Separate release, approval, enrollment and checkpoint purposes. Reject unknown suites, duplicate signatures, wrong roles and missing components. The verifier selects acceptable suites from pinned policy. An incoming envelope cannot negotiate away a signature. A suite transition requires authorization under the existing root rules and proof under the replacement rules.

## Platform implementation

| Target | Device key and signing path | Optional evidence for a separate verifier |
|---|---|---|
| Apple silicon, macOS 26+ | Use a small Swift helper with [CryptoKit SecureEnclave.MLDSA65](https://developer.apple.com/documentation/cryptokit/secureenclave/mldsa65/privatekey/signature%28for%3A%29). Protect the saved key representation and restrict helper access. Verify exact deployment entitlements, restart and lock behavior. | [Managed Device Attestation](https://support.apple.com/en-euro/guide/security/sec8a37b4cb2/web) on macOS 14+ via device management or ACME can report device properties including Secure Boot configuration. [App Attest](https://developer.apple.com/videos/play/wwdc2026/201/) on macOS 27+ is an additional candidate for a supported packaged app. |
| AMD or Intel, Windows | Use CNG NCrypt with the [Microsoft Platform Crypto Provider](https://learn.microsoft.com/en-us/windows/win32/seccertenroll/cng-key-storage-providers) for a non-exportable TPM 2.0 signing key. Use a restricted service and software ML-DSA alongside it. Protect the software seed with a TPM-backed wrapping key where supported. | [TPM key attestation](https://learn.microsoft.com/en-us/windows-server/identity/ad-ds/manage/component-updates/tpm-key-attestation) and [measured boot health attestation](https://learn.microsoft.com/en-us/windows/security/operating-system-security/system-security/protect-high-value-assets-by-controlling-the-health-of-windows-10-based-devices) answer different questions. Check provisioning, algorithm and service requirements independently. |
| AMD or Intel, Linux | Use TPM2-TSS through [tpm2-openssl](https://github.com/tpm2-software/tpm2-openssl) for a fixed TPM signing key. Use software ML-DSA with a separate wrapping secret [sealed to the TPM](https://docs.kernel.org/security/keys/trusted-encrypted.html). Restrict TPM access to the broker. | Verify a fresh [TPM quote](https://tpm2-tools.readthedocs.io/en/latest/man/tpm2_quote.1/) and replay the measured boot event log against expected PCR values. Add IMA only with a tested measurement policy covering the intended files. |

**The portable guarantee is post-quantum verification.** Do not assume a TPM can execute ML-DSA because a library exposes it. The PC design combines hardware possession today with quantum-resistant software signatures. Once unwrapped, the software key can be stolen from a compromised signer. A future attacker who can forge the classical component and has stolen the software key defeats both. If policy requires hardware-confined ML-DSA, deny that operation or route it to a separately qualified signer.

Probe the real service account and sandbox on each machine. Check the selected provider, available algorithms, key attributes and a sign/verify challenge. Test whether copied key material works elsewhere. On earlier Macs evaluate a Secure Enclave classical companion plus software ML-DSA under the same constraints as PCs. A missing TPM, disabled enclave or unavailable required algorithm leaves offline review and public verification available. Never silently substitute a software device identity. Virtual TPMs need an explicit trust decision about the hypervisor.

### Evidence from the development Mac

On 6 December 2026, an arm64 Mac running macOS 27.2 with the 27.2 SDK exposed the Secure Enclave ML-DSA-65 API with a macOS 26 availability annotation. A temporary Swift probe inside the development sandbox reported `isAvailable == false` and `noSEP`. Outside that sandbox, key creation succeeded, a 3,309-byte signature verified and a one-byte change failed verification. No key representation was saved. This confirms the API path in that process. It does not establish where every computation executes, remote attestability of that key, or availability to a deployed daemon. See [Apple’s CryptoKit overview](https://developer.apple.com/videos/play/wwdc2025/314/).

Separately, Homebrew OpenSSL 4.1.0 generated temporary ML-DSA-65 and ML-DSA-87 keys, signed synthetic messages and rejected changed messages for both. The system command resolved to LibreSSL 3.3.6. Pin the provider rather than relying on PATH.

### ML-DSA-65 interoperability on 6 December 2026

**Both directions passed on the same Mac.** Each signer generated an independent temporary key and signed the same 46 UTF-8 bytes, `{"artifact":"charis-test-adapter","version":1}`, without a trailing newline. Both used pure ML-DSA-65 with an empty context and no external prehash. Each verifier checked the original and three independent negative controls.

| Signer | Verifier | Original | One message bit flipped | One signature bit flipped | Wrong public key |
|---|---|---|---|---|---|
| CryptoKit `SecureEnclave.MLDSA65.PrivateKey` | Homebrew OpenSSL 4.1.0 | Accepted | Rejected | Rejected | Rejected |
| Homebrew OpenSSL 4.1.0 | CryptoKit `MLDSA65.PublicKey` | Accepted | Rejected | Rejected | Rejected |

The Secure Enclave API performed the private-key operation in the first row. In the reverse direction, CryptoKit verified the OpenSSL signature using the imported public key, including inside the sandbox with no enclave access. Verification requires no private key or enclave access. The test provides no evidence of hardware execution for public verification.

**Only the public key encoding changed.** CryptoKit used a 1,952-byte raw public key. OpenSSL used a 1,974-byte DER SubjectPublicKeyInfo with the ML-DSA-65 algorithm identifier (`2.16.840.1.101.3.4.3.18`). The probe wrapped the Apple key for OpenSSL and checked the exact DER header and length before extracting the OpenSSL key for CryptoKit. Use a strict ASN.1 decoder in production. Both consumed the same 3,309-byte signature format without conversion.

To repeat the check, use OpenSSL `genpkey -algorithm ML-DSA-65`, `pkey -pubout -outform DER` and `pkeyutl -sign -rawin`. Import the decoded public key with `MLDSA65.PublicKey(rawRepresentation:)` and call `isValidSignature(_:for:)`. For the other direction, call `signature(for:)` on a fresh Secure Enclave key outside the development sandbox and run `openssl pkeyutl -verify -rawin -pubin -keyform DER -inkey se.der -sigfile se.sig -in manifest`. Repeat with each mutation and the other signer's public key.

This establishes signature interoperability for one fixture. Windows and Linux hardware, nonempty contexts, the production envelope, remote attestation and persistent key recovery remain untested.

## How the brokers enforce authority

### Sending a message

The broker resolves the recipient and freezes the exact message and attachments. It renders them for review and binds their digests, destination, action, assignment, installation, policy epoch, expiry, nonce and use limit into the approval. The owner service signs the approved envelope. A scheduled action instead needs a previously signed delegation covering the destination, permitted data, budget and time window.

Recheck policy and revocation at execution. Atomically reserve the nonce and record the pending operation before sending the frozen bytes. Reject concurrent reuse. If the process crashes after transmission and the provider cannot confirm delivery, mark the outcome unknown and require reconciliation before retrying. A signed grant cannot guarantee exactly-once external effects.

### Installing an agent-generated adapter

Build and test in isolation. Bind the exact artifact digest, dependencies, target platform, allowed capabilities, version and expiration to a signed release manifest. Require a separate owner deployment grant for that digest and target. An adapter signer cannot authorize changes to the broker or policy. Install from verified staging into a protected versioned directory, switch atomically and recheck at launch. Keep the adapter confined after installation.

Use [The Update Framework](https://theupdateframework.io/docs/security/) for update metadata, delegation, expiry and rollback checks where supported. Independently enforce the pinned ML-DSA manifest before activation. Do not assume a TUF client supports ML-DSA or allow its metadata to replace the Charis root. A recovery release can restore prior code only through a newly authorized manifest with a higher sequence.

### Preserving memory and audit evidence

Keep owner decisions, model inferences and external observations distinct in the [memory design](PROPOSAL-memory-architecture.md). Preserve source references and signed corrections. A device checkpoint establishes what was recorded. Only a valid owner grant can confer authority.

Chain events by digest and periodically sign the installation, epoch, sequence, previous checkpoint and current chain head. Optionally send only the checkpoint to an owner-controlled witness that rejects conflicting histories and decreasing sequences. Retain independent version floors for releases and revocations too. Detect truncation up to the last witnessed checkpoint. Keep the unwitnessed interval visible. If a required witness is unreachable, suspend operations that require current rollback evidence and keep local review available.

## When attestation earns its cost

Add attestation when an independent credential or deployment broker can refuse access. For a single offline installation, prioritize confinement, protected installation and signed grants. Vendor services add connectivity, privacy and provisioning costs.

The verifier issues a fresh challenge, validates the evidence chain and freshness, checks the enrolled identity and expected configuration, and binds the result to the requesting session and operation. Where the platform cannot bind evidence to the operational key, treat the evidence as a separate posture signal. Reject stale, mismatched or incomplete evidence for actions requiring that assurance. Issue a short-lived, narrow capability or execute the operation remotely. Never return the underlying API credential to the worker.

Maintain approved boot baselines across OS updates. A valid boot measurement does not identify every loaded Python module or prove that the live process remains uncompromised. No common Apple and PC interface supplies that guarantee.

## Recovery and acceptance gates

Rotate roots with signatures meeting both the old and new policies. Pre-provision a separately protected offline recovery authority for loss of the primary root. Revoke a lost device, advance the authority epoch, invalidate outstanding grants and enroll fresh keys. Back up data encryption keys separately if records must survive hardware loss. Test recovery before tying unsealing to boot measurements. If all trusted recovery paths are lost, require explicit re-provisioning from trusted media and mark the break in audit continuity.

| Stage | Evidence required before enabling it |
|---|---|
| Offline verifier | Shared fixtures pass across providers and OSes. Reject modified bytes, wrong roles, signature stripping, unsupported suites, stale roots and rollback. |
| Privileged broker | On Apple silicon and on both AMD and Intel under Windows and Linux, test service confinement, missing hardware, key migration, reboot, lock, OS update and replacement hardware. Record each result separately. |
| Owner actions | Hostile memory, an altered recipient, concurrent replay, expiry, revocation and a crash after sending cannot cause an unauthorized retry. |
| Deployment | Reject a valid adapter signature over a core update, a swapped dependency, an old signed manifest and a changed artifact after approval. Exercise interrupted activation and offline recovery. |
| Independent verification | Replay old evidence, substitute a second device, change the boot baseline, restore an old database and disconnect the witness. Verify each affected privilege closes while local review remains usable. |

Next, repeat the Mac interoperability checks with the canonical release envelope and run the same fixtures on Windows and Linux before investing in platform-specific attestation infrastructure.
