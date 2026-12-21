package schemas

import "list"

// Threat Modeling as Code (TMaC) & Crypto-Agile Policy schema (e0da/tau#674).
//
// Prior art:
//   - Information-Flow Label Lattice: Denning (CACM 1976), Bell-LaPadula, FIPS 199.
//   - Threat Modeling as Code: STRIDE (Shostack, 2014), CUE policy-as-code.
//   - Post-Quantum Cryptography Floor: NIST FIPS 203 (ML-KEM), FIPS 204 (ML-DSA),
//     FIPS 205 (SLH-DSA), NIST SP 800-57, NIST IR 8547, CNSA 2.0, OpenSSH hybrid PQC.
//
// Keep domain-specific private classification labels strictly in overlays via
// #DataClassExtension so public tau schemas never leak private terminology.

// ---------------------------------------------------------------------------
// 1. Data & Metadata Classification Lattice
// ---------------------------------------------------------------------------

#DataClass:
	"public" |
		"internal" |
		"confidential" |
		"restricted" |
		"secret"

#DataClassRank: {
	public:       0
	internal:     1
	confidential: 2
	restricted:   3
	secret:       4
}

// Overlay extension point: custom domain labels map onto a base #DataClass
// so they inherit all mandatory floor controls without modifying public tau.
#DataClassExtension: close({
	label:       =~"^[a-z][a-z0-9_]*$"
	maps_to:     #DataClass
	description: string & !=""
})

#EncryptionInTransit:
	"none" |
		"tls13" |
		"tls13_hybrid_pqc" |
		"wireguard" |
		"ssh_hybrid_pqc"

#EncryptionAtRest:
	"none" |
		"aes256_gcm" |
		"chacha20_poly1305" |
		"host_vault"

// Compile-time control invariants for any store, route, bus topic, or sink.
// Controls are enforced against the lattice join max(data_class, metadata_class).
#DataHandlingPolicy: close({
	data_class:               #DataClass
	metadata_class:           #DataClass
	persist_in_journal:       bool
	log_redacted:             bool
	encryption_in_transit:    #EncryptionInTransit
	encryption_at_rest:       #EncryptionAtRest
	allow_local_fs_for_fleet: bool

	_effective_rank: list.Max([#DataClassRank[data_class], #DataClassRank[metadata_class]])

	if _effective_rank >= 4 {
		persist_in_journal:       false
		log_redacted:             true
		encryption_in_transit:    "tls13_hybrid_pqc" | "wireguard" | "ssh_hybrid_pqc"
		encryption_at_rest:       "aes256_gcm" | "chacha20_poly1305" | "host_vault"
		allow_local_fs_for_fleet: false
	}

	if _effective_rank == 3 {
		log_redacted:          true
		encryption_in_transit: "tls13" | "tls13_hybrid_pqc" | "wireguard" | "ssh_hybrid_pqc"
		encryption_at_rest:    "aes256_gcm" | "chacha20_poly1305" | "host_vault"
	}

	if _effective_rank == 2 {
		encryption_in_transit: "tls13" | "tls13_hybrid_pqc" | "wireguard" | "ssh_hybrid_pqc"
	}
})

// ---------------------------------------------------------------------------
// 2. Crypto-Agile Policy Floors (NIST FIPS 203/204/205, SP 800-57 & CNSA 2.0)
// ---------------------------------------------------------------------------

#CryptoFloorId: =~"^crypto\\.[a-z][a-z0-9_]*$"

#CryptoAlgorithmClass:
	"symmetric_aead" |
		"hash" |
		"mac" |
		"kdf" |
		"key_exchange" |
		"signature" |
		"transport"

#CryptoControlScope: "owned" | "external_assumption"

