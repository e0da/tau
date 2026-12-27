defmodule Tau.App.Journal do
  @moduledoc """
  Transport-agnostic application context for the `tau` durable journal (`#403`).
  """

  alias Tau.Domain.GithubEvent

  def verify_github_signature(secret, raw, signature),
    do: GithubEvent.verify_signature(secret, raw, signature)

  def valid_github_delivery?(id), do: GithubEvent.valid_delivery?(id)

  def github_record(id, type, body, policy, observed_at),
    do: GithubEvent.normalize(id, type, body, policy, observed_at)

  def github_subscription_topic(policy, principal, repo, type),
    do: GithubEvent.subscription_topic(policy, principal, repo, type)

  def github_supported_events, do: GithubEvent.supported_events()

  def normalize_github_repo(slug), do: GithubEvent.normalize_repo(slug)

  def github_wake_for_record(record), do: GithubEvent.wake_for_record(record)

  def github_sse_frame(wake, record), do: GithubEvent.sse_frame(wake, record)

  def github_matches_subscription?(record, repo, events, repo_visibility, repo_boundary),
    do: GithubEvent.matches_subscription?(record, repo, events, repo_visibility, repo_boundary)

  @spec migrate!(module(), Postgrex.conn()) :: :ok
  def migrate!(store, conn), do: store.migrate!(conn)

  @spec capture(module(), Postgrex.conn(), map()) ::
          {:ok, :captured, pos_integer()}
          | {:ok, :duplicate}
          | {:error, :invalid_record | :duplicate_record_id}
  def capture(store, conn, record), do: store.capture(conn, record)

  @spec query(module(), Postgrex.conn(), [String.t()], map()) :: [map()]
  def query(store, conn, allowed_visibilities, filters \\ %{}),
    do: store.query(conn, allowed_visibilities, filters)

  @spec checkpoint(module(), Postgrex.conn(), String.t(), [String.t()]) :: non_neg_integer()
  def checkpoint(store, conn, visibility, allowed_visibilities),
    do: store.checkpoint(conn, visibility, allowed_visibilities)

  @spec pending_outbox(module(), Postgrex.conn()) :: [pos_integer()]
  def pending_outbox(store, conn), do: store.pending_outbox(conn)

  @spec mark_outbox_published(module(), Postgrex.conn(), pos_integer()) ::
          :ok | {:error, :not_pending}
  def mark_outbox_published(store, conn, seq), do: store.mark_outbox_published(conn, seq)

  @spec pin_verdict(
          module(),
          Postgrex.conn(),
          String.t(),
          String.t(),
          String.t(),
          [{map(), String.t()}]
        ) ::
          :ok | {:error, :invalid_visibility | :missing_pinned_subject}
  def pin_verdict(store, conn, verdict_id, visibility, validator_revision, pinned_subjects),
    do: store.pin_verdict(conn, verdict_id, visibility, validator_revision, pinned_subjects)

  @spec verdicts(module(), Postgrex.conn(), [String.t()]) :: [map()]
  def verdicts(store, conn, allowed_visibilities), do: store.verdicts(conn, allowed_visibilities)

  @spec relay_child_spec(module(), keyword()) :: Supervisor.child_spec()
  def relay_child_spec(relay, opts), do: {relay, opts}

  @spec sweep_outbox(module(), GenServer.server()) :: [pos_integer()]
  def sweep_outbox(relay, server), do: relay.sweep(server)
end
