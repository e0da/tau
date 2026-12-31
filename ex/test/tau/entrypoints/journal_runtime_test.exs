defmodule Tau.Entrypoints.JournalRuntimeTest do
  use ExUnit.Case, async: false

  import Plug.Test

  alias Tau.Composition.{FleetCi, Journal}
  alias Tau.Entrypoints.Journal.Release
  alias Tau.Entrypoints.Journal.Router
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

  test "Fleet CI publishers require the release switch and an opted-in private repo" do
    env = fleet_ci_runtime_env()

    refute Enum.any?(Runtime.children_from_env(env), &publication_child?/1)

    enabled = Map.put(env, "TAU_FLEET_CI_PUBLICATION_ENABLED", "true")
    publishers = Enum.filter(Runtime.children_from_env(enabled), &publication_child?/1)

    assert [%{id: {Tau.Adapters.FleetCi.PublicationSweep, "acme/active"}}] = publishers

    assert_raise ArgumentError, ~r/Fleet CI.*vault/, fn ->
      Runtime.children_from_env(Map.delete(enabled, "TAU_BROKER_VAULT_DIR"))
    end
  end

  test "an invalid Fleet CI policy stops an explicitly enabled release" do
    for visibility <- ["public", "public\n", "private:acme\n"] do
      env = fleet_ci_runtime_env(visibility)
      enabled = Map.put(env, "TAU_FLEET_CI_PUBLICATION_ENABLED", "true")

      assert_raise ArgumentError, ~r/Fleet CI.*policy/, fn ->
        Runtime.children_from_env(enabled)
      end
    end
  end

  test "Fleet CI rejects an enabled release without a journal database" do
    for env <- [%{}, %{"DATABASE_URL" => ""}] do
      assert_raise ArgumentError, ~r/Fleet CI.*DATABASE_URL/, fn ->
        Runtime.children_from_env(Map.put(env, "TAU_FLEET_CI_PUBLICATION_ENABLED", "true"))
      end
    end

    assert_raise ArgumentError, ~r/TAU_FLEET_CI_PUBLICATION_ENABLED/, fn ->
      Runtime.children_from_env(%{"TAU_FLEET_CI_PUBLICATION_ENABLED" => "yes"})
    end
  end

  test "Fleet CI rejects incompatible Vault scopes before publisher startup" do
    env = fleet_ci_runtime_env()
    vault_path = Path.join(env["TAU_BROKER_VAULT_DIR"], "apps.json")
    base_manifest = vault_path |> File.read!() |> JSON.decode!()
    enabled = Map.put(env, "TAU_FLEET_CI_PUBLICATION_ENABLED", "true")

    for {field, value, error} <- [
          {"app_id", "90002", "ci_app_mismatch"},
          {"repos", ["acme/other"], "repo_not_allowed"},
          {"permissions", %{"checks" => "read"}, "invalid_ci_app_permissions"}
        ] do
      manifest = put_in(base_manifest, ["principal.ci_app", field], value)
      File.write!(vault_path, JSON.encode!(manifest))

      assert_raise ArgumentError, ~r/#{error}/, fn -> Runtime.children_from_env(enabled) end
    end
  end

  test "the disabled Fleet CI extension preserves existing journal authority" do
    env = fleet_ci_runtime_env()
    policy_path = env["TAU_AUTHORITY_POLICY_PATH"]
    policy = policy_path |> File.read!() |> JSON.decode!()
    malformed = put_in(policy, ["repos", "acme/active", "fleet_ci"], %{})
    File.write!(policy_path, JSON.encode!(malformed))

    assert {Bandit, [plug: {Router, router_opts}, port: _, ip: _]} =
             env |> Runtime.children_from_env() |> List.last()

    assert %{repos: %{"acme/active" => %{visibility: "private:acme"}}} =
             Keyword.fetch!(router_opts, :authority_policy)

    assert_raise ArgumentError, ~r/Fleet CI.*policy/, fn ->
      Runtime.children_from_env(Map.put(env, "TAU_FLEET_CI_PUBLICATION_ENABLED", "true"))
    end
  end

  test "an unavailable journal connection is a retryable publication page failure" do
    conn = :tau_fleet_disconnected_test_database
    broker = fn _, _ -> flunk("an unavailable journal must not mint a token") end

    assert %{start: {_, :start_link, [opts]}} =
             FleetCi.publication_child_spec(conn, "acme/active", %{}, broker)

    assert {:error, :publication_database_unavailable} = Keyword.fetch!(opts, :read_page).(nil)
  end

  defp publication_child?(%{id: {Tau.Adapters.FleetCi.PublicationSweep, _}}), do: true
  defp publication_child?(_), do: false

  defp fleet_ci_runtime_env(visibility \\ "private:acme") do
    root = Path.join(System.tmp_dir!(), "tau_fleet_runtime_#{System.unique_integer([:positive])}")
    File.mkdir_p!(root)
    on_exit(fn -> File.rm_rf!(root) end)
    policy_path = Path.join(root, "authority.json")

    File.write!(
      policy_path,
      JSON.encode!(%{
        "principals" => %{},
        "repos" => %{
          "acme/active" => %{
            "trust_boundary" => "boundary.acme",
            "visibility" => visibility,
            "fleet_ci" => %{
              "ci_app_id" => 90_001,
              "policy_revision" => "pol-v1",
              "default_branch" => "main",
              "check_names" => ["tau / ci"]
            }
          },
          "acme/inactive" => %{
            "trust_boundary" => "boundary.acme",
            "visibility" => "private:acme"
          }
        }
      })
    )

    key = :public_key.generate_key({:rsa, 2048, 65_537})
    pem = :public_key.pem_encode([:public_key.pem_entry_encode(:RSAPrivateKey, key)])
    pem_path = Path.join(root, "ci.pem")
    File.write!(pem_path, pem)
    File.chmod!(pem_path, 0o600)

    File.write!(
      Path.join(root, "apps.json"),
      JSON.encode!(%{
        "principal.ci_app" => %{
          "app_id" => "90001",
          "installation_id" => "42001",
          "pem_path" => "ci.pem",
          "repos" => ["acme/active"]
        }
      })
    )

    %{
      "DATABASE_URL" => "postgres://journal_app@localhost/tau_journal",
      "JOURNAL_BEARER_TOKEN" => "fixture",
      "TAU_DASHBOARD_ENABLED" => "false",
      "TAU_AUTHORITY_POLICY_PATH" => policy_path,
      "TAU_BROKER_VAULT_DIR" => root
    }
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

  test "the journal release upgrades an existing database with the durable Fleet CI tables", %{
    cluster: cluster
  } do
    assert :ok = Journal.migrate!(cluster.conn)

    postgres =
      start_supervised!(
        {Postgrex, socket_dir: cluster.socket_dir, username: "postgres", database: "tau_test"}
      )

    Postgrex.query!(postgres, "CREATE ROLE journal_runtime LOGIN NOSUPERUSER NOBYPASSRLS")
    Postgrex.query!(cluster.conn, "GRANT SELECT ON journal_records TO journal_runtime")

    assert %{rows: [[nil]]} =
             Postgrex.query!(cluster.conn, "SELECT to_regclass('fleet_ci_publish_intents')::text")

    url = "postgres://tau_app@/tau_test?host=#{URI.encode_www_form(cluster.socket_dir)}"
    assert :ok = Release.migrate!(%{"DATABASE_URL" => url})

    assert %{rows: [[true]]} =
             Postgrex.query!(
               cluster.conn,
               """
               SELECT bool_and(to_regclass(name) IS NOT NULL)
               FROM unnest($1::text[]) AS name
               """,
               [~w(fleet_ci_consumer_cursors fleet_ci_admissions fleet_ci_workers
                    fleet_ci_generations fleet_ci_publish_intents)]
             )

    assert :ok = Release.migrate!(%{"DATABASE_URL" => url})

    assert %{rows: [[true, false]]} =
             Postgrex.query!(cluster.conn, """
             SELECT has_table_privilege('journal_runtime', 'journal_records', 'SELECT'),
                    has_table_privilege('journal_runtime', 'fleet_ci_publish_intents', 'SELECT')
             """)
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
            "TAU_BROKER_ALLOWED_VISIBILITIES" => "public",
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
            "JOURNAL_ALLOWED_VISIBILITIES" => "public, private:a",
            "TAU_BROKER_ALLOWED_VISIBILITIES" => "public, private:b",
            "TAU_BROKER_BEARER_TOKEN" => "broker-secret-token",
            "TAU_DASHBOARD_ENABLED" => "false"
          },
          principal_override
        )

      children = Runtime.children_from_env(env)
      {Bandit, bandit_opts} = List.last(children)
      {Tau.Entrypoints.Journal.Router, plug_opts} = bandit_opts[:plug]
      auth_fn = Keyword.fetch!(plug_opts, :auth_fn)
      broker_auth_fn = Keyword.fetch!(plug_opts, :broker_auth_fn)

      assert is_function(broker_auth_fn, 1)
      refute inspect(bandit_opts) =~ "broker-secret-token"

      journal_read_conn =
        conn(:get, "/v1/journal/records")
        |> Plug.Conn.put_req_header("authorization", "Bearer journal-secret")

      assert {:ok, ["public", "private:a"]} = auth_fn.(journal_read_conn)

      ok_conn =
        conn(:post, "/v1/broker/git-credential")
        |> Plug.Conn.put_req_header("authorization", "Bearer broker-secret-token")

      assert {:ok,
              %{visibilities: ["public", "private:b"], principal: "principal.integrator_app"}} =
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
        "TAU_BROKER_ALLOWED_VISIBILITIES" => "public",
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
        "TAU_BROKER_ALLOWED_VISIBILITIES" => "public",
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

  test "children_from_env falls back to Application env when TAU_AUTHORITY_POLICY_PATH is unset or blank" do
    prev = Application.get_env(:tau, :journal_authority_policy)

    on_exit(fn ->
      if is_nil(prev) do
        Application.delete_env(:tau, :journal_authority_policy)
      else
        Application.put_env(:tau, :journal_authority_policy, prev)
      end
    end)

    fallback_policy = %{
      principals: %{
        "principal.integrator_app" => %{
          kind: :github_app,
          trust_boundary: "boundary.primary",
          capabilities: [:push_branch, :read_repo]
        }
      },
      repos: %{
        "example/repo" => %{trust_boundary: "boundary.primary", visibility: "public"}
      }
    }

    Application.put_env(:tau, :journal_authority_policy, fallback_policy)

    for env_override <- [
          %{},
          %{"TAU_AUTHORITY_POLICY_PATH" => ""},
          %{"TAU_AUTHORITY_POLICY_PATH" => "   "}
        ] do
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
      assert Keyword.fetch!(plug_opts, :authority_policy) == fallback_policy
    end
  end

  test "children_from_env loads TAU_AUTHORITY_POLICY_PATH and serves 200 git-credential with audit",
       %{cluster: cluster} do
    url = "postgres://postgres@/postgres?host=#{URI.encode_www_form(cluster.socket_dir)}"
    Journal.migrate!(cluster.conn)

    dir =
      Path.join(
        System.tmp_dir!(),
        "tau_runtime_policy_ok_#{System.unique_integer([:positive, :monotonic])}"
      )

    File.mkdir_p!(dir)
    on_exit(fn -> File.rm_rf!(dir) end)

    policy_path = Path.join(dir, "authority_policy.json")

    File.write!(
      policy_path,
      JSON.encode!(%{
        "principals" => %{
          "principal.integrator_app" => %{
            "kind" => "github_app",
            "trust_boundary" => "boundary.primary",
            "capabilities" => ["open_pr", "push_branch", "arm_auto_merge", "read_repo"]
          }
        },
        "repos" => %{
          "example/policy-e2e" => %{
            "trust_boundary" => "boundary.primary",
            "visibility" => "public"
          }
        }
      })
    )

    File.chmod!(policy_path, 0o600)

    children =
      Runtime.children_from_env(%{
        "DATABASE_URL" => url,
        "JOURNAL_BEARER_TOKEN" => "journal-secret",
        "TAU_BROKER_BEARER_TOKEN" => "broker-secret",
        "JOURNAL_ALLOWED_VISIBILITIES" => "public",
        "TAU_BROKER_ALLOWED_VISIBILITIES" => "public",
        "TAU_AUTHORITY_POLICY_PATH" => policy_path,
        "TAU_DASHBOARD_ENABLED" => "false"
      })

    {Bandit, bandit_opts} = List.last(children)
    {Router, plug_opts} = bandit_opts[:plug]

    assert Keyword.fetch!(plug_opts, :authority_policy) == %{
             principals: %{
               "principal.integrator_app" => %{
                 kind: :github_app,
                 trust_boundary: "boundary.primary",
                 capabilities: [:open_pr, :push_branch, :arm_auto_merge, :read_repo]
               }
             },
             repos: %{
               "example/policy-e2e" => %{
                 trust_boundary: "boundary.primary",
                 visibility: "public"
               }
             }
           }

    router_opts =
      plug_opts
      |> Keyword.put(:conn, cluster.conn)
      |> Keyword.put(:broker_fn, fn "principal.integrator_app", "example/policy-e2e" ->
        {:ok, %{token: "minted-e2e-secret", expires_at: "2026-12-24T12:00:00Z"}}
      end)
      |> Router.init()

    req =
      conn(
        :post,
        "/v1/broker/git-credential",
        JSON.encode!(%{"repo" => "example/policy-e2e", "capability" => "push_branch"})
      )
      |> Plug.Conn.put_req_header("authorization", "Bearer broker-secret")
      |> Plug.Conn.put_req_header("content-type", "application/json")
      |> Router.call(router_opts)

    assert req.status == 200
    resp = JSON.decode!(req.resp_body)
    assert resp["username"] == "x-access-token"
    assert resp["password"] == "minted-e2e-secret"
    assert resp["expires_at"] == "2026-12-24T12:00:00Z"

    records = Journal.query(cluster.conn, ["public"], %{kind: "verdict"})

    assert Enum.any?(records, fn rec ->
             rec["payload"]["event"] == "broker.git_credential.minted" and
               rec["subject"]["repo"] == "example/policy-e2e"
           end)

    refute String.contains?(JSON.encode!(records), "minted-e2e-secret")
  end

  test "children_from_env fails closed (nil -> 503 broker_unconfigured) on invalid TAU_AUTHORITY_POLICY_PATH",
       %{cluster: cluster} do
    dir =
      Path.join(
        System.tmp_dir!(),
        "tau_runtime_policy_bad_#{System.unique_integer([:positive, :monotonic])}"
      )

    File.mkdir_p!(dir)
    on_exit(fn -> File.rm_rf!(dir) end)

    valid_json =
      JSON.encode!(%{
        "principals" => %{
          "principal.integrator_app" => %{
            "kind" => "github_app",
            "trust_boundary" => "boundary.primary",
            "capabilities" => ["push_branch"]
          }
        },
        "repos" => %{
          "example/repo" => %{"trust_boundary" => "boundary.primary", "visibility" => "public"}
        }
      })

    target_path = Path.join(dir, "target.json")
    File.write!(target_path, valid_json)
    File.chmod!(target_path, 0o600)

    symlink_path = Path.join(dir, "symlink.json")
    File.ln_s!(target_path, symlink_path)

    world_writable_path = Path.join(dir, "world_writable.json")
    File.write!(world_writable_path, valid_json)
    File.chmod!(world_writable_path, 0o666)

    malformed_path = Path.join(dir, "malformed.json")
    File.write!(malformed_path, "{broken json")
    File.chmod!(malformed_path, 0o600)

    unknown_kind_path = Path.join(dir, "unknown_kind.json")

    File.write!(
      unknown_kind_path,
      JSON.encode!(%{
        "principals" => %{
          "principal.integrator_app" => %{
            "kind" => "unknown_kind_value",
            "trust_boundary" => "boundary.primary",
            "capabilities" => ["push_branch"]
          }
        },
        "repos" => %{
          "example/repo" => %{"trust_boundary" => "boundary.primary", "visibility" => "public"}
        }
      })
    )

    File.chmod!(unknown_kind_path, 0o600)

    unknown_cap_path = Path.join(dir, "unknown_cap.json")

    File.write!(
      unknown_cap_path,
      JSON.encode!(%{
        "principals" => %{
          "principal.integrator_app" => %{
            "kind" => "github_app",
            "trust_boundary" => "boundary.primary",
            "capabilities" => ["unknown_cap_value"]
          }
        },
        "repos" => %{
          "example/repo" => %{"trust_boundary" => "boundary.primary", "visibility" => "public"}
        }
      })
    )

    File.chmod!(unknown_cap_path, 0o600)

    missing_fields_path = Path.join(dir, "missing_fields.json")
    File.write!(missing_fields_path, JSON.encode!(%{"principals" => %{}}))
    File.chmod!(missing_fields_path, 0o600)

    missing_file_path = Path.join(dir, "does_not_exist.json")

    for bad_path <- [
          symlink_path,
          world_writable_path,
          malformed_path,
          unknown_kind_path,
          unknown_cap_path,
          missing_fields_path,
          missing_file_path
        ] do
      children =
        Runtime.children_from_env(%{
          "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
          "JOURNAL_BEARER_TOKEN" => "journal-secret",
          "TAU_BROKER_BEARER_TOKEN" => "broker-secret",
          "JOURNAL_ALLOWED_VISIBILITIES" => "public",
          "TAU_BROKER_ALLOWED_VISIBILITIES" => "public",
          "TAU_AUTHORITY_POLICY_PATH" => bad_path,
          "TAU_DASHBOARD_ENABLED" => "false"
        })

      {Bandit, bandit_opts} = List.last(children)
      {Router, plug_opts} = bandit_opts[:plug]
      assert Keyword.fetch!(plug_opts, :authority_policy) == nil

      router_opts =
        plug_opts
        |> Keyword.put(:conn, cluster.conn)
        |> Keyword.put(:broker_fn, fn _principal, _repo ->
          {:ok, %{token: "should-not-mint", expires_at: "2026-12-24T12:00:00Z"}}
        end)
        |> Router.init()

      req =
        conn(
          :post,
          "/v1/broker/git-credential",
          JSON.encode!(%{"repo" => "example/repo", "capability" => "push_branch"})
        )
        |> Plug.Conn.put_req_header("authorization", "Bearer broker-secret")
        |> Plug.Conn.put_req_header("content-type", "application/json")
        |> Router.call(router_opts)

      assert req.status == 503
      assert JSON.decode!(req.resp_body) == %{"error" => "broker_unconfigured"}
    end
  end

  test "children_from_env wires both TAU_BROKER_BEARER_TOKEN and TAU_BROKER_REVIEW_BEARER_TOKEN without leaking tokens" do
    children =
      Runtime.children_from_env(%{
        "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
        "JOURNAL_BEARER_TOKEN" => "journal-secret",
        "JOURNAL_ALLOWED_VISIBILITIES" => "public, private:a",
        "TAU_BROKER_ALLOWED_VISIBILITIES" => "public, private:b",
        "TAU_BROKER_BEARER_TOKEN" => "integrator-secret-token",
        "TAU_BROKER_REVIEW_BEARER_TOKEN" => "review-secret-token",
        "TAU_DASHBOARD_ENABLED" => "false"
      })

    {Bandit, bandit_opts} = List.last(children)
    {Tau.Entrypoints.Journal.Router, plug_opts} = bandit_opts[:plug]
    auth_fn = Keyword.fetch!(plug_opts, :auth_fn)
    broker_auth_fn = Keyword.fetch!(plug_opts, :broker_auth_fn)

    assert is_function(broker_auth_fn, 1)
    inspected = inspect(bandit_opts)
    refute inspected =~ "journal-secret"
    refute inspected =~ "integrator-secret-token"
    refute inspected =~ "review-secret-token"

    journal_read_conn =
      conn(:get, "/v1/journal/records")
      |> Plug.Conn.put_req_header("authorization", "Bearer journal-secret")

    assert {:ok, ["public", "private:a"]} = auth_fn.(journal_read_conn)

    integrator_conn =
      conn(:post, "/v1/broker/git-credential")
      |> Plug.Conn.put_req_header("authorization", "Bearer integrator-secret-token")

    assert {:ok, %{visibilities: ["public", "private:b"], principal: "principal.integrator_app"}} =
             broker_auth_fn.(integrator_conn)

    review_conn =
      conn(:post, "/v1/broker/git-credential")
      |> Plug.Conn.put_req_header("authorization", "Bearer review-secret-token")

    assert {:ok, %{visibilities: ["public", "private:b"], principal: "principal.review_app"}} =
             broker_auth_fn.(review_conn)

    journal_conn =
      conn(:post, "/v1/broker/git-credential")
      |> Plug.Conn.put_req_header("authorization", "Bearer journal-secret")

    assert :unauthorized == broker_auth_fn.(journal_conn)

    wrong_conn =
      conn(:post, "/v1/broker/git-credential")
      |> Plug.Conn.put_req_header("authorization", "Bearer unknown-token")

    assert :unauthorized == broker_auth_fn.(wrong_conn)
  end

  test "children_from_env supports TAU_BROKER_REVIEW_BEARER_TOKEN alone and fails closed on token collisions" do
    review_only_children =
      Runtime.children_from_env(%{
        "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
        "JOURNAL_BEARER_TOKEN" => "journal-secret",
        "TAU_BROKER_BEARER_TOKEN" => "   ",
        "TAU_BROKER_REVIEW_BEARER_TOKEN" => "review-only-secret",
        "TAU_BROKER_ALLOWED_VISIBILITIES" => "public",
        "TAU_DASHBOARD_ENABLED" => "false"
      })

    {Bandit, review_bandit_opts} = List.last(review_only_children)
    {Tau.Entrypoints.Journal.Router, review_plug_opts} = review_bandit_opts[:plug]
    review_auth_fn = Keyword.fetch!(review_plug_opts, :broker_auth_fn)
    refute inspect(review_bandit_opts) =~ "review-only-secret"

    ok_review =
      conn(:post, "/v1/broker/git-credential")
      |> Plug.Conn.put_req_header("authorization", "Bearer review-only-secret")

    assert {:ok, %{visibilities: ["public"], principal: "principal.review_app"}} =
             review_auth_fn.(ok_review)

    # Collision cases: review == journal, or review == primary broker token
    for env_override <- [
          %{
            "TAU_BROKER_REVIEW_BEARER_TOKEN" => "journal-secret"
          },
          %{
            "TAU_BROKER_BEARER_TOKEN" => "integrator-secret",
            "TAU_BROKER_REVIEW_BEARER_TOKEN" => "journal-secret"
          },
          %{
            "TAU_BROKER_BEARER_TOKEN" => "same-broker-secret",
            "TAU_BROKER_REVIEW_BEARER_TOKEN" => "same-broker-secret"
          }
        ] do
      env =
        Map.merge(
          %{
            "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
            "JOURNAL_BEARER_TOKEN" => "journal-secret",
            "TAU_BROKER_ALLOWED_VISIBILITIES" => "public",
            "TAU_DASHBOARD_ENABLED" => "false"
          },
          env_override
        )

      children = Runtime.children_from_env(env)
      {Bandit, bandit_opts} = List.last(children)
      {Tau.Entrypoints.Journal.Router, plug_opts} = bandit_opts[:plug]
      broker_auth_fn = Keyword.fetch!(plug_opts, :broker_auth_fn)

      assert is_function(broker_auth_fn, 1)

      for candidate <- ["journal-secret", "integrator-secret", "same-broker-secret"] do
        req =
          conn(:post, "/v1/broker/git-credential")
          |> Plug.Conn.put_req_header("authorization", "Bearer " <> candidate)

        assert :unauthorized == broker_auth_fn.(req)
      end
    end
  end

  test "children_from_env raises ArgumentError when broker tokens are configured without valid TAU_BROKER_ALLOWED_VISIBILITIES" do
    base_env = %{
      "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
      "JOURNAL_BEARER_TOKEN" => "journal-secret",
      "JOURNAL_ALLOWED_VISIBILITIES" => "public,private:a",
      "TAU_DASHBOARD_ENABLED" => "false"
    }

    token_configs = [
      %{"TAU_BROKER_BEARER_TOKEN" => "integrator-secret"},
      %{"TAU_BROKER_REVIEW_BEARER_TOKEN" => "review-secret"},
      %{
        "TAU_BROKER_BEARER_TOKEN" => "integrator-secret",
        "TAU_BROKER_REVIEW_BEARER_TOKEN" => "review-secret"
      }
    ]

    invalid_broker_visibilities = [
      %{},
      %{"TAU_BROKER_ALLOWED_VISIBILITIES" => ""},
      %{"TAU_BROKER_ALLOWED_VISIBILITIES" => "   "},
      %{"TAU_BROKER_ALLOWED_VISIBILITIES" => " , "},
      %{"TAU_BROKER_ALLOWED_VISIBILITIES" => "invalid"},
      %{"TAU_BROKER_ALLOWED_VISIBILITIES" => "public,private:"},
      %{"TAU_BROKER_ALLOWED_VISIBILITIES" => "public,PRIVATE:A"},
      %{"TAU_BROKER_ALLOWED_VISIBILITIES" => "public,private:bad/slash"}
    ]

    for token_cfg <- token_configs, vis_cfg <- invalid_broker_visibilities do
      env = base_env |> Map.merge(token_cfg) |> Map.merge(vis_cfg)

      assert_raise ArgumentError, ~r/TAU_BROKER_ALLOWED_VISIBILITIES/, fn ->
        Runtime.children_from_env(env)
      end
    end
  end

  test "children_from_env does not require TAU_BROKER_ALLOWED_VISIBILITIES when no broker tokens are configured" do
    for env_override <- [
          %{},
          %{"TAU_BROKER_BEARER_TOKEN" => " ", "TAU_BROKER_REVIEW_BEARER_TOKEN" => ""}
        ] do
      env =
        Map.merge(
          %{
            "DATABASE_URL" => "postgres://u:p@localhost:5432/tau_journal",
            "JOURNAL_BEARER_TOKEN" => "journal-secret",
            "JOURNAL_ALLOWED_VISIBILITIES" => "public,private:a",
            "TAU_DASHBOARD_ENABLED" => "false"
          },
          env_override
        )

      children = Runtime.children_from_env(env)
      {Bandit, bandit_opts} = List.last(children)
      {Tau.Entrypoints.Journal.Router, plug_opts} = bandit_opts[:plug]
      assert Keyword.fetch!(plug_opts, :broker_auth_fn) == nil

      auth_fn = Keyword.fetch!(plug_opts, :auth_fn)

      req =
        conn(:get, "/v1/journal/records")
        |> Plug.Conn.put_req_header("authorization", "Bearer journal-secret")

      assert {:ok, ["public", "private:a"]} = auth_fn.(req)
    end
  end
end
