defmodule Tau.Entrypoints.Journal.Router do
  @moduledoc """
  HTTP ingress and visibility-scoped query router for the `tau` durable journal (`#403`).

  Every request (except `GET /healthz`) is authenticated via the configured `auth_fn`
  returning `{:ok, allowed_visibilities}` or `:error`, and every read/write is strictly
  bounded to those visibilities.
  """

  use Plug.Router

  alias Tau.Composition.Journal

  plug(:match)
  plug(:dispatch)

  @impl Plug
  def init(opts) do
    %{
      conn: Keyword.fetch!(opts, :conn),
      auth_fn: Keyword.fetch!(opts, :auth_fn)
    }
  end

  @impl Plug
  def call(conn, %{conn: db, auth_fn: auth_fn}) do
    conn
    |> Plug.Conn.put_private(:tau_db, db)
    |> Plug.Conn.put_private(:tau_auth_fn, auth_fn)
    |> super([])
  end

  get "/healthz" do
    send_json(conn, 200, %{"status" => "ok"})
  end

  @max_body_bytes 1_048_576

  post "/v1/journal/records" do
    with {:ok, allowed} <- authenticate(conn),
         {:ok, record, conn} <- read_json_body(conn),
         :ok <- authorize_record_visibility(record, allowed) do
      handle_capture(conn, record)
    else
      :unauthorized -> send_json(conn, 401, %{"error" => "unauthorized"})
      :too_large -> send_json(conn, 413, %{"error" => "payload_too_large"})
      :bad_json -> send_json(conn, 400, %{"error" => "invalid_json"})
      :forbidden -> send_json(conn, 403, %{"error" => "forbidden_visibility"})
    end
  end

  get "/v1/journal/records" do
    conn = Plug.Conn.fetch_query_params(conn)

    with {:ok, allowed} <- authenticate(conn),
         {:ok, filters} <- parse_query_filters(conn.query_params) do
      records = Journal.query(conn.private.tau_db, allowed, filters)
      send_json(conn, 200, %{"records" => records})
    else
      :unauthorized -> send_json(conn, 401, %{"error" => "unauthorized"})
      :invalid_query -> send_json(conn, 400, %{"error" => "invalid_query_params"})
    end
  end

  get "/v1/journal/checkpoint/:visibility" do
    case authenticate(conn) do
      {:ok, allowed} ->
        seq = Journal.checkpoint(conn.private.tau_db, visibility, allowed)
        send_json(conn, 200, %{"visibility" => visibility, "journal_seq" => seq})

      :unauthorized ->
        send_json(conn, 401, %{"error" => "unauthorized"})
    end
  end

  match _ do
    send_json(conn, 404, %{"error" => "not_found"})
  end

  defp handle_capture(conn, record) do
    case Journal.capture(conn.private.tau_db, record) do
      {:ok, :captured, seq} ->
        send_json(conn, 201, %{"status" => "captured", "journal_seq" => seq})

      {:ok, :duplicate} ->
        send_json(conn, 200, %{"status" => "duplicate"})

      {:error, :duplicate_record_id} ->
        send_json(conn, 409, %{"error" => "duplicate_record_id"})

      {:error, :invalid_record} ->
        send_json(conn, 422, %{"error" => "invalid_record"})
    end
  end

  defp authenticate(conn) do
    case conn.private.tau_auth_fn.(conn) do
      {:ok, allowed} when is_list(allowed) -> {:ok, allowed}
      _ -> :unauthorized
    end
  end

  defp read_json_body(conn) do
    case Plug.Conn.read_body(conn, length: @max_body_bytes) do
      {:ok, raw, conn} ->
        case JSON.decode(raw) do
          {:ok, map} when is_map(map) -> {:ok, map, conn}
          _ -> :bad_json
        end

      {:more, _partial, _conn} ->
        :too_large

      {:error, _reason} ->
        :bad_json
    end
  end

  defp authorize_record_visibility(%{"subject" => %{"visibility" => vis}}, allowed)
       when is_binary(vis) do
    if vis in allowed, do: :ok, else: :forbidden
  end

  defp authorize_record_visibility(_, _), do: :ok

  @max_bigint 9_223_372_036_854_775_807

  defp parse_query_filters(params) do
    with {:ok, kind} <- parse_optional_string(Map.get(params, "kind")),
         {:ok, subject_id} <- parse_optional_string(Map.get(params, "subject_id")),
         {:ok, since_seq} <- parse_optional_non_neg_int(Map.get(params, "since_seq")),
         {:ok, limit} <- parse_optional_pos_int(Map.get(params, "limit")) do
      filters =
        %{}
        |> maybe_put_filter(:kind, kind)
        |> maybe_put_filter(:subject_id, subject_id)
        |> maybe_put_filter(:since_seq, since_seq)
        |> maybe_put_filter(:limit, limit)

      {:ok, filters}
    else
      :error -> :invalid_query
    end
  end

  defp parse_optional_string(nil), do: {:ok, nil}
  defp parse_optional_string(""), do: {:ok, nil}
  defp parse_optional_string(raw) when is_binary(raw), do: {:ok, raw}
  defp parse_optional_string(_), do: :error

  defp parse_optional_non_neg_int(nil), do: {:ok, nil}
  defp parse_optional_non_neg_int(""), do: {:ok, nil}

  defp parse_optional_non_neg_int(raw) when is_binary(raw) do
    case Integer.parse(raw) do
      {n, ""} when n >= 0 and n <= @max_bigint -> {:ok, n}
      _ -> :error
    end
  end

  defp parse_optional_non_neg_int(_), do: :error

  defp parse_optional_pos_int(nil), do: {:ok, nil}
  defp parse_optional_pos_int(""), do: {:ok, nil}

  defp parse_optional_pos_int(raw) when is_binary(raw) do
    case Integer.parse(raw) do
      {n, ""} when n > 0 and n <= @max_bigint -> {:ok, n}
      _ -> :error
    end
  end

  defp parse_optional_pos_int(_), do: :error

  defp maybe_put_filter(map, _key, nil), do: map
  defp maybe_put_filter(map, _key, ""), do: map
  defp maybe_put_filter(map, key, val), do: Map.put(map, key, val)

  defp send_json(conn, status, payload) do
    conn
    |> Plug.Conn.put_resp_content_type("application/json")
    |> Plug.Conn.send_resp(status, JSON.encode!(payload))
  end
end
