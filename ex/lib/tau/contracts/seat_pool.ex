defmodule Tau.Contracts.SeatPool do
  @moduledoc """
  Port contract for the central Elixir control-plane managed browser seat pool (`#667`).

  Implementations MUST serialize concurrent seat transitions atomically, enforce
  single-ring isolation on every mutation, reject anti-bot bypass policies, and
  enforce exclusive single-owner leasing with expiry and human VNC re-authentication.
  """

  @type pool :: term()
  @type seat_id :: String.t()
  @type ring :: String.t()
  @type lease_owner :: String.t()
  @type intent_id :: String.t()
  @type timestamp :: non_neg_integer()
  @type reason :: String.t()

  @type seat_spec :: map()
  @type seat_state :: map()
  @type vnc_ticket :: map()

  @type error_reason ::
          :bypass_anti_bot_forbidden
          | :duplicate_seat_id
          | :human_reauth_requires_vnc
          | :invalid_intent_id
          | :invalid_keep_alive
          | :invalid_lease_owner
          | :invalid_max_concurrency
          | :invalid_reason
          | :invalid_spec
          | :invalid_timestamp
          | :invalid_ttl
          | :invalid_vnc_endpoint
          | :invalid_vnc_policy
          | :isolated_profile_required
          | :lease_exceeds_idle_ttl
          | :reauth_not_required
          | :ring_isolation_violation
          | :seat_auth_required
          | :seat_not_found
          | :seat_ownership_error
          | :seat_unavailable
          | :vnc_escalation_disabled

  @callback register_seat(pool(), seat_spec()) :: {:ok, seat_state()} | {:error, error_reason()}

  @callback register_seat(pool(), seat_spec(), timestamp()) ::
              {:ok, seat_state()} | {:error, error_reason()}

  @callback checkout(pool(), seat_id(), ring(), lease_owner(), timestamp()) ::
              {:ok, seat_state()} | {:error, error_reason()}

  @callback release(pool(), seat_id(), ring(), lease_owner()) ::
              {:ok, seat_state()} | {:error, error_reason()}

  @callback release(pool(), seat_id(), ring(), lease_owner(), timestamp()) ::
              {:ok, seat_state()} | {:error, error_reason()}

  @callback mark_auth_expired(pool(), seat_id(), ring(), timestamp()) ::
              {:ok, seat_state()} | {:error, error_reason()}

  @callback mark_auth_expired(pool(), seat_id(), ring(), timestamp(), reason()) ::
              {:ok, seat_state()} | {:error, error_reason()}

  @callback escalate_human_vnc(pool(), seat_id(), ring(), intent_id(), timestamp()) ::
              {:ok, vnc_ticket()} | {:error, error_reason()}

  @callback complete_human_reauth(pool(), seat_id(), ring(), timestamp()) ::
              {:ok, [intent_id()]} | {:error, error_reason()}

  @callback get_seat(pool(), seat_id()) :: {:ok, seat_state()} | {:error, error_reason()}

  @optional_callbacks register_seat: 3, release: 5, mark_auth_expired: 5
end