#CryptoStandard:
	"NIST_FIPS_197" |
		"NIST_FIPS_180_4" |
		"NIST_FIPS_202" |
		"NIST_FIPS_203" |
		"NIST_FIPS_204" |
		"NIST_FIPS_205" |
		"NIST_SP_800_57" |
		"NIST_IR_8547" |
		"CNSA_2_0" |
		"RFC_8439" |
		"RFC_8446" |
		"RFC_9106" |
		"OPENSSH_HYBRID_PQC"

// Approved classical floors (weak primitives such as MD5, SHA-1, DES, 3DES,
// RC4, ECB, PKCS1v15, and ssh-rsa are structurally excluded).
#ClassicalPrimitive:
	"AES-256-GCM" |
		"ChaCha20-Poly1305" |
		"SHA-256" |
		"SHA-384" |
		"SHA-512" |
		"BLAKE3" |
		"HMAC-SHA256" |
		"HMAC-SHA384" |
		"HMAC-SHA512" |
		"HKDF-SHA256" |
		"HKDF-SHA384" |
		"Argon2id" |
		"X25519" |
		"Ed25519" |
		"TLS-1.3" |
		"RS256-RSA2048+"

// Approved PQC / hybrid transition targets (NIST FIPS 203/204/205, CNSA 2.0).
#PqcHybridTarget:
	"AES-256-GCM" |
		"ChaCha20-Poly1305" |
		"SHA-384" |
		"SHA-512" |
		"BLAKE3" |
		"HMAC-SHA384" |
		"HMAC-SHA512" |
		"HKDF-SHA384" |
		"Argon2id" |
		"X25519MLKEM768" |
		"ML-KEM-1024" |
		"mlkem768x25519-sha256" |
		"sntrup761x25519-sha512" |
		"Ed25519+ML-DSA-65" |
		"ML-DSA-87" |
		"SLH-DSA-SHA2-256s"

#CryptoFloor: close({
	algorithm_class:     #CryptoAlgorithmClass
	control_scope:       #CryptoControlScope
	min_classical_floor: #ClassicalPrimitive
	pqc_target:          #PqcHybridTarget
	min_security_bits:   int & >=112
	standards:           [#CryptoStandard, ...#CryptoStandard]
	banned_primitives:   [...(string & !="")]
	max_ttl_seconds?:    int & >0
	sunset_trigger?:     string & !=""
	description:         string & !=""

	// 112-bit classical strength (e.g., RSA-2048 per NIST SP 800-57) is ONLY
	// permitted for tracked external platform assumptions; owned floors require >= 128 bits.
	if control_scope == "owned" {
		min_security_bits: >=128
	}

	// 256-bit key/output floor for symmetric AEAD, MAC, and KDF.
	// Hash collision resistance is >= 128 bits (SHA-256: 128-bit collision / 256-bit preimage).
	if algorithm_class == "symmetric_aead" || algorithm_class == "mac" || algorithm_class == "kdf" {
		min_security_bits: >=256
	}

	// External platform mandates (e.g., GitHub App RS256 JWTs) must never be
	// falsely asserted as locally owned and must declare a sunset trigger.
	if min_classical_floor == "RS256-RSA2048+" {
		control_scope:   "external_assumption"
		sunset_trigger!: string & !=""
	}

	if control_scope == "external_assumption" {
		sunset_trigger!: string & !=""
	}
})

// ---------------------------------------------------------------------------
// 3. Threat Bindings (STRIDE)
// ---------------------------------------------------------------------------

#ThreatControlId: =~"^threat\\.[a-z][a-z0-9_]*$"
#BoundaryRef:     =~"^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)+$"

#StrideCategory:
	"spoofing" |
		"tampering" |
		"repudiation" |
		"information_disclosure" |
		"denial_of_service" |
		"elevation_of_privilege"

#VerificationMechanism:
	"cue_invariant" |
		"ast_policy" |
		"quint_invariant" |
		"conformance_test" |
		"review_lens" |
		"runtime_monitor"

