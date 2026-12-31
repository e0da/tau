defmodule Tau.App.FleetCi do
  @moduledoc """
  Transport-agnostic application context for Fleet CI Reactor admission,
  worker registry, priority failover, and lease fencing (`#788`).
  """

  @check_lookup [:repo_id, :commit_sha, :check_name, :external_id, :verdict]
  @check_run @check_lookup ++ [:summary]

  @spec migrate!(module(), Postgrex.conn()) :: :ok
  def migrate!(store, conn), do: store.migrate!(conn)

  @spec admit(module(), Postgrex.conn(), map(), map()) ::
          {:ok, :admitted | :duplicate, map()}
          | {:error, {:rejected, atom()} | :invalid_policy | :invalid_event}
  def admit(store, conn, policy, event), do: store.admit(conn, policy, event)

  @spec cursor(module(), Postgrex.conn(), String.t()) :: non_neg_integer()
  def cursor(store, conn, consumer_id), do: store.cursor(conn, consumer_id)

  @spec generations(module(), Postgrex.conn(), String.t(), String.t(), String.t()) :: [map()]
  def generations(store, conn, repo_id, commit_sha, check_name),
    do: store.generations(conn, repo_id, commit_sha, check_name)

  @spec admission(module(), Postgrex.conn(), String.t()) :: {:ok, map()} | :error
  def admission(store, conn, delivery_id), do: store.admission(conn, delivery_id)

  @spec register_worker(module(), Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def register_worker(store, conn, params), do: store.register_worker(conn, params)

  @spec heartbeat_worker(module(), Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def heartbeat_worker(store, conn, params), do: store.heartbeat_worker(conn, params)

  @spec pause_worker(module(), Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def pause_worker(store, conn, params), do: store.pause_worker(conn, params)

  @spec resume_worker(module(), Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def resume_worker(store, conn, params), do: store.resume_worker(conn, params)

  @spec worker(module(), Postgrex.conn(), String.t()) :: {:ok, map()} | :error
  def worker(store, conn, worker_id), do: store.worker(conn, worker_id)

  @spec claim_lease(module(), Postgrex.conn(), map()) ::
          {:ok, :claimed, map()} | {:ok, :none_available, DateTime.t() | nil} | {:error, atom()}
  def claim_lease(store, conn, params), do: store.claim_lease(conn, params)

  @spec renew_lease(module(), Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def renew_lease(store, conn, params), do: store.renew_lease(conn, params)

  @spec expire_leases(module(), Postgrex.conn(), map()) :: {:ok, map()} | {:error, atom()}
  def expire_leases(store, conn, params \\ %{}), do: store.expire_leases(conn, params)

  @spec submit_verdict(module(), Postgrex.conn(), map()) ::
          {:ok, :committed | :requeued | :terminal_infra_error, map()} | {:error, atom()}
  def submit_verdict(store, conn, params), do: store.submit_verdict(conn, params)

  @spec list_pending_publish_intents(module(), Postgrex.conn(), map()) ::
          {:ok, [map()]} | {:error, atom()}
  def list_pending_publish_intents(store, conn, params \\ %{}),
    do: store.list_pending_publish_intents(conn, params)

  @doc "Attempt one outbox page, returning the cursor even when individual projections fail."
  @spec project_page(module(), Postgrex.conn(), map(), (String.t() -> term())) ::
          {:ok, %{next_after: String.t() | nil, results: [{String.t(), term()}]}}
          | {:error, atom()}
  def project_page(store, conn, params, project) do
    with {:ok, intents} <- list_pending_publish_intents(store, conn, params) do
      ids = Enum.map(intents, & &1.external_id)
      {:ok, %{next_after: List.last(ids), results: Enum.map(ids, &{&1, project.(&1)})}}
    end
  end

  @spec claim_publish_intent(module(), Postgrex.conn(), map()) ::
          {:ok, map()} | {:error, atom()}
  def claim_publish_intent(store, conn, params), do: store.claim_publish_intent(conn, params)

  @spec mark_publish_succeeded(module(), Postgrex.conn(), map()) ::
          {:ok, map()} | {:error, atom()}
  def mark_publish_succeeded(store, conn, params), do: store.mark_publish_succeeded(conn, params)

  @spec project_check(
          module(),
          Postgrex.conn(),
          String.t(),
          Tau.Contracts.FleetCi.check_projection()
        ) ::
          {:ok, map()} | {:error, term()}
  def project_check(store, conn, external_id, checks) do
    with {:ok, intent} <- store.fetch_publish_intent(conn, external_id) do
      project_intent(store, conn, intent, checks)
    end
  end

  defp project_intent(store, conn, %{status: "pending", external_id: id}, checks) do
    with {:ok, claimed} <- claim_publish_intent(store, conn, %{external_id: id}),
         {:ok, check_id} <- checks.create.(Map.take(claimed, @check_run)) do
      confirm_check(store, conn, id, check_id)
    end
  end

  defp project_intent(store, conn, %{status: "uncertain", external_id: id} = intent, checks) do
    case checks.find.(Map.take(intent, @check_lookup)) do
      {:ok, check_id} -> confirm_check(store, conn, id, check_id)
      :not_found -> {:error, :check_run_unconfirmed}
      {:error, _reason} = error -> error
    end
  end

  defp project_intent(_store, _conn, %{status: status} = intent, _checks)
       when status in ["published", "superseded"],
       do: {:ok, intent}

  defp confirm_check(store, conn, id, check_id) do
    mark_publish_succeeded(store, conn, %{external_id: id, github_check_run_id: check_id})
  end
end
