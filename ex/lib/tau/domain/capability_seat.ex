defmodule Tau.Domain.CapabilitySeat do
  @moduledoc """
  Pure, Sans-IO domain model for single-ring, profile-isolated managed browser seats (`#667`).

  Mirrors `py/tau/domain/capability_ladder.py` seat-pool semantics:
  - Single-ring binding with hard `{:error, :ring_isolation_violation}` on any cross-ring attempt.
  - `bypass_anti_bot: false`, `isolated_profile: true`, and `max_concurrency: 1` invariants.
  - Strict non-negative integer timestamps for lease and idle TTL evaluation.
  - Exclusive lease checkout, renewal, expiry/reclaim, and active-owner release enforcement.
  - Human-in-the-loop VNC escalation and re-authentication with queued intent resumption.
  """

  @vnc_endpoint_re ~r/^vncs?:\/\/[a-zA-Z0-9._:-]+(?:\/[a-zA-Z0-9._\/?=&%-]*)?$/
  @valid_keep_alives [
    :none,
    :token_refresh,
    :lightweight_ping,
    :session_cookie_probe,
    :human_reauth
  ]
  @valid_auth_states [:authenticated, :needs_auth, :expired]

  defmodule VncPolicy do
    @moduledoc """
    Human-in-the-loop VNC escalation policy for login, 2FA, or CAPTCHA challenges.
    """

    defstruct enabled: false,
              vnc_endpoint: nil,
              max_wait_seconds: 900,
              pause_queued_intents: true,
              bypass_anti_bot: false

    @type t :: %__MODULE__{
            enabled: boolean(),
            vnc_endpoint: String.t() | nil,
            max_wait_seconds: pos_integer(),
            pause_queued_intents: boolean(),
            bypass_anti_bot: false
          }
  end

  defmodule Spec do
    @moduledoc """
    Immutable single-ring, profile-isolated managed browser seat specification.
    """

    @enforce_keys [
      :seat_id,
      :ring,
      :principal,
      :site_domain,
      :idle_ttl_seconds,
      :lease_ttl_seconds,
      :keep_alive,
      :vnc_escalation
    ]
    defstruct [
      :seat_id,
      :ring,
      :principal,
      :site_domain,
      :idle_ttl_seconds,
      :lease_ttl_seconds,
      :keep_alive,
      :vnc_escalation,
      isolated_profile: true,
      max_concurrency: 1
    ]

    @type keep_alive ::
            :none
            | :token_refresh
            | :lightweight_ping
            | :session_cookie_probe
            | :human_reauth

    @type t :: %__MODULE__{
            seat_id: String.t(),
            ring: String.t(),
            principal: String.t(),
            site_domain: String.t(),
            idle_ttl_seconds: pos_integer(),
            lease_ttl_seconds: pos_integer(),
            keep_alive: keep_alive(),
            vnc_escalation: VncPolicy.t(),
            isolated_profile: true,
            max_concurrency: 1
          }
  end

  defmodule Seat do
    @moduledoc """
    Immutable runtime state of a single managed browser seat.
    """

    @enforce_keys [:spec]
    defstruct [
      :spec,
      auth_state: :authenticated,
      lease_owner: nil,
      lease_expires_at: nil,
      last_activity_at: 0,
      vnc_escalation_active: false,
      queued_intents: [],
      auth_expired_reason: nil
    ]

    @type auth_state :: :authenticated | :needs_auth | :expired

    @type t :: %__MODULE__{
            spec: Spec.t(),
            auth_state: auth_state(),
            lease_owner: String.t() | nil,
            lease_expires_at: non_neg_integer() | nil,
            last_activity_at: non_neg_integer(),
            vnc_escalation_active: boolean(),
            queued_intents: [String.t()],
            auth_expired_reason: String.t() | nil
          }
  end

  defmodule VncTicket do
    @moduledoc """
    Human re-authentication ticket returned when escalating a seat to VNC.
    """

    @enforce_keys [
      :seat_id,
      :ring,
      :vnc_endpoint,
      :intent_id,
      :queued_intents,
      :escalated_at,
      :max_wait_seconds
    ]
    defstruct [
      :seat_id,
      :ring,
      :vnc_endpoint,
      :intent_id,
      :queued_intents,
      :escalated_at,
      :max_wait_seconds
    ]

    @type t :: %__MODULE__{
            seat_id: String.t(),
            ring: String.t(),
            vnc_endpoint: String.t(),
            intent_id: String.t(),
            queued_intents: [String.t()],
            escalated_at: non_neg_integer(),
            max_wait_seconds: pos_integer()
          }
  end

  defmodule Pool do
    @moduledoc """
    Immutable pool of ring-isolated managed browser seats.
    """

    defstruct seats: %{}

    @type t :: %__MODULE__{
            seats: %{optional(String.t()) => Seat.t()}
          }
  end

  @doc """
  Returns the allowed keep-alive strategy atoms.
  """
  @spec valid_keep_alives() :: [Spec.keep_alive()]
  def valid_keep_alives, do: @valid_keep_alives

  @doc """
  Returns the allowed seat authentication state atoms.
  """
  @spec valid_auth_states() :: [Seat.auth_state()]
  def valid_auth_states, do: @valid_auth_states

  @doc """
  Validates a non-negative integer timestamp.
  """
  @spec validate_timestamp(term()) :: {:ok, non_neg_integer()} | {:error, :invalid_timestamp}
  def validate_timestamp(now) when is_integer(now) and now >= 0, do: {:ok, now}
  def validate_timestamp(_), do: {:error, :invalid_timestamp}

  @doc """
  Constructs and validates a `VncPolicy` struct.
  """
  @spec new_vnc_policy(VncPolicy.t() | map()) ::
          {:ok, VncPolicy.t()}
          | {:error, :bypass_anti_bot_forbidden | :invalid_vnc_endpoint | :invalid_vnc_policy}
  def new_vnc_policy(%VncPolicy{} = policy) do
    validate_vnc_policy(policy)
  end

  def new_vnc_policy(attrs) when is_map(attrs) do
    policy = %VncPolicy{
      enabled: Map.get(attrs, :enabled, false),
      vnc_endpoint: Map.get(attrs, :vnc_endpoint),
      max_wait_seconds: Map.get(attrs, :max_wait_seconds, 900),
      pause_queued_intents: Map.get(attrs, :pause_queued_intents, true),
      bypass_anti_bot: Map.get(attrs, :bypass_anti_bot, false)
    }

    validate_vnc_policy(policy)
  end

  def new_vnc_policy(_), do: {:error, :invalid_vnc_policy}

  @doc """
  Constructs and validates a `Spec` struct.
  """
  @spec new_spec(Spec.t() | map()) :: {:ok, Spec.t()} | {:error, atom()}
  def new_spec(%Spec{} = spec) do
    validate_spec(spec)
  end

  def new_spec(attrs) when is_map(attrs) do
    with {:ok, vnc} <- new_vnc_policy(Map.get(attrs, :vnc_escalation, %VncPolicy{})) do
      spec = %Spec{
        seat_id: Map.get(attrs, :seat_id),
        ring: Map.get(attrs, :ring),
        principal: Map.get(attrs, :principal),
        site_domain: Map.get(attrs, :site_domain),
        idle_ttl_seconds: Map.get(attrs, :idle_ttl_seconds),
        lease_ttl_seconds: Map.get(attrs, :lease_ttl_seconds),
        keep_alive: Map.get(attrs, :keep_alive),
        vnc_escalation: vnc,
        isolated_profile: Map.get(attrs, :isolated_profile, true),
        max_concurrency: Map.get(attrs, :max_concurrency, 1)
      }

      validate_spec(spec)
    end
  end

  def new_spec(_), do: {:error, :invalid_spec}

  @doc """
  Validates an existing `Spec` struct or map into a canonical `Spec`.
  """
  @spec validate_spec(Spec.t() | map()) :: {:ok, Spec.t()} | {:error, atom()}
  def validate_spec(%Spec{} = spec) do
    with :ok <- require_non_blank(spec.seat_id, :invalid_spec),
         :ok <- require_non_blank(spec.ring, :invalid_spec),
         :ok <- require_non_blank(spec.principal, :invalid_spec),
         :ok <- require_non_blank(spec.site_domain, :invalid_spec),
         :ok <- validate_isolation_and_concurrency(spec),
         :ok <- validate_ttls(spec.lease_ttl_seconds, spec.idle_ttl_seconds),
         :ok <- validate_keep_alive(spec.keep_alive),
         {:ok, vnc} <- new_vnc_policy(spec.vnc_escalation),
         :ok <- validate_keep_alive_vnc(spec.keep_alive, vnc) do
      {:ok, %{spec | vnc_escalation: vnc}}
    end
  end

  def validate_spec(attrs) when is_map(attrs), do: new_spec(attrs)
  def validate_spec(_), do: {:error, :invalid_spec}

  @doc """
  Creates an empty seat pool.
  """
  @spec new_pool() :: Pool.t()
  def new_pool, do: %Pool{}

  @doc """
  Creates a fresh authenticated seat pool from a list of seat specifications.
  """
  @spec from_specs([Spec.t() | map()], non_neg_integer()) :: {:ok, Pool.t()} | {:error, atom()}
  def from_specs(specs, now \\ 0) when is_list(specs) do
    with {:ok, validated_now} <- validate_timestamp(now) do
      register_specs(specs, validated_now)
    end
  end

  defp register_specs(specs, now) do
    Enum.reduce_while(specs, {:ok, new_pool()}, fn spec, {:ok, pool} ->
      case register_seat(pool, spec, now) do
        {:ok, next_pool, _seat} -> {:cont, {:ok, next_pool}}
        {:error, reason} -> {:halt, {:error, reason}}
      end
    end)
  end

  @doc """
  Registers a new seat in the pool with initial authenticated state.
  """
  @spec register_seat(Pool.t(), Spec.t() | map(), non_neg_integer()) ::
          {:ok, Pool.t(), Seat.t()} | {:error, atom()}
  def register_seat(%Pool{seats: seats} = pool, spec, now \\ 0) do
    with {:ok, validated_now} <- validate_timestamp(now),
         {:ok, valid_spec} <- validate_spec(spec) do
      if Map.has_key?(seats, valid_spec.seat_id) do
        {:error, :duplicate_seat_id}
      else
        seat = %Seat{spec: valid_spec, last_activity_at: validated_now}
        {:ok, put_seat(pool, seat), seat}
      end
    end
  end

  @doc """
  Fetches a seat by `seat_id`.
  """
  @spec get_seat(Pool.t(), String.t()) :: {:ok, Seat.t()} | {:error, :seat_not_found}
  def get_seat(%Pool{seats: seats}, seat_id) when is_binary(seat_id) do
    case Map.fetch(seats, seat_id) do
      {:ok, seat} -> {:ok, seat}
      :error -> {:error, :seat_not_found}
    end
  end

  def get_seat(%Pool{}, _), do: {:error, :seat_not_found}

  @doc """
  Returns true when `seat` has an active (unexpired) lease at timestamp `now`.
  """
  @spec lease_active?(Seat.t(), non_neg_integer()) :: boolean()
  def lease_active?(%Seat{lease_owner: owner, lease_expires_at: expires_at}, now)
      when is_binary(owner) and is_integer(expires_at) and is_integer(now) do
    now < expires_at
  end

  def lease_active?(_, _), do: false

  @doc """
  Returns true when `seat` has no active lease and has been idle for at least `idle_ttl_seconds`.
  """
  @spec idle_expired?(Seat.t(), non_neg_integer()) :: boolean()
  def idle_expired?(%Seat{spec: spec, last_activity_at: last_activity_at} = seat, now)
      when is_integer(now) do
    not lease_active?(seat, now) and now - last_activity_at >= spec.idle_ttl_seconds
  end

  @doc """
  Exclusively checks out a ring-isolated browser seat with lease expiry enforcement.
  """
  @spec checkout(Pool.t(), String.t(), String.t(), String.t(), non_neg_integer()) ::
          {:ok, Pool.t(), Seat.t()} | {:error, atom()}
  def checkout(%Pool{} = pool, seat_id, ring, lease_owner, now) do
    with {:ok, validated_now} <- validate_timestamp(now),
         :ok <- require_non_blank(lease_owner, :invalid_lease_owner),
         {:ok, seat} <- get_seat(pool, seat_id),
         :ok <- check_ring(seat, ring),
         :ok <- check_checkout_auth(seat, validated_now),
         :ok <- check_checkout_availability(seat, lease_owner, validated_now) do
      updated = %{
        seat
        | lease_owner: lease_owner,
          lease_expires_at: validated_now + seat.spec.lease_ttl_seconds,
          last_activity_at: validated_now
      }

      {:ok, put_seat(pool, updated), updated}
    end
  end

  @doc """
  Releases an active browser seat lease held by `lease_owner` within its bound ring.
  """
  @spec release(Pool.t(), String.t(), String.t(), String.t(), non_neg_integer()) ::
          {:ok, Pool.t(), Seat.t()} | {:error, atom()}
  def release(%Pool{} = pool, seat_id, ring, lease_owner, now) do
    with {:ok, validated_now} <- validate_timestamp(now),
         :ok <- require_non_blank(lease_owner, :invalid_lease_owner),
         {:ok, seat} <- get_seat(pool, seat_id),
         :ok <- check_ring(seat, ring),
         :ok <- check_active_ownership(seat, lease_owner, validated_now) do
      updated = %{
        seat
        | lease_owner: nil,
          lease_expires_at: nil,
          last_activity_at: validated_now
      }

      {:ok, put_seat(pool, updated), updated}
    end
  end

  @doc """
  Marks a ring-isolated browser seat as auth-expired and revokes any active lease.
  """
  @spec mark_auth_expired(Pool.t(), String.t(), String.t(), non_neg_integer(), String.t()) ::
          {:ok, Pool.t(), Seat.t()} | {:error, atom()}
  def mark_auth_expired(%Pool{} = pool, seat_id, ring, now, reason \\ "session_expired") do
    with {:ok, validated_now} <- validate_timestamp(now),
         :ok <- require_non_blank(reason, :invalid_reason),
         {:ok, seat} <- get_seat(pool, seat_id),
         :ok <- check_ring(seat, ring) do
      updated = %{
        seat
        | auth_state: :expired,
          lease_owner: nil,
          lease_expires_at: nil,
          last_activity_at: validated_now,
          auth_expired_reason: reason
      }

      {:ok, put_seat(pool, updated), updated}
    end
  end

  @doc """
  Transitions a seat to `:needs_auth`, queues the intent, and issues a human VNC ticket.
  """
  @spec escalate_human_vnc(Pool.t(), String.t(), String.t(), String.t(), non_neg_integer()) ::
          {:ok, Pool.t(), Seat.t(), VncTicket.t()} | {:error, atom()}
  def escalate_human_vnc(%Pool{} = pool, seat_id, ring, intent_id, now) do
    with {:ok, validated_now} <- validate_timestamp(now),
         :ok <- require_non_blank(intent_id, :invalid_intent_id),
         {:ok, seat} <- get_seat(pool, seat_id),
         :ok <- check_ring(seat, ring),
         :ok <- check_vnc_enabled(seat.spec.vnc_escalation) do
      queued = enqueue_unique(seat.queued_intents, intent_id)
      vnc = seat.spec.vnc_escalation

      updated = %{
        seat
        | auth_state: :needs_auth,
          lease_owner: nil,
          lease_expires_at: nil,
          last_activity_at: validated_now,
          vnc_escalation_active: true,
          queued_intents: queued
      }

      ticket = %VncTicket{
        seat_id: seat_id,
        ring: ring,
        vnc_endpoint: vnc.vnc_endpoint,
        intent_id: intent_id,
        queued_intents: queued,
        escalated_at: validated_now,
        max_wait_seconds: vnc.max_wait_seconds
      }

      {:ok, put_seat(pool, updated), updated, ticket}
    end
  end

  @doc """
  Restores seat authentication after human VNC login and returns queued intents to resume.
  """
  @spec complete_human_reauth(Pool.t(), String.t(), String.t(), non_neg_integer()) ::
          {:ok, Pool.t(), Seat.t(), [String.t()]} | {:error, atom()}
  def complete_human_reauth(%Pool{} = pool, seat_id, ring, now) do
    with {:ok, validated_now} <- validate_timestamp(now),
         {:ok, seat} <- get_seat(pool, seat_id),
         :ok <- check_ring(seat, ring),
         :ok <- check_reauth_required(seat, validated_now) do
      resumed = seat.queued_intents

      updated = %{
        seat
        | auth_state: :authenticated,
          lease_owner: nil,
          lease_expires_at: nil,
          last_activity_at: validated_now,
          vnc_escalation_active: false,
          queued_intents: [],
          auth_expired_reason: nil
      }

      {:ok, put_seat(pool, updated), updated, resumed}
    end
  end

  defp put_seat(%Pool{seats: seats} = pool, %Seat{spec: %Spec{seat_id: seat_id}} = seat) do
    %{pool | seats: Map.put(seats, seat_id, seat)}
  end

  defp require_non_blank(value, error) when is_binary(value) do
    if String.trim(value) == "", do: {:error, error}, else: :ok
  end

  defp require_non_blank(_, error), do: {:error, error}

  defp validate_vnc_policy(%VncPolicy{bypass_anti_bot: bypass}) when bypass != false do
    {:error, :bypass_anti_bot_forbidden}
  end

  defp validate_vnc_policy(
         %VncPolicy{
           enabled: enabled,
           vnc_endpoint: endpoint,
           max_wait_seconds: max_wait,
           pause_queued_intents: pause,
           bypass_anti_bot: false
         } = policy
       )
       when is_boolean(enabled) and is_boolean(pause) and is_integer(max_wait) and max_wait > 0 do
    cond do
      enabled and not valid_vnc_endpoint?(endpoint) ->
        {:error, :invalid_vnc_endpoint}

      enabled and not pause ->
        {:error, :invalid_vnc_policy}

      true ->
        {:ok, policy}
    end
  end

  defp validate_vnc_policy(_), do: {:error, :invalid_vnc_policy}

  defp valid_vnc_endpoint?(endpoint) when is_binary(endpoint) do
    Regex.match?(@vnc_endpoint_re, endpoint)
  end

  defp valid_vnc_endpoint?(_), do: false

  defp validate_isolation_and_concurrency(%Spec{isolated_profile: isolated})
       when isolated != true do
    {:error, :isolated_profile_required}
  end

  defp validate_isolation_and_concurrency(%Spec{max_concurrency: max_conc}) when max_conc != 1 do
    {:error, :invalid_max_concurrency}
  end

  defp validate_isolation_and_concurrency(_), do: :ok

  defp validate_ttls(lease_ttl, idle_ttl)
       when is_integer(lease_ttl) and is_integer(idle_ttl) and lease_ttl > 0 and idle_ttl > 0 do
    if lease_ttl <= idle_ttl, do: :ok, else: {:error, :lease_exceeds_idle_ttl}
  end

  defp validate_ttls(_, _), do: {:error, :invalid_ttl}

  defp validate_keep_alive(keep_alive) when keep_alive in @valid_keep_alives, do: :ok
  defp validate_keep_alive(_), do: {:error, :invalid_keep_alive}

  defp validate_keep_alive_vnc(:human_reauth, %VncPolicy{enabled: false}) do
    {:error, :human_reauth_requires_vnc}
  end

  defp validate_keep_alive_vnc(_, _), do: :ok

  defp check_ring(%Seat{spec: %Spec{ring: seat_ring}}, ring) when seat_ring == ring, do: :ok
  defp check_ring(_, _), do: {:error, :ring_isolation_violation}

  defp check_checkout_auth(%Seat{auth_state: :authenticated} = seat, now) do
    if idle_expired?(seat, now), do: {:error, :seat_auth_required}, else: :ok
  end

  defp check_checkout_auth(_, _), do: {:error, :seat_auth_required}

  defp check_checkout_availability(%Seat{} = seat, lease_owner, now) do
    if lease_active?(seat, now) and seat.lease_owner != lease_owner do
      {:error, :seat_unavailable}
    else
      :ok
    end
  end

  defp check_active_ownership(%Seat{} = seat, lease_owner, now) do
    if seat.lease_owner == lease_owner and lease_active?(seat, now) do
      :ok
    else
      {:error, :seat_ownership_error}
    end
  end

  defp check_vnc_enabled(%VncPolicy{enabled: true, vnc_endpoint: endpoint})
       when is_binary(endpoint) do
    :ok
  end

  defp check_vnc_enabled(_), do: {:error, :vnc_escalation_disabled}

  defp check_reauth_required(
         %Seat{auth_state: :authenticated, vnc_escalation_active: false} = seat,
         now
       ) do
    if idle_expired?(seat, now), do: :ok, else: {:error, :reauth_not_required}
  end

  defp check_reauth_required(_, _), do: :ok

  defp enqueue_unique(queued, intent_id) do
    if intent_id in queued, do: queued, else: queued ++ [intent_id]
  end
end