#ThreatControl: close({
	id:                     #ThreatControlId
	stride:                 #StrideCategory
	title:                  string & !=""
	min_data_class:         #DataClass
	trust_boundary?:        #BoundaryRef
	verification_mechanism: #VerificationMechanism
	enforced_by:            string & !=""
	mitigation:             string & !=""
	crypto_floor_ref?:      #CryptoFloorId
})

// ---------------------------------------------------------------------------
// 4. Security Model Registry & Tau Baseline Policy
// ---------------------------------------------------------------------------

#SecurityModel: close({
	data_class_extensions: {[string]: #DataClassExtension}
	crypto_floors:         {[#CryptoFloorId]: #CryptoFloor}
	_known_floor_ids:      or([for fk, _ in crypto_floors {fk}])
	threat_controls: {
		[#ThreatControlId]~(K,_): #ThreatControl & {
			id:                K
			crypto_floor_ref?: _known_floor_ids
		}
	}
})

security_model: #SecurityModel & {
	data_class_extensions: {}

	crypto_floors: {
		"crypto.symmetric_aead": {
			algorithm_class:     "symmetric_aead"
			control_scope:       "owned"
			min_classical_floor: "AES-256-GCM"
			pqc_target:          "AES-256-GCM"
			min_security_bits:   256
			standards:           ["NIST_FIPS_197", "RFC_8439", "CNSA_2_0"]
			banned_primitives:   ["DES", "3DES", "RC4", "ECB", "AES-128-ECB", "unauthenticated-CBC"]
			description:         "Authenticated encryption with 256-bit keys (AES-256-GCM or ChaCha20-Poly1305) and unique 96-bit nonces."
		}
		"crypto.hashing": {
			algorithm_class:     "hash"
			control_scope:       "owned"
			min_classical_floor: "SHA-256"
			pqc_target:          "SHA-384"
			min_security_bits:   128
			standards:           ["NIST_FIPS_180_4", "NIST_SP_800_57", "CNSA_2_0"]
			banned_primitives:   ["MD5", "SHA-1"]
			description:         "SHA-256 floor (128-bit collision / 256-bit preimage resistance per NIST SP 800-57; SHA-384/SHA-512/BLAKE3 for long-term commitments); MD5 and security-relevant SHA-1 banned."
		}
		"crypto.mac": {
			algorithm_class:     "mac"
			control_scope:       "owned"
			min_classical_floor: "HMAC-SHA256"
			pqc_target:          "HMAC-SHA384"
			min_security_bits:   256
			standards:           ["NIST_FIPS_180_4", "CNSA_2_0"]
			banned_primitives:   ["HMAC-MD5", "HMAC-SHA1"]
			description:         "HMAC-SHA256 minimum floor with SHA-384/512 target for CNSA 2.0 alignment."
		}
		"crypto.kdf": {
			algorithm_class:     "kdf"
			control_scope:       "owned"
			min_classical_floor: "HKDF-SHA256"
			pqc_target:          "HKDF-SHA384"
			min_security_bits:   256
			standards:           ["NIST_FIPS_180_4", "RFC_9106", "CNSA_2_0"]
			banned_primitives:   ["PBKDF2-SHA1", "MD5-KDF"]
			description:         "HKDF-SHA256+ for key derivation and Argon2id for password hashing."
		}
		"crypto.key_exchange": {
			algorithm_class:     "key_exchange"
			control_scope:       "owned"
			min_classical_floor: "X25519"
			pqc_target:          "X25519MLKEM768"
			min_security_bits:   128
			standards:           ["NIST_FIPS_203", "NIST_IR_8547", "CNSA_2_0"]
			banned_primitives:   ["RSA-1024", "PKCS1v15", "DH-1024"]
			description:         "Hybrid X25519MLKEM768 (FIPS 203) transitioning to ML-KEM-1024 for CNSA 2.0 maximal tier."
		}
		"crypto.signatures": {
			algorithm_class:     "signature"
			control_scope:       "owned"
			min_classical_floor: "Ed25519"
			pqc_target:          "Ed25519+ML-DSA-65"
			min_security_bits:   128
			standards:           ["NIST_FIPS_204", "NIST_FIPS_205", "NIST_IR_8547", "CNSA_2_0"]
			banned_primitives:   ["ssh-rsa", "PKCS1v15", "DSA", "ECDSA-SHA1"]
			description:         "Crypto-agile signature envelopes targeting Hybrid Ed25519+ML-DSA-65 (FIPS 204), ML-DSA-87, with SLH-DSA (FIPS 205) fallback."
		}
		"crypto.transport_ssh": {
			algorithm_class:     "transport"
			control_scope:       "owned"
			min_classical_floor: "TLS-1.3"
			pqc_target:          "mlkem768x25519-sha256"
			min_security_bits:   128
			standards:           ["RFC_8446", "NIST_FIPS_203", "OPENSSH_HYBRID_PQC"]
			banned_primitives:   ["TLS-1.0", "TLS-1.1", "ssh-rsa", "diffie-hellman-group1-sha1"]
			description:         "TLS 1.3 with hybrid X25519MLKEM768 and OpenSSH hybrid mlkem768x25519-sha256 / sntrup761x25519-sha512."
		}
		"crypto.github_app_jwt": {
			algorithm_class:     "signature"
			control_scope:       "external_assumption"
			min_classical_floor: "RS256-RSA2048+"
			pqc_target:          "Ed25519+ML-DSA-65"
			min_security_bits:   112
			standards:           ["NIST_SP_800_57", "NIST_IR_8547"]
			banned_primitives:   ["RSA-1024", "HS256", "none"]
			max_ttl_seconds:     600
			sunset_trigger:      "GitHub Apps API supports EdDSA or PQC JWT signing algorithms."
			description:         "External GitHub App JWT mandate: RS256 with RSA >= 2048 bits (112-bit NIST SP 800-57 strength) and strict <= 600s TTL."
		}
	}

	threat_controls: {
		"threat.weak_crypto_regression": {
			id:                     "threat.weak_crypto_regression"
			stride:                 "tampering"
			title:                  "Deprecated or weak cryptographic primitive introduced in Python code"
			min_data_class:         "internal"
			verification_mechanism: "ast_policy"
			enforced_by:            "py/tests/test_crypto_policy.py"
			mitigation:             "AST policy scan over py/tau forbids MD5, security-relevant SHA-1, DES, RC4, ECB, and PKCS1v15 unless explicitly audited."
			crypto_floor_ref:       "crypto.hashing"
		}
		"threat.secret_journal_leakage": {
			id:                     "threat.secret_journal_leakage"
			stride:                 "information_disclosure"
			title:                  "Secret credential persisted to unredacted logs or durable journal"
			min_data_class:         "secret"
			trust_boundary:         "trust_boundary.privileged_host"
			verification_mechanism: "cue_invariant"
			enforced_by:            "schemas/security_model.cue#DataHandlingPolicy"
			mitigation:             "CUE compile-time invariant requires persist_in_journal=false, log_redacted=true, and strong encryption for secret data."
			crypto_floor_ref:       "crypto.symmetric_aead"
		}
		"threat.harvest_now_decrypt_later": {
			id:                     "threat.harvest_now_decrypt_later"
			stride:                 "information_disclosure"
			title:                  "Long-lived confidential traffic harvested for future quantum decryption"
			min_data_class:         "confidential"
			verification_mechanism: "cue_invariant"
			enforced_by:            "schemas/security_model.cue#CryptoFloor"
			mitigation:             "Require NIST FIPS 203 hybrid PQC key exchange targets (X25519MLKEM768 / mlkem768x25519-sha256) in owned transport policies."
			crypto_floor_ref:       "crypto.key_exchange"
		}
	}
}
