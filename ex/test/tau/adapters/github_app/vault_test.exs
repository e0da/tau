defmodule Tau.Adapters.GitHubApp.VaultTest do
  use ExUnit.Case, async: true

  alias Tau.Adapters.GitHubApp.Vault

  setup_all do
    rsa_key = :public_key.generate_key({:rsa, 2048, 65_537})
    pem_entry = :public_key.pem_entry_encode(:RSAPrivateKey, rsa_key)
    pem = :public_key.pem_encode([pem_entry])

    pkcs8_entry = :public_key.pem_entry_encode(:PrivateKeyInfo, rsa_key)
    pkcs8_pem = :public_key.pem_encode([pkcs8_entry])

    {:RSAPrivateKey, _, modulus, public_exp, _, _, _, _, _, _, _} = rsa_key
    public_key = {:RSAPublicKey, modulus, public_exp}
    pub_pem = :public_key.pem_encode([:public_key.pem_entry_encode(:RSAPublicKey, public_key)])

    ec_key = :public_key.generate_key({:namedCurve, :secp256r1})
    ec_pem = :public_key.pem_encode([:public_key.pem_entry_encode(:ECPrivateKey, ec_key)])

    {:ok,
     pem: pem, pkcs8_pem: pkcs8_pem, pub_pem: pub_pem, ec_pem: ec_pem, public_key: public_key}
  end

  test "sign_app_jwt produces a valid RS256 JWT verifiable with :public_key.verify/4", %{
    pem: pem,
    public_key: public_key
  } do
    now = 1_760_000_000
    assert {:ok, jwt} = Vault.sign_app_jwt("12345", pem, now)

    [header_b64, payload_b64, sig_b64] = String.split(jwt, ".")
    signing_input = header_b64 <> "." <> payload_b64

    assert {:ok, header_json} = Base.url_decode64(header_b64, padding: false)
    assert {:ok, payload_json} = Base.url_decode64(payload_b64, padding: false)
    assert {:ok, signature} = Base.url_decode64(sig_b64, padding: false)

    assert JSON.decode!(header_json) == %{"alg" => "RS256", "typ" => "JWT"}

    assert JSON.decode!(payload_json) == %{
             "iss" => "12345",
             "iat" => now - 60,
             "exp" => now + 540
           }

    assert :public_key.verify(signing_input, :sha256, signature, public_key)
  end

  test "sign_app_jwt accepts PKCS#8 RSA and rejects ECDSA, RSAPublicKey, invalid PEM, or empty app_id",
       %{pkcs8_pem: pkcs8_pem, pub_pem: pub_pem, ec_pem: ec_pem, public_key: public_key} do
    assert {:ok, jwt} = Vault.sign_app_jwt("12345", pkcs8_pem, 1_760_000_000)
    [header_b64, payload_b64, sig_b64] = String.split(jwt, ".")
    assert {:ok, signature} = Base.url_decode64(sig_b64, padding: false)
    assert :public_key.verify(header_b64 <> "." <> payload_b64, :sha256, signature, public_key)

    assert {:error, :invalid_pem} == Vault.sign_app_jwt("12345", ec_pem, 1_760_000_000)
    assert {:error, :invalid_pem} == Vault.sign_app_jwt("12345", pub_pem, 1_760_000_000)
    assert {:error, :invalid_pem} == Vault.sign_app_jwt("12345", "not-a-pem", 1_760_000_000)
    assert {:error, :invalid_jwt_args} == Vault.sign_app_jwt("", "pem", 1_760_000_000)
  end

  test "mint_installation_token scopes request to single repository via injectable HTTP", %{
    pem: pem
  } do
    http_fn = fn url, headers, body ->
      assert url == "https://api.github.com/app/installations/999/access_tokens"

      assert Enum.any?(headers, fn {k, v} ->
               k == "authorization" and String.starts_with?(v, "Bearer ")
             end)

      decoded = JSON.decode!(body)
      assert decoded["repositories"] == ["repo"]
      assert decoded["permissions"] == %{"contents" => "write"}

      {:ok, 201,
       JSON.encode!(%{
         "token" => "test-ephemeral-token-123",
         "expires_at" => "2026-12-20T18:00:00Z"
       })}
    end

    assert {:ok, %{token: "test-ephemeral-token-123", expires_at: "2026-12-20T18:00:00Z"}} ==
             Vault.mint_installation_token(
               "12345",
               pem,
               "999",
               "example/repo",
               %{"contents" => "write"},
               http_fn: http_fn,
               now_unix: 1_760_000_000
             )
  end

  test "mint_installation_token rejects invalid args, repo format, and HTTP errors", %{pem: pem} do
    perms = %{"contents" => "write"}

    assert {:error, :invalid_mint_args} ==
             Vault.mint_installation_token("12345", pem, "999", "example/repo", %{},
               http_fn: fn _, _, _ -> {:ok, 201, "{}"} end
             )

    assert {:error, :invalid_installation_id} ==
             Vault.mint_installation_token("12345", pem, "999/../../x", "example/repo", perms,
               http_fn: fn _, _, _ -> {:ok, 201, "{}"} end
             )

    assert {:error, :invalid_repo} ==
             Vault.mint_installation_token("12345", pem, "999", "not-a-repo", perms,
               http_fn: fn _, _, _ -> {:ok, 201, "{}"} end
             )

    assert {:error, :invalid_repo} ==
             Vault.mint_installation_token("12345", pem, "999", "example/..", perms,
               http_fn: fn _, _, _ -> {:ok, 201, "{}"} end
             )

    assert {:error, :invalid_broker_response} ==
             Vault.mint_installation_token("12345", pem, "999", "example/repo", perms,
               http_fn: fn _, _, _ -> {:ok, 201, nil} end
             )

    assert {:error, {:github_http_error, 403}} ==
             Vault.mint_installation_token("12345", pem, "999", "example/repo", perms,
               http_fn: fn _, _, _ -> {:ok, 403, ~s({"message":"forbidden"})} end
             )

    assert {:error, :invalid_broker_response} ==
             Vault.mint_installation_token("12345", pem, "999", "example/repo", perms,
               http_fn: fn _, _, _ -> {:ok, 201, "{}"} end
             )

    assert {:error, :econnrefused} ==
             Vault.mint_installation_token("12345", pem, "999", "example/repo", perms,
               http_fn: fn _, _, _ -> {:error, :econnrefused} end
             )

    assert {:error, :http_request_failed} ==
             Vault.mint_installation_token("12345", pem, "999", "example/repo", perms,
               api_base: "http://127.0.0.1:1"
             )
  end
end
