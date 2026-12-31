defmodule Tau.Entrypoints.Journal.Runtime do
  @moduledoc """
  Runtime configuration and child-spec assembly for the `tau` durable journal service (`#403`).
  """

  alias Tau.Composition.{FleetCi, Journal}
  alias Tau.Contracts.Journal, as: JournalContract
  alias Tau.Entrypoints.Journal.Router

  @default_port 4080
  @default_outbox_sweep_ms 5_000
  @default_dashboard_ledger_path "tmp/dashboard_ledger.jsonl"
  @default_dashboard_config_path "config/dashboard/default.cue"
  @default_broker_principal "principal.integrator_app"
  @review_broker_principal "principal.review_app"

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

  @spec parse_broker_allowed_visibilities!(String.t() | nil) :: [String.t()]
  def parse_broker_allowed_visibilities!(raw) when is_binary(raw) do
    visibilities =
      raw
      |> String.split(",", trim: true)
      |> Enum.map(&String.trim/1)
      |> Enum.reject(&(&1 == ""))

    cond do
      visibilities == [] ->
        raise ArgumentError,
              "missing required environment variable TAU_BROKER_ALLOWED_VISIBILITIES"

      Enum.all?(visibilities, &JournalContract.valid_visibility?/1) ->
        Enum.uniq(visibilities)

      true ->
        raise ArgumentError,
              "invalid visibility in TAU_BROKER_ALLOWED_VISIBILITIES"
    end
  end

  def parse_broker_allowed_visibilities!(_) do
    raise ArgumentError,
          "missing required environment variable TAU_BROKER_ALLOWED_VISIBILITIES"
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

  @spec build_broker_auth_fn(String.t(), [String.t()], String.t()) ::
          (Plug.Conn.t() ->
             {:ok, %{visibilities: [String.t()], principal: String.t()}} | :unauthorized)
  def build_broker_auth_fn(
        bearer_token,
        allowed_visibilities,
        principal \\ @default_broker_principal
      )
      when is_binary(bearer_token) and bearer_token != "" and is_list(allowed_visibilities) and
             is_binary(principal) and principal != "" do
    build_multi_broker_auth_fn([{bearer_token, principal}], allowed_visibilities)
  end

  @spec children_from_env(%{optional(String.t()) => String.t()}) :: [Supervisor.child_spec()]
  def children_from_env(env) when is_map(env) do
    publication_enabled = publication_enabled?(env)

    case Map.get(env, "DATABASE_URL") do
      url when url in [nil, ""] and publication_enabled ->
        raise ArgumentError, "Fleet CI publication requires DATABASE_URL"

      url when url in [nil, ""] ->
        []

      db_url ->
        {:ok, pg_opts} = parse_database_url(db_url)
        token = fetch_required!(env, "JOURNAL_BEARER_TOKEN")
        port = parse_port(Map.get(env, "PORT"))
        visibilities = parse_allowed_visibilities(Map.get(env, "JOURNAL_ALLOWED_VISIBILITIES"))
        auth_fn = build_auth_fn(token, visibilities)
        broker_auth_fn = broker_auth_fn_from_env(env, token)
        authority_policy = Journal.authority_policy(Map.get(env, "TAU_AUTHORITY_POLICY_PATH"))
        vault_dir = Map.get(env, "TAU_BROKER_VAULT_DIR")

        sweep_ms =
          parse_positive_int(Map.get(env, "JOURNAL_OUTBOX_SWEEP_MS"), @default_outbox_sweep_ms)

        dashboard_config_path =
          non_empty_or(
            Map.get(env, "TAU_DASHBOARD_CONFIG_PATH"),
            @default_dashboard_config_path
          )

        dashboard_children =
          if dashboard_enabled?(Map.get(env, "TAU_DASHBOARD_ENABLED"), dashboard_config_path) do
            [
              {Tau.Composition.Dashboard,
               name: Tau.Composition.Dashboard,
               ledger_path:
                 non_empty_or(
                   Map.get(env, "TAU_DASHBOARD_LEDGER_PATH"),
                   @default_dashboard_ledger_path
                 ),
               config_path: dashboard_config_path,
               pubsub: Tau.PubSub}
            ]
          else
            []
          end

        [
          %{
            id: Tau.Journal.Repo,
            start: {Postgrex, :start_link, [Keyword.put(pg_opts, :name, Tau.Journal.Repo)]}
          },
          {Phoenix.PubSub, name: Tau.PubSub},
          {Tau.Entrypoints.Journal.Supervisor,
           relay_name: Tau.Journal.OutboxRelay,
           conn: Tau.Journal.Repo,
           publish_fn: Journal.outbox_publisher(Tau.Journal.Repo, Tau.PubSub),
           sweep_interval_ms: sweep_ms}
        ] ++
          dashboard_children ++
          publication_children(publication_enabled, authority_policy, vault_dir) ++
          [
            {Bandit,
             plug:
               {Router,
                conn: Tau.Journal.Repo,
                auth_fn: auth_fn,
                broker_auth_fn: broker_auth_fn,
                authority_policy: authority_policy,
                broker_fn: Journal.broker_fn(vault_dir),
                github_webhook_verifier: webhook_verifier(Map.get(env, "GITHUB_WEBHOOK_SECRET")),
                pubsub: Tau.PubSub},
             port: port,
             ip: {0, 0, 0, 0}}
          ]
    end
  end

  defp publication_enabled?(env) do
    case Map.get(env, "TAU_FLEET_CI_PUBLICATION_ENABLED") do
      enabled when enabled in [nil, "false"] -> false
      "true" -> true
      _ -> raise ArgumentError, "invalid TAU_FLEET_CI_PUBLICATION_ENABLED"
    end
  end

  defp publication_children(false, _policy, _vault_dir), do: []

  defp publication_children(true, policy, vault_dir),
    do: FleetCi.publication_children(Tau.Journal.Repo, policy, vault_dir)

  defp broker_auth_fn_from_env(env, journal_token) do
    entries =
      [
        {Map.get(env, "TAU_BROKER_BEARER_TOKEN"),
         parse_broker_principal(Map.get(env, "TAU_BROKER_PRINCIPAL"))},
        {Map.get(env, "TAU_BROKER_REVIEW_BEARER_TOKEN"), @review_broker_principal}
      ]
      |> Enum.filter(fn {token, _principal} ->
        is_binary(token) and String.trim(token) != ""
      end)

    build_broker_auth_fn_from_entries(entries, env, journal_token)
  end

  defp build_broker_auth_fn_from_entries([], _env, _journal_token), do: nil

  defp build_broker_auth_fn_from_entries(entries, env, journal_token) do
    broker_visibilities =
      parse_broker_allowed_visibilities!(Map.get(env, "TAU_BROKER_ALLOWED_VISIBILITIES"))

    if token_collision?(entries, journal_token) do
      fn _conn -> :unauthorized end
    else
      build_multi_broker_auth_fn(entries, broker_visibilities)
    end
  end

  defp token_collision?(entries, journal_token) do
    tokens = Enum.map(entries, fn {token, _principal} -> token end)

    matches_journal? =
      Enum.any?(tokens, fn token -> Plug.Crypto.secure_compare(token, journal_token) end)

    duplicate_broker_tokens? =
      case tokens do
        [first, second] -> Plug.Crypto.secure_compare(first, second)
        _ -> false
      end

    matches_journal? or duplicate_broker_tokens?
  end

  defp build_multi_broker_auth_fn(entries, allowed_visibilities) do
    expected_entries =
      Enum.map(entries, fn {token, principal} -> {"Bearer " <> token, principal} end)

    fn conn ->
      case Plug.Conn.get_req_header(conn, "authorization") do
        [provided] ->
          match_broker_entries(provided, expected_entries, allowed_visibilities)

        _ ->
          :unauthorized
      end
    end
  end

  defp match_broker_entries(provided, expected_entries, allowed_visibilities) do
    matched_principal =
      Enum.reduce(expected_entries, nil, fn {expected, principal}, acc ->
        if Plug.Crypto.secure_compare(provided, expected), do: principal, else: acc
      end)

    case matched_principal do
      principal when is_binary(principal) ->
        {:ok, %{visibilities: allowed_visibilities, principal: principal}}

      nil ->
        :unauthorized
    end
  end

  defp parse_broker_principal(raw) when is_binary(raw) do
    case String.trim(raw) do
      "" -> @default_broker_principal
      principal -> principal
    end
  end

  defp parse_broker_principal(_), do: @default_broker_principal

  defp webhook_verifier(secret) when is_binary(secret) and secret != "",
    do: fn raw, signature -> Journal.verify_github_signature(secret, raw, signature) end

  defp webhook_verifier(_), do: nil

  defp fetch_required!(env, key) do
    case Map.get(env, key) do
      val when is_binary(val) and val != "" -> val
      _ -> raise ArgumentError, "missing required environment variable #{key}"
    end
  end

  defp parse_port(nil), do: @default_port
  defp parse_port(""), do: @default_port
  defp parse_port(raw), do: String.to_integer(raw)

  defp parse_positive_int(nil, default), do: default
  defp parse_positive_int("", default), do: default

  defp parse_positive_int(raw, default) when is_binary(raw) do
    case Integer.parse(String.trim(raw)) do
      {n, ""} when n > 0 -> n
      _ -> default
    end
  end

  defp parse_positive_int(_, default), do: default

  defp non_empty_or(nil, default), do: default
  defp non_empty_or("", default), do: default
  defp non_empty_or(val, _default), do: val

  defp dashboard_enabled?(nil, config_path), do: dashboard_config_available?(config_path)
  defp dashboard_enabled?("", config_path), do: dashboard_config_available?(config_path)

  defp dashboard_enabled?(raw, _config_path) when is_binary(raw) do
    String.downcase(String.trim(raw)) in ["1", "true", "yes"]
  end

  defp dashboard_config_available?(config_path) do
    File.exists?(config_path) and System.find_executable("cue") != nil
  end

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
