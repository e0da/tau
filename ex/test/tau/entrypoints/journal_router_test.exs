defmodule Tau.Entrypoints.JournalRouterTest do
  use ExUnit.Case, async: false
  import Plug.Test
  import Plug.Conn

  alias Tau.Composition.Journal
  alias Tau.Entrypoints.Journal.Router
  alias Tau.Test.PgCluster

  setup_all do
    cluster = PgCluster.start!()
    Journal.migrate!(cluster.conn)

    on_exit(fn -> PgCluster.stop!(cluster) end)

    auth_fn = fn conn ->
      case get_req_header(conn, "authorization") do
        ["Bearer public-token"] -> {:ok, ["public"]}
        ["Bearer private-token"] -> {:ok, ["public", "private:acme"]}
        _ -> :error
      end
    end

    opts = Router.init(conn: cluster.conn, auth_fn: auth_fn)
    {:ok, conn: cluster.conn, opts: opts}
  end

  setup %{conn: conn} do
    Postgrex.query!(
      conn,
      "TRUNCATE journal_verdicts, journal_checkpoints, journal_outbox, journal_records RESTART IDENTITY",
      []
    )

    :ok
  end

  defp sample_record(visibility, record_id, hash) do
    %{
      "schema_version" => "1.0.0",
      "journal_seq" => 1,
      "record_id" => record_id,
      "subject" => %{
        "visibility" => visibility,
        "repo" => "e0da/tau",
        "kind" => "issue",
        "external_id" => "403"
      },
      "content_hash" => hash,
      "source_updated_at" => "2026-12-12T10:00:00Z",
      "observed_at" => "2026-12-12T10:00:01Z",
      "payload" => %{"title" => "HTTP journal record"}
    }
  end

  defp request(method, path, body, token, opts) do
    c =
      if is_nil(body) do
        conn(method, path)
      else
        conn(method, path, body)
        |> put_req_header("content-type", "application/json")
      end

    c =
      if token do
        put_req_header(c, "authorization", "Bearer #{token}")
      else
        c
      end

    Router.call(c, opts)
  end

  test "healthz and 404 routes", %{opts: opts} do
    res = request(:get, "/healthz", nil, nil, opts)
    assert res.status == 200
    assert JSON.decode!(res.resp_body) == %{"status" => "ok"}

    not_found = request(:get, "/unknown", nil, nil, opts)
    assert not_found.status == 404
    assert JSON.decode!(not_found.resp_body) == %{"error" => "not_found"}
  end

  test "rejects unauthenticated requests on all journal endpoints", %{opts: opts} do
    assert request(:get, "/v1/journal/records", nil, nil, opts).status == 401
    assert request(:get, "/v1/journal/checkpoint/public", nil, nil, opts).status == 401
    assert request(:post, "/v1/journal/records", "{}", nil, opts).status == 401
  end

  test "captures, deduplicates, rejects conflicts/invalid/forbidden, and isolates reads via RLS",
       %{
         opts: opts
       } do
    pub = sample_record("public", "jrec_01h2xcejqtf2nbrexx3vqjhp61", String.duplicate("a", 64))

    priv =
      sample_record("private:acme", "jrec_01h2xcejqtf2nbrexx3vqjhp62", String.duplicate("b", 64))

    # Oversized body -> 413
    oversized = String.duplicate("x", 1_048_577)
    assert request(:post, "/v1/journal/records", oversized, "public-token", opts).status == 413

    # Bad JSON -> 400
    assert request(:post, "/v1/journal/records", "{not-json", "public-token", opts).status == 400

    # Invalid record -> 422
    assert request(
             :post,
             "/v1/journal/records",
             JSON.encode!(%{"bad" => true}),
             "public-token",
             opts
           ).status ==
             422

    # Public caller cannot write private record -> 403
    assert request(:post, "/v1/journal/records", JSON.encode!(priv), "public-token", opts).status ==
             403

    # First capture -> 201, duplicate -> 200, conflicting record_id -> 409
    r1 = request(:post, "/v1/journal/records", JSON.encode!(pub), "public-token", opts)
    assert r1.status == 201
    assert JSON.decode!(r1.resp_body) == %{"status" => "captured", "journal_seq" => 1}

    r2 = request(:post, "/v1/journal/records", JSON.encode!(pub), "public-token", opts)
    assert r2.status == 200
    assert JSON.decode!(r2.resp_body) == %{"status" => "duplicate"}

    conflict = Map.put(pub, "content_hash", String.duplicate("c", 64))

    assert request(:post, "/v1/journal/records", JSON.encode!(conflict), "public-token", opts).status ==
             409

    # Private caller captures private record -> 201
    r_priv = request(:post, "/v1/journal/records", JSON.encode!(priv), "private-token", opts)
    assert r_priv.status == 201
    %{"status" => "captured", "journal_seq" => priv_seq} = JSON.decode!(r_priv.resp_body)

    # Public caller reusing a private record_id does not get 409 (no cross-visibility oracle)
    pub_same_id = sample_record("public", priv["record_id"], String.duplicate("d", 64))

    assert request(:post, "/v1/journal/records", JSON.encode!(pub_same_id), "public-token", opts).status ==
             201

    # Public reader sees only public records and checkpoint 0 for private:acme
    pub_list = request(:get, "/v1/journal/records", nil, "public-token", opts)
    assert pub_list.status == 200
    assert length(JSON.decode!(pub_list.resp_body)["records"]) == 2

    pub_cp = request(:get, "/v1/journal/checkpoint/private:acme", nil, "public-token", opts)
    assert pub_cp.status == 200
    assert JSON.decode!(pub_cp.resp_body) == %{"visibility" => "private:acme", "journal_seq" => 0}

    # Private reader sees all 3 records and private checkpoint matching priv_seq
    priv_list = request(:get, "/v1/journal/records", nil, "private-token", opts)
    assert priv_list.status == 200
    assert length(JSON.decode!(priv_list.resp_body)["records"]) == 3

    priv_cp = request(:get, "/v1/journal/checkpoint/private:acme", nil, "private-token", opts)
    assert priv_cp.status == 200

    assert JSON.decode!(priv_cp.resp_body) == %{
             "visibility" => "private:acme",
             "journal_seq" => priv_seq
           }
  end

  test "supports kind, subject_id, since_seq, and limit query filters with RLS enforcement", %{
    opts: opts
  } do
    r1 =
      sample_record("public", "jrec_01h2xcejqtf2nbrexx3vqjhp71", String.duplicate("1", 64))
      |> put_in(["subject", "kind"], "ci_telemetry")
      |> put_in(["subject", "external_id"], "run-1")

    r2 =
      sample_record("public", "jrec_01h2xcejqtf2nbrexx3vqjhp72", String.duplicate("2", 64))
      |> put_in(["subject", "kind"], "deck_state")
      |> put_in(["subject", "external_id"], "card-1")

    r3 =
      sample_record("private:acme", "jrec_01h2xcejqtf2nbrexx3vqjhp73", String.duplicate("3", 64))
      |> put_in(["subject", "kind"], "ci_telemetry")
      |> put_in(["subject", "external_id"], "run-2")

    r4 =
      sample_record("public", "jrec_01h2xcejqtf2nbrexx3vqjhp74", String.duplicate("4", 64))
      |> put_in(["subject", "kind"], "ci_telemetry")
      |> put_in(["subject", "external_id"], "run-3")

    for {rec, tok} <- [
          {r1, "public-token"},
          {r2, "public-token"},
          {r3, "private-token"},
          {r4, "public-token"}
        ] do
      assert request(:post, "/v1/journal/records", JSON.encode!(rec), tok, opts).status == 201
    end

    # Filter by kind (public token must not see private ci_telemetry)
    by_kind_pub =
      request(:get, "/v1/journal/records?kind=ci_telemetry", nil, "public-token", opts)

    assert by_kind_pub.status == 200
    pub_ids = Enum.map(JSON.decode!(by_kind_pub.resp_body)["records"], & &1["record_id"])
    assert pub_ids == [r1["record_id"], r4["record_id"]]

    # Private token sees all 3 ci_telemetry records
    by_kind_priv =
      request(:get, "/v1/journal/records?kind=ci_telemetry", nil, "private-token", opts)

    assert by_kind_priv.status == 200
    priv_ids = Enum.map(JSON.decode!(by_kind_priv.resp_body)["records"], & &1["record_id"])
    assert priv_ids == [r1["record_id"], r3["record_id"], r4["record_id"]]

    # Filter by subject_id
    by_sub = request(:get, "/v1/journal/records?subject_id=card-1", nil, "public-token", opts)
    assert by_sub.status == 200

    assert Enum.map(JSON.decode!(by_sub.resp_body)["records"], & &1["record_id"]) == [
             r2["record_id"]
           ]

    # Filter by since_seq and limit
    by_seq =
      request(:get, "/v1/journal/records?since_seq=1&limit=1", nil, "public-token", opts)

    assert by_seq.status == 200

    assert Enum.map(JSON.decode!(by_seq.resp_body)["records"], & &1["record_id"]) == [
             r2["record_id"]
           ]

    # Invalid query params -> 400
    assert request(:get, "/v1/journal/records?since_seq=-1", nil, "public-token", opts).status ==
             400

    assert request(:get, "/v1/journal/records?limit=0", nil, "public-token", opts).status == 400
    assert request(:get, "/v1/journal/records?limit=abc", nil, "public-token", opts).status == 400

    # Structured (list/map) query params and BIGINT overflow -> 400
    for bad_query <- [
          "since_seq[]=1",
          "limit[a]=1",
          "kind[]=issue",
          "subject_id[a]=1",
          "since_seq=99999999999999999999",
          "limit=99999999999999999999"
        ] do
      res = request(:get, "/v1/journal/records?#{bad_query}", nil, "public-token", opts)
      assert res.status == 400
      assert JSON.decode!(res.resp_body) == %{"error" => "invalid_query_params"}
    end
  end
end
