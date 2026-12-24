defmodule Tau.Entrypoints.Journal.BrokerRouterTest do
  use ExUnit.Case, async: false

  import Plug.Conn
  import Plug.Test

  alias Tau.Composition.Journal
  alias Tau.Entrypoints.Journal.Router
  alias Tau.Entrypoints.Journal.Runtime
  alias Tau.Test.PgCluster

  @policy %{
    principals: %{
      "principal.human_sovereign" => %{
        kind: :human_sovereign,
        trust_boundary: "boundary.primary",
        capabilities: [:open_pr, :push_branch, :approve_pr, :arm_auto_merge, :bypass_protect_main]
      },
      "principal.integrator_app" => %{
        kind: :github_app,
        trust_boundary: "boundary.primary",
        capabilities: [:open_pr, :push_branch, :arm_auto_merge, :read_repo]
      },
      "principal.external_advisory_agent" => %{
        kind: :github_app,
        trust_boundary: "boundary.primary",
        capabilities: [:read_repo]
      },
      "principal.foreign_app" => %{
        kind: :github_app,
        trust_boundary: "boundary.external_org",
        capabilities: [:push_branch, :arm_auto_merge, :read_repo]
      }
    },
    repos: %{
      "example/repo" => %{trust_boundary: "boundary.primary", visibility: "public"},
      "private/repo" => %{trust_boundary: "boundary.primary", visibility: "private:org"}
    }
  }

  setup_all do
    cluster = PgCluster.start!()
    Journal.migrate!(cluster.conn)
    on_exit(fn -> PgCluster.stop!(cluster) end)

    opts =
      Router.init(
        conn: cluster.conn,
        auth_fn: fn conn ->
          case get_req_header(conn, "authorization") do
            ["Bearer good-token"] ->
              {:ok,
               %{visibilities: ["public", "private:org"], principal: "principal.integrator_app"}}

            ["Bearer public-only-integrator"] ->
              {:ok, %{visibilities: ["public"], principal: "principal.integrator_app"}}

            ["Bearer readonly-public"] ->
              {:ok, ["public"]}

            ["Bearer advisory-token"] ->
              {:ok, %{visibilities: ["public"], principal: "principal.external_advisory_agent"}}

            ["Bearer human-token"] ->
              {:ok,
               %{visibilities: ["public", "private:org"], principal: "principal.human_sovereign"}}

            ["Bearer foreign-token"] ->
              {:ok, %{visibilities: ["public"], principal: "principal.foreign_app"}}

            _ ->
              :error
          end
        end,
        authority_policy: @policy,
        broker_fn: fn _principal, _repo ->
          {:ok, %{token: "test-secret-never-log-me", expires_at: "2026-12-20T18:00:00Z"}}
        end
      )

    {:ok, db: cluster.conn, opts: opts}
  end

  test "POST /v1/broker/git-credential mints token and journals audit WITHOUT secret token", %{
    db: db,
    opts: opts
  } do
    body = JSON.encode!(%{"principal" => "principal.integrator_app", "repo" => "example/repo"})

    conn =
      conn(:post, "/v1/broker/git-credential", body)
      |> put_req_header("authorization", "Bearer good-token")
      |> put_req_header("content-type", "application/json")
      |> Router.call(opts)

    assert conn.status == 200
    resp = JSON.decode!(conn.resp_body)
    assert resp["username"] == "x-access-token"
    assert resp["password"] == "test-secret-never-log-me"
    assert resp["expires_at"] == "2026-12-20T18:00:00Z"

    records = Journal.query(db, ["public"], %{kind: "verdict"})
    assert length(records) == 1
    assert hd(records)["payload"]["event"] == "broker.git_credential.minted"
    refute String.contains?(JSON.encode!(records), "test-secret-never-log-me")
  end

  test "POST /v1/broker/git-credential rejects 401, 403 cross-boundary, and 422 malformed", %{
    opts: opts
  } do
    unauth =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo"})
      )
      |> Router.call(opts)

    assert unauth.status == 401

    cross =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.foreign_app","repo":"example/repo"})
      )
      |> put_req_header("authorization", "Bearer foreign-token")
      |> Router.call(opts)

    assert cross.status == 403
    assert JSON.decode!(cross.resp_body)["error"] == "cross_boundary_write_denied"

    bad =
      conn(:post, "/v1/broker/git-credential", ~s({"repo":""}))
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(opts)

    assert bad.status == 422
  end

  test "POST /v1/broker/git-credential enforces caller principal, app kind, and repo visibility",
       %{
         db: db,
         opts: opts
       } do
    # (a) Read-only ["public"] token cannot mint by asserting principal
    readonly =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo"})
      )
      |> put_req_header("authorization", "Bearer readonly-public")
      |> Router.call(opts)

    assert readonly.status == 403
    assert JSON.decode!(readonly.resp_body)["error"] == "forbidden_principal"

    # (b) Advisory agent token cannot impersonate integrator_app
    impersonate =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo"})
      )
      |> put_req_header("authorization", "Bearer advisory-token")
      |> Router.call(opts)

    assert impersonate.status == 403
    assert JSON.decode!(impersonate.resp_body)["error"] == "forbidden_principal"

    # (c) human_sovereign token is rejected on GitHub App credential broker
    human =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.human_sovereign","repo":"example/repo"})
      )
      |> put_req_header("authorization", "Bearer human-token")
      |> Router.call(opts)

    assert human.status == 403
    assert JSON.decode!(human.resp_body)["error"] == "non_app_principal"

    # Visibility check: public-only integrator cannot mint for private:org repo
    vis_denied =
      conn(:post, "/v1/broker/git-credential", ~s({"repo":"private/repo"}))
      |> put_req_header("authorization", "Bearer public-only-integrator")
      |> Router.call(opts)

    assert vis_denied.status == 403
    assert JSON.decode!(vis_denied.resp_body)["error"] == "forbidden_visibility"

    # (d) Private repo audit record is written to "private:org", NEVER "public"
    public_before = Journal.query(db, ["public"], %{kind: "verdict"})

    priv_conn =
      conn(:post, "/v1/broker/git-credential", ~s({"repo":"private/repo"}))
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(opts)

    assert priv_conn.status == 200
    public_after = Journal.query(db, ["public"], %{kind: "verdict"})
    assert length(public_after) == length(public_before)

    priv_records = Journal.query(db, ["private:org"], %{kind: "verdict"})
    assert Enum.any?(priv_records, &(&1["subject"]["repo"] == "private/repo"))
    refute Enum.any?(public_after, &(&1["subject"]["repo"] == "private/repo"))
  end

  test "POST /v1/broker/auto-merge/check enforces base==main and single armed pointer", %{
    opts: opts
  } do
    ok_body =
      JSON.encode!(%{
        "principal" => "principal.integrator_app",
        "repo" => "example/repo",
        "base_ref" => "main",
        "armed_prs" => [],
        "pr_number" => 10
      })

    ok_conn =
      conn(:post, "/v1/broker/auto-merge/check", ok_body)
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(opts)

    assert ok_conn.status == 200
    assert JSON.decode!(ok_conn.resp_body) == %{"allowed" => true}

    non_main_body =
      JSON.encode!(%{
        "principal" => "principal.integrator_app",
        "repo" => "example/repo",
        "base_ref" => "feat/stack-1",
        "armed_prs" => [],
        "pr_number" => 11
      })

    non_main_conn =
      conn(:post, "/v1/broker/auto-merge/check", non_main_body)
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(opts)

    assert non_main_conn.status == 403
    assert JSON.decode!(non_main_conn.resp_body)["error"] == "non_main_base"

    unauth_am = conn(:post, "/v1/broker/auto-merge/check", ok_body) |> Router.call(opts)
    assert unauth_am.status == 401

    bad_am =
      conn(:post, "/v1/broker/auto-merge/check", ~s({"repo":"example/repo"}))
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(opts)

    assert bad_am.status == 422

    bad_json_cred =
      conn(:post, "/v1/broker/git-credential", "not-json")
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(opts)

    assert bad_json_cred.status == 400

    # auto-merge/check enforces caller principal and repo visibility
    am_impersonate =
      conn(:post, "/v1/broker/auto-merge/check", ok_body)
      |> put_req_header("authorization", "Bearer advisory-token")
      |> Router.call(opts)

    assert am_impersonate.status == 403
    assert JSON.decode!(am_impersonate.resp_body)["error"] == "forbidden_principal"

    am_vis_denied =
      conn(
        :post,
        "/v1/broker/auto-merge/check",
        JSON.encode!(%{
          "repo" => "private/repo",
          "base_ref" => "main",
          "armed_prs" => [],
          "pr_number" => 12
        })
      )
      |> put_req_header("authorization", "Bearer public-only-integrator")
      |> Router.call(opts)

    assert am_vis_denied.status == 403
    assert JSON.decode!(am_vis_denied.resp_body)["error"] == "forbidden_visibility"

    am_unknown_repo =
      conn(
        :post,
        "/v1/broker/auto-merge/check",
        JSON.encode!(%{
          "repo" => "unknown/repo",
          "base_ref" => "main",
          "armed_prs" => [],
          "pr_number" => 12
        })
      )
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(opts)

    assert am_unknown_repo.status == 403
    assert JSON.decode!(am_unknown_repo.resp_body)["error"] == "unknown_repo"
  end

  test "returns 503 when broker, policy, or audit capture fails", %{db: db} do
    unconfigured_opts =
      Router.init(
        conn: db,
        auth_fn: fn _ ->
          {:ok, %{visibilities: ["public"], principal: "principal.integrator_app"}}
        end
      )

    res =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo"})
      )
      |> Router.call(unconfigured_opts)

    assert res.status == 503
    assert JSON.decode!(res.resp_body)["error"] == "broker_unconfigured"

    failing_opts =
      Router.init(
        conn: db,
        auth_fn: fn _ ->
          {:ok, %{visibilities: ["public"], principal: "principal.integrator_app"}}
        end,
        authority_policy: @policy,
        broker_fn: fn _, _ -> {:error, :upstream_down} end
      )

    res2 =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo"})
      )
      |> Router.call(failing_opts)

    assert res2.status == 503
    assert JSON.decode!(res2.resp_body)["error"] == "broker_unavailable"

    audit_fail_opts =
      Router.init(
        conn: :broken_db_conn,
        auth_fn: fn _ ->
          {:ok, %{visibilities: ["public"], principal: "principal.integrator_app"}}
        end,
        authority_policy: @policy,
        broker_fn: fn _, _ ->
          {:ok, %{token: "test-secret-never-log-me", expires_at: "2026-12-20T18:00:00Z"}}
        end
      )

    res3 =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo"})
      )
      |> Router.call(audit_fail_opts)

    assert res3.status == 503
    assert JSON.decode!(res3.resp_body)["error"] == "audit_capture_failed"
  end

  test "POST /v1/broker/git-credential integrates with host-vault Journal.broker_fn/2", %{
    db: db
  } do
    # Unset vault dir -> broker_fn: nil -> 503 broker_unconfigured
    unconfigured_opts =
      Router.init(
        conn: db,
        auth_fn: fn _ ->
          {:ok, %{visibilities: ["public"], principal: "principal.integrator_app"}}
        end,
        authority_policy: @policy,
        broker_fn: Journal.broker_fn(nil)
      )

    res_unconfigured =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo"})
      )
      |> Router.call(unconfigured_opts)

    assert res_unconfigured.status == 503
    assert JSON.decode!(res_unconfigured.resp_body)["error"] == "broker_unconfigured"

    # Valid host vault -> 200 with minted token via injected mint_fn
    vault_dir =
      Path.join(
        System.tmp_dir!(),
        "tau_router_vault_#{System.unique_integer([:positive, :monotonic])}"
      )

    File.mkdir_p!(vault_dir)
    on_exit(fn -> File.rm_rf!(vault_dir) end)

    rsa_key = :public_key.generate_key({:rsa, 2048, 65_537})
    pem = :public_key.pem_encode([:public_key.pem_entry_encode(:RSAPrivateKey, rsa_key)])
    pem_path = Path.join(vault_dir, "integrator.pem")
    File.write!(pem_path, pem)
    File.chmod!(pem_path, 0o600)

    File.write!(
      Path.join(vault_dir, "apps.json"),
      JSON.encode!(%{
        "integrator" => %{
          "principal" => "principal.integrator_app",
          "app_id" => "12345",
          "installation_id" => "67890",
          "pem_path" => "integrator.pem",
          "repos" => ["private/repo"]
        }
      })
    )

    vault_opts =
      Router.init(
        conn: db,
        auth_fn: fn _ ->
          {:ok, %{visibilities: ["public", "private:org"], principal: "principal.integrator_app"}}
        end,
        authority_policy: @policy,
        broker_fn:
          Journal.broker_fn(vault_dir,
            mint_fn: fn "12345", ^pem, "67890", "private/repo", _perms ->
              {:ok, %{token: "vault-secret-token", expires_at: "2026-12-24T14:00:00Z"}}
            end
          )
      )

    res_ok =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"private/repo"})
      )
      |> Router.call(vault_opts)

    assert res_ok.status == 200
    resp = JSON.decode!(res_ok.resp_body)
    assert resp["username"] == "x-access-token"
    assert resp["password"] == "vault-secret-token"
    assert resp["expires_at"] == "2026-12-24T14:00:00Z"

    records = Journal.query(db, ["private:org"], %{kind: "verdict"})
    assert Enum.any?(records, &(&1["payload"]["expires_at"] == "2026-12-24T14:00:00Z"))
    refute String.contains?(JSON.encode!(records), "vault-secret-token")

    # Repo allowed by policy but NOT in vault repos allowlist -> 503 broker_unavailable
    res_disallowed =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo"})
      )
      |> Router.call(vault_opts)

    assert res_disallowed.status == 503
    assert JSON.decode!(res_disallowed.resp_body)["error"] == "broker_unavailable"

    # Unsafe PEM permissions (0644) -> fail-closed 503 broker_unavailable
    File.chmod!(pem_path, 0o644)

    unsafe_opts =
      Router.init(
        conn: db,
        auth_fn: fn _ ->
          {:ok, %{visibilities: ["public"], principal: "principal.integrator_app"}}
        end,
        authority_policy: @policy,
        broker_fn: Journal.broker_fn(vault_dir)
      )

    res_unsafe =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo"})
      )
      |> Router.call(unsafe_opts)

    assert res_unsafe.status == 503
    assert JSON.decode!(res_unsafe.resp_body)["error"] == "broker_unavailable"
  end

  test "POST /v1/broker/git-credential stays fail-closed when Journal.Runtime has unset or blank TAU_BROKER_BEARER_TOKEN",
       %{db: db} do
    for env_override <- [%{}, %{"TAU_BROKER_BEARER_TOKEN" => "  "}] do
      env =
        Map.merge(
          %{
            "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
            "JOURNAL_BEARER_TOKEN" => "journal-only-secret",
            "JOURNAL_ALLOWED_VISIBILITIES" => "public",
            "TAU_DASHBOARD_ENABLED" => "false"
          },
          env_override
        )

      {Bandit, bandit_opts} = Runtime.children_from_env(env) |> List.last()
      {Router, plug_opts} = bandit_opts[:plug]

      router_opts =
        Router.init(
          conn: db,
          auth_fn: Keyword.fetch!(plug_opts, :auth_fn),
          broker_auth_fn: Keyword.fetch!(plug_opts, :broker_auth_fn),
          authority_policy: @policy,
          broker_fn: fn _, _ ->
            {:ok, %{token: "should-never-mint", expires_at: "2026-12-24T14:00:00Z"}}
          end
        )

      res_journal_token =
        conn(
          :post,
          "/v1/broker/git-credential",
          ~s({"principal":"principal.integrator_app","repo":"example/repo"})
        )
        |> put_req_header("authorization", "Bearer journal-only-secret")
        |> Router.call(router_opts)

      assert res_journal_token.status == 403
      assert JSON.decode!(res_journal_token.resp_body)["error"] == "forbidden_principal"

      res_wrong_token =
        conn(
          :post,
          "/v1/broker/git-credential",
          ~s({"principal":"principal.integrator_app","repo":"example/repo"})
        )
        |> put_req_header("authorization", "Bearer wrong-token")
        |> Router.call(router_opts)

      assert res_wrong_token.status == 401
      assert JSON.decode!(res_wrong_token.resp_body)["error"] == "unauthorized"
    end
  end

  test "POST /v1/broker/git-credential returns 401 when Journal.Runtime detects identical journal and broker tokens",
       %{db: db} do
    env = %{
      "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
      "JOURNAL_BEARER_TOKEN" => "reused-secret",
      "TAU_BROKER_BEARER_TOKEN" => "reused-secret",
      "JOURNAL_ALLOWED_VISIBILITIES" => "public",
      "TAU_DASHBOARD_ENABLED" => "false"
    }

    {Bandit, bandit_opts} = Runtime.children_from_env(env) |> List.last()
    {Router, plug_opts} = bandit_opts[:plug]

    router_opts =
      Router.init(
        conn: db,
        auth_fn: Keyword.fetch!(plug_opts, :auth_fn),
        broker_auth_fn: Keyword.fetch!(plug_opts, :broker_auth_fn),
        authority_policy: @policy,
        broker_fn: fn _, _ ->
          {:ok, %{token: "should-never-mint", expires_at: "2026-12-24T14:00:00Z"}}
        end
      )

    res =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo"})
      )
      |> put_req_header("authorization", "Bearer reused-secret")
      |> Router.call(router_opts)

    assert res.status == 401
    assert JSON.decode!(res.resp_body)["error"] == "unauthorized"
  end

  test "POST /v1/broker/git-credential works end-to-end with Journal.Runtime broker_auth_fn and host-vault Journal.broker_fn",
       %{db: db} do
    vault_dir =
      Path.join(
        System.tmp_dir!(),
        "tau_router_runtime_e2e_#{System.unique_integer([:positive, :monotonic])}"
      )

    File.mkdir_p!(vault_dir)
    on_exit(fn -> File.rm_rf!(vault_dir) end)

    rsa_key = :public_key.generate_key({:rsa, 2048, 65_537})
    pem = :public_key.pem_encode([:public_key.pem_entry_encode(:RSAPrivateKey, rsa_key)])
    pem_path = Path.join(vault_dir, "integrator.pem")
    File.write!(pem_path, pem)
    File.chmod!(pem_path, 0o600)

    File.write!(
      Path.join(vault_dir, "apps.json"),
      JSON.encode!(%{
        "integrator" => %{
          "principal" => "principal.integrator_app",
          "app_id" => "12345",
          "installation_id" => "67890",
          "pem_path" => "integrator.pem",
          "repos" => ["private/repo"]
        }
      })
    )

    env = %{
      "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
      "JOURNAL_BEARER_TOKEN" => "journal-test-token",
      "TAU_BROKER_BEARER_TOKEN" => "broker-test-token",
      "JOURNAL_ALLOWED_VISIBILITIES" => "public,private:org",
      "TAU_DASHBOARD_ENABLED" => "false"
    }

    {Bandit, bandit_opts} = Runtime.children_from_env(env) |> List.last()
    {Router, plug_opts} = bandit_opts[:plug]

    router_opts =
      Router.init(
        conn: db,
        auth_fn: Keyword.fetch!(plug_opts, :auth_fn),
        broker_auth_fn: Keyword.fetch!(plug_opts, :broker_auth_fn),
        authority_policy: @policy,
        broker_fn:
          Journal.broker_fn(vault_dir,
            mint_fn: fn "12345", ^pem, "67890", "private/repo", _perms ->
              {:ok, %{token: "e2e-minted-secret-token", expires_at: "2026-12-24T15:30:00Z"}}
            end
          )
      )

    # Journal token is rejected on broker routes with 401
    res_journal =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"private/repo"})
      )
      |> put_req_header("authorization", "Bearer journal-test-token")
      |> Router.call(router_opts)

    assert res_journal.status == 401
    assert JSON.decode!(res_journal.resp_body)["error"] == "unauthorized"

    # Broker token mints credential and writes secret-free audit record
    res_ok =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"private/repo"})
      )
      |> put_req_header("authorization", "Bearer broker-test-token")
      |> Router.call(router_opts)

    assert res_ok.status == 200
    resp = JSON.decode!(res_ok.resp_body)
    assert resp["username"] == "x-access-token"
    assert resp["password"] == "e2e-minted-secret-token"
    assert resp["expires_at"] == "2026-12-24T15:30:00Z"

    records = Journal.query(db, ["private:org"], %{kind: "verdict"})
    assert Enum.any?(records, &(&1["payload"]["expires_at"] == "2026-12-24T15:30:00Z"))
    refute String.contains?(JSON.encode!(records), "e2e-minted-secret-token")
    refute String.contains?(JSON.encode!(records), "broker-test-token")
  end
end
