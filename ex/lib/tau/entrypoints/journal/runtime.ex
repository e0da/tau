defmodule Tau.Entrypoints.Journal.Runtime do
  @moduledoc """
  Runtime configuration and child-spec assembly for the `tau` durable journal service (`#403`).
  """

  alias Tau.Entrypoints.Journal.Router

  @default_port 4080

  @spec parse_database_url(String.t()) :: {:ok, keyword()} | {:error, term()}
  def parse_database_url(url) when is_binary(url) do
    uri = URI.parse(url)
    query = URI.decode_query(uri.query || "")
    socket_dir = Map.get(query, "host")

    with true <- uri.scheme in ["postgres", "postgresql"],
         "/" <> db when db != "" <- uri.path,
         {:ok, conn_target} <- resolve_target(uri.host, socket_dir) do
      {username, password} = parse_userinfo(uri.userinfo)

      opts =
        conn_target
        |> Keyword.merge(port: uri.port || 5432, database: db, username: username)
        |> maybe_put(:password, password)

      {:ok, opts}
    else
      _ -> {:error, :invalid_database_url}
    end
  end

  defp resolve_target(_host, socket_dir) when is_binary(socket_dir) and socket_dir != "" do
    {:ok, [socket_dir: socket_dir]}
  end

  defp resolve_target(host, _socket_dir) when is_binary(host) and host != "" do
    {:ok, [hostname: host]}
  end

  defp resolve_target(_host, _socket_dir), do: :error

  @spec parse_allowed_visibilities(String.t() | nil) :: [String.t()]
  def parse_allowed_visibilities(nil), do: ["public"]
  def parse_allowed_visibilities(""), do: ["public"]

  def parse_allowed_visibilities(raw) when is_binary(raw) do
    raw
    |> String.split(",", trim: true)
    |> Enum.map(&String.trim/1)
    |> Enum.reject(&(&1 == ""))
    |> case do
      [] -> ["public"]
      list -> list
    end
  end

  @spec build_auth_fn(String.t(), [String.t()]) ::
          (Plug.Conn.t() -> {:ok, [String.t()]} | :error)
  def build_auth_fn(bearer_token, allowed_visibilities)
      when is_binary(bearer_token) and bearer_token != "" and is_list(allowed_visibilities) do
    expected = "Bearer " <> bearer_token

    fn conn ->
      with [provided] <- Plug.Conn.get_req_header(conn, "authorization"),
           true <- Plug.Crypto.secure_compare(provided, expected) do
        {:ok, allowed_visibilities}
      else
        _ -> :error
      end
    end
  end

  @spec children_from_env(%{optional(String.t()) => String.t()}) :: [Supervisor.child_spec()]
  def children_from_env(env) when is_map(env) do
    case Map.get(env, "DATABASE_URL") do
      nil ->
        []

      "" ->
        []

      db_url ->
        {:ok, pg_opts} = parse_database_url(db_url)
        token = fetch_required!(env, "JOURNAL_BEARER_TOKEN")
        port = parse_port(Map.get(env, "PORT"))
        visibilities = parse_allowed_visibilities(Map.get(env, "JOURNAL_ALLOWED_VISIBILITIES"))
        auth_fn = build_auth_fn(token, visibilities)

        [
          %{
            id: Tau.Journal.Repo,
            start: {Postgrex, :start_link, [Keyword.put(pg_opts, :name, Tau.Journal.Repo)]}
          },
          {Bandit,
           plug: {Router, conn: Tau.Journal.Repo, auth_fn: auth_fn}, port: port, ip: {0, 0, 0, 0}}
        ]
    end
  end

  defp fetch_required!(env, key) do
    case Map.get(env, key) do
      val when is_binary(val) and val != "" -> val
      _ -> raise ArgumentError, "missing required environment variable #{key}"
    end
  end

  defp parse_port(nil), do: @default_port
  defp parse_port(""), do: @default_port
  defp parse_port(raw), do: String.to_integer(raw)

  defp parse_userinfo(nil), do: {"postgres", nil}

  defp parse_userinfo(userinfo) do
    case String.split(userinfo, ":", parts: 2) do
      [user, pass] -> {URI.decode(user), URI.decode(pass)}
      [user] -> {URI.decode(user), nil}
    end
  end

  defp maybe_put(opts, _key, nil), do: opts
  defp maybe_put(opts, key, val), do: Keyword.put(opts, key, val)
end
