defmodule Tau.Entrypoints.Journal.EventStreamTest do
  use ExUnit.Case, async: false

  import Plug.Conn
  import Plug.Test

  alias Tau.Composition.Journal
  alias Tau.Domain.GithubEvent
  alias Tau.Entrypoints.Journal.Router
  alias Tau.Test.PgCluster

  @secret "stream-webhook-secret"
  @local_token "local-stream-token"
  @foreign_token "foreign-stream-token"
  @no_principal_token "no-principal-token"
  @no_read_token "no-read-stream-token"

  @policy %{
    repos: %{
      "example/private-repo" => %{visibility: "private:ring", trust_boundary: "ring"},
      "example/public-repo" => %{visibility: "public", trust_boundary: "ring"}
    },
    principals: %{
      "local" => %{trust_boundary: "ring", capabilities: [:read_repo]},
      "foreign" => %{trust_boundary: "foreign", capabilities: [:read_repo]},
      "no_read" => %{trust_boundary: "ring", capabilities: []}
    }
  }

  @review_approved_body ~s({"action":"submitted","repository":{"full_name":"example/private-repo"},"pull_request":{"number":17},"review":{"state":"approved"}})
  @release_published_body ~s({"action":"published","repository":{"full_name":"example/private-repo"},"release":{"tag_name":"v2.1.0","draft":false,"prerelease":false}})

  setup_all do
    cluster = PgCluster.start!()
    Journal.migrate!(cluster.conn)
    on_exit(fn -> PgCluster.stop!(cluster) end)
    {:ok, db: cluster.conn}
  end

  setup %{db: db} do
    id = System.unique_integer([:positive])
    pubsub = Module.concat(Tau.EventStreamTest.PubSub, :"P#{id}")
    relay_name = Module.concat(Tau.EventStreamTest.Relay, :"R#{id}")

    start_supervised!({Phoenix.PubSub, name: pubsub})

    {relay, opts} =
      Journal.relay_child_spec(
        name: relay_name,
        conn: db,
        publish_fn: Journal.outbox_publisher(db, pubsub),
        sweep_interval_ms: 60_000
      )

    server = start_supervised!({relay, opts})
    # Drain any pending outbox entries left by prior tests in the shared PgCluster
    _ = Journal.sweep_outbox(server)
    {:ok, pubsub: pubsub, relay: server}
  end

  test "rejects missing or invalid bearer tokens with 401", %{db: db, pubsub: pubsub} do
    missing = get_stream(db, pubsub, "/v1/events/stream?repo=example/private-repo", token: nil)
    assert missing.status == 401
    assert JSON.decode!(missing.resp_body) == %{"error" => "unauthorized"}

    wrong = get_stream(db, pubsub, "/v1/events/stream?repo=example/private-repo", token: "wrong")
    assert wrong.status == 401
    assert JSON.decode!(wrong.resp_body) == %{"error" => "unauthorized"}

    no_broker_auth =
      get_stream(db, pubsub, "/v1/events/stream?repo=example/private-repo",
        auth_fn: fn _ ->
          {:ok, %{visibilities: ["public", "private:ring"], principal: "local"}}
        end,
        broker_auth_fn: nil
      )

    assert no_broker_auth.status == 401
    assert JSON.decode!(no_broker_auth.resp_body) == %{"error" => "unauthorized"}
  end

  test "fails closed with 403 for missing principal, missing policy, missing read_repo, or cross-boundary access",
       %{db: db, pubsub: pubsub} do
    no_principal =
      get_stream(db, pubsub, "/v1/events/stream?repo=example/private-repo",
        token: @no_principal_token
      )

    assert no_principal.status == 403
    assert JSON.decode!(no_principal.resp_body) == %{"error" => "forbidden_principal"}

    missing_policy =
      get_stream(db, pubsub, "/v1/events/stream?repo=example/private-repo", policy: nil)

    assert missing_policy.status == 403
    assert JSON.decode!(missing_policy.resp_body) == %{"error" => "forbidden_subscription"}

    foreign_private =
      get_stream(db, pubsub, "/v1/events/stream?repo=example/private-repo", token: @foreign_token)

    assert foreign_private.status == 403
    assert JSON.decode!(foreign_private.resp_body) == %{"error" => "forbidden_subscription"}

    no_read =
      get_stream(db, pubsub, "/v1/events/stream?repo=example/private-repo", token: @no_read_token)

    assert no_read.status == 403
    assert JSON.decode!(no_read.resp_body) == %{"error" => "forbidden_subscription"}
  end

  test "validates query parameters strictly and fails closed with 400", %{
    db: db,
    pubsub: pubsub
  } do
    bad_queries = [
      "/v1/events/stream",
      "/v1/events/stream?repo=invalid",
      "/v1/events/stream?repo=example/..",
      "/v1/events/stream?repo=example/private-repo&events=",
      "/v1/events/stream?repo=example/private-repo&events=unknown_event",
      "/v1/events/stream?repo=example/private-repo&events=release,",
      "/v1/events/stream?repo=example/private-repo&since_seq=-1",
      "/v1/events/stream?repo=example/private-repo&since_seq=abc",
      "/v1/events/stream?repo=example/private-repo&since_seq=",
      "/v1/events/stream?repo=example/private-repo&timeout_ms=0",
      "/v1/events/stream?repo=example/private-repo&timeout_ms=300001",
      "/v1/events/stream?repo=example/private-repo&timeout_ms=fast",
      "/v1/events/stream?repo=example/private-repo&max_events=0",
      "/v1/events/stream?repo=example/private-repo&max_events=1001"
    ]

    for query <- bad_queries do
      resp = get_stream(db, pubsub, query)
      assert resp.status == 400, "expected 400 for #{query}, got #{resp.status}"
      assert JSON.decode!(resp.resp_body) == %{"error" => "invalid_query_params"}
    end
  end

  test "fails closed with 503 when pubsub is unconfigured", %{db: db} do
    resp = get_stream(db, nil, "/v1/events/stream?repo=example/private-repo&timeout_ms=50")
    assert resp.status == 503
    assert JSON.decode!(resp.resp_body) == %{"error" => "stream_unconfigured"}
  end

  test "live pull_request_review and release webhooks wake active SSE subscribers", %{
    db: db,
    pubsub: pubsub,
    relay: relay
  } do
    {:ok, review_topic} =
      GithubEvent.subscription_topic(
        @policy,
        "local",
        "example/private-repo",
        "pull_request_review"
      )

    review_task =
      Task.async(fn ->
        get_stream(
          db,
          pubsub,
          "/v1/events/stream?repo=example/private-repo&events=pull_request_review&max_events=1&timeout_ms=5000"
        )
      end)

    wait_for_subscriber!(pubsub, review_topic)

    delivery_id = "stream-review-#{System.unique_integer([:positive])}"

    assert %{status: 201, resp_body: hook_resp} =
             post_webhook(db,
               id: delivery_id,
               type: "pull_request_review",
               body: @review_approved_body
             )

    assert %{"journal_seq" => seq, "status" => "captured"} = JSON.decode!(hook_resp)
    assert seq in Journal.sweep_outbox(relay)

    stream_conn = Task.await(review_task, 5_000)
    assert stream_conn.status == 200
    assert get_resp_header(stream_conn, "content-type") == ["text/event-stream; charset=utf-8"]
    assert get_resp_header(stream_conn, "cache-control") == ["no-cache"]

    [frame] = parse_sse_frames(stream_conn.resp_body)
    assert frame.id == Integer.to_string(seq)
    assert frame.event == "check_ready"
    decoded = JSON.decode!(frame.data)
    assert decoded["journal_seq"] == seq
    assert decoded["subject"]["external_id"] == "pr:example/private-repo#17"
    assert decoded["payload"]["event_type"] == "pull_request_review"

    {:ok, release_topic} =
      GithubEvent.subscription_topic(@policy, "local", "example/private-repo", "release")

    release_task =
      Task.async(fn ->
        get_stream(
          db,
          pubsub,
          "/v1/events/stream?repo=example/private-repo&events=release&max_events=1&timeout_ms=5000"
        )
      end)

    wait_for_subscriber!(pubsub, release_topic)

    rel_delivery = "stream-release-#{System.unique_integer([:positive])}"

    assert %{status: 201, resp_body: rel_resp} =
             post_webhook(db,
               id: rel_delivery,
               type: "release",
               body: @release_published_body
             )

    assert %{"journal_seq" => rel_seq, "status" => "captured"} = JSON.decode!(rel_resp)
    assert rel_seq in Journal.sweep_outbox(relay)

    rel_conn = Task.await(release_task, 5_000)
    assert rel_conn.status == 200
    [rel_frame] = parse_sse_frames(rel_conn.resp_body)
    assert rel_frame.id == Integer.to_string(rel_seq)
    assert rel_frame.event == "reconcile_release_rollout"
    rel_decoded = JSON.decode!(rel_frame.data)
    assert rel_decoded["journal_seq"] == rel_seq
    assert rel_decoded["subject"]["external_id"] == "release:example/private-repo:v2.1.0"
  end

  test "replays events after since_seq and deduplicates live PubSub deliveries", %{
    db: db,
    pubsub: pubsub,
    relay: relay
  } do
    first_id = "stream-replay-1-#{System.unique_integer([:positive])}"

    assert %{status: 201, resp_body: resp1} =
             post_webhook(db,
               id: first_id,
               type: "pull_request_review",
               body: @review_approved_body
             )

    assert %{"journal_seq" => seq1} = JSON.decode!(resp1)
    assert seq1 in Journal.sweep_outbox(relay)

    {:ok, review_topic} =
      GithubEvent.subscription_topic(
        @policy,
        "local",
        "example/private-repo",
        "pull_request_review"
      )

    stream_task =
      Task.async(fn ->
        get_stream(
          db,
          pubsub,
          "/v1/events/stream?repo=example/private-repo&events=pull_request_review&since_seq=#{seq1 - 1}&max_events=2&timeout_ms=5000"
        )
      end)

    wait_for_subscriber!(pubsub, review_topic)

    [replayed_record] =
      Journal.query(db, ["private:ring"], %{kind: "github_event", since_seq: seq1 - 1})
      |> Enum.filter(&(&1["journal_seq"] == seq1))

    # Duplicate PubSub broadcast of seq1 must be deduplicated against replay
    Phoenix.PubSub.broadcast(pubsub, review_topic, {:github_event, :check_ready, replayed_record})

    second_id = "stream-replay-2-#{System.unique_integer([:positive])}"
    second_body = String.replace(@review_approved_body, ~s("number":17), ~s("number":18))

    assert %{status: 201, resp_body: resp2} =
             post_webhook(db, id: second_id, type: "pull_request_review", body: second_body)

    assert %{"journal_seq" => seq2} = JSON.decode!(resp2)
    assert seq2 in Journal.sweep_outbox(relay)

    stream_conn = Task.await(stream_task, 5_000)
    assert stream_conn.status == 200
    frames = parse_sse_frames(stream_conn.resp_body)
    assert length(frames) == 2
    assert Enum.map(frames, & &1.id) == [Integer.to_string(seq1), Integer.to_string(seq2)]
    assert Enum.map(frames, & &1.event) == ["check_ready", "check_ready"]
  end

  test "replay satisfying max_events returns immediately without waiting for timeout", %{
    db: db,
    pubsub: pubsub
  } do
    id1 = "stream-max-1-#{System.unique_integer([:positive])}"
    id2 = "stream-max-2-#{System.unique_integer([:positive])}"
    body2 = String.replace(@review_approved_body, ~s("number":17), ~s("number":21))

    assert %{status: 201, resp_body: r1} =
             post_webhook(db, id: id1, type: "pull_request_review", body: @review_approved_body)

    assert %{status: 201, resp_body: _r2} =
             post_webhook(db, id: id2, type: "pull_request_review", body: body2)

    assert %{"journal_seq" => seq1} = JSON.decode!(r1)

    started_ms = System.monotonic_time(:millisecond)

    resp =
      get_stream(
        db,
        pubsub,
        "/v1/events/stream?repo=example/private-repo&events=pull_request_review&since_seq=#{seq1 - 1}&max_events=1&timeout_ms=5000"
      )

    elapsed_ms = System.monotonic_time(:millisecond) - started_ms
    assert resp.status == 200
    assert elapsed_ms < 2_000

    [frame] = parse_sse_frames(resp.resp_body)
    assert frame.id == Integer.to_string(seq1)
    assert frame.event == "check_ready"
  end

  test "paginates replay across multiple pages and advances cursor past filtered records", %{
    db: db,
    pubsub: pubsub
  } do
    suffix = System.unique_integer([:positive])

    # Capture 5 records: 3 pull_request_review interleaved with 2 release events
    entries = [
      {"pull_request_review",
       String.replace(@review_approved_body, ~s("number":17), ~s("number":31))},
      {"release", String.replace(@release_published_body, "v2.1.0", "v3.0.1-#{suffix}")},
      {"pull_request_review",
       String.replace(@review_approved_body, ~s("number":17), ~s("number":32))},
      {"release", String.replace(@release_published_body, "v2.1.0", "v3.0.2-#{suffix}")},
      {"pull_request_review",
       String.replace(@review_approved_body, ~s("number":17), ~s("number":33))}
    ]

    seqs =
      for {{type, body}, idx} <- Enum.with_index(entries, 1) do
        assert %{status: 201, resp_body: resp_body} =
                 post_webhook(db, id: "stream-page-#{suffix}-#{idx}", type: type, body: body)

        %{"journal_seq" => seq} = JSON.decode!(resp_body)
        {type, seq}
      end

    first_seq = seqs |> hd() |> elem(1)
    expected_review_seqs = for {"pull_request_review", s} <- seqs, do: Integer.to_string(s)

    resp =
      get_stream(
        db,
        pubsub,
        "/v1/events/stream?repo=example/private-repo&events=pull_request_review&since_seq=#{first_seq - 1}&max_events=3&timeout_ms=5000",
        replay_page_size: 2
      )

    assert resp.status == 200
    frames = parse_sse_frames(resp.resp_body)
    assert Enum.map(frames, & &1.id) == expected_review_seqs
    assert Enum.all?(frames, &(&1.event == "check_ready"))
  end

  test "isolates replay to the subscribed repo visibility and trust boundary", %{
    db: db,
    pubsub: pubsub
  } do
    suffix = System.unique_integer([:positive])
    now_iso = DateTime.utc_now() |> DateTime.truncate(:second) |> DateTime.to_iso8601()

    # 1. Record with same repo slug but "public" visibility (caller has both public and private:ring)
    public_record =
      raw_github_record(
        id: "iso-pub-#{suffix}",
        visibility: "public",
        trust_boundary: "ring",
        repo: "example/private-repo",
        pr_number: 41,
        now_iso: now_iso
      )

    assert {:ok, :captured, pub_seq} = Journal.capture(db, public_record)

    # 2. Record with same repo and visibility but a different trust_boundary
    wrong_boundary_record =
      raw_github_record(
        id: "iso-other-boundary-#{suffix}",
        visibility: "private:ring",
        trust_boundary: "other-ring",
        repo: "example/private-repo",
        pr_number: 42,
        now_iso: now_iso
      )

    assert {:ok, :captured, _wrong_boundary_seq} = Journal.capture(db, wrong_boundary_record)

    # 3. Legitimate record matching both visibility "private:ring" and trust_boundary "ring"
    valid_record =
      raw_github_record(
        id: "iso-valid-#{suffix}",
        visibility: "private:ring",
        trust_boundary: "ring",
        repo: "example/private-repo",
        pr_number: 43,
        now_iso: now_iso
      )

    assert {:ok, :captured, valid_seq} = Journal.capture(db, valid_record)

    resp =
      get_stream(
        db,
        pubsub,
        "/v1/events/stream?repo=example/private-repo&events=pull_request_review&since_seq=#{pub_seq - 1}&timeout_ms=80"
      )

    assert resp.status == 200
    frames = parse_sse_frames(resp.resp_body)
    event_frames = Enum.reject(frames, &(&1.event == "timeout"))
    assert length(event_frames) == 1
    assert hd(event_frames).id == Integer.to_string(valid_seq)
  end

  test "emits timeout frame cleanly when deadline_exceeded and unsubscribes on exit", %{
    db: db,
    pubsub: pubsub
  } do
    {:ok, release_topic} =
      GithubEvent.subscription_topic(@policy, "local", "example/private-repo", "release")

    resp =
      get_stream(
        db,
        pubsub,
        "/v1/events/stream?repo=example/private-repo&events=release&timeout_ms=40"
      )

    assert resp.status == 200
    [frame] = parse_sse_frames(resp.resp_body)
    assert frame.id == nil
    assert frame.event == "timeout"
    assert JSON.decode!(frame.data) == %{"reason" => "deadline_exceeded"}

    # after block must have unsubscribed the handler process from PubSub
    assert Registry.lookup(pubsub, release_topic) == []
  end

  test "GithubEvent.sse_frame/2 rejects carriage returns and newlines in wake names" do
    record = %{"journal_seq" => 1}
    bad_lf = String.to_atom("bad\nevent")
    bad_cr = String.to_atom("bad\revent")

    assert_raise ArgumentError, fn -> GithubEvent.sse_frame(bad_lf, record) end
    assert_raise ArgumentError, fn -> GithubEvent.sse_frame(bad_cr, record) end
  end

  defp raw_github_record(opts) do
    id = Keyword.fetch!(opts, :id)
    visibility = Keyword.fetch!(opts, :visibility)
    trust_boundary = Keyword.fetch!(opts, :trust_boundary)
    repo = Keyword.fetch!(opts, :repo)
    pr_number = Keyword.fetch!(opts, :pr_number)
    now_iso = Keyword.fetch!(opts, :now_iso)
    hash = :crypto.hash(:sha256, id) |> Base.encode16(case: :lower)

    %{
      "schema_version" => "1.0.0",
      "journal_seq" => 1,
      "record_id" => "github-" <> hash,
      "subject" => %{
        "visibility" => visibility,
        "repo" => repo,
        "kind" => "github_event",
        "external_id" => "pr:#{repo}##{pr_number}"
      },
      "content_hash" => hash,
      "source_updated_at" => now_iso,
      "observed_at" => now_iso,
      "delivery_id" => id,
      "payload" => %{
        "event_type" => "pull_request_review",
        "body" => %{
          "action" => "submitted",
          "repository" => %{"full_name" => repo},
          "pull_request" => %{"number" => pr_number},
          "review" => %{"state" => "approved"}
        },
        "trust_boundary" => trust_boundary
      }
    }
  end

  defp wait_for_subscriber!(pubsub, topic, attempts \\ 50) do
    case Registry.lookup(pubsub, topic) do
      [_ | _] ->
        :ok

      [] when attempts > 0 ->
        Process.sleep(10)
        wait_for_subscriber!(pubsub, topic, attempts - 1)

      [] ->
        flunk("timed out waiting for PubSub subscriber on #{topic}")
    end
  end

  defp parse_sse_frames(body) do
    body
    |> String.split("\n\n", trim: true)
    |> Enum.reject(&String.starts_with?(&1, ":"))
    |> Enum.map(fn block ->
      lines = String.split(block, "\n", trim: true)

      Enum.reduce(lines, %{id: nil, event: nil, data: ""}, fn
        "id: " <> id, acc -> %{acc | id: id}
        "event: " <> ev, acc -> %{acc | event: ev}
        "data: " <> data, acc -> %{acc | data: data}
        _, acc -> acc
      end)
    end)
  end

  defp get_stream(db, pubsub, path, opts \\ []) do
    token = Keyword.get(opts, :token, @local_token)
    policy = Keyword.get(opts, :policy, @policy)
    replay_page_size = Keyword.get(opts, :replay_page_size)
    auth_fn = Keyword.get(opts, :auth_fn, fn _ -> :error end)
    broker_auth_fn = Keyword.get(opts, :broker_auth_fn, &test_broker_auth/1)

    router =
      Router.init(
        conn: db,
        auth_fn: auth_fn,
        broker_auth_fn: broker_auth_fn,
        authority_policy: policy,
        pubsub: pubsub
      )

    req = conn(:get, path)

    req =
      if is_integer(replay_page_size) do
        put_private(req, :tau_replay_page_size, replay_page_size)
      else
        req
      end

    req =
      if is_binary(token) do
        put_req_header(req, "authorization", "Bearer " <> token)
      else
        req
      end

    Router.call(req, router)
  end

  defp test_broker_auth(conn) do
    case get_req_header(conn, "authorization") do
      ["Bearer " <> @local_token] ->
        {:ok, %{visibilities: ["public", "private:ring"], principal: "local"}}

      ["Bearer " <> @foreign_token] ->
        {:ok, %{visibilities: ["public", "private:ring"], principal: "foreign"}}

      ["Bearer " <> @no_read_token] ->
        {:ok, %{visibilities: ["public", "private:ring"], principal: "no_read"}}

      ["Bearer " <> @no_principal_token] ->
        {:ok, ["public", "private:ring"]}

      _ ->
        :unauthorized
    end
  end

  defp post_webhook(db, opts) do
    body = Keyword.fetch!(opts, :body)
    sig = :crypto.mac(:hmac, :sha256, @secret, body)

    router =
      Router.init(
        conn: db,
        auth_fn: fn _ -> :error end,
        authority_policy: @policy,
        github_webhook_verifier: fn raw, signature ->
          GithubEvent.verify_signature(@secret, raw, signature)
        end
      )

    conn(:post, "/v1/webhooks/github", body)
    |> put_req_header("content-type", "application/json")
    |> put_req_header("x-github-delivery", Keyword.fetch!(opts, :id))
    |> put_req_header("x-github-event", Keyword.fetch!(opts, :type))
    |> put_req_header("x-hub-signature-256", "sha256=" <> Base.encode16(sig, case: :lower))
    |> Router.call(router)
  end
end
