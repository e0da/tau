defmodule Tau.Composition.FleetCi do
  @moduledoc """
  Composition root wiring `Tau.Adapters.FleetCi.Postgres` into `Tau.App.FleetCi` (`#788`).
  """

  alias Tau.Adapters.FleetCi.{Postgres, PublicationSweep}
  alias Tau.Adapters.GitHubApp.CheckRuns
  alias Tau.Adapters.GitHubApp.Vault
  alias Tau.App.FleetCi
  alias Tau.Contracts.FleetCi, as: Policy
  alias Tau.Contracts.Journal
  alias Tau.Domain.GithubEvent

  @spec migrate!(Postgrex.conn()) :: :ok
  def migrate!(conn), do: FleetCi.migrate!(Postgres, conn)

  @spec admit(Postgrex.conn(), map(), map()) ::
          {:ok, :admitted | :duplicate, map()}
          | {:error, {:rejected, atom()} | :invalid_policy | :invalid_event}
  def admit(conn, policy, event), do: FleetCi.admit(Postgres, conn, policy, event)

  @spec cursor(Postgrex.conn(), String.t()) :: non_neg_integer()
  def cursor(conn, consumer_id), do: FleetCi.cursor(Postgres, conn, consumer_id)

  @spec generations(Postgrex.conn(), String.t(), String.t(), String.t()) :: [map()]
  def generations(conn, repo_id, commit_sha, check_name),
    do: FleetCi.generations(Postgres, conn, repo_id, commit_sha, check_name)

  @spec admission(Postgrex.conn(), String.t()) :: {:ok, map()} | :error
  def admission(conn, delivery_id), do: FleetCi.admission(Postgres, conn, delivery_id)

  @spec register_worker(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def register_worker(conn, params), do: FleetCi.register_worker(Postgres, conn, params)

  @spec heartbeat_worker(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def heartbeat_worker(conn, params), do: FleetCi.heartbeat_worker(Postgres, conn, params)

  @spec pause_worker(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def pause_worker(conn, params), do: FleetCi.pause_worker(Postgres, conn, params)

  @spec resume_worker(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def resume_worker(conn, params), do: FleetCi.resume_worker(Postgres, conn, params)

  @spec worker(Postgrex.conn(), String.t()) :: {:ok, map()} | :error
  def worker(conn, worker_id), do: FleetCi.worker(Postgres, conn, worker_id)

  @spec claim_lease(Postgrex.conn(), map()) ::
          {:ok, :claimed, map()} | {:ok, :none_available, DateTime.t() | nil} | {:error, atom()}
  def claim_lease(conn, params), do: FleetCi.claim_lease(Postgres, conn, params)

  @spec renew_lease(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def renew_lease(conn, params), do: FleetCi.renew_lease(Postgres, conn, params)

  @spec expire_leases(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def expire_leases(conn, params \\ %{}), do: FleetCi.expire_leases(Postgres, conn, params)

  @spec submit_verdict(Postgrex.conn(), map()) ::
          {:ok, :committed | :requeued | :terminal_infra_error, map()} | {:error, atom()}
  def submit_verdict(conn, params), do: FleetCi.submit_verdict(Postgres, conn, params)

  @spec list_pending_publish_intents(Postgrex.conn(), map()) :: {:ok, [map()]} | {:error, atom()}
  def list_pending_publish_intents(conn, params \\ %{}),
    do: FleetCi.list_pending_publish_intents(Postgres, conn, params)

  @spec claim_publish_intent(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def claim_publish_intent(conn, params),
    do: FleetCi.claim_publish_intent(Postgres, conn, params)

  @spec mark_publish_succeeded(Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def mark_publish_succeeded(conn, params),
    do: FleetCi.mark_publish_succeeded(Postgres, conn, params)

  @spec project_check(Postgrex.conn(), String.t(), Tau.Contracts.FleetCi.check_projection()) ::
          {:ok, map()} | {:error, term()}
  def project_check(conn, external_id, checks),
    do: FleetCi.project_check(Postgres, conn, external_id, checks)

  @spec project_page(Postgrex.conn(), map(), (String.t() -> term())) ::
          {:ok, %{next_after: String.t() | nil, results: [{String.t(), term()}]}}
          | {:error, atom()}
  def project_page(conn, params, project),
    do: FleetCi.project_page(Postgres, conn, params, project)

  @spec project_github_page(Postgrex.conn(), map(), map(), Vault.ci_broker_fn()) ::
          {:ok, %{next_after: String.t() | nil, results: [{String.t(), term()}]}}
          | {:error, atom()}
  def project_github_page(conn, params, policy, broker) do
    project_page(conn, params, &project_github_check(conn, &1, policy, broker))
  end

  @spec publication_child_spec(Postgrex.conn(), String.t(), map(), Vault.ci_broker_fn()) ::
          Supervisor.child_spec()
  def publication_child_spec(conn, repo_id, policy, broker) do
    if GithubEvent.normalize_repo(repo_id) != {:ok, repo_id} do
      raise ArgumentError, "Fleet CI publication requires a canonical repository scope"
    end

    read_page = fn cursor ->
      read_publication_page(conn, %{repo_id: repo_id, after: cursor, limit: 10}, policy, broker)
    end

    Supervisor.child_spec(
      {PublicationSweep, read_page: read_page, interval_ms: 5_000},
      id: {PublicationSweep, repo_id}
    )
  end

  defp read_publication_page(conn, params, policy, broker) do
    project_github_page(conn, params, policy, broker)
  rescue
    _ in DBConnection.ConnectionError -> {:error, :publication_database_unavailable}
    _ in Postgrex.Error -> {:error, :publication_database_query_failed}
  catch
    :exit, {:noproc, {DBConnection.Holder, :checkout, _}} ->
      {:error, :publication_database_unavailable}
  end

  @spec publication_children(Postgrex.conn(), map() | nil, String.t() | nil) ::
          [Supervisor.child_spec()]
  def publication_children(conn, %{repos: repos}, vault_dir) do
    opted_in =
      for {id, %{fleet_ci: config} = repo} <- repos,
          into: %{} do
        {id, publication_policy!(id, repo, config)}
      end

    if map_size(opted_in) == 0 do
      raise ArgumentError, "Fleet CI publication requires an opted-in private repository policy"
    end

    required_scopes = Map.new(opted_in, fn {repo, config} -> {repo, config.ci_app_id} end)

    case Vault.build_ci_broker_fn(vault_dir, required_scopes: required_scopes) do
      {:ok, broker} ->
        opted_in
        |> Map.keys()
        |> Enum.sort()
        |> Enum.map(&publication_child_spec(conn, &1, %{repos: opted_in}, broker))

      {:error, reason} ->
        raise ArgumentError, "Fleet CI publication vault unavailable (#{reason})"
    end
  end

  def publication_children(_conn, _policy, _vault_dir) do
    raise ArgumentError, "Fleet CI publication requires a valid authority policy"
  end

  defp publication_policy!(repo_id, %{visibility: "private:" <> _ = visibility} = repo, raw) do
    with {:ok, ^repo_id} <- GithubEvent.normalize_repo(repo_id),
         true <- visibility == String.trim(visibility) and Journal.valid_visibility?(visibility),
         {:ok, config} <- Policy.parse_publication_config(raw) do
      Map.merge(config, Map.take(repo, [:visibility, :trust_boundary]))
    else
      _ -> raise ArgumentError, "invalid Fleet CI repository policy"
    end
  end

  defp publication_policy!(_repo_id, _repo, _raw),
    do: raise(ArgumentError, "Fleet CI publication requires a private repository policy")

  @spec project_github_check(Postgrex.conn(), String.t(), map(), Vault.ci_broker_fn()) ::
          {:ok, map()} | {:error, term()}
  def project_github_check(conn, external_id, policy, broker) do
    with {:ok, intent} <- Postgres.fetch_publish_intent(conn, external_id) do
      project_github_intent(conn, intent, policy, broker)
    end
  end

  defp project_github_intent(_conn, %{status: status} = intent, _policy, _broker)
       when status in ["published", "superseded"],
       do: {:ok, intent}

  defp project_github_intent(conn, intent, policy, broker) do
    with {:ok, app_id} <- Policy.projection_app(policy, intent),
         {:ok, token} <- broker.(intent.repo_id, app_id) do
      checks = CheckRuns.port(intent.repo_id, app_id, fn -> {:ok, token} end)
      project_check(conn, intent.external_id, checks)
    end
  end
end
