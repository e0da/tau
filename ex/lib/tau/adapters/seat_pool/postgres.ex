defmodule Tau.Adapters.SeatPool.Postgres do
  @moduledoc """
  Central PostgreSQL adapter for `Tau.Contracts.SeatPool` (`#667`).

  Enforces single-ring isolation, `bypass_anti_bot = false`, `isolated_profile = true`,
  `max_concurrency = 1`, exclusive single-owner leasing, lease/idle expiry, and human
  VNC escalation directly in Postgres via table CHECK constraints and atomic CAS
  `UPDATE ... WHERE seat_id = $1 AND ring = $2 AND ...` statements.
  """

  @behaviour Tau.Contracts.SeatPool

  alias Tau.Domain.CapabilitySeat
  alias Tau.Domain.CapabilitySeat.{Seat, Spec, VncPolicy, VncTicket}

  @select_columns """
  seat_id,
  ring,
  principal,
  site_domain,
  idle_ttl_seconds,
  lease_ttl_seconds,
  keep_alive,
  isolated_profile,
  max_concurrency,
  vnc_enabled,
  vnc_endpoint,
  vnc_max_wait_seconds,
  vnc_pause_queued_intents,
  bypass_anti_bot,
  auth_state,
  lease_owner,
  lease_expires_at,
  last_activity_at,
  vnc_escalation_active,
  queued_intents::text,
  auth_expired_reason
  """

  @schema_statements [
    """
    CREATE TABLE IF NOT EXISTS capability_seats (
      seat_id TEXT PRIMARY KEY CHECK (btrim(seat_id) <> ''),
      ring TEXT NOT NULL CHECK (btrim(ring) <> ''),
      principal TEXT NOT NULL CHECK (btrim(principal) <> ''),
      site_domain TEXT NOT NULL CHECK (btrim(site_domain) <> ''),
      idle_ttl_seconds BIGINT NOT NULL CHECK (idle_ttl_seconds > 0),
      lease_ttl_seconds BIGINT NOT NULL CHECK (lease_ttl_seconds > 0 AND lease_ttl_seconds <= idle_ttl_seconds),
      keep_alive TEXT NOT NULL CHECK (
        keep_alive IN ('none', 'token_refresh', 'lightweight_ping', 'session_cookie_probe', 'human_reauth')
      ),
      isolated_profile BOOLEAN NOT NULL DEFAULT true CHECK (isolated_profile = true),
      max_concurrency INTEGER NOT NULL DEFAULT 1 CHECK (max_concurrency = 1),
      vnc_enabled BOOLEAN NOT NULL DEFAULT false,
      vnc_endpoint TEXT,
      vnc_max_wait_seconds BIGINT NOT NULL DEFAULT 900 CHECK (vnc_max_wait_seconds > 0),
      vnc_pause_queued_intents BOOLEAN NOT NULL DEFAULT true,
      bypass_anti_bot BOOLEAN NOT NULL DEFAULT false CHECK (bypass_anti_bot = false),
      auth_state TEXT NOT NULL DEFAULT 'authenticated' CHECK (
        auth_state IN ('authenticated', 'needs_auth', 'expired')
      ),
      lease_owner TEXT,
      lease_expires_at BIGINT CHECK (lease_expires_at IS NULL OR lease_expires_at >= 0),
      last_activity_at BIGINT NOT NULL DEFAULT 0 CHECK (last_activity_at >= 0),
      vnc_escalation_active BOOLEAN NOT NULL DEFAULT false,
      queued_intents JSONB NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(queued_intents) = 'array'),
      auth_expired_reason TEXT,
      CONSTRAINT capability_seats_vnc_enabled_check CHECK (
        NOT vnc_enabled OR (vnc_endpoint IS NOT NULL AND vnc_pause_queued_intents = true)
      ),
      CONSTRAINT capability_seats_human_reauth_check CHECK (
        keep_alive <> 'human_reauth' OR vnc_enabled = true
      )
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS capability_seats_ring_idx
      ON capability_seats (ring)
    """
  ]

  @checkout_cas_sql """
  UPDATE capability_seats
  SET lease_owner = $3,
      lease_expires_at = $4 + lease_ttl_seconds,
      last_activity_at = $4
  WHERE seat_id = $1
    AND ring = $2
    AND auth_state = 'authenticated'
    AND (
      (lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL AND $4 < lease_expires_at AND lease_owner = $3)
      OR (
        (lease_owner IS NULL OR lease_expires_at IS NULL OR $4 >= lease_expires_at)
        AND ($4 - last_activity_at) < idle_ttl_seconds
      )
    )
  RETURNING #{@select_columns}
  """

  @release_cas_sql """
  UPDATE capability_seats
  SET lease_owner = NULL,
      lease_expires_at = NULL,
      last_activity_at = $4
  WHERE seat_id = $1
    AND ring = $2
    AND lease_owner = $3
    AND lease_expires_at IS NOT NULL
    AND $4 < lease_expires_at
  RETURNING #{@select_columns}
  """

  @mark_auth_expired_cas_sql """
  UPDATE capability_seats
  SET auth_state = 'expired',
      lease_owner = NULL,
      lease_expires_at = NULL,
      last_activity_at = $3,
      auth_expired_reason = $4
  WHERE seat_id = $1
    AND ring = $2
  RETURNING #{@select_columns}
  """

  @escalate_vnc_cas_sql """
  UPDATE capability_seats
  SET auth_state = 'needs_auth',
      lease_owner = NULL,
      lease_expires_at = NULL,
      last_activity_at = $4,
      vnc_escalation_active = true,
      queued_intents = CASE
        WHEN queued_intents @> jsonb_build_array($3::text) THEN queued_intents
        ELSE queued_intents || jsonb_build_array($3::text)
      END
  WHERE seat_id = $1
    AND ring = $2
    AND vnc_enabled = true
    AND vnc_endpoint IS NOT NULL
  RETURNING #{@select_columns}
  """

  @complete_reauth_cas_sql """
  UPDATE capability_seats AS s
  SET auth_state = 'authenticated',
      lease_owner = NULL,
      lease_expires_at = NULL,
      last_activity_at = $3,
      vnc_escalation_active = false,
      queued_intents = '[]'::jsonb,
      auth_expired_reason = NULL
  FROM (
    SELECT seat_id, queued_intents AS prev_queued_intents
    FROM capability_seats
    WHERE seat_id = $1 AND ring = $2
    FOR UPDATE
  ) AS prev
  WHERE s.seat_id = prev.seat_id
    AND s.ring = $2
    AND (
      s.auth_state <> 'authenticated'
      OR s.vnc_escalation_active = true
      OR (
        (s.lease_owner IS NULL OR s.lease_expires_at IS NULL OR $3 >= s.lease_expires_at)
        AND ($3 - s.last_activity_at) >= s.idle_ttl_seconds
      )
    )
  RETURNING prev.prev_queued_intents::text
  """

  @doc """
  Returns the idempotent PostgreSQL DDL statements for the `capability_seats` table.
  """
  @spec schema_statements() :: [String.t()]
  def schema_statements, do: @schema_statements

  @doc """
  Returns the atomic CAS SQL statements used for seat state transitions.
  """
  @spec cas_queries() :: %{
          checkout: String.t(),
          release: String.t(),
          mark_auth_expired: String.t(),
          escalate_human_vnc: String.t(),
          complete_human_reauth: String.t()
        }
  def cas_queries do
    %{
      checkout: @checkout_cas_sql,
      release: @release_cas_sql,
      mark_auth_expired: @mark_auth_expired_cas_sql,
      escalate_human_vnc: @escalate_vnc_cas_sql,
      complete_human_reauth: @complete_reauth_cas_sql
    }
  end

  @doc """
  Creates the `capability_seats` table and indexes idempotently.
  """
  @spec migrate!(Postgrex.conn()) :: :ok
  def migrate!(conn) do
    {:ok, :ok} =
      Postgrex.transaction(conn, fn tx ->
        Enum.each(@schema_statements, &Postgrex.query!(tx, &1, []))
        :ok
      end)

    :ok
  end

  @impl Tau.Contracts.SeatPool
  def register_seat(conn, spec), do: register_seat(conn, spec, 0)

  @impl Tau.Contracts.SeatPool
  def register_seat(conn, spec, now) do
    with {:ok, validated_now} <- CapabilitySeat.validate_timestamp(now),
         {:ok, %Spec{} = valid} <- CapabilitySeat.validate_spec(spec) do
      vnc = valid.vnc_escalation

      params = [
        valid.seat_id,
        valid.ring,
        valid.principal,
        valid.site_domain,
        valid.idle_ttl_seconds,
        valid.lease_ttl_seconds,
        Atom.to_string(valid.keep_alive),
        valid.isolated_profile,
        valid.max_concurrency,
        vnc.enabled,
        vnc.vnc_endpoint,
        vnc.max_wait_seconds,
        vnc.pause_queued_intents,
        vnc.bypass_anti_bot,
        validated_now
      ]

      %{rows: rows} =
        Postgrex.query!(
          conn,
          """
          INSERT INTO capability_seats (
            seat_id, ring, principal, site_domain, idle_ttl_seconds, lease_ttl_seconds,
            keep_alive, isolated_profile, max_concurrency,
            vnc_enabled, vnc_endpoint, vnc_max_wait_seconds, vnc_pause_queued_intents, bypass_anti_bot,
            last_activity_at
          )
          VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)
          ON CONFLICT (seat_id) DO NOTHING
          RETURNING #{@select_columns}
          """,
          params
        )

      case rows do
        [row] -> {:ok, row_to_seat(row)}
        [] -> {:error, :duplicate_seat_id}
      end
    end
  end

  @impl Tau.Contracts.SeatPool
  def get_seat(conn, seat_id) when is_binary(seat_id) do
    %{rows: rows} =
      Postgrex.query!(
        conn,
        "SELECT #{@select_columns} FROM capability_seats WHERE seat_id = $1",
        [seat_id]
      )

    case rows do
      [row] -> {:ok, row_to_seat(row)}
      [] -> {:error, :seat_not_found}
    end
  end

  def get_seat(_conn, _seat_id), do: {:error, :seat_not_found}

  @impl Tau.Contracts.SeatPool
  def checkout(conn, seat_id, ring, lease_owner, now) do
    with {:ok, validated_now} <- CapabilitySeat.validate_timestamp(now),
         :ok <- require_non_blank(lease_owner, :invalid_lease_owner),
         :ok <- validate_seat_and_ring(conn, seat_id, ring) do
      in_tx(conn, &do_checkout(&1, seat_id, ring, lease_owner, validated_now))
    end
  end

  @impl Tau.Contracts.SeatPool
  def release(conn, seat_id, ring, lease_owner) do
    release(conn, seat_id, ring, lease_owner, System.os_time(:second))
  end

  @impl Tau.Contracts.SeatPool
  def release(conn, seat_id, ring, lease_owner, now) do
    with {:ok, validated_now} <- CapabilitySeat.validate_timestamp(now),
         :ok <- require_non_blank(lease_owner, :invalid_lease_owner),
         :ok <- validate_seat_and_ring(conn, seat_id, ring) do
      in_tx(conn, &do_release(&1, seat_id, ring, lease_owner, validated_now))
    end
  end

  @impl Tau.Contracts.SeatPool
  def mark_auth_expired(conn, seat_id, ring, now) do
    mark_auth_expired(conn, seat_id, ring, now, "session_expired")
  end

  @impl Tau.Contracts.SeatPool
  def mark_auth_expired(conn, seat_id, ring, now, reason) do
    with {:ok, validated_now} <- CapabilitySeat.validate_timestamp(now),
         :ok <- require_non_blank(reason, :invalid_reason),
         :ok <- validate_seat_and_ring(conn, seat_id, ring) do
      in_tx(conn, &do_mark_auth_expired(&1, seat_id, ring, validated_now, reason))
    end
  end

  @impl Tau.Contracts.SeatPool
  def escalate_human_vnc(conn, seat_id, ring, intent_id, now) do
    with {:ok, validated_now} <- CapabilitySeat.validate_timestamp(now),
         :ok <- require_non_blank(intent_id, :invalid_intent_id),
         :ok <- validate_seat_and_ring(conn, seat_id, ring) do
      in_tx(conn, &do_escalate_human_vnc(&1, seat_id, ring, intent_id, validated_now))
    end
  end

  @impl Tau.Contracts.SeatPool
  def complete_human_reauth(conn, seat_id, ring, now) do
    with {:ok, validated_now} <- CapabilitySeat.validate_timestamp(now),
         :ok <- validate_seat_and_ring(conn, seat_id, ring) do
      in_tx(conn, &do_complete_human_reauth(&1, seat_id, ring, validated_now))
    end
  end

  defp in_tx(conn, fun) do
    {:ok, result} = Postgrex.transaction(conn, fun)
    result
  end

  defp do_checkout(tx, seat_id, ring, lease_owner, now) do
    case Postgrex.query!(tx, @checkout_cas_sql, [seat_id, ring, lease_owner, now]).rows do
      [row] -> {:ok, row_to_seat(row)}
      [] -> classify_checkout_failure(tx, seat_id, ring, now)
    end
  end

  defp do_release(tx, seat_id, ring, lease_owner, now) do
    case Postgrex.query!(tx, @release_cas_sql, [seat_id, ring, lease_owner, now]).rows do
      [row] -> {:ok, row_to_seat(row)}
      [] -> classify_ring_or(tx, seat_id, ring, :seat_ownership_error)
    end
  end

  defp do_mark_auth_expired(tx, seat_id, ring, now, reason) do
    case Postgrex.query!(tx, @mark_auth_expired_cas_sql, [seat_id, ring, now, reason]).rows do
      [row] -> {:ok, row_to_seat(row)}
      [] -> classify_ring_or(tx, seat_id, ring, :seat_not_found)
    end
  end

  defp validate_seat_and_ring(conn, seat_id, ring) do
    cond do
      not is_binary(seat_id) -> {:error, :seat_not_found}
      not is_binary(ring) -> classify_non_binary_ring(conn, seat_id)
      true -> :ok
    end
  end

  defp classify_non_binary_ring(conn, seat_id) do
    case get_seat(conn, seat_id) do
      {:ok, _seat} -> {:error, :ring_isolation_violation}
      {:error, :seat_not_found} -> {:error, :seat_not_found}
    end
  end

  defp do_escalate_human_vnc(tx, seat_id, ring, intent_id, now) do
    case Postgrex.query!(tx, @escalate_vnc_cas_sql, [seat_id, ring, intent_id, now]).rows do
      [row] -> {:ok, build_ticket(row_to_seat(row), intent_id, now)}
      [] -> classify_ring_or(tx, seat_id, ring, :vnc_escalation_disabled)
    end
  end

  defp do_complete_human_reauth(tx, seat_id, ring, now) do
    case Postgrex.query!(tx, @complete_reauth_cas_sql, [seat_id, ring, now]).rows do
      [[prev_queued_json]] -> {:ok, JSON.decode!(prev_queued_json)}
      [] -> classify_ring_or(tx, seat_id, ring, :reauth_not_required)
    end
  end

  defp classify_checkout_failure(tx, seat_id, ring, now) do
    case get_seat(tx, seat_id) do
      {:error, :seat_not_found} ->
        {:error, :seat_not_found}

      {:ok, %Seat{spec: %Spec{ring: seat_ring}}} when seat_ring != ring ->
        {:error, :ring_isolation_violation}

      {:ok, %Seat{auth_state: auth_state} = seat} ->
        if auth_state != :authenticated or CapabilitySeat.idle_expired?(seat, now) do
          {:error, :seat_auth_required}
        else
          {:error, :seat_unavailable}
        end
    end
  end

  defp classify_ring_or(tx, seat_id, ring, fallback_error) do
    case get_seat(tx, seat_id) do
      {:error, :seat_not_found} ->
        {:error, :seat_not_found}

      {:ok, %Seat{spec: %Spec{ring: seat_ring}}} when seat_ring != ring ->
        {:error, :ring_isolation_violation}

      {:ok, _seat} ->
        {:error, fallback_error}
    end
  end

  defp build_ticket(%Seat{spec: spec, queued_intents: queued}, intent_id, escalated_at) do
    %VncTicket{
      seat_id: spec.seat_id,
      ring: spec.ring,
      vnc_endpoint: spec.vnc_escalation.vnc_endpoint,
      intent_id: intent_id,
      queued_intents: queued,
      escalated_at: escalated_at,
      max_wait_seconds: spec.vnc_escalation.max_wait_seconds
    }
  end

  defp require_non_blank(value, error) when is_binary(value) do
    if String.trim(value) == "", do: {:error, error}, else: :ok
  end

  defp require_non_blank(_, error), do: {:error, error}

  defp row_to_seat([
         seat_id,
         ring,
         principal,
         site_domain,
         idle_ttl_seconds,
         lease_ttl_seconds,
         keep_alive,
         isolated_profile,
         max_concurrency,
         vnc_enabled,
         vnc_endpoint,
         vnc_max_wait_seconds,
         vnc_pause_queued_intents,
         bypass_anti_bot,
         auth_state,
         lease_owner,
         lease_expires_at,
         last_activity_at,
         vnc_escalation_active,
         queued_intents_json,
         auth_expired_reason
       ]) do
    %Seat{
      spec: %Spec{
        seat_id: seat_id,
        ring: ring,
        principal: principal,
        site_domain: site_domain,
        idle_ttl_seconds: idle_ttl_seconds,
        lease_ttl_seconds: lease_ttl_seconds,
        keep_alive: decode_keep_alive(keep_alive),
        isolated_profile: isolated_profile,
        max_concurrency: max_concurrency,
        vnc_escalation: %VncPolicy{
          enabled: vnc_enabled,
          vnc_endpoint: vnc_endpoint,
          max_wait_seconds: vnc_max_wait_seconds,
          pause_queued_intents: vnc_pause_queued_intents,
          bypass_anti_bot: bypass_anti_bot
        }
      },
      auth_state: decode_auth_state(auth_state),
      lease_owner: lease_owner,
      lease_expires_at: lease_expires_at,
      last_activity_at: last_activity_at,
      vnc_escalation_active: vnc_escalation_active,
      queued_intents: JSON.decode!(queued_intents_json),
      auth_expired_reason: auth_expired_reason
    }
  end

  defp decode_keep_alive("none"), do: :none
  defp decode_keep_alive("token_refresh"), do: :token_refresh
  defp decode_keep_alive("lightweight_ping"), do: :lightweight_ping
  defp decode_keep_alive("session_cookie_probe"), do: :session_cookie_probe
  defp decode_keep_alive("human_reauth"), do: :human_reauth

  defp decode_auth_state("authenticated"), do: :authenticated
  defp decode_auth_state("needs_auth"), do: :needs_auth
  defp decode_auth_state("expired"), do: :expired
end
