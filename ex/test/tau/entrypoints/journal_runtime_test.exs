defmodule Tau.Entrypoints.JournalRuntimeTest do
  use ExUnit.Case, async: false

  import Plug.Test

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
        "PORT" => "4090",
        "JOURNAL_ALLOWED_VISIBILITIES" => "public,private:ops"
      })

    assert length(children) == 2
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
end
