defmodule Tau.App.Journal do
  @moduledoc """
  Transport-agnostic application context for the `tau` durable journal (`#403`).
  """

  alias Tau.Adapters.Journal.{OutboxRelay, Postgres}

  @spec migrate!(Postgrex.conn()) :: :ok
  defdelegate migrate!(conn), to: Postgres

  @spec capture(Postgrex.conn(), map()) ::
          {:ok, :captured, pos_integer()}
          | {:ok, :duplicate}
          | {:error, :invalid_record | :duplicate_record_id}
  defdelegate capture(conn, record), to: Postgres

  @spec query(Postgrex.conn(), [String.t()]) :: [map()]
  defdelegate query(conn, allowed_visibilities), to: Postgres

  @spec checkpoint(Postgrex.conn(), String.t(), [String.t()]) :: non_neg_integer()
  defdelegate checkpoint(conn, visibility, allowed_visibilities), to: Postgres

  @spec pending_outbox(Postgrex.conn()) :: [pos_integer()]
  defdelegate pending_outbox(conn), to: Postgres

  @spec mark_outbox_published(Postgrex.conn(), pos_integer()) :: :ok | {:error, :not_pending}
  defdelegate mark_outbox_published(conn, seq), to: Postgres

  @spec pin_verdict(Postgrex.conn(), String.t(), String.t(), String.t(), [{map(), String.t()}]) ::
          :ok | {:error, :invalid_visibility | :missing_pinned_subject}
  defdelegate pin_verdict(conn, verdict_id, visibility, validator_revision, pinned_subjects),
    to: Postgres

  @spec verdicts(Postgrex.conn(), [String.t()]) :: [map()]
  defdelegate verdicts(conn, allowed_visibilities), to: Postgres

  @spec relay_child_spec(keyword()) :: Supervisor.child_spec()
  def relay_child_spec(opts), do: {OutboxRelay, opts}

  @spec sweep_outbox(GenServer.server()) :: [pos_integer()]
  defdelegate sweep_outbox(server), to: OutboxRelay, as: :sweep
end
