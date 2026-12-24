defmodule Tau.Entrypoints.JournalRuntimeTest do
  use ExUnit.Case, async: false

  import Plug.Test

  alias Tau.Composition.Journal
  alias Tau.Entrypoints.Journal.Release
  alias Tau.Entrypoints.Journal.Runtime
  alias Tau.Test.PgCluster

  test "parse_database_url parses valid postgres URLs and rejects invalid ones" do
    assert {:ok, opts} =
             Runtime.parse_database_url(
               "postgres://journal_app:s3cr%40t@postgres:5432/tau_journal"
             )

    assert opts[:hostname] == "postgres"
    assert opts[:port] == 5432
    assert opts[:database] == "tau_journal"
    assert opts[:username] == "journal_app"
    assert opts[:password] == "s3cr@t"

    assert {:ok, default_port} = Runtime.parse_database_url("postgresql://user@db.local/app")
    assert default_port[:port] == 5432
    refute Keyword.has_key?(default_port, :password)

    assert {:error, :invalid_database_url} = Runtime.parse_database_url("http://example.com/db")
    assert {:error, :invalid_database_url} = Runtime.parse_database_url("postgres://host/")
  end

  test "parse_allowed_visibilities defaults to public and trims comma-separated values" do
    assert Runtime.parse_allowed_visibilities(nil) == ["public"]
    assert Runtime.parse_allowed_visibilities("") == ["public"]
    assert Runtime.parse_allowed_visibilities(" , ") == ["public"]

    assert Runtime.parse_allowed_visibilities("public, private:acme ") == [
             "public",
             "private:acme"
           ]
  end

  test "build_auth_fn enforces exact Bearer token match" do
    auth_fn = Runtime.build_auth_fn("top-secret", ["public", "private:acme"])

    ok_conn =
      conn(:get, "/v1/journal/records")
      |> Plug.Conn.put_req_header("authorization", "Bearer top-secret")

    assert {:ok, ["public", "private:acme"]} = auth_fn.(ok_conn)

    bad_conn =
      conn(:get, "/v1/journal/records")
      |> Plug.Conn.put_req_header("authorization", "Bearer wrong")

    assert :error = auth_fn.(bad_conn)
    assert :error = auth_fn.(conn(:get, "/v1/journal/records"))
  end

  test "children_from_env returns empty list when DATABASE_URL is unset and requires token when set" do
    assert Runtime.children_from_env(%{}) == []
    assert Runtime.children_from_env(%{"DATABASE_URL" => ""}) == []

    assert_raise ArgumentError, ~r/JOURNAL_BEARER_TOKEN/, fn ->
      Runtime.children_from_env(%{"DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal"})
    end

    children =
      Runtime.children_from_env(%{
        "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
        "JOURNAL_BEARER_TOKEN" => "secret",
        "GITHUB_WEBHOOK_SECRET" => "runtime-webhook-test",
        "PORT" => "4090",
        "JOURNAL_ALLOWED_VISIBILITIES" => "public,private:ops",
        "JOURNAL_OUTBOX_SWEEP_MS" => "2500",
        "TAU_DASHBOARD_ENABLED" => "true",
        "TAU_DASHBOARD_LEDGER_PATH" => "/tmp/test_ledger.jsonl",
        "TAU_DASHBOARD_CONFIG_PATH" => "config/dashboard/default.cue"
      })

    assert length(children) == 5

    ids =
      Enum.map(children, fn
        %{id: id} -> id
        {mod, _opts} -> mod
      end)

    assert ids == [
             Tau.Journal.Repo,
             Phoenix.PubSub,
             Tau.Entrypoints.Journal.Supervisor,
             Tau.Composition.Dashboard,
             Bandit
           ]

    {Tau.Entrypoints.Journal.Supervisor, relay_opts} = Enum.at(children, 2)
    assert relay_opts[:conn] == Tau.Journal.Repo
    assert relay_opts[:sweep_interval_ms] == 2500
    assert is_function(relay_opts[:publish_fn], 1)

    {Tau.Composition.Dashboard, dash_opts} = Enum.at(children, 3)
    assert dash_opts[:ledger_path] == "/tmp/test_ledger.jsonl"
    assert dash_opts[:config_path] == "config/dashboard/default.cue"
    assert dash_opts[:pubsub] == Tau.PubSub

    {Bandit, bandit_opts} = List.last(children)
    {Tau.Entrypoints.Journal.Router, plug_opts} = bandit_opts[:plug]
    verifier = Keyword.fetch!(plug_opts, :github_webhook_verifier)
    raw = "{}"
    signature = :crypto.mac(:hmac, :sha256, "runtime-webhook-test", raw)
    signature = "sha256=" <> Base.encode16(signature, case: :lower)
    assert verifier.(raw, signature)
    refute verifier.("[]", signature)
    refute inspect(bandit_opts) =~ "runtime-webhook-test"

    for spec <- children do
      normalized = Supervisor.child_spec(spec, [])
      assert is_map(normalized)
      assert Map.has_key?(normalized, :id)
      assert Map.has_key?(normalized, :start)
    end

    disabled_children =
      Runtime.children_from_env(%{
        "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
        "JOURNAL_BEARER_TOKEN" => "secret",
        "TAU_DASHBOARD_ENABLED" => "false"
      })

    assert length(disabled_children) == 4
    refute Enum.any?(disabled_children, &match?({Tau.Composition.Dashboard, _}, &1))

    missing_cfg_children =
      Runtime.children_from_env(%{
        "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
        "JOURNAL_BEARER_TOKEN" => "secret",
        "TAU_DASHBOARD_CONFIG_PATH" => "/nonexistent/path/dashboard.cue"
      })

    assert length(missing_cfg_children) == 4
    refute Enum.any?(missing_cfg_children, &match?({Tau.Composition.Dashboard, _}, &1))

    for bad_sweep <- ["0", "-5", "abc", "10ms"] do
      c =
        Runtime.children_from_env(%{
          "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
          "JOURNAL_BEARER_TOKEN" => "secret",
          "JOURNAL_OUTBOX_SWEEP_MS" => bad_sweep,
          "TAU_DASHBOARD_ENABLED" => "false"
        })

      {Tau.Entrypoints.Journal.Supervisor, opts} = Enum.at(c, 2)
      assert opts[:sweep_interval_ms] == 5_000
    end
  end

  test "Phoenix.PubSub and OutboxRelay child specs boot cleanly under a supervisor", %{
    cluster: cluster
  } do
    url = "postgres://postgres@/postgres?host=#{URI.encode_www_form(cluster.socket_dir)}"
    assert :ok = Release.migrate!(%{"DATABASE_URL" => url})

    children =
      Runtime.children_from_env(%{
        "DATABASE_URL" => url,
        "JOURNAL_BEARER_TOKEN" => "secret",
        "TAU_DASHBOARD_ENABLED" => "false"
      })

    # Boot PubSub and OutboxRelay with unique test names and live Postgres connection
    {Phoenix.PubSub, _} = Enum.at(children, 1)
    {Tau.Entrypoints.Journal.Supervisor, relay_opts} = Enum.at(children, 2)

    test_pubsub = :"tau_runtime_test_pubsub_#{System.unique_integer([:positive])}"
    test_relay = :"tau_runtime_test_relay_#{System.unique_integer([:positive])}"

    {:ok, sup} =
      Supervisor.start_link(
        [
          {Phoenix.PubSub, name: test_pubsub},
          {Tau.Entrypoints.Journal.Supervisor,
           Keyword.merge(relay_opts,
             relay_name: test_relay,
             conn: cluster.conn,
             publish_fn: Journal.outbox_publisher(cluster.conn, test_pubsub)
           )}
        ],
        strategy: :one_for_one
      )

    assert Process.alive?(sup)
    assert is_pid(Process.whereis(test_relay))
    Supervisor.stop(sup)
  end

  setup_all do
    cluster = PgCluster.start!()
    on_exit(fn -> PgCluster.stop!(cluster) end)
    %{cluster: cluster}
  end

  test "Release.migrate!/1 requires DATABASE_URL and migrates a live Postgres database", %{
    cluster: cluster
  } do
    assert_raise ArgumentError, ~r/DATABASE_URL/, fn ->
      Release.migrate!(%{})
    end

    url = "postgres://postgres@/postgres?host=#{URI.encode_www_form(cluster.socket_dir)}"
    assert :ok = Release.migrate!(%{"DATABASE_URL" => url})
  end

  test "children_from_env leaves broker_fn nil when TAU_BROKER_VAULT_DIR is unset or blank" do
    for env_override <- [%{}, %{"TAU_BROKER_VAULT_DIR" => ""}, %{"TAU_BROKER_VAULT_DIR" => "   "}] do
      env =
        Map.merge(
          %{
            "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
            "JOURNAL_BEARER_TOKEN" => "secret",
            "TAU_DASHBOARD_ENABLED" => "false"
          },
          env_override
        )

      children = Runtime.children_from_env(env)
      {Bandit, bandit_opts} = List.last(children)
      {Tau.Entrypoints.Journal.Router, plug_opts} = bandit_opts[:plug]
      assert Keyword.fetch!(plug_opts, :broker_fn) == nil
    end
  end

  test "children_from_env wires host-vault broker_fn from TAU_BROKER_VAULT_DIR without leaking PEM" do
    vault_dir =
      Path.join(
        System.tmp_dir!(),
        "tau_runtime_vault_#{System.unique_integer([:positive, :monotonic])}"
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
        "principal.integrator_app" => %{
          "app_id" => "12345",
          "installation_id" => "67890",
          "pem_path" => "integrator.pem",
          "repos" => ["example/repo"]
        }
      })
    )

    children =
      Runtime.children_from_env(%{
        "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
        "JOURNAL_BEARER_TOKEN" => "secret",
        "TAU_DASHBOARD_ENABLED" => "false",
        "TAU_BROKER_VAULT_DIR" => vault_dir
      })

    {Bandit, bandit_opts} = List.last(children)
    {Tau.Entrypoints.Journal.Router, plug_opts} = bandit_opts[:plug]
    broker_fn = Keyword.fetch!(plug_opts, :broker_fn)

    assert is_function(broker_fn, 2)
    refute inspect(bandit_opts) =~ "BEGIN RSA PRIVATE KEY"
    assert {:error, :unknown_principal} == broker_fn.("principal.unknown", "example/repo")
    assert {:error, :repo_not_allowed} == broker_fn.("principal.integrator_app", "other/repo")
  end

  test "children_from_env fails closed without crashing when TAU_BROKER_VAULT_DIR is nonexistent" do
    children =
      Runtime.children_from_env(%{
        "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
        "JOURNAL_BEARER_TOKEN" => "secret",
        "TAU_DASHBOARD_ENABLED" => "false",
        "TAU_BROKER_VAULT_DIR" => "/nonexistent/tau/vault/dir"
      })

    {Bandit, bandit_opts} = List.last(children)
    {Tau.Entrypoints.Journal.Router, plug_opts} = bandit_opts[:plug]
    broker_fn = Keyword.fetch!(plug_opts, :broker_fn)

    assert is_function(broker_fn, 2)

    assert {:error, :vault_dir_unavailable} ==
             broker_fn.("principal.integrator_app", "example/repo")
  end

  test "build_broker_auth_fn enforces exact Bearer token match and binds principal" do
    default_fn = Runtime.build_broker_auth_fn("broker-secret", ["public", "private:acme"])

    ok_conn =
      conn(:post, "/v1/broker/git-credential")
      |> Plug.Conn.put_req_header("authorization", "Bearer broker-secret")

    assert {:ok,
            %{visibilities: ["public", "private:acme"], principal: "principal.integrator_app"}} =
             default_fn.(ok_conn)

    custom_fn =
      Runtime.build_broker_auth_fn("broker-secret", ["public"], "principal.custom_app")

    assert {:ok, %{visibilities: ["public"], principal: "principal.custom_app"}} =
             custom_fn.(ok_conn)

    bad_conn =
      conn(:post, "/v1/broker/git-credential")
      |> Plug.Conn.put_req_header("authorization", "Bearer wrong")

    assert :unauthorized == default_fn.(bad_conn)
    assert :unauthorized == default_fn.(conn(:post, "/v1/broker/git-credential"))
  end

  test "children_from_env leaves broker_auth_fn nil when TAU_BROKER_BEARER_TOKEN is unset or blank" do
    for env_override <- [
          %{},
          %{"TAU_BROKER_BEARER_TOKEN" => ""},
          %{"TAU_BROKER_BEARER_TOKEN" => "   "}
        ] do
      env =
        Map.merge(
          %{
            "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
            "JOURNAL_BEARER_TOKEN" => "journal-secret",
            "TAU_DASHBOARD_ENABLED" => "false"
          },
          env_override
        )

      children = Runtime.children_from_env(env)
      {Bandit, bandit_opts} = List.last(children)
      {Tau.Entrypoints.Journal.Router, plug_opts} = bandit_opts[:plug]
      assert Keyword.fetch!(plug_opts, :broker_auth_fn) == nil
    end
  end

  test "children_from_env wires principal-bound broker_auth_fn without leaking token or accepting journal token" do
    for principal_override <- [
          %{},
          %{"TAU_BROKER_PRINCIPAL" => ""},
          %{"TAU_BROKER_PRINCIPAL" => "  "}
        ] do
      env =
        Map.merge(
          %{
            "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
            "JOURNAL_BEARER_TOKEN" => "journal-secret",
            "JOURNAL_ALLOWED_VISIBILITIES" => "public, private:ops",
            "TAU_BROKER_BEARER_TOKEN" => "broker-secret-token",
            "TAU_DASHBOARD_ENABLED" => "false"
          },
          principal_override
        )

      children = Runtime.children_from_env(env)
      {Bandit, bandit_opts} = List.last(children)
      {Tau.Entrypoints.Journal.Router, plug_opts} = bandit_opts[:plug]
      broker_auth_fn = Keyword.fetch!(plug_opts, :broker_auth_fn)

      assert is_function(broker_auth_fn, 1)
      refute inspect(bandit_opts) =~ "broker-secret-token"

      ok_conn =
        conn(:post, "/v1/broker/git-credential")
        |> Plug.Conn.put_req_header("authorization", "Bearer broker-secret-token")

      assert {:ok,
              %{visibilities: ["public", "private:ops"], principal: "principal.integrator_app"}} =
               broker_auth_fn.(ok_conn)

      journal_conn =
        conn(:post, "/v1/broker/git-credential")
        |> Plug.Conn.put_req_header("authorization", "Bearer journal-secret")

      assert :unauthorized == broker_auth_fn.(journal_conn)

      wrong_conn =
        conn(:post, "/v1/broker/git-credential")
        |> Plug.Conn.put_req_header("authorization", "Bearer wrong-token")

      assert :unauthorized == broker_auth_fn.(wrong_conn)
    end

    custom_children =
      Runtime.children_from_env(%{
        "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
        "JOURNAL_BEARER_TOKEN" => "journal-secret",
        "JOURNAL_ALLOWED_VISIBILITIES" => "public",
        "TAU_BROKER_BEARER_TOKEN" => "broker-secret-custom",
        "TAU_BROKER_PRINCIPAL" => "  principal.release_app  ",
        "TAU_DASHBOARD_ENABLED" => "false"
      })

    {Bandit, custom_bandit_opts} = List.last(custom_children)
    {Tau.Entrypoints.Journal.Router, custom_plug_opts} = custom_bandit_opts[:plug]
    custom_broker_auth_fn = Keyword.fetch!(custom_plug_opts, :broker_auth_fn)

    refute inspect(custom_bandit_opts) =~ "broker-secret-custom"

    ok_custom_conn =
      conn(:post, "/v1/broker/git-credential")
      |> Plug.Conn.put_req_header("authorization", "Bearer broker-secret-custom")

    assert {:ok, %{visibilities: ["public"], principal: "principal.release_app"}} =
             custom_broker_auth_fn.(ok_custom_conn)
  end

  test "children_from_env fails closed without crashing when TAU_BROKER_BEARER_TOKEN matches JOURNAL_BEARER_TOKEN" do
    children =
      Runtime.children_from_env(%{
        "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
        "JOURNAL_BEARER_TOKEN" => "shared-secret",
        "TAU_BROKER_BEARER_TOKEN" => "shared-secret",
        "TAU_DASHBOARD_ENABLED" => "false"
      })

    {Bandit, bandit_opts} = List.last(children)
    {Tau.Entrypoints.Journal.Router, plug_opts} = bandit_opts[:plug]
    broker_auth_fn = Keyword.fetch!(plug_opts, :broker_auth_fn)

    assert is_function(broker_auth_fn, 1)
    refute inspect(bandit_opts) =~ "shared-secret"

    req =
      conn(:post, "/v1/broker/git-credential")
      |> Plug.Conn.put_req_header("authorization", "Bearer shared-secret")

    assert :unauthorized == broker_auth_fn.(req)
  end
end
