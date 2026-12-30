defmodule Tau.Composition.FleetCi do
  @moduledoc """
  Composition root wiring `Tau.Adapters.FleetCi.Postgres` into `Tau.App.FleetCi` (`#788`).
  """

  alias Tau.Adapters.FleetCi.Postgres
  alias Tau.App.FleetCi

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
end
