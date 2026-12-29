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
      "principal.review_app" => %{
        kind: :github_app,
        trust_boundary: "boundary.primary",
        capabilities: [:post_review_check, :read_repo]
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
        auth_fn: fn _ -> :error end,
        broker_auth_fn: fn conn ->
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

            ["Bearer review-token"] ->
              {:ok, %{visibilities: ["public", "private:org"], principal: "principal.review_app"}}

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
    records_before = Journal.query(db, ["public"], %{kind: "verdict"})

    body =
      JSON.encode!(%{
        "principal" => "principal.integrator_app",
        "repo" => "example/repo",
        "capability" => "push_branch"
      })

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
    assert length(records) == length(records_before) + 1
    latest = List.last(records)
    assert latest["payload"]["event"] == "broker.git_credential.minted"
    assert latest["payload"]["principal"] == "principal.integrator_app"
    assert latest["payload"]["capability"] == "push_branch"
    refute String.contains?(JSON.encode!(records), "test-secret-never-log-me")
  end

  test "POST /v1/broker/git-credential rejects 401, 403 cross-boundary, and 422 malformed", %{
    opts: opts
  } do
    unauth =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo","capability":"push_branch"})
      )
      |> Router.call(opts)

    assert unauth.status == 401

    cross =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.foreign_app","repo":"example/repo","capability":"push_branch"})
      )
      |> put_req_header("authorization", "Bearer foreign-token")
      |> Router.call(opts)

    assert cross.status == 403
    assert JSON.decode!(cross.resp_body)["error"] == "cross_boundary_write_denied"

    bad =
      conn(:post, "/v1/broker/git-credential", ~s({"repo":"","capability":"push_branch"}))
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(opts)

    assert bad.status == 422

    missing_cap =
      conn(:post, "/v1/broker/git-credential", ~s({"repo":"example/repo"}))
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(opts)

    assert missing_cap.status == 422
    assert JSON.decode!(missing_cap.resp_body)["error"] == "invalid_request"

    null_cap =
      conn(:post, "/v1/broker/git-credential", ~s({"repo":"example/repo","capability":null}))
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(opts)

    assert null_cap.status == 422
    assert JSON.decode!(null_cap.resp_body)["error"] == "invalid_request"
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
        ~s({"principal":"principal.integrator_app","repo":"example/repo","capability":"push_branch"})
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
        ~s({"principal":"principal.integrator_app","repo":"example/repo","capability":"push_branch"})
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
        ~s({"principal":"principal.human_sovereign","repo":"example/repo","capability":"push_branch"})
      )
      |> put_req_header("authorization", "Bearer human-token")
      |> Router.call(opts)

    assert human.status == 403
    assert JSON.decode!(human.resp_body)["error"] == "non_app_principal"

    # Visibility check: public-only integrator cannot mint for private:org repo
    vis_denied =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"repo":"private/repo","capability":"push_branch"})
      )
      |> put_req_header("authorization", "Bearer public-only-integrator")
      |> Router.call(opts)

    assert vis_denied.status == 403
    assert JSON.decode!(vis_denied.resp_body)["error"] == "forbidden_visibility"

    # (d) Private repo audit record is written to "private:org", NEVER "public"
    public_before = Journal.query(db, ["public"], %{kind: "verdict"})

    priv_conn =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"repo":"private/repo","capability":"push_branch"})
      )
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
        auth_fn: fn _ -> :error end,
        broker_auth_fn: fn _ ->
          {:ok, %{visibilities: ["public"], principal: "principal.integrator_app"}}
        end
      )

    res =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo","capability":"push_branch"})
      )
      |> Router.call(unconfigured_opts)

    assert res.status == 503
    assert JSON.decode!(res.resp_body)["error"] == "broker_unconfigured"

    failing_opts =
      Router.init(
        conn: db,
        auth_fn: fn _ -> :error end,
        broker_auth_fn: fn _ ->
          {:ok, %{visibilities: ["public"], principal: "principal.integrator_app"}}
        end,
        authority_policy: @policy,
        broker_fn: fn _, _ -> {:error, :upstream_down} end
      )

    res2 =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo","capability":"push_branch"})
      )
      |> Router.call(failing_opts)

    assert res2.status == 503
    assert JSON.decode!(res2.resp_body)["error"] == "broker_unavailable"

    audit_fail_opts =
      Router.init(
        conn: :broken_db_conn,
        auth_fn: fn _ -> :error end,
        broker_auth_fn: fn _ ->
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
        ~s({"principal":"principal.integrator_app","repo":"example/repo","capability":"push_branch"})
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
        auth_fn: fn _ -> :error end,
        broker_auth_fn: fn _ ->
          {:ok, %{visibilities: ["public"], principal: "principal.integrator_app"}}
        end,
        authority_policy: @policy,
        broker_fn: Journal.broker_fn(nil)
      )

    res_unconfigured =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo","capability":"push_branch"})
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
        auth_fn: fn _ -> :error end,
        broker_auth_fn: fn _ ->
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
        ~s({"principal":"principal.integrator_app","repo":"private/repo","capability":"push_branch"})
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
        ~s({"principal":"principal.integrator_app","repo":"example/repo","capability":"push_branch"})
      )
      |> Router.call(vault_opts)

    assert res_disallowed.status == 503
    assert JSON.decode!(res_disallowed.resp_body)["error"] == "broker_unavailable"

    # Unsafe PEM permissions (0644) -> fail-closed 503 broker_unavailable
    File.chmod!(pem_path, 0o644)

    unsafe_opts =
      Router.init(
        conn: db,
        auth_fn: fn _ -> :error end,
        broker_auth_fn: fn _ ->
          {:ok, %{visibilities: ["public"], principal: "principal.integrator_app"}}
        end,
        authority_policy: @policy,
        broker_fn: Journal.broker_fn(vault_dir)
      )

    res_unsafe =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo","capability":"push_branch"})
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
          ~s({"principal":"principal.integrator_app","repo":"example/repo","capability":"push_branch"})
        )
        |> put_req_header("authorization", "Bearer journal-only-secret")
        |> Router.call(router_opts)

      assert res_journal_token.status == 401
      assert JSON.decode!(res_journal_token.resp_body)["error"] == "unauthorized"

      res_wrong_token =
        conn(
          :post,
          "/v1/broker/git-credential",
          ~s({"principal":"principal.integrator_app","repo":"example/repo","capability":"push_branch"})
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
      "TAU_BROKER_ALLOWED_VISIBILITIES" => "public",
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
        ~s({"principal":"principal.integrator_app","repo":"example/repo","capability":"push_branch"})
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
      "TAU_BROKER_ALLOWED_VISIBILITIES" => "public,private:org",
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
        ~s({"principal":"principal.integrator_app","repo":"private/repo","capability":"push_branch"})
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
        ~s({"principal":"principal.integrator_app","repo":"private/repo","capability":"push_branch"})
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

  test "POST /v1/broker/git-credential requires explicit capability and rejects principal.reviewer_app synonym",
       %{db: db, opts: opts} do
    # principal.review_app succeeds with explicit post_review_check capability
    ok_conn =
      conn(
        :post,
        "/v1/broker/git-credential",
        JSON.encode!(%{
          "principal" => "principal.review_app",
          "repo" => "example/repo",
          "capability" => "post_review_check"
        })
      )
      |> put_req_header("authorization", "Bearer review-token")
      |> put_req_header("content-type", "application/json")
      |> Router.call(opts)

    assert ok_conn.status == 200
    assert JSON.decode!(ok_conn.resp_body)["password"] == "test-secret-never-log-me"

    records = Journal.query(db, ["public"], %{kind: "verdict"})

    assert Enum.any?(records, fn rec ->
             rec["payload"]["event"] == "broker.git_credential.minted" and
               rec["payload"]["principal"] == "principal.review_app" and
               rec["payload"]["capability"] == "post_review_check"
           end)

    refute String.contains?(JSON.encode!(records), "test-secret-never-log-me")

    # Spoofed principal is rejected (review caller requesting integrator, integrator requesting review)
    spoof_integrator =
      conn(
        :post,
        "/v1/broker/git-credential",
        JSON.encode!(%{
          "principal" => "principal.integrator_app",
          "repo" => "example/repo",
          "capability" => "push_branch"
        })
      )
      |> put_req_header("authorization", "Bearer review-token")
      |> Router.call(opts)

    assert spoof_integrator.status == 403
    assert JSON.decode!(spoof_integrator.resp_body)["error"] == "forbidden_principal"

    spoof_review =
      conn(
        :post,
        "/v1/broker/git-credential",
        JSON.encode!(%{
          "principal" => "principal.review_app",
          "repo" => "example/repo",
          "capability" => "post_review_check"
        })
      )
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(opts)

    assert spoof_review.status == 403
    assert JSON.decode!(spoof_review.resp_body)["error"] == "forbidden_principal"

    # Missing :post_review_check for principal.review_app -> 403 capability_denied
    # Missing :push_branch for principal.integrator_app (even with :post_review_check) -> 403 capability_denied
    # Legacy synonym principal.reviewer_app is denied post_review_check
    restricted_policy = %{
      principals: %{
        "principal.review_app" => %{
          kind: :github_app,
          trust_boundary: "boundary.primary",
          capabilities: [:push_branch, :read_repo]
        },
        "principal.reviewer_app" => %{
          kind: :github_app,
          trust_boundary: "boundary.primary",
          capabilities: [:post_review_check, :read_repo]
        },
        "principal.integrator_app" => %{
          kind: :github_app,
          trust_boundary: "boundary.primary",
          capabilities: [:post_review_check, :read_repo]
        }
      },
      repos: %{
        "example/repo" => %{trust_boundary: "boundary.primary", visibility: "public"}
      }
    }

    restricted_opts =
      Router.init(
        conn: db,
        auth_fn: fn _ -> :error end,
        broker_auth_fn: fn conn ->
          case get_req_header(conn, "authorization") do
            ["Bearer review-token"] ->
              {:ok, %{visibilities: ["public"], principal: "principal.review_app"}}

            ["Bearer synonym-token"] ->
              {:ok, %{visibilities: ["public"], principal: "principal.reviewer_app"}}

            ["Bearer integrator-token"] ->
              {:ok, %{visibilities: ["public"], principal: "principal.integrator_app"}}

            _ ->
              :error
          end
        end,
        authority_policy: restricted_policy,
        broker_fn: fn _, _ ->
          {:ok, %{token: "should-never-mint", expires_at: "2026-12-24T15:00:00Z"}}
        end
      )

    denied_review =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"repo":"example/repo","capability":"post_review_check"})
      )
      |> put_req_header("authorization", "Bearer review-token")
      |> Router.call(restricted_opts)

    assert denied_review.status == 403
    assert JSON.decode!(denied_review.resp_body)["error"] == "capability_denied"

    denied_synonym =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"repo":"example/repo","capability":"post_review_check"})
      )
      |> put_req_header("authorization", "Bearer synonym-token")
      |> Router.call(restricted_opts)

    assert denied_synonym.status == 403
    assert JSON.decode!(denied_synonym.resp_body)["error"] == "capability_denied"

    denied_integrator =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"repo":"example/repo","capability":"push_branch"})
      )
      |> put_req_header("authorization", "Bearer integrator-token")
      |> Router.call(restricted_opts)

    assert denied_integrator.status == 403
    assert JSON.decode!(denied_integrator.resp_body)["error"] == "capability_denied"
  end

  test "POST /v1/broker/git-credential supports TAU_BROKER_REVIEW_BEARER_TOKEN end-to-end with per-principal isolation and duplicate fail-closed",
       %{db: db} do
    vault_dir =
      Path.join(
        System.tmp_dir!(),
        "tau_router_review_e2e_#{System.unique_integer([:positive, :monotonic])}"
      )

    File.mkdir_p!(vault_dir)
    on_exit(fn -> File.rm_rf!(vault_dir) end)

    rsa_key = :public_key.generate_key({:rsa, 2048, 65_537})
    pem = :public_key.pem_encode([:public_key.pem_entry_encode(:RSAPrivateKey, rsa_key)])
    integrator_pem = Path.join(vault_dir, "integrator.pem")
    review_pem = Path.join(vault_dir, "review.pem")
    File.write!(integrator_pem, pem)
    File.chmod!(integrator_pem, 0o600)
    File.write!(review_pem, pem)
    File.chmod!(review_pem, 0o600)

    File.write!(
      Path.join(vault_dir, "apps.json"),
      JSON.encode!(%{
        "integrator" => %{
          "principal" => "principal.integrator_app",
          "app_id" => "11111",
          "installation_id" => "22222",
          "pem_path" => "integrator.pem",
          "repos" => ["private/repo"]
        },
        "review" => %{
          "principal" => "principal.review_app",
          "app_id" => "33333",
          "installation_id" => "44444",
          "pem_path" => "review.pem",
          "repos" => ["private/repo"]
        }
      })
    )

    env = %{
      "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
      "JOURNAL_BEARER_TOKEN" => "journal-dual-token",
      "TAU_BROKER_BEARER_TOKEN" => "integrator-dual-token",
      "TAU_BROKER_REVIEW_BEARER_TOKEN" => "review-dual-token",
      "JOURNAL_ALLOWED_VISIBILITIES" => "public,private:org",
      "TAU_BROKER_ALLOWED_VISIBILITIES" => "public,private:org",
      "TAU_DASHBOARD_ENABLED" => "false"
    }

    {Bandit, bandit_opts} = Runtime.children_from_env(env) |> List.last()
    {Router, plug_opts} = bandit_opts[:plug]
    parent = self()

    router_opts =
      Router.init(
        conn: db,
        auth_fn: Keyword.fetch!(plug_opts, :auth_fn),
        broker_auth_fn: Keyword.fetch!(plug_opts, :broker_auth_fn),
        authority_policy: @policy,
        broker_fn:
          Journal.broker_fn(vault_dir,
            mint_fn: fn app_id, ^pem, installation_id, repo, perms ->
              send(parent, {:minted, app_id, installation_id, repo, perms})
              {:ok, %{token: "review-e2e-secret", expires_at: "2026-12-24T17:00:00Z"}}
            end
          )
      )

    # Review bearer token mints for principal.review_app with explicit post_review_check
    res_review =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.review_app","repo":"private/repo","capability":"post_review_check"})
      )
      |> put_req_header("authorization", "Bearer review-dual-token")
      |> Router.call(router_opts)

    assert res_review.status == 200
    assert JSON.decode!(res_review.resp_body)["password"] == "review-e2e-secret"

    assert_received {:minted, "33333", "44444", "private/repo",
                     %{"checks" => "write", "pull_requests" => "write"}}

    records = Journal.query(db, ["private:org"], %{kind: "verdict"})

    assert Enum.any?(records, fn rec ->
             rec["payload"]["event"] == "broker.git_credential.minted" and
               rec["payload"]["principal"] == "principal.review_app" and
               rec["payload"]["capability"] == "post_review_check" and
               rec["payload"]["expires_at"] == "2026-12-24T17:00:00Z"
           end)

    refute String.contains?(JSON.encode!(records), "review-e2e-secret")
    refute String.contains?(JSON.encode!(records), "review-dual-token")

    # Cross-principal rejections (403)
    cross_review_to_integrator =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"private/repo","capability":"push_branch"})
      )
      |> put_req_header("authorization", "Bearer review-dual-token")
      |> Router.call(router_opts)

    assert cross_review_to_integrator.status == 403
    assert JSON.decode!(cross_review_to_integrator.resp_body)["error"] == "forbidden_principal"

    cross_integrator_to_review =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.review_app","repo":"private/repo","capability":"post_review_check"})
      )
      |> put_req_header("authorization", "Bearer integrator-dual-token")
      |> Router.call(router_opts)

    assert cross_integrator_to_review.status == 403
    assert JSON.decode!(cross_integrator_to_review.resp_body)["error"] == "forbidden_principal"

    # Duplicate-token fail-closed rejections (401)
    for {dup_env, presented_token} <- [
          {Map.put(env, "TAU_BROKER_REVIEW_BEARER_TOKEN", "integrator-dual-token"),
           "integrator-dual-token"},
          {Map.put(env, "TAU_BROKER_REVIEW_BEARER_TOKEN", "journal-dual-token"),
           "journal-dual-token"}
        ] do
      {Bandit, dup_bandit_opts} = Runtime.children_from_env(dup_env) |> List.last()
      {Router, dup_plug_opts} = dup_bandit_opts[:plug]

      dup_router_opts =
        Router.init(
          conn: db,
          auth_fn: Keyword.fetch!(dup_plug_opts, :auth_fn),
          broker_auth_fn: Keyword.fetch!(dup_plug_opts, :broker_auth_fn),
          authority_policy: @policy,
          broker_fn: fn _, _ ->
            {:ok, %{token: "should-never-mint", expires_at: "2026-12-24T17:00:00Z"}}
          end
        )

      res_dup =
        conn(
          :post,
          "/v1/broker/git-credential",
          ~s({"principal":"principal.review_app","repo":"private/repo","capability":"post_review_check"})
        )
        |> put_req_header("authorization", "Bearer " <> presented_token)
        |> Router.call(dup_router_opts)

      assert res_dup.status == 401
      assert JSON.decode!(res_dup.resp_body)["error"] == "unauthorized"
    end
  end

  test "POST /v1/broker/git-credential supports :post_pr_review for review_app while blocking forbidden capabilities",
       %{db: db, opts: opts} do
    review_policy =
      put_in(
        @policy,
        [:principals, "principal.review_app", :capabilities],
        [:post_pr_review, :post_review_check, :read_repo]
      )
      |> put_in(
        [:principals, "principal.misconfigured_review_app"],
        %{
          kind: :github_app,
          trust_boundary: "boundary.primary",
          capabilities: [:approve_pr, :bypass_protect_main, :post_pr_review]
        }
      )

    review_opts =
      Router.init(
        conn: db,
        auth_fn: fn _ -> :error end,
        broker_auth_fn: fn conn ->
          case get_req_header(conn, "authorization") do
            ["Bearer review-token"] ->
              {:ok, %{visibilities: ["public"], principal: "principal.review_app"}}

            ["Bearer misconf-token"] ->
              {:ok, %{visibilities: ["public"], principal: "principal.misconfigured_review_app"}}

            ["Bearer integrator-token"] ->
              {:ok, %{visibilities: ["public"], principal: "principal.integrator_app"}}

            _ ->
              :error
          end
        end,
        authority_policy: review_policy,
        broker_fn: fn _principal, _repo ->
          {:ok, %{token: "review-pr-secret", expires_at: "2026-12-26T20:00:00Z"}}
        end
      )

    # review_app requesting post_pr_review succeeds and audits capability=post_pr_review
    ok_res =
      conn(
        :post,
        "/v1/broker/git-credential",
        JSON.encode!(%{
          "principal" => "principal.review_app",
          "repo" => "example/repo",
          "capability" => "post_pr_review"
        })
      )
      |> put_req_header("authorization", "Bearer review-token")
      |> Router.call(review_opts)

    assert ok_res.status == 200
    assert JSON.decode!(ok_res.resp_body)["password"] == "review-pr-secret"

    records = Journal.query(db, ["public"], %{kind: "verdict"})

    assert Enum.any?(records, fn rec ->
             rec["payload"]["event"] == "broker.git_credential.minted" and
               rec["payload"]["principal"] == "principal.review_app" and
               rec["payload"]["capability"] == "post_pr_review"
           end)

    refute String.contains?(JSON.encode!(records), "review-pr-secret")

    # review_app without :post_pr_review in @policy -> 403 capability_denied
    missing_cap =
      conn(
        :post,
        "/v1/broker/git-credential",
        JSON.encode!(%{
          "principal" => "principal.review_app",
          "repo" => "example/repo",
          "capability" => "post_pr_review"
        })
      )
      |> put_req_header("authorization", "Bearer review-token")
      |> Router.call(opts)

    assert missing_cap.status == 403
    assert JSON.decode!(missing_cap.resp_body)["error"] == "capability_denied"

    # review_app requesting push_branch -> 403 capability_denied
    wrong_cap_review =
      conn(
        :post,
        "/v1/broker/git-credential",
        JSON.encode!(%{
          "principal" => "principal.review_app",
          "repo" => "example/repo",
          "capability" => "push_branch"
        })
      )
      |> put_req_header("authorization", "Bearer review-token")
      |> Router.call(review_opts)

    assert wrong_cap_review.status == 403
    assert JSON.decode!(wrong_cap_review.resp_body)["error"] == "capability_denied"

    # integrator_app requesting post_pr_review -> 403 capability_denied
    wrong_cap_integrator =
      conn(
        :post,
        "/v1/broker/git-credential",
        JSON.encode!(%{
          "principal" => "principal.integrator_app",
          "repo" => "example/repo",
          "capability" => "post_pr_review"
        })
      )
      |> put_req_header("authorization", "Bearer integrator-token")
      |> Router.call(review_opts)

    assert wrong_cap_integrator.status == 403
    assert JSON.decode!(wrong_cap_integrator.resp_body)["error"] == "capability_denied"

    # approve_pr and bypass_protect_main remain strictly forbidden (403 human_sovereignty_violation)
    for forbidden <- ["approve_pr", "bypass_protect_main"] do
      forbidden_res =
        conn(
          :post,
          "/v1/broker/git-credential",
          JSON.encode!(%{
            "principal" => "principal.misconfigured_review_app",
            "repo" => "example/repo",
            "capability" => forbidden
          })
        )
        |> put_req_header("authorization", "Bearer misconf-token")
        |> Router.call(review_opts)

      assert forbidden_res.status == 403
      assert JSON.decode!(forbidden_res.resp_body)["error"] == "human_sovereignty_violation"
    end

    # Unknown capability -> 422 invalid_request (no dynamic atom creation)
    unknown_cap =
      conn(
        :post,
        "/v1/broker/git-credential",
        JSON.encode!(%{
          "principal" => "principal.review_app",
          "repo" => "example/repo",
          "capability" => "never_create_atom_cap"
        })
      )
      |> put_req_header("authorization", "Bearer review-token")
      |> Router.call(review_opts)

    assert unknown_cap.status == 422
    assert JSON.decode!(unknown_cap.resp_body)["error"] == "invalid_request"
  end

  test "broker routes reject journal auth_fn when broker_auth_fn is nil and journal routes reject map auth shape",
       %{db: db} do
    journal_map_auth_opts =
      Router.init(
        conn: db,
        auth_fn: fn _ ->
          {:ok, %{visibilities: ["public"], principal: "principal.integrator_app"}}
        end,
        authority_policy: @policy,
        broker_fn: fn _, _ ->
          {:ok, %{token: "should-never-mint", expires_at: "2026-12-26T20:00:00Z"}}
        end
      )

    broker_res =
      conn(
        :post,
        "/v1/broker/git-credential",
        ~s({"principal":"principal.integrator_app","repo":"example/repo","capability":"push_branch"})
      )
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(journal_map_auth_opts)

    assert broker_res.status == 401
    assert JSON.decode!(broker_res.resp_body)["error"] == "unauthorized"

    journal_res =
      conn(:get, "/v1/journal/records")
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(journal_map_auth_opts)

    assert journal_res.status == 401
    assert JSON.decode!(journal_res.resp_body)["error"] == "unauthorized"
  end

  test "TAU_BROKER_ALLOWED_VISIBILITIES isolates broker visibilities from JOURNAL_ALLOWED_VISIBILITIES end-to-end",
       %{db: db} do
    split_policy = %{
      principals: %{
        "principal.integrator_app" => %{
          kind: :github_app,
          trust_boundary: "boundary.primary",
          capabilities: [:open_pr, :push_branch, :arm_auto_merge, :read_repo]
        },
        "principal.review_app" => %{
          kind: :github_app,
          trust_boundary: "boundary.primary",
          capabilities: [:post_review_check, :post_pr_review, :read_repo]
        }
      },
      repos: %{
        "example/public-repo" => %{trust_boundary: "boundary.primary", visibility: "public"},
        "example/private-a" => %{trust_boundary: "boundary.primary", visibility: "private:a"},
        "example/private-b" => %{trust_boundary: "boundary.primary", visibility: "private:b"}
      }
    }

    webhook_secret = "split-webhook-secret"

    env = %{
      "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
      "JOURNAL_BEARER_TOKEN" => "journal-split-token",
      "JOURNAL_ALLOWED_VISIBILITIES" => "public,private:a",
      "TAU_BROKER_BEARER_TOKEN" => "integrator-split-token",
      "TAU_BROKER_REVIEW_BEARER_TOKEN" => "review-split-token",
      "TAU_BROKER_ALLOWED_VISIBILITIES" => "public,private:a,private:b",
      "GITHUB_WEBHOOK_SECRET" => webhook_secret,
      "TAU_DASHBOARD_ENABLED" => "false"
    }

    {Bandit, bandit_opts} = Runtime.children_from_env(env) |> List.last()
    {Router, plug_opts} = bandit_opts[:plug]

    router_opts =
      Router.init(
        conn: db,
        auth_fn: Keyword.fetch!(plug_opts, :auth_fn),
        broker_auth_fn: Keyword.fetch!(plug_opts, :broker_auth_fn),
        github_webhook_verifier: Keyword.fetch!(plug_opts, :github_webhook_verifier),
        authority_policy: split_policy,
        broker_fn: fn _principal, _repo ->
          {:ok, %{token: "split-minted-secret", expires_at: "2026-12-29T20:00:00Z"}}
        end
      )

    # Broker mints push_branch, post_pr_review, and post_review_check for both private:a and private:b
    for {token, principal, capability} <- [
          {"integrator-split-token", "principal.integrator_app", "push_branch"},
          {"review-split-token", "principal.review_app", "post_pr_review"},
          {"review-split-token", "principal.review_app", "post_review_check"}
        ],
        repo <- ["example/private-a", "example/private-b"] do
      res =
        conn(
          :post,
          "/v1/broker/git-credential",
          JSON.encode!(%{
            "principal" => principal,
            "repo" => repo,
            "capability" => capability
          })
        )
        |> put_req_header("authorization", "Bearer " <> token)
        |> put_req_header("content-type", "application/json")
        |> Router.call(router_opts)

      assert res.status == 200
      assert JSON.decode!(res.resp_body)["password"] == "split-minted-secret"
    end

    # Broker auto-merge/check succeeds for private:b
    am_res =
      conn(
        :post,
        "/v1/broker/auto-merge/check",
        JSON.encode!(%{
          "principal" => "principal.integrator_app",
          "repo" => "example/private-b",
          "base_ref" => "main",
          "armed_prs" => [],
          "pr_number" => 42
        })
      )
      |> put_req_header("authorization", "Bearer integrator-split-token")
      |> Router.call(router_opts)

    assert am_res.status == 200
    assert JSON.decode!(am_res.resp_body) == %{"allowed" => true}

    # Audit records exist in both private:a and private:b
    a_records = Journal.query(db, ["private:a"], %{kind: "verdict"})
    b_records = Journal.query(db, ["private:b"], %{kind: "verdict"})
    assert Enum.any?(a_records, &(&1["subject"]["repo"] == "example/private-a"))
    assert Enum.any?(b_records, &(&1["subject"]["repo"] == "example/private-b"))

    # Ordinary Journal token (JOURNAL_ALLOWED_VISIBILITIES="public,private:a") CANNOT read private:b
    query_res =
      conn(:get, "/v1/journal/records?kind=verdict")
      |> put_req_header("authorization", "Bearer journal-split-token")
      |> Router.call(router_opts)

    assert query_res.status == 200
    visible_records = JSON.decode!(query_res.resp_body)["records"]
    assert Enum.any?(visible_records, &(&1["subject"]["repo"] == "example/private-a"))
    refute Enum.any?(visible_records, &(&1["subject"]["repo"] == "example/private-b"))
    refute Enum.any?(visible_records, &(&1["subject"]["visibility"] == "private:b"))

    # Ordinary Journal token CANNOT read checkpoint for private:b (returns 0), while private:a > 0
    cp_a =
      conn(:get, "/v1/journal/checkpoint/private:a")
      |> put_req_header("authorization", "Bearer journal-split-token")
      |> Router.call(router_opts)

    assert cp_a.status == 200
    assert JSON.decode!(cp_a.resp_body)["journal_seq"] > 0

    cp_b =
      conn(:get, "/v1/journal/checkpoint/private:b")
      |> put_req_header("authorization", "Bearer journal-split-token")
      |> Router.call(router_opts)

    assert cp_b.status == 200
    assert JSON.decode!(cp_b.resp_body)["journal_seq"] == 0

    # Ordinary Journal token CANNOT capture a record in private:b
    capture_b =
      conn(
        :post,
        "/v1/journal/records",
        JSON.encode!(%{
          "schema_version" => "1.0.0",
          "journal_seq" => 1,
          "record_id" => "rec_private_b_denied",
          "subject" => %{
            "visibility" => "private:b",
            "repo" => "example/private-b",
            "kind" => "verdict",
            "external_id" => "ext_private_b_denied"
          },
          "content_hash" => String.duplicate("a", 64),
          "source_updated_at" => "2026-12-29T20:00:00Z",
          "observed_at" => "2026-12-29T20:00:00Z",
          "payload" => %{"status" => "denied"}
        })
      )
      |> put_req_header("authorization", "Bearer journal-split-token")
      |> Router.call(router_opts)

    assert capture_b.status == 403
    assert JSON.decode!(capture_b.resp_body)["error"] == "forbidden_visibility"

    # Ordinary Journal token CANNOT open SSE stream for private:b
    sse_res =
      conn(:get, "/v1/events/stream?repo=example/private-b&timeout_ms=100")
      |> put_req_header("authorization", "Bearer journal-split-token")
      |> Router.call(router_opts)

    assert sse_res.status == 401
    assert JSON.decode!(sse_res.resp_body)["error"] == "unauthorized"

    # Webhooks do not gain visibilities from TAU_BROKER_ALLOWED_VISIBILITIES (repo outside policy is rejected)
    webhook_body =
      JSON.encode!(%{
        "action" => "opened",
        "repository" => %{"full_name" => "example/unregistered-b"},
        "pull_request" => %{"number" => 1, "updated_at" => "2026-12-29T20:00:00Z"}
      })

    sig =
      "sha256=" <>
        (:crypto.mac(:hmac, :sha256, webhook_secret, webhook_body)
         |> Base.encode16(case: :lower))

    webhook_res =
      conn(:post, "/v1/webhooks/github", webhook_body)
      |> put_req_header("content-type", "application/json")
      |> put_req_header("x-hub-signature-256", sig)
      |> put_req_header("x-github-delivery", "delivery-split-1")
      |> put_req_header("x-github-event", "pull_request")
      |> Router.call(router_opts)

    assert webhook_res.status == 422
    assert JSON.decode!(webhook_res.resp_body) == %{"error" => "invalid_payload"}
  end
end
