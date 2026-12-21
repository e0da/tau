defmodule Tau.Adapters.SeatPoolTest do
  use ExUnit.Case, async: false

  alias Tau.Adapters.SeatPool.{Memory, Postgres}
  alias Tau.Domain.CapabilitySeat.{Seat, VncTicket}
  alias Tau.Test.PgCluster

  setup_all do
    cluster = PgCluster.start!()
    Postgres.migrate!(cluster.conn)
    on_exit(fn -> PgCluster.stop!(cluster) end)
    {:ok, conn: cluster.conn, socket_dir: cluster.socket_dir}
  end

  setup %{conn: conn} do
    Postgrex.query!(conn, "TRUNCATE capability_seats", [])
    mem = start_supervised!(Memory)
    {:ok, mem: mem, pg: conn}
  end

  defp spec_attrs(overrides \\ %{}) do
    Map.merge(
      %{
        seat_id: "seat-alpha",
        ring: "private:ring_a",
        principal: "agent-alpha",
        site_domain: "portal.example.org",
        idle_ttl_seconds: 300,
        lease_ttl_seconds: 60,
        keep_alive: :session_cookie_probe,
        vnc_escalation: %{
          enabled: true,
          vnc_endpoint: "vncs://vnc.example.org:5901/alpha",
          max_wait_seconds: 900,
          pause_queued_intents: true,
          bypass_anti_bot: false
        },
        isolated_profile: true,
        max_concurrency: 1
      },
      overrides
    )
  end

  defp adapters(%{mem: mem, pg: pg}) do
    [{Memory, mem}, {Postgres, pg}]
  end

  describe "shared SeatPool contract conformance (Memory + Postgres)" do
    test "registration, lookup, duplicate rejection, and spec invariants", ctx do
      for {mod, pool} <- adapters(ctx) do
        assert {:error, :seat_not_found} = mod.get_seat(pool, "missing")
        assert {:error, :seat_not_found} = mod.get_seat(pool, :bad_id)

        assert {:error, :bypass_anti_bot_forbidden} =
                 mod.register_seat(
                   pool,
                   spec_attrs(%{
                     vnc_escalation: %{
                       enabled: true,
                       vnc_endpoint: "vnc://vnc.example.org:5900/a",
                       bypass_anti_bot: true
                     }
                   })
                 )

        assert {:ok, %Seat{spec: spec, auth_state: :authenticated, last_activity_at: 0}} =
                 mod.register_seat(pool, spec_attrs())

        assert spec.seat_id == "seat-alpha"
        assert spec.ring == "private:ring_a"
        assert spec.vnc_escalation.bypass_anti_bot == false

        assert {:error, :duplicate_seat_id} = mod.register_seat(pool, spec_attrs())
        assert {:ok, %Seat{spec: ^spec}} = mod.get_seat(pool, "seat-alpha")
      end
    end

    test "hard ring isolation violation across every operation", ctx do
      for {mod, pool} <- adapters(ctx) do
        assert {:ok, _seat} = mod.register_seat(pool, spec_attrs(), 100)

        assert {:error, :ring_isolation_violation} =
                 mod.checkout(pool, "seat-alpha", "public", "worker-1", 110)

        assert {:ok, _seat} =
                 mod.checkout(pool, "seat-alpha", "private:ring_a", "worker-1", 110)

        assert {:error, :ring_isolation_violation} =
                 mod.release(pool, "seat-alpha", "private:ring_b", "worker-1", 120)

        assert {:error, :ring_isolation_violation} =
                 mod.mark_auth_expired(pool, "seat-alpha", "public", 125)

        assert {:error, :ring_isolation_violation} =
                 mod.escalate_human_vnc(pool, "seat-alpha", "private:ring_b", "intent-1", 130)

        assert {:error, :ring_isolation_violation} =
                 mod.complete_human_reauth(pool, "seat-alpha", "public", 135)
      end
    end

    test "exclusive lease checkout, renewal, expiry reclaim, and expired-lease release rejection",
         ctx do
      for {mod, pool} <- adapters(ctx) do
        assert {:ok, _seat} = mod.register_seat(pool, spec_attrs(), 100)

        assert {:ok, seat} = mod.checkout(pool, "seat-alpha", "private:ring_a", "worker-1", 110)
        assert seat.lease_owner == "worker-1"
        assert seat.lease_expires_at == 170

        # Conflicting owner blocked while active
        assert {:error, :seat_unavailable} =
                 mod.checkout(pool, "seat-alpha", "private:ring_a", "worker-2", 150)

        # Same owner renews lease
        assert {:ok, renewed} =
                 mod.checkout(pool, "seat-alpha", "private:ring_a", "worker-1", 140)

        assert renewed.lease_expires_at == 200

        # Wrong owner cannot release
        assert {:error, :seat_ownership_error} =
                 mod.release(pool, "seat-alpha", "private:ring_a", "worker-2", 150)

        # Expired lease cannot be released by previous owner
        assert {:error, :seat_ownership_error} =
                 mod.release(pool, "seat-alpha", "private:ring_a", "worker-1", 200)

        # Another owner reclaims expired lease at t=200
        assert {:ok, reclaimed} =
                 mod.checkout(pool, "seat-alpha", "private:ring_a", "worker-2", 200)

        assert reclaimed.lease_owner == "worker-2"
        assert reclaimed.lease_expires_at == 260

        # Active owner releases before expiry
        assert {:ok, released} =
                 mod.release(pool, "seat-alpha", "private:ring_a", "worker-2", 210)

        assert released.lease_owner == nil
        assert released.lease_expires_at == nil

        # Also exercise 4-arity release/4 using wall-clock epoch
        now = System.os_time(:second)
        assert {:ok, _} = mod.register_seat(pool, spec_attrs(%{seat_id: "seat-live"}), now)
        assert {:ok, _} = mod.checkout(pool, "seat-live", "private:ring_a", "worker-live", now)

        assert {:ok, released_live} =
                 mod.release(pool, "seat-live", "private:ring_a", "worker-live")

        assert released_live.lease_owner == nil
      end
    end

    test "idle expiry, auth expiry, VNC escalation, and human re-authentication", ctx do
      for {mod, pool} <- adapters(ctx) do
        assert {:ok, _} = mod.register_seat(pool, spec_attrs(), 100)

        # Idle-expired seat cannot be checked out
        assert {:error, :seat_auth_required} =
                 mod.checkout(pool, "seat-alpha", "private:ring_a", "worker-1", 400)

        # Complete re-auth on idle-expired seat
        assert {:ok, []} = mod.complete_human_reauth(pool, "seat-alpha", "private:ring_a", 400)

        # Redundant re-auth rejected
        assert {:error, :reauth_not_required} =
                 mod.complete_human_reauth(pool, "seat-alpha", "private:ring_a", 410)

        # Checkout then mark_auth_expired revokes active lease
        assert {:ok, _} = mod.checkout(pool, "seat-alpha", "private:ring_a", "worker-1", 415)

        assert {:ok, expired} =
                 mod.mark_auth_expired(pool, "seat-alpha", "private:ring_a", 420)

        assert expired.auth_state == :expired
        assert expired.lease_owner == nil
        assert expired.auth_expired_reason == "session_expired"

        assert {:ok, expired_custom} =
                 mod.mark_auth_expired(pool, "seat-alpha", "private:ring_a", 425, "sso_revoked")

        assert expired_custom.auth_expired_reason == "sso_revoked"

        # Escalate to human VNC queues intents uniquely and returns ticket
        assert {:ok, %VncTicket{} = t1} =
                 mod.escalate_human_vnc(pool, "seat-alpha", "private:ring_a", "intent-1", 430)

        assert t1.seat_id == "seat-alpha"
        assert t1.ring == "private:ring_a"
        assert t1.vnc_endpoint == "vncs://vnc.example.org:5901/alpha"
        assert t1.queued_intents == ["intent-1"]

        assert {:ok, t2} =
                 mod.escalate_human_vnc(pool, "seat-alpha", "private:ring_a", "intent-1", 435)

        assert t2.queued_intents == ["intent-1"]

        assert {:ok, t3} =
                 mod.escalate_human_vnc(pool, "seat-alpha", "private:ring_a", "intent-2", 440)

        assert t3.queued_intents == ["intent-1", "intent-2"]

        # Complete human re-auth returns queued intents and clears queue
        assert {:ok, ["intent-1", "intent-2"]} =
                 mod.complete_human_reauth(pool, "seat-alpha", "private:ring_a", 450)

        assert {:ok, restored} = mod.get_seat(pool, "seat-alpha")
        assert restored.auth_state == :authenticated
        assert restored.vnc_escalation_active == false
        assert restored.queued_intents == []
        assert restored.auth_expired_reason == nil

        # VNC-disabled seat rejects escalation
        no_vnc = spec_attrs(%{seat_id: "seat-no-vnc", vnc_escalation: %{enabled: false}})
        assert {:ok, _} = mod.register_seat(pool, no_vnc, 100)

        assert {:error, :vnc_escalation_disabled} =
                 mod.escalate_human_vnc(pool, "seat-no-vnc", "private:ring_a", "intent-9", 110)
      end
    end

    test "input validation and missing seat errors", ctx do
      for {mod, pool} <- adapters(ctx) do
        assert {:error, :seat_not_found} =
                 mod.checkout(pool, "missing", "public", "worker-1", 10)

        assert {:error, :seat_not_found} =
                 mod.release(pool, "missing", "public", "worker-1", 10)

        assert {:error, :seat_not_found} =
                 mod.mark_auth_expired(pool, "missing", "public", 10)

        assert {:error, :seat_not_found} =
                 mod.escalate_human_vnc(pool, "missing", "public", "intent-1", 10)

        assert {:error, :seat_not_found} =
                 mod.complete_human_reauth(pool, "missing", "public", 10)

        assert {:error, :invalid_timestamp} =
                 mod.checkout(pool, "missing", "public", "worker-1", -1)

        assert {:error, :invalid_lease_owner} =
                 mod.checkout(pool, "missing", "public", "  ", 10)

        assert {:error, :invalid_lease_owner} =
                 mod.release(pool, "missing", "public", nil, 10)

        assert {:error, :invalid_reason} =
                 mod.mark_auth_expired(pool, "missing", "public", 10, " ")

        assert {:error, :invalid_intent_id} =
                 mod.escalate_human_vnc(pool, "missing", "public", "", 10)

        # Non-binary seat_id and ring return domain errors rather than raising encode errors
        assert {:ok, _} = mod.register_seat(pool, spec_attrs(), 100)

        assert {:error, :seat_not_found} = mod.checkout(pool, 123, "public", "worker-1", 110)
        assert {:error, :seat_not_found} = mod.release(pool, :bad_id, "public", "worker-1", 110)
        assert {:error, :seat_not_found} = mod.mark_auth_expired(pool, nil, "public", 110)

        assert {:error, :seat_not_found} =
                 mod.escalate_human_vnc(pool, 123, "public", "intent-1", 110)

        assert {:error, :seat_not_found} = mod.complete_human_reauth(pool, :bad_id, "public", 110)

        assert {:error, :seat_not_found} = mod.checkout(pool, "missing", nil, "worker-1", 110)

        assert {:error, :ring_isolation_violation} =
                 mod.checkout(pool, "seat-alpha", :bad_ring, "worker-1", 110)

        assert {:error, :ring_isolation_violation} =
                 mod.release(pool, "seat-alpha", nil, "worker-1", 110)

        assert {:error, :ring_isolation_violation} =
                 mod.mark_auth_expired(pool, "seat-alpha", 42, 110)

        assert {:error, :ring_isolation_violation} =
                 mod.escalate_human_vnc(pool, "seat-alpha", nil, "intent-1", 110)

        assert {:error, :ring_isolation_violation} =
                 mod.complete_human_reauth(pool, "seat-alpha", :bad_ring, 110)
      end
    end
  end

  describe "Memory adapter init" do
    test "initializes with valid specs and rejects invalid specs" do
      {:ok, pid} = Memory.start_link(specs: [spec_attrs()], now: 50)
      assert {:ok, %Seat{last_activity_at: 50}} = Memory.get_seat(pid, "seat-alpha")
      GenServer.stop(pid)

      Process.flag(:trap_exit, true)
      assert {:error, :invalid_timestamp} = Memory.start_link(specs: [spec_attrs()], now: -1)
    end
  end

  describe "Postgres CAS query structure, DDL constraints, and concurrency" do
    test "exposes idempotent DDL and ring-scoped CAS UPDATE queries" do
      ddl = Enum.join(Postgres.schema_statements(), "\n")
      assert ddl =~ "CREATE TABLE IF NOT EXISTS capability_seats"
      assert ddl =~ "bypass_anti_bot = false"
      assert ddl =~ "isolated_profile = true"
      assert ddl =~ "max_concurrency = 1"
      assert ddl =~ "btrim(seat_id) <> ''"
      assert ddl =~ "jsonb_typeof(queued_intents) = 'array'"

      queries = Postgres.cas_queries()

      for {name, sql} <- queries do
        assert sql =~ "UPDATE capability_seats", "#{name} must use UPDATE capability_seats"
        assert sql =~ "seat_id = $1", "#{name} must bind seat_id = $1"
        assert sql =~ "ring = $2", "#{name} must enforce ring = $2 in SQL WHERE"
      end

      assert queries.checkout =~ "$4 < lease_expires_at"
      assert queries.release =~ "lease_owner = $3"
      assert queries.release =~ "$4 < lease_expires_at"
    end

    test "Postgres CHECK constraints reject bypass_anti_bot = true at the database layer", %{
      pg: conn
    } do
      assert {:error, %Postgrex.Error{postgres: %{code: :check_violation}}} =
               Postgrex.query(
                 conn,
                 """
                 INSERT INTO capability_seats (
                   seat_id, ring, principal, site_domain, idle_ttl_seconds, lease_ttl_seconds,
                   keep_alive, bypass_anti_bot
                 )
                 VALUES ('bad-seat', 'public', 'agent', 'example.org', 300, 60, 'none', true)
                 """,
                 []
               )
    end

    test "concurrent checkout across two Postgres connections grants exactly one lease", %{
      pg: conn1,
      socket_dir: socket_dir
    } do
      conn2 =
        start_supervised!(
          {Postgrex, socket_dir: socket_dir, username: "tau_app", database: "tau_test"}
        )

      assert {:ok, _} = Postgres.register_seat(conn1, spec_attrs(), 100)

      t1 =
        Task.async(fn ->
          Postgres.checkout(conn1, "seat-alpha", "private:ring_a", "worker-1", 110)
        end)

      t2 =
        Task.async(fn ->
          Postgres.checkout(conn2, "seat-alpha", "private:ring_a", "worker-2", 110)
        end)

      results = [Task.await(t1), Task.await(t2)]
      ok_results = Enum.filter(results, &match?({:ok, %Seat{}}, &1))
      err_results = Enum.filter(results, &match?({:error, :seat_unavailable}, &1))

      assert length(ok_results) == 1
      assert length(err_results) == 1
    end
  end
end
