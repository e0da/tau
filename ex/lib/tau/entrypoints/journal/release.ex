defmodule Tau.Entrypoints.Journal.Release do
  @moduledoc """
  Release tasks for administering the `tau` durable journal (`#403`).

  Run migrations with the admin database URL before starting the service as the
  restricted `journal_app` role. Provision runtime role privileges separately:

      DATABASE_URL=postgres://journal_admin:...@postgres:5432/tau_journal \\
        /app/bin/tau eval "Tau.Entrypoints.Journal.Release.migrate!()"
  """

  alias Tau.Composition.{FleetCi, Journal}
  alias Tau.Entrypoints.Journal.Runtime

  @spec migrate!(%{optional(String.t()) => String.t()}) :: :ok
  def migrate!(env \\ System.get_env()) when is_map(env) do
    {:ok, _} = Application.ensure_all_started(:postgrex)

    db_url =
      case Map.get(env, "DATABASE_URL") do
        val when is_binary(val) and val != "" -> val
        _ -> raise ArgumentError, "missing required environment variable DATABASE_URL"
      end

    {:ok, pg_opts} = Runtime.parse_database_url(db_url)
    {:ok, conn} = Postgrex.start_link(pg_opts)

    try do
      :ok = Journal.migrate!(conn)
      FleetCi.migrate!(conn)
    after
      GenServer.stop(conn)
    end
  end
end
