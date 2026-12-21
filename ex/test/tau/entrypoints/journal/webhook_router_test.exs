defmodule Tau.Entrypoints.Journal.WebhookRouterTest do
  use ExUnit.Case, async: false

  import Plug.Conn
  import Plug.Test

  alias Tau.Composition.Journal
  alias Tau.Domain.GithubEvent
  alias Tau.Entrypoints.Journal.Router
  alias Tau.Test.PgCluster

  @secret "webhook-test-secret"
  @policy %{
    repos: %{"example/repo" => %{visibility: "private:ring", trust_boundary: "ring"}},
    principals: %{
      "local" => %{trust_boundary: "ring", capabilities: [:read_repo]},
      "foreign" => %{trust_boundary: "foreign", capabilities: [:read_repo]}
    }
  }
  @body ~s({ "action": "closed", "number": 4, "repository": {"full_name":"example/repo"}, "pull_request": {"merged":true} })

  setup_all do
    cluster = PgCluster.start!()
    Journal.migrate!(cluster.conn)
    on_exit(fn -> PgCluster.stop!(cluster) end)
    {:ok, db: cluster.conn}
  end

  test "captures a signed private delivery and queues one scoped publication", %{db: db} do
    pubsub = Tau.WebhookTest.PubSub
    start_supervised!({Phoenix.PubSub, name: pubsub})

    {relay, opts} =
      Journal.relay_child_spec(
        name: Tau.WebhookTest.Relay,
        conn: db,
        publish_fn: Journal.outbox_publisher(db, pubsub),
        sweep_interval_ms: 60_000
      )

    server = start_supervised!({relay, opts})
    public = GithubEvent.topic("example/repo", "pull_request")
    foreign = GithubEvent.scoped_topic("private:ring", "foreign", "example/repo", "pull_request")

    for topic <- [public, foreign, "journal:outbox"] do
      Phoenix.PubSub.subscribe(pubsub, topic)
    end

    assert {:error, :forbidden_subscription} =
             Journal.subscribe_github(pubsub, @policy, "foreign", "example/repo", "pull_request")

    parent = self()

    listener =
      spawn_link(fn ->
        :ok = Journal.subscribe_github(pubsub, @policy, "local", "example/repo", "pull_request")
        send(parent, :subscribed)
        forward_events(parent)
      end)

    assert_receive :subscribed

    assert %{status: 201, resp_body: response} = post(db)
    assert %{"journal_seq" => seq, "status" => "captured"} = JSON.decode!(response)
    assert [^seq] = Journal.sweep_outbox(server)

    assert_receive {:private_event, {:github_event, :advance_auto_merge_pointer, record}}
    assert record["subject"]["external_id"] == "pr:example/repo#4"
    assert record["journal_seq"] == seq

    refute Enum.any?(Journal.query(db, ["public"], %{kind: "github_event"}), fn public_record ->
             public_record["journal_seq"] == seq
           end)

    assert [^record] = Journal.query(db, ["private:ring"], %{kind: "github_event"})

    assert %{status: 200, resp_body: ~s({"status":"duplicate"})} = post(db)
    changed = String.replace(@body, ~s("number": 4), ~s("number": 5))
    assert %{status: 200, resp_body: ~s({"status":"duplicate"})} = post(db, body: changed)
    assert [] = Journal.sweep_outbox(server)
    refute_receive {:private_event, _}
    refute_received {:github_event, _, _}
    refute_received {:journal_outbox_published, _}
    send(listener, :stop)
  end

  test "rejects a bad signature and fails closed without a secret", %{db: db} do
    assert post(db, signing_secret: "wrong").status == 401
    assert post(db, signing_secret: "wrong", body: "{").status == 401
    assert post(db, webhook_secret: nil).status == 503
  end

  test "ignores signed unsupported events and rejects invalid input", %{db: db} do
    assert %{status: 202, resp_body: ~s({"status":"ignored"})} = post(db, type: "ping")
    assert post(db, body: "{").status == 422
    assert post(db, id: "invalid delivery").status == 422
  end

  test "rejects missing and duplicate webhook headers", %{db: db} do
    assert post(db, omit: "x-hub-signature-256").status == 401
    assert post(db, duplicate_signature: true).status == 401

    for header <- ["x-github-delivery", "x-github-event"] do
      assert post(db, omit: header).status == 422
    end
  end

  test "authenticates a multi-chunk body at the limit and rejects one byte more", %{db: db} do
    body = @body <> String.duplicate(" ", 1_048_576 - byte_size(@body))
    assert post(db, body: body, type: "ping").status == 202

    assert %{status: 413, resp_body: ~s({"error":"payload_too_large"})} =
             post(db, body: body <> " ")
  end

  test "rejects ambiguous check suites and deliveries without repository authority", %{db: db} do
    for prs <- [[], [%{"number" => 4}, %{"number" => 5}]] do
      body =
        @body
        |> JSON.decode!()
        |> Map.put("check_suite", %{"pull_requests" => prs})
        |> JSON.encode!()

      assert post(db, body: body, type: "check_suite").status == 422
    end

    assert post(db, policy: nil).status == 422
  end

  test "rejects a forged GitHub record from an authorized journal writer", %{db: db} do
    router = Router.init(conn: db, auth_fn: fn _ -> {:ok, ["public"]} end)

    {:ok, record} =
      GithubEvent.normalize(
        "forged-1",
        "pull_request",
        JSON.decode!(@body),
        public_policy(),
        "2026-01-01T00:00:00Z"
      )

    assert %{status: 403} =
             conn(:post, "/v1/journal/records", JSON.encode!(record))
             |> Router.call(router)
  end

  test "publishes public GitHub deliveries to cross-boundary subscribers", %{db: db} do
    pubsub = Tau.WebhookTest.PubSub
    start_supervised!({Phoenix.PubSub, name: pubsub})
    policy = public_policy()

    assert :ok =
             Journal.subscribe_github(pubsub, policy, "foreign", "Example/Repo", "pull_request")

    assert %{status: 201, resp_body: response} = post(db, id: "public-1", policy: policy)
    assert %{"journal_seq" => seq} = JSON.decode!(response)

    {relay, opts} =
      Journal.relay_child_spec(
        name: Tau.WebhookTest.Relay,
        conn: db,
        publish_fn: Journal.outbox_publisher(db, pubsub),
        sweep_interval_ms: 60_000
      )

    server = start_supervised!({relay, opts})
    assert [^seq] = Journal.sweep_outbox(server)
    assert_receive {:github_event, :advance_auto_merge_pointer, %{"journal_seq" => ^seq}}
  end

  defp public_policy do
    %{@policy | repos: %{"example/repo" => %{visibility: "public", trust_boundary: "ring"}}}
  end

  defp forward_events(parent) do
    receive do
      :stop ->
        :ok

      event ->
        send(parent, {:private_event, event})
        forward_events(parent)
    end
  end

  defp post(db, opts \\ []) do
    body = Keyword.get(opts, :body, @body)
    sig = :crypto.mac(:hmac, :sha256, Keyword.get(opts, :signing_secret, @secret), body)

    router =
      Router.init(
        conn: db,
        auth_fn: fn _ -> :error end,
        authority_policy: Keyword.get(opts, :policy, @policy),
        github_webhook_verifier: verifier(Keyword.get(opts, :webhook_secret, @secret))
      )

    conn(:post, "/v1/webhooks/github", body)
    |> put_req_header("content-type", "application/json")
    |> put_req_header("x-github-delivery", Keyword.get(opts, :id, "delivery-123"))
    |> put_req_header("x-github-event", Keyword.get(opts, :type, "pull_request"))
    |> put_req_header("x-hub-signature-256", "sha256=" <> Base.encode16(sig, case: :lower))
    |> delete_req_header(Keyword.get(opts, :omit, "unused"))
    |> duplicate_signature(Keyword.get(opts, :duplicate_signature, false))
    |> Router.call(router)
  end

  defp verifier(nil), do: nil

  defp verifier(secret),
    do: fn raw, signature -> GithubEvent.verify_signature(secret, raw, signature) end

  defp duplicate_signature(conn, true) do
    header = "x-hub-signature-256"
    [signature] = get_req_header(conn, header)
    %{conn | req_headers: [{header, signature} | conn.req_headers]}
  end

  defp duplicate_signature(conn, false), do: conn
end
