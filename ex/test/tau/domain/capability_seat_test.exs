defmodule Tau.Domain.CapabilitySeatTest do
  use ExUnit.Case, async: true

  alias Tau.Domain.CapabilitySeat
  alias Tau.Domain.CapabilitySeat.{Pool, Seat, Spec, VncPolicy, VncTicket}

  defp valid_vnc_attrs(overrides \\ %{}) do
    Map.merge(
      %{
        enabled: true,
        vnc_endpoint: "vncs://vnc.example.org:5901/seat-1",
        max_wait_seconds: 900,
        pause_queued_intents: true,
        bypass_anti_bot: false
      },
      overrides
    )
  end

  defp valid_spec_attrs(overrides \\ %{}) do
    Map.merge(
      %{
        seat_id: "seat-public-1",
        ring: "public",
        principal: "agent-alpha",
        site_domain: "portal.example.org",
        idle_ttl_seconds: 300,
        lease_ttl_seconds: 60,
        keep_alive: :session_cookie_probe,
        vnc_escalation: valid_vnc_attrs(),
        isolated_profile: true,
        max_concurrency: 1
      },
      overrides
    )
  end

  defp build_pool!(spec_overrides, now) do
    {:ok, spec} = CapabilitySeat.new_spec(valid_spec_attrs(spec_overrides))
    {:ok, pool} = CapabilitySeat.from_specs([spec], now)
    pool
  end

  describe "VncPolicy and Spec validation" do
    test "accepts valid VNC policy and seat spec" do
      assert :human_reauth in CapabilitySeat.valid_keep_alives()
      assert :authenticated in CapabilitySeat.valid_auth_states()

      assert {:ok, %VncPolicy{enabled: true, bypass_anti_bot: false}} =
               CapabilitySeat.new_vnc_policy(valid_vnc_attrs())

      assert {:ok, %Spec{seat_id: "seat-public-1", isolated_profile: true, max_concurrency: 1}} =
               CapabilitySeat.new_spec(valid_spec_attrs())
    end

    test "rejects bypass_anti_bot: true in map or struct" do
      assert {:error, :bypass_anti_bot_forbidden} =
               CapabilitySeat.new_vnc_policy(valid_vnc_attrs(%{bypass_anti_bot: true}))

      assert {:error, :bypass_anti_bot_forbidden} =
               CapabilitySeat.new_spec(
                 valid_spec_attrs(%{vnc_escalation: valid_vnc_attrs(%{bypass_anti_bot: true})})
               )

      {:ok, spec} = CapabilitySeat.new_spec(valid_spec_attrs())
      tampered = %{spec | vnc_escalation: %{spec.vnc_escalation | bypass_anti_bot: true}}
      assert {:error, :bypass_anti_bot_forbidden} = CapabilitySeat.validate_spec(tampered)
    end

    test "rejects invalid VNC policies" do
      assert {:error, :invalid_vnc_endpoint} =
               CapabilitySeat.new_vnc_policy(
                 valid_vnc_attrs(%{vnc_endpoint: "http://bad.example"})
               )

      assert {:error, :invalid_vnc_endpoint} =
               CapabilitySeat.new_vnc_policy(valid_vnc_attrs(%{vnc_endpoint: nil}))

      assert {:error, :invalid_vnc_policy} =
               CapabilitySeat.new_vnc_policy(valid_vnc_attrs(%{pause_queued_intents: false}))

      assert {:error, :invalid_vnc_policy} =
               CapabilitySeat.new_vnc_policy(valid_vnc_attrs(%{max_wait_seconds: 0}))

      assert {:error, :invalid_vnc_policy} = CapabilitySeat.new_vnc_policy(:not_a_map)

      assert {:ok, %VncPolicy{enabled: false}} =
               CapabilitySeat.new_vnc_policy(%{enabled: false})
    end

    test "rejects invalid seat spec invariants" do
      assert {:error, :isolated_profile_required} =
               CapabilitySeat.new_spec(valid_spec_attrs(%{isolated_profile: false}))

      assert {:error, :invalid_max_concurrency} =
               CapabilitySeat.new_spec(valid_spec_attrs(%{max_concurrency: 2}))

      assert {:error, :lease_exceeds_idle_ttl} =
               CapabilitySeat.new_spec(
                 valid_spec_attrs(%{lease_ttl_seconds: 400, idle_ttl_seconds: 300})
               )

      assert {:error, :invalid_ttl} =
               CapabilitySeat.new_spec(valid_spec_attrs(%{lease_ttl_seconds: 0}))

      assert {:error, :invalid_keep_alive} =
               CapabilitySeat.new_spec(valid_spec_attrs(%{keep_alive: :unsupported}))

      assert {:error, :human_reauth_requires_vnc} =
               CapabilitySeat.new_spec(
                 valid_spec_attrs(%{
                   keep_alive: :human_reauth,
                   vnc_escalation: %{enabled: false}
                 })
               )

      assert {:error, :invalid_spec} =
               CapabilitySeat.new_spec(valid_spec_attrs(%{seat_id: "   "}))

      assert {:error, :invalid_spec} =
               CapabilitySeat.new_spec(valid_spec_attrs(%{ring: nil}))

      assert {:error, :invalid_spec} = CapabilitySeat.new_spec(:bad)
      assert {:error, :invalid_spec} = CapabilitySeat.validate_spec(:bad)
    end
  end

  describe "timestamp and pool registration" do
    test "enforces non-negative integer timestamps" do
      assert {:ok, 0} = CapabilitySeat.validate_timestamp(0)
      assert {:ok, 1234} = CapabilitySeat.validate_timestamp(1234)
      assert {:error, :invalid_timestamp} = CapabilitySeat.validate_timestamp(-1)
      assert {:error, :invalid_timestamp} = CapabilitySeat.validate_timestamp(true)
      assert {:error, :invalid_timestamp} = CapabilitySeat.validate_timestamp(1.5)
      assert {:error, :invalid_timestamp} = CapabilitySeat.validate_timestamp("100")
    end

    test "from_specs and register_seat reject duplicates and invalid inputs" do
      {:ok, spec} = CapabilitySeat.new_spec(valid_spec_attrs())
      assert {:error, :duplicate_seat_id} = CapabilitySeat.from_specs([spec, spec], 10)
      assert {:error, :invalid_timestamp} = CapabilitySeat.from_specs([spec], -5)

      pool = CapabilitySeat.new_pool()
      assert %Pool{seats: %{}} = pool
      assert {:error, :seat_not_found} = CapabilitySeat.get_seat(pool, "missing")
      assert {:error, :seat_not_found} = CapabilitySeat.get_seat(pool, 123)

      assert {:ok, pool, %Seat{last_activity_at: 25}} =
               CapabilitySeat.register_seat(pool, spec, 25)

      assert {:error, :duplicate_seat_id} = CapabilitySeat.register_seat(pool, spec, 25)
      assert {:ok, %Seat{spec: ^spec}} = CapabilitySeat.get_seat(pool, "seat-public-1")
    end
  end

  describe "ring isolation across every operation" do
    test "returns :ring_isolation_violation on cross-ring attempts" do
      pool = build_pool!(%{seat_id: "seat-ring-a", ring: "private:ring_a"}, 100)

      assert {:error, :ring_isolation_violation} =
               CapabilitySeat.checkout(pool, "seat-ring-a", "public", "worker-1", 110)

      assert {:ok, pool, _seat} =
               CapabilitySeat.checkout(pool, "seat-ring-a", "private:ring_a", "worker-1", 110)

      assert {:error, :ring_isolation_violation} =
               CapabilitySeat.release(pool, "seat-ring-a", "private:ring_b", "worker-1", 120)

      assert {:error, :ring_isolation_violation} =
               CapabilitySeat.mark_auth_expired(pool, "seat-ring-a", "public", 125)

      assert {:error, :ring_isolation_violation} =
               CapabilitySeat.escalate_human_vnc(
                 pool,
                 "seat-ring-a",
                 "private:ring_b",
                 "intent-1",
                 130
               )

      assert {:error, :ring_isolation_violation} =
               CapabilitySeat.complete_human_reauth(pool, "seat-ring-a", "public", 135)
    end
  end

  describe "exclusive leasing, expiry/reclaim, and release enforcement" do
    test "enforces single-owner lease, renewal, expiry reclaim, and expired-lease release rejection" do
      pool = build_pool!(%{lease_ttl_seconds: 60, idle_ttl_seconds: 300}, 100)

      # Checkout by worker-1 at t=110 -> expires at 170
      assert {:ok, pool, seat} =
               CapabilitySeat.checkout(pool, "seat-public-1", "public", "worker-1", 110)

      assert seat.lease_owner == "worker-1"
      assert seat.lease_expires_at == 170
      assert CapabilitySeat.lease_active?(seat, 169)
      refute CapabilitySeat.lease_active?(seat, 170)

      # Other owner rejected while active
      assert {:error, :seat_unavailable} =
               CapabilitySeat.checkout(pool, "seat-public-1", "public", "worker-2", 150)

      # Same owner can renew
      assert {:ok, pool, renewed} =
               CapabilitySeat.checkout(pool, "seat-public-1", "public", "worker-1", 140)

      assert renewed.lease_expires_at == 200

      # Non-owner release rejected
      assert {:error, :seat_ownership_error} =
               CapabilitySeat.release(pool, "seat-public-1", "public", "worker-2", 150)

      # Expired lease release rejected at exact boundary t=200
      assert {:error, :seat_ownership_error} =
               CapabilitySeat.release(pool, "seat-public-1", "public", "worker-1", 200)

      # Another owner can reclaim expired lease at t=200
      assert {:ok, pool, reclaimed} =
               CapabilitySeat.checkout(pool, "seat-public-1", "public", "worker-2", 200)

      assert reclaimed.lease_owner == "worker-2"
      assert reclaimed.lease_expires_at == 260

      # Active owner release succeeds before expiry
      assert {:ok, pool, released} =
               CapabilitySeat.release(pool, "seat-public-1", "public", "worker-2", 210)

      assert released.lease_owner == nil
      assert released.lease_expires_at == nil
      assert released.last_activity_at == 210

      # Double release rejected
      assert {:error, :seat_ownership_error} =
               CapabilitySeat.release(pool, "seat-public-1", "public", "worker-2", 215)
    end

    test "enforces idle TTL expiry and rejects invalid lease owners" do
      pool = build_pool!(%{lease_ttl_seconds: 60, idle_ttl_seconds: 120}, 100)

      assert {:error, :invalid_lease_owner} =
               CapabilitySeat.checkout(pool, "seat-public-1", "public", "  ", 110)

      # Idle for 120s (220 - 100 >= 120) blocks checkout
      assert {:error, :seat_auth_required} =
               CapabilitySeat.checkout(pool, "seat-public-1", "public", "worker-1", 220)

      # Re-auth restores an idle-expired seat
      assert {:ok, pool, seat, []} =
               CapabilitySeat.complete_human_reauth(pool, "seat-public-1", "public", 220)

      assert seat.auth_state == :authenticated
      assert seat.last_activity_at == 220

      assert {:ok, _pool, _seat} =
               CapabilitySeat.checkout(pool, "seat-public-1", "public", "worker-1", 225)
    end
  end

  describe "auth expiry, VNC escalation, and human re-authentication" do
    test "mark_auth_expired revokes active lease and blocks checkout until reauth" do
      pool = build_pool!(%{}, 100)

      assert {:ok, pool, _seat} =
               CapabilitySeat.checkout(pool, "seat-public-1", "public", "worker-1", 110)

      assert {:ok, pool, expired} =
               CapabilitySeat.mark_auth_expired(
                 pool,
                 "seat-public-1",
                 "public",
                 120,
                 "cookie_401"
               )

      assert expired.auth_state == :expired
      assert expired.lease_owner == nil
      assert expired.lease_expires_at == nil
      assert expired.auth_expired_reason == "cookie_401"

      assert {:error, :seat_auth_required} =
               CapabilitySeat.checkout(pool, "seat-public-1", "public", "worker-1", 125)

      assert {:ok, pool, restored, []} =
               CapabilitySeat.complete_human_reauth(pool, "seat-public-1", "public", 130)

      assert restored.auth_state == :authenticated
      assert restored.auth_expired_reason == nil

      # Already authenticated and not idle-expired rejects redundant re-auth
      assert {:error, :reauth_not_required} =
               CapabilitySeat.complete_human_reauth(pool, "seat-public-1", "public", 135)
    end

    test "escalate_human_vnc queues intents uniquely, issues ticket, and resumes on reauth" do
      pool = build_pool!(%{}, 100)

      assert {:ok, pool, _seat} =
               CapabilitySeat.checkout(pool, "seat-public-1", "public", "worker-1", 110)

      assert {:ok, pool, seat1, %VncTicket{} = t1} =
               CapabilitySeat.escalate_human_vnc(
                 pool,
                 "seat-public-1",
                 "public",
                 "intent-1",
                 120
               )

      assert seat1.auth_state == :needs_auth
      assert seat1.lease_owner == nil
      assert seat1.vnc_escalation_active == true
      assert t1.vnc_endpoint == "vncs://vnc.example.org:5901/seat-1"
      assert t1.queued_intents == ["intent-1"]
      assert t1.escalated_at == 120

      # Duplicate intent_id is deduplicated; new intent appends in order
      assert {:ok, pool, _seat, t2} =
               CapabilitySeat.escalate_human_vnc(
                 pool,
                 "seat-public-1",
                 "public",
                 "intent-1",
                 125
               )

      assert t2.queued_intents == ["intent-1"]

      assert {:ok, pool, _seat, t3} =
               CapabilitySeat.escalate_human_vnc(
                 pool,
                 "seat-public-1",
                 "public",
                 "intent-2",
                 130
               )

      assert t3.queued_intents == ["intent-1", "intent-2"]

      assert {:ok, _pool, resumed_seat, ["intent-1", "intent-2"]} =
               CapabilitySeat.complete_human_reauth(pool, "seat-public-1", "public", 140)

      assert resumed_seat.auth_state == :authenticated
      assert resumed_seat.vnc_escalation_active == false
      assert resumed_seat.queued_intents == []
    end

    test "escalate_human_vnc fails when VNC is disabled or intent_id is blank" do
      pool = build_pool!(%{vnc_escalation: %{enabled: false}}, 100)

      assert {:error, :vnc_escalation_disabled} =
               CapabilitySeat.escalate_human_vnc(
                 pool,
                 "seat-public-1",
                 "public",
                 "intent-1",
                 110
               )

      assert {:error, :invalid_intent_id} =
               CapabilitySeat.escalate_human_vnc(pool, "seat-public-1", "public", "   ", 110)
    end
  end
end
