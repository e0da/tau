defmodule Tau.App.FleetCi do
  @moduledoc """
  Transport-agnostic application context for Fleet CI Reactor Peel 2a admission (`#788`).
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
end
