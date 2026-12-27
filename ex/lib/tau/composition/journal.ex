defmodule Tau.Composition.Journal do
  @moduledoc """
  Composed journal actions wiring `Tau.Adapters.Journal` drivers into `Tau.App.Journal` (TEP-0004).
  """

  alias Tau.Adapters.GitHubApp.Vault
  alias Tau.Adapters.Journal.{AuthorityPolicy, OutboxRelay, Postgres}
  alias Tau.App.Journal
  alias Tau.Domain.PrincipalAuthority

  defdelegate verify_github_signature(secret, raw, signature), to: Journal
  defdelegate valid_github_delivery?(id), to: Journal
  defdelegate github_record(id, type, body, policy, observed_at), to: Journal
  defdelegate github_subscription_topic(policy, principal, repo, type), to: Journal
  defdelegate github_supported_events(), to: Journal
  defdelegate normalize_github_repo(slug), to: Journal
  defdelegate github_wake_for_record(record), to: Journal
  defdelegate github_sse_frame(wake, record), to: Journal

  defdelegate github_matches_subscription?(record, repo, events, repo_visibility, repo_boundary),
    to: Journal

  @doc "Subscribes the calling coordinator using its authenticated principal and repository policy."
  def subscribe_github(pubsub, policy, principal, repo, type) do
    with {:ok, topic} <- Journal.github_subscription_topic(policy, principal, repo, type) do
      Phoenix.PubSub.subscribe(pubsub, topic)
    end
  end

  def outbox_publisher(conn, pubsub), do: OutboxRelay.publisher(conn, pubsub)

  def authority_policy, do: Application.get_env(:tau, :journal_authority_policy)

  @doc """
  Loads a fail-closed `Tau.Domain.PrincipalAuthority` policy from `policy_path` (`#766`).

  When `policy_path` is `nil` or blank, falls back to `authority_policy/0`
  (`Application.get_env(:tau, :journal_authority_policy)`). When `policy_path` is
  set but fails validation or cannot be loaded, returns `nil` (fail closed ->
  `503 broker_unconfigured`) without raising.
  """
  @spec authority_policy(String.t() | nil) :: PrincipalAuthority.policy() | nil
  def authority_policy(nil), do: authority_policy()

  def authority_policy(policy_path) when is_binary(policy_path) do
    case String.trim(policy_path) do
      "" ->
        authority_policy()

      trimmed ->
        case AuthorityPolicy.load(trimmed) do
          {:ok, policy} -> policy
          {:error, _reason} -> nil
        end
    end
  end

  def authority_policy(_), do: nil

  @doc """
  Builds a fail-closed GitHub App broker function from a host-vault directory (`#758`).

  Returns `nil` when `vault_dir` is unset or blank (causing the router to respond with
  `503 broker_unconfigured`). When `vault_dir` is configured but fails validation, returns
  a fail-closed function returning `{:error, reason}`.
  """
  @spec broker_fn(String.t() | nil, keyword()) :: Vault.broker_fn() | nil
  def broker_fn(vault_dir, opts \\ [])

  def broker_fn(nil, _opts), do: nil

  def broker_fn(vault_dir, opts) when is_binary(vault_dir) and is_list(opts) do
    case String.trim(vault_dir) do
      "" -> nil
      trimmed -> build_fail_closed_broker(trimmed, opts)
    end
  end

  def broker_fn(_, _opts), do: nil

  defp build_fail_closed_broker(vault_dir, opts) do
    case Vault.build_broker_fn(vault_dir, opts) do
      {:ok, fun} -> fun
      {:error, reason} -> fn _principal, _repo -> {:error, reason} end
    end
  end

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
