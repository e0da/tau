defmodule Tau.Composition.Journal do
  @moduledoc """
  Composed journal actions wiring `Tau.Adapters.Journal` drivers into `Tau.App.Journal` (TEP-0004).
  """

  alias Tau.Adapters.Journal.{OutboxRelay, Postgres}
  alias Tau.App.Journal

  @spec migrate!(Postgrex.conn()) :: :ok
  def migrate!(conn), do: Journal.migrate!(Postgres, conn)

  @spec capture(Postgrex.conn(), map()) ::
          {:ok, :captured, pos_integer()}
          | {:ok, :duplicate}
          | {:error, :invalid_record | :duplicate_record_id}
  def capture(conn, record), do: Journal.capture(Postgres, conn, record)

  @spec query(Postgrex.conn(), [String.t()], map()) :: [map()]
  def query(conn, allowed_visibilities, filters \\ %{}),
    do: Journal.query(Postgres, conn, allowed_visibilities, filters)

  @spec checkpoint(Postgrex.conn(), String.t(), [String.t()]) :: non_neg_integer()
  def checkpoint(conn, visibility, allowed_visibilities),
    do: Journal.checkpoint(Postgres, conn, visibility, allowed_visibilities)

  @spec pending_outbox(Postgrex.conn()) :: [pos_integer()]
  def pending_outbox(conn), do: Journal.pending_outbox(Postgres, conn)

  @spec mark_outbox_published(Postgrex.conn(), pos_integer()) :: :ok | {:error, :not_pending}
  def mark_outbox_published(conn, seq), do: Journal.mark_outbox_published(Postgres, conn, seq)

  @spec pin_verdict(Postgrex.conn(), String.t(), String.t(), String.t(), [{map(), String.t()}]) ::
          :ok | {:error, :invalid_visibility | :missing_pinned_subject}
  def pin_verdict(conn, verdict_id, visibility, validator_revision, pinned_subjects),
    do:
      Journal.pin_verdict(
        Postgres,
        conn,
        verdict_id,
        visibility,
        validator_revision,
        pinned_subjects
      )

  @spec verdicts(Postgrex.conn(), [String.t()]) :: [map()]
  def verdicts(conn, allowed_visibilities),
    do: Journal.verdicts(Postgres, conn, allowed_visibilities)

  @spec relay_child_spec(keyword()) :: Supervisor.child_spec()
  def relay_child_spec(opts), do: Journal.relay_child_spec(OutboxRelay, opts)

  @spec sweep_outbox(GenServer.server()) :: [pos_integer()]
  def sweep_outbox(server), do: Journal.sweep_outbox(OutboxRelay, server)
end
