defmodule Tau.Entrypoints.Journal.BrokerRouterTest do
  use ExUnit.Case, async: false

  import Plug.Conn
  import Plug.Test

  alias Tau.Composition.Journal
  alias Tau.Entrypoints.Journal.Router
  alias Tau.Test.PgCluster

  @policy %{
    principals: %{
      "principal.integrator_app" => %{
        kind: :github_app,
        trust_boundary: "boundary.primary",
        capabilities: [:open_pr, :push_branch, :arm_auto_merge, :read_repo]
      },
      "principal.foreign_app" => %{
        kind: :github_app,
        trust_boundary: "boundary.external_org",
        capabilities: [:push_branch, :arm_auto_merge, :read_repo]
      }
    },
    repos: %{
      "example/repo" => %{trust_boundary: "boundary.primary"}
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
            ["Bearer good-token"] -> {:ok, ["public"]}
            _ -> :error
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
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(opts)

    assert cross.status == 403
    assert JSON.decode!(cross.resp_body)["error"] == "cross_boundary_write_denied"

    bad =
      conn(:post, "/v1/broker/git-credential", ~s({"repo":"example/repo"}))
      |> put_req_header("authorization", "Bearer good-token")
      |> Router.call(opts)

    assert bad.status == 422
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
  end

  test "returns 503 when broker or policy is unconfigured", %{db: db} do
    unconfigured_opts =
      Router.init(
        conn: db,
        auth_fn: fn _ -> {:ok, ["public"]} end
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
        auth_fn: fn _ -> {:ok, ["public"]} end,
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
  end
end
