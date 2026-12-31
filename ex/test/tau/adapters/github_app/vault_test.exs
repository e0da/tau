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

  describe "host-vault manifest loading and build_broker_fn/2" do
    setup do
      root =
        Path.join(
          System.tmp_dir!(),
          "tau_vault_test_#{System.unique_integer([:positive, :monotonic])}"
        )

      File.mkdir_p!(root)
      on_exit(fn -> File.rm_rf!(root) end)
      {:ok, tmp_root: root}
    end

    defp write_pem!(path, pem, mode) do
      File.mkdir_p!(Path.dirname(path))
      File.write!(path, pem)
      File.chmod!(path, mode)
      path
    end

    defp write_manifest!(vault_dir, manifest) do
      File.write!(Path.join(vault_dir, "apps.json"), JSON.encode!(manifest))
    end

    test "mints token when apps.json is keyed by principal ID with 0600 PEM and default permissions",
         %{tmp_root: tmp_root, pem: pem} do
      vault_dir = Path.join(tmp_root, "vault_by_principal")
      File.mkdir_p!(vault_dir)
      write_pem!(Path.join(vault_dir, "integrator.pem"), pem, 0o600)

      write_manifest!(vault_dir, %{
        "principal.integrator_app" => %{
          "app_id" => "12345",
          "installation_id" => "67890",
          "pem_path" => "integrator.pem",
          "repos" => ["example/repo"]
        }
      })

      parent = self()

      mint_fn = fn app_id, loaded_pem, installation_id, repo, permissions ->
        send(parent, {:minted, app_id, loaded_pem, installation_id, repo, permissions})
        {:ok, %{token: "ghs_minted_1", expires_at: "2026-12-24T12:00:00Z"}}
      end

      assert {:ok, broker_fn} = Vault.build_broker_fn(vault_dir, mint_fn: mint_fn)

      assert {:ok, %{token: "ghs_minted_1", expires_at: "2026-12-24T12:00:00Z"}} =
               broker_fn.("principal.integrator_app", "example/repo")

      assert_received {:minted, "12345", ^pem, "67890", "example/repo", permissions}

      assert permissions == %{
               "checks" => "read",
               "contents" => "write",
               "pull_requests" => "write"
             }

      refute permissions["checks"] == "write"
      refute Map.has_key?(permissions, "statuses")
    end

    test "Fleet CI mints only for the admitted App and scoped repo", %{
      tmp_root: tmp_root,
      pem: pem
    } do
      vault_dir = Path.join(tmp_root, "ci_app")
      File.mkdir_p!(vault_dir)
      write_pem!(Path.join(vault_dir, "ci.pem"), pem, 0o600)

      manifest = %{
        "app_id" => "12345",
        "installation_id" => "67890",
        "pem_path" => "ci.pem",
        "repos" => ["example/repo"]
      }

      write_manifest!(vault_dir, %{"principal.ci_app" => manifest})

      parent = self()

      mint_fn = fn app, _, _, repo, permissions ->
        send(parent, {:ci_mint, app, repo, permissions})
        {:ok, %{token: "scoped-token", expires_at: "2026-12-24T12:00:00Z"}}
      end

      assert {:ok, generic} = Vault.build_broker_fn(vault_dir, mint_fn: mint_fn)
      assert {:error, :ci_broker_only} = generic.("principal.ci_app", "example/repo")

      assert {:ok, broker} = Vault.build_ci_broker_fn(vault_dir, mint_fn: mint_fn)
      assert {:error, :ci_app_mismatch} = broker.("example/repo", 12_346)
      assert {:error, :repo_not_allowed} = broker.("example/other", 12_345)
      refute_received {:ci_mint, _, _, _}
      assert {:ok, %{token: "scoped-token"}} = broker.("example/repo", 12_345)
      assert_received {:ci_mint, "12345", "example/repo", %{"checks" => "write"}}

      broad = Map.put(manifest, "permissions", %{"checks" => "write", "contents" => "write"})
      write_manifest!(vault_dir, %{"principal.ci_app" => broad})
      assert {:ok, broker} = Vault.build_ci_broker_fn(vault_dir, mint_fn: mint_fn)
      assert {:error, :invalid_ci_app_permissions} = broker.("example/repo", 12_345)
      refute_received {:ci_mint, _, _, _}
    end

    test "mints token when apps.json is keyed by slug with explicit principal and custom permissions",
         %{tmp_root: tmp_root, pem: pem} do
      vault_dir = Path.join(tmp_root, "vault_by_slug")
      File.mkdir_p!(vault_dir)
      pem_abs = write_pem!(Path.join([vault_dir, "keys", "reviewer.pem"]), pem, 0o400)

      write_manifest!(vault_dir, %{
        "reviewer" => %{
          "principal" => "principal.reviewer_app",
          "app_id" => "54321",
          "installation_id" => "98765",
          "pem_path" => pem_abs,
          "repos" => ["example/repo", "example/other"],
          "permissions" => %{"checks" => "write", "contents" => "read"}
        }
      })

      parent = self()

      mint_fn = fn app_id, loaded_pem, installation_id, repo, permissions ->
        send(parent, {:minted, app_id, loaded_pem, installation_id, repo, permissions})
        {:ok, %{token: "ghs_minted_2", expires_at: "2026-12-24T13:00:00Z"}}
      end

      assert {:ok, broker_fn} = Vault.build_broker_fn(vault_dir, mint_fn: mint_fn)

      assert {:ok, %{token: "ghs_minted_2", expires_at: "2026-12-24T13:00:00Z"}} =
               broker_fn.("principal.reviewer_app", "example/other")

      assert_received {:minted, "54321", ^pem, "98765", "example/other",
                       %{"checks" => "write", "contents" => "read"}}
    end

    test "rejects unknown principal, disallowed repo, and malformed repo fail-closed", %{
      tmp_root: tmp_root,
      pem: pem
    } do
      vault_dir = Path.join(tmp_root, "vault_allowlist")
      File.mkdir_p!(vault_dir)
      write_pem!(Path.join(vault_dir, "app.pem"), pem, 0o600)

      write_manifest!(vault_dir, %{
        "principal.integrator_app" => %{
          "app_id" => "12345",
          "installation_id" => "67890",
          "pem_path" => "app.pem",
          "repos" => ["example/repo"]
        }
      })

      never_called = fn _, _, _, _, _ -> flunk("mint_fn should not be invoked") end
      assert {:ok, broker_fn} = Vault.build_broker_fn(vault_dir, mint_fn: never_called)

      assert {:error, :unknown_principal} ==
               broker_fn.("principal.other_app", "example/repo")

      assert {:error, :repo_not_allowed} ==
               broker_fn.("principal.integrator_app", "example/forbidden")

      assert {:error, :invalid_repo} ==
               broker_fn.("principal.integrator_app", "../escape")
    end

    test "rejects symlink vault_dir, apps.json, pem_path, and symlink intermediate directory", %{
      tmp_root: tmp_root,
      pem: pem
    } do
      real_vault = Path.join(tmp_root, "real_vault")
      File.mkdir_p!(real_vault)
      write_pem!(Path.join(real_vault, "app.pem"), pem, 0o600)

      write_manifest!(real_vault, %{
        "principal.integrator_app" => %{
          "app_id" => "12345",
          "installation_id" => "67890",
          "pem_path" => "app.pem",
          "repos" => ["example/repo"]
        }
      })

      # 1. Symlink vault_dir (with and without trailing slash)
      link_vault = Path.join(tmp_root, "link_vault")
      File.ln_s!(real_vault, link_vault)
      assert {:error, :symlink_not_allowed} == Vault.load_manifest(link_vault)
      assert {:error, :symlink_not_allowed} == Vault.load_manifest(link_vault <> "/")
      assert {:error, :symlink_not_allowed} == Vault.load_manifest(link_vault <> "/.")

      # 2. Symlink apps.json
      sym_manifest_dir = Path.join(tmp_root, "sym_manifest")
      File.mkdir_p!(sym_manifest_dir)
      write_pem!(Path.join(sym_manifest_dir, "app.pem"), pem, 0o600)
      File.ln_s!(Path.join(real_vault, "apps.json"), Path.join(sym_manifest_dir, "apps.json"))
      assert {:error, :symlink_not_allowed} == Vault.load_manifest(sym_manifest_dir)

      # 3. Symlink pem_path
      sym_pem_dir = Path.join(tmp_root, "sym_pem")
      File.mkdir_p!(sym_pem_dir)
      File.ln_s!(Path.join(real_vault, "app.pem"), Path.join(sym_pem_dir, "app.pem"))

      write_manifest!(sym_pem_dir, %{
        "principal.integrator_app" => %{
          "app_id" => "12345",
          "installation_id" => "67890",
          "pem_path" => "app.pem",
          "repos" => ["example/repo"]
        }
      })

      assert {:error, :symlink_not_allowed} == Vault.load_manifest(sym_pem_dir)

      # 4. Symlink intermediate directory inside vault_dir
      sym_sub_dir = Path.join(tmp_root, "sym_sub")
      File.mkdir_p!(sym_sub_dir)
      File.ln_s!(real_vault, Path.join(sym_sub_dir, "keys"))

      write_manifest!(sym_sub_dir, %{
        "principal.integrator_app" => %{
          "app_id" => "12345",
          "installation_id" => "67890",
          "pem_path" => "keys/app.pem",
          "repos" => ["example/repo"]
        }
      })

      assert {:error, :symlink_not_allowed} == Vault.load_manifest(sym_sub_dir)
    end

    test "rejects pem_path escaping vault_dir via .. or absolute path", %{
      tmp_root: tmp_root,
      pem: pem
    } do
      outside_pem = write_pem!(Path.join(tmp_root, "outside.pem"), pem, 0o600)
      vault_dir = Path.join(tmp_root, "vault_escape")
      File.mkdir_p!(vault_dir)

      for bad_path <- ["../outside.pem", "sub/../../outside.pem", outside_pem] do
        write_manifest!(vault_dir, %{
          "principal.integrator_app" => %{
            "app_id" => "12345",
            "installation_id" => "67890",
            "pem_path" => bad_path,
            "repos" => ["example/repo"]
          }
        })

        assert {:error, :pem_path_escapes_vault} == Vault.load_manifest(vault_dir)
      end
    end

    test "rejects group or world readable PEM permissions (0644, 0640, 0604)", %{
      tmp_root: tmp_root,
      pem: pem
    } do
      vault_dir = Path.join(tmp_root, "vault_perms")
      File.mkdir_p!(vault_dir)
      pem_file = Path.join(vault_dir, "app.pem")

      write_manifest!(vault_dir, %{
        "principal.integrator_app" => %{
          "app_id" => "12345",
          "installation_id" => "67890",
          "pem_path" => "app.pem",
          "repos" => ["example/repo"]
        }
      })

      for mode <- [0o644, 0o640, 0o604] do
        write_pem!(pem_file, pem, mode)
        assert {:error, :insecure_pem_permissions} == Vault.load_manifest(vault_dir)
      end
    end

    test "rejects missing apps.json, malformed JSON, and duplicate principal entries", %{
      tmp_root: tmp_root,
      pem: pem
    } do
      missing_dir = Path.join(tmp_root, "missing_manifest")
      File.mkdir_p!(missing_dir)
      assert {:error, :manifest_unavailable} == Vault.load_manifest(missing_dir)

      File.write!(Path.join(missing_dir, "apps.json"), "{not-json")
      assert {:error, :invalid_manifest} == Vault.load_manifest(missing_dir)

      write_pem!(Path.join(missing_dir, "app.pem"), pem, 0o600)

      write_manifest!(missing_dir, %{
        "principal.integrator_app" => %{
          "app_id" => "12345",
          "installation_id" => "67890",
          "pem_path" => "app.pem",
          "repos" => ["example/repo"]
        },
        "integrator_alias" => %{
          "principal" => "principal.integrator_app",
          "app_id" => "12345",
          "installation_id" => "67890",
          "pem_path" => "app.pem",
          "repos" => ["example/repo"]
        }
      })

      assert {:error, :duplicate_principal} == Vault.load_manifest(missing_dir)
    end

    test "rejects group or world writable vault_dir, intermediate directory, and apps.json", %{
      tmp_root: tmp_root,
      pem: pem
    } do
      vault_dir = Path.join(tmp_root, "vault_writable")
      File.mkdir_p!(Path.join(vault_dir, "keys"))
      write_pem!(Path.join([vault_dir, "keys", "app.pem"]), pem, 0o600)

      write_manifest!(vault_dir, %{
        "principal.integrator_app" => %{
          "app_id" => "12345",
          "installation_id" => "67890",
          "pem_path" => "keys/app.pem",
          "repos" => ["example/repo"]
        }
      })

      # Writable vault_dir (0777, 0775)
      for mode <- [0o777, 0o775] do
        File.chmod!(vault_dir, mode)
        assert {:error, :insecure_vault_permissions} == Vault.load_manifest(vault_dir)
      end

      File.chmod!(vault_dir, 0o700)

      # Writable apps.json (0666, 0664)
      manifest_path = Path.join(vault_dir, "apps.json")

      for mode <- [0o666, 0o664] do
        File.chmod!(manifest_path, mode)
        assert {:error, :insecure_manifest_permissions} == Vault.load_manifest(vault_dir)
      end

      File.chmod!(manifest_path, 0o644)

      # Writable intermediate directory (0777)
      keys_dir = Path.join(vault_dir, "keys")
      File.chmod!(keys_dir, 0o777)
      assert {:error, :insecure_vault_permissions} == Vault.load_manifest(vault_dir)

      File.chmod!(keys_dir, 0o755)
      assert {:ok, _} = Vault.load_manifest(vault_dir)
    end

    test "rejects corrupted or non-RSA PEM content at load_manifest/1 time", %{
      tmp_root: tmp_root,
      pub_pem: pub_pem,
      ec_pem: ec_pem
    } do
      vault_dir = Path.join(tmp_root, "vault_bad_pem")
      File.mkdir_p!(vault_dir)
      pem_file = Path.join(vault_dir, "app.pem")

      write_manifest!(vault_dir, %{
        "principal.integrator_app" => %{
          "app_id" => "12345",
          "installation_id" => "67890",
          "pem_path" => "app.pem",
          "repos" => ["example/repo"]
        }
      })

      for bad_pem <- ["not-a-valid-pem", pub_pem, ec_pem] do
        write_pem!(pem_file, bad_pem, 0o600)
        assert {:error, :invalid_pem} == Vault.load_manifest(vault_dir)
      end
    end

    test "defaults principal.review_app permissions to checks:write and pull_requests:write when omitted",
         %{tmp_root: tmp_root, pem: pem} do
      vault_dir = Path.join(tmp_root, "vault_review_default_perms")
      File.mkdir_p!(vault_dir)
      write_pem!(Path.join(vault_dir, "review.pem"), pem, 0o600)

      write_manifest!(vault_dir, %{
        "review" => %{
          "principal" => "principal.review_app",
          "app_id" => "54321",
          "installation_id" => "98765",
          "pem_path" => "review.pem",
          "repos" => ["example/repo"]
        }
      })

      parent = self()

      mint_fn = fn app_id, loaded_pem, installation_id, repo, permissions ->
        send(parent, {:minted, app_id, loaded_pem, installation_id, repo, permissions})
        {:ok, %{token: "ghs_review_1", expires_at: "2026-12-24T12:00:00Z"}}
      end

      assert {:ok, broker_fn} = Vault.build_broker_fn(vault_dir, mint_fn: mint_fn)

      assert {:ok, %{token: "ghs_review_1", expires_at: "2026-12-24T12:00:00Z"}} =
               broker_fn.("principal.review_app", "example/repo")

      assert_received {:minted, "54321", ^pem, "98765", "example/repo",
                       %{"checks" => "write", "pull_requests" => "write"}}
    end
  end
end
