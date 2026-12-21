defmodule Tau.Composition.Journal do
  @moduledoc """
  Composed journal actions wiring `Tau.Adapters.Journal` drivers into `Tau.App.Journal` (TEP-0004).
  """

  alias Tau.Adapters.Journal.{OutboxRelay, Postgres}
  alias Tau.App.Journal

  defdelegate verify_github_signature(secret, raw, signature), to: Journal
  defdelegate valid_github_delivery?(id), to: Journal
  defdelegate github_record(id, type, body, policy, observed_at), to: Journal

  @doc "Subscribes the calling coordinator using its authenticated principal and repository policy."
  def subscribe_github(pubsub, policy, principal, repo, type) do
    with {:ok, topic} <- Journal.github_subscription_topic(policy, principal, repo, type) do
      Phoenix.PubSub.subscribe(pubsub, topic)
    end
  end

  def outbox_publisher(conn, pubsub), do: OutboxRelay.publisher(conn, pubsub)

  def authority_policy, do: Application.get_env(:tau, :journal_authority_policy)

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
