defmodule Tau.App.FleetCi do
  @moduledoc """
  Transport-agnostic application context for Fleet CI Reactor admission,
  worker registry, priority failover, and lease fencing (`#788`).
  """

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
end
