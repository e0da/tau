defmodule Tau.Entrypoints.Journal.EventStream do
  @moduledoc """
  Authorized Server-Sent Events (SSE) subscription stream (`GET /v1/events/stream`)
  with zero-lost-wakeup replay and bounded deadline wakeups.
  """

  alias Tau.Composition.Journal

  @max_bigint 9_223_372_036_854_775_807
  @default_timeout_ms 30_000
  @max_timeout_ms 300_000
  @max_events_limit 1_000
  @default_replay_page_size 1_000
  @heartbeat_ms 15_000
  @timeout_frame ~s(event: timeout\ndata: {"reason":"deadline_exceeded"}\n\n)
  @keepalive_frame ": keepalive\n\n"

  @spec call(Plug.Conn.t()) :: Plug.Conn.t()
  def call(conn) do
    conn = Plug.Conn.fetch_query_params(conn)

    with {:ok, allowed, principal} <- authenticate(conn),
         {:ok, params} <- parse_params(conn.query_params),
         {:ok, repo_visibility, repo_boundary, topics} <-
           authorize_subscription(conn, allowed, principal, params),
         {:ok, pubsub} <- fetch_pubsub(conn) do
      stream(conn, pubsub, {repo_visibility, repo_boundary}, params, topics)
    else
      :unauthorized ->
        send_json(conn, 401, %{"error" => "unauthorized"})

      {:error, :invalid_query} ->
        send_json(conn, 400, %{"error" => "invalid_query_params"})

      {:error, :forbidden_principal} ->
        send_json(conn, 403, %{"error" => "forbidden_principal"})

      {:error, :forbidden_subscription} ->
        send_json(conn, 403, %{"error" => "forbidden_subscription"})

      {:error, :stream_unconfigured} ->
        send_json(conn, 503, %{"error" => "stream_unconfigured"})
    end
  end

  defp authenticate(conn) do
    case conn.private.tau_broker_auth_fn do
      auth_fn when is_function(auth_fn, 1) ->
        case auth_fn.(conn) do
          {:ok, %{visibilities: allowed, principal: principal}}
          when is_list(allowed) and is_binary(principal) and principal != "" ->
            {:ok, allowed, principal}

          {:ok, allowed} when is_list(allowed) ->
            {:error, :forbidden_principal}

          {:ok, %{visibilities: allowed}} when is_list(allowed) ->
            {:error, :forbidden_principal}

          _ ->
            :unauthorized
        end

      _ ->
        :unauthorized
    end
  end

  defp parse_params(params) do
    with {:ok, repo} <- parse_repo(params),
         {:ok, events} <- parse_events(params),
         {:ok, since_seq} <- parse_optional_int(params, "since_seq", 0, @max_bigint, nil),
         {:ok, timeout_ms} <-
           parse_optional_int(params, "timeout_ms", 1, @max_timeout_ms, @default_timeout_ms),
         {:ok, max_events} <-
           parse_optional_int(params, "max_events", 1, @max_events_limit, nil) do
      {:ok,
       %{
         repo: repo,
         events: events,
         since_seq: since_seq,
         timeout_ms: timeout_ms,
         max_events: max_events
       }}
    else
      :error -> {:error, :invalid_query}
    end
  end

  defp parse_repo(params) do
    case Map.fetch(params, "repo") do
      {:ok, raw} -> Journal.normalize_github_repo(raw)
      :error -> :error
    end
  end

  defp parse_events(params) do
    supported = Journal.github_supported_events()

    case Map.fetch(params, "events") do
      :error ->
        {:ok, supported}

      {:ok, raw} when is_binary(raw) and raw != "" ->
        items =
          raw
          |> String.split(",", trim: false)
          |> Enum.map(&String.trim/1)

        if Enum.all?(items, &(&1 in supported)) do
          {:ok, Enum.uniq(items)}
        else
          :error
        end

      {:ok, _} ->
        :error
    end
  end

  defp parse_optional_int(params, key, min_val, max_val, default) do
    case Map.fetch(params, key) do
      :error ->
        {:ok, default}

      {:ok, raw} when is_binary(raw) ->
        case Integer.parse(raw) do
          {n, ""} when n >= min_val and n <= max_val -> {:ok, n}
          _ -> :error
        end

      {:ok, _} ->
        :error
    end
  end

  defp authorize_subscription(conn, allowed, principal, %{repo: repo, events: events}) do
    policy = conn.private.tau_authority_policy

    with true <- is_map(policy),
         {:ok, repo_visibility, repo_boundary} <- authorize_repo_visibility(policy, repo, allowed),
         {:ok, topics} <- authorize_topics(policy, principal, repo, events) do
      {:ok, repo_visibility, repo_boundary, topics}
    else
      _ -> {:error, :forbidden_subscription}
    end
  end

  defp authorize_repo_visibility(%{repos: repos}, repo, allowed) when is_map(repos) do
    case Map.fetch(repos, repo) do
      {:ok, %{visibility: vis, trust_boundary: boundary}}
      when is_binary(vis) and vis != "" and is_binary(boundary) and boundary != "" ->
        if vis in allowed do
          {:ok, vis, boundary}
        else
          {:error, :forbidden_subscription}
        end

      _ ->
        {:error, :forbidden_subscription}
    end
  end

  defp authorize_repo_visibility(_, _, _), do: {:error, :forbidden_subscription}

  defp authorize_topics(policy, principal, repo, events) do
    events
    |> Enum.reduce_while({:ok, []}, fn type, {:ok, acc} ->
      case Journal.github_subscription_topic(policy, principal, repo, type) do
        {:ok, topic} -> {:cont, {:ok, [topic | acc]}}
        {:error, :forbidden_subscription} -> {:halt, {:error, :forbidden_subscription}}
      end
    end)
    |> case do
      {:ok, topics} -> {:ok, Enum.reverse(topics)}
      error -> error
    end
  end

  defp fetch_pubsub(conn) do
    case conn.private.tau_pubsub do
      nil -> {:error, :stream_unconfigured}
      pubsub -> {:ok, pubsub}
    end
  end

  defp stream(conn, pubsub, scope, params, topics) do
    Enum.each(topics, &Phoenix.PubSub.subscribe(pubsub, &1))

    conn =
      conn
      |> Plug.Conn.put_resp_header("content-type", "text/event-stream; charset=utf-8")
      |> Plug.Conn.put_resp_header("cache-control", "no-cache")
      |> Plug.Conn.send_chunked(200)

    state = %{
      last_seq: params.since_seq || 0,
      sent_count: 0,
      max_events: params.max_events,
      deadline_ms: System.monotonic_time(:millisecond) + params.timeout_ms
    }

    case replay(conn, scope, params, state) do
      {:continue, conn, next_state} ->
        receive_loop(conn, next_state)

      {:stop, conn} ->
        conn
    end
  after
    Enum.each(topics, &Phoenix.PubSub.unsubscribe(pubsub, &1))
  end

  defp replay(conn, _scope, %{since_seq: nil}, state), do: {:continue, conn, state}

  defp replay(conn, scope, %{since_seq: since_seq} = params, state) do
    replay_page(conn, scope, params, state, since_seq, replay_page_size(conn))
  end

  defp replay_page(conn, scope, params, state, cursor_seq, page_size) do
    if state.deadline_ms - System.monotonic_time(:millisecond) <= 0 do
      {:stop, emit_timeout(conn)}
    else
      fetch_and_emit_page(conn, scope, params, state, cursor_seq, page_size)
    end
  end

  defp fetch_and_emit_page(
         conn,
         {repo_visibility, repo_boundary} = scope,
         %{repo: repo, events: events} = params,
         state,
         cursor_seq,
         page_size
       ) do
    batch =
      Journal.query(conn.private.tau_db, [repo_visibility], %{
        kind: "github_event",
        repo: repo,
        since_seq: cursor_seq,
        limit: page_size
      })

    case emit_replay_batch(conn, batch, repo, events, repo_visibility, repo_boundary, state) do
      {:stop, next_conn} ->
        {:stop, next_conn}

      {:continue, next_conn, next_state} ->
        maybe_next_page(next_conn, scope, params, next_state, batch, cursor_seq, page_size)
    end
  end

  defp maybe_next_page(conn, scope, params, state, batch, cursor_seq, page_size) do
    next_cursor = batch_max_seq(batch, cursor_seq)

    if length(batch) < page_size or next_cursor <= cursor_seq do
      {:continue, conn, state}
    else
      replay_page(conn, scope, params, state, next_cursor, page_size)
    end
  end

  defp emit_replay_batch(conn, batch, repo, events, repo_visibility, repo_boundary, state) do
    batch
    |> Enum.filter(
      &Journal.github_matches_subscription?(&1, repo, events, repo_visibility, repo_boundary)
    )
    |> Enum.reduce_while({:continue, conn, state}, fn record, {:continue, acc_conn, acc_state} ->
      wake = Journal.github_wake_for_record(record)
      emit_record(acc_conn, wake, record, acc_state)
    end)
  end

  defp batch_max_seq(batch, fallback) do
    Enum.reduce(batch, fallback, fn
      %{"journal_seq" => seq}, acc when is_integer(seq) -> max(acc, seq)
      _, acc -> acc
    end)
  end

  defp replay_page_size(conn) do
    case Map.get(conn.private, :tau_replay_page_size) do
      n when is_integer(n) and n > 0 -> min(n, @default_replay_page_size)
      _ -> @default_replay_page_size
    end
  end

  defp receive_loop(conn, %{max_events: max, sent_count: sent})
       when is_integer(max) and sent >= max do
    conn
  end

  defp receive_loop(conn, state) do
    remaining = state.deadline_ms - System.monotonic_time(:millisecond)

    if remaining <= 0 do
      emit_timeout(conn)
    else
      wait_ms = min(remaining, @heartbeat_ms)

      receive do
        {:github_event, wake, %{"journal_seq" => seq} = record} when is_integer(seq) ->
          handle_live_event(conn, wake, record, state)
      after
        wait_ms ->
          handle_timeout_tick(conn, state)
      end
    end
  end

  defp handle_live_event(conn, _wake, %{"journal_seq" => seq}, %{last_seq: last_seq} = state)
       when seq <= last_seq do
    receive_loop(conn, state)
  end

  defp handle_live_event(conn, wake, record, state) do
    case emit_record(conn, wake, record, state) do
      {:cont, {:continue, next_conn, next_state}} -> receive_loop(next_conn, next_state)
      {:halt, {:stop, next_conn}} -> next_conn
    end
  end

  defp handle_timeout_tick(conn, state) do
    if state.deadline_ms - System.monotonic_time(:millisecond) <= 0 do
      emit_timeout(conn)
    else
      case Plug.Conn.chunk(conn, @keepalive_frame) do
        {:ok, next_conn} -> receive_loop(next_conn, state)
        {:error, _reason} -> conn
      end
    end
  end

  defp emit_record(conn, wake, %{"journal_seq" => seq} = record, state) do
    case Plug.Conn.chunk(conn, Journal.github_sse_frame(wake, record)) do
      {:ok, next_conn} ->
        next_state = %{
          state
          | last_seq: max(state.last_seq, seq),
            sent_count: state.sent_count + 1
        }

        if is_integer(next_state.max_events) and next_state.sent_count >= next_state.max_events do
          {:halt, {:stop, next_conn}}
        else
          {:cont, {:continue, next_conn, next_state}}
        end

      {:error, _reason} ->
        {:halt, {:stop, conn}}
    end
  end

  defp emit_timeout(conn) do
    case Plug.Conn.chunk(conn, @timeout_frame) do
      {:ok, next_conn} -> next_conn
      {:error, _reason} -> conn
    end
  end

  defp send_json(conn, status, payload) do
    conn
    |> Plug.Conn.put_resp_content_type("application/json")
    |> Plug.Conn.send_resp(status, JSON.encode!(payload))
  end
end
