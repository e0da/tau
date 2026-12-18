defmodule Tau.Contracts.DataAccessTest do
  use ExUnit.Case, async: true

  alias Tau.Contracts.DataAccess
  alias Tau.Contracts.DataAccess.{CallContext, Request}

  describe "CallContext.new/1" do
    test "constructs a valid CallContext with required and optional fields" do
      assert {:ok, ctx} =
               CallContext.new(
                 principal: "alice",
                 trust_ring: "personal",
                 deadline_ms: 5_000,
                 trace_id: "trace-1",
                 idempotency_key: "idem-1"
               )

      assert ctx.principal == "alice"
      assert ctx.trust_ring == "personal"
      assert ctx.deadline_ms == 5_000
      assert ctx.trace_id == "trace-1"
      assert ctx.idempotency_key == "idem-1"
    end

    test "rejects missing or invalid fields loudly" do
      assert {:error, :invalid_principal} = CallContext.new(principal: "", trust_ring: "personal")
      assert {:error, :invalid_trust_ring} = CallContext.new(principal: "alice", trust_ring: nil)

      assert {:error, :invalid_deadline_ms} =
               CallContext.new(principal: "alice", trust_ring: "personal", deadline_ms: "5s")

      assert {:error, :invalid_trace_id} =
               CallContext.new(principal: "alice", trust_ring: "personal", trace_id: "")

      assert {:error, :invalid_idempotency_key} =
               CallContext.new(principal: "alice", trust_ring: "personal", idempotency_key: "")
    end
  end

  describe "Request.new/1" do
    test "constructs a valid request with defaults" do
      assert {:ok, req} = Request.new(source: :github, key: {:pr, 42})
      assert req.effect_class == :read
      assert req.cache_scope == :principal
    end

    test "rejects invalid source, key, effect_class, or cache_scope" do
      assert {:error, :invalid_source} = Request.new(source: nil, key: 1)
      assert {:error, :invalid_key} = Request.new(source: :github, key: nil)

      assert {:error, :invalid_effect_class} =
               Request.new(source: :github, key: 1, effect_class: :side_effect)

      assert {:error, :invalid_cache_scope} =
               Request.new(source: :github, key: 1, cache_scope: {:ring, ""})
    end
  end

  describe "effect_class policies (CI3, CI5)" do
    test "memoizable? and cacheable? are true only for reads" do
      assert DataAccess.memoizable?(:read)
      refute DataAccess.memoizable?(:idempotent_write)
      refute DataAccess.memoizable?(:mutation)

      assert DataAccess.cacheable?(:read)
      refute DataAccess.cacheable?(:idempotent_write)
      refute DataAccess.cacheable?(:mutation)
    end

    test "retryable? allows reads, idempotent_write only with idempotency_key, and never mutation" do
      {:ok, no_key} = CallContext.new(principal: "alice", trust_ring: "personal")

      {:ok, with_key} =
        CallContext.new(principal: "alice", trust_ring: "personal", idempotency_key: "k-1")

      assert DataAccess.retryable?(:read, no_key)
      refute DataAccess.retryable?(:idempotent_write, no_key)
      assert DataAccess.retryable?(:idempotent_write, with_key)
      refute DataAccess.retryable?(:mutation, with_key)
    end
  end

  describe "cache_key/2 scope isolation (CI2)" do
    test "isolates principal, ring, and public scopes and refuses cross-ring reads" do
      {:ok, alice} = CallContext.new(principal: "alice", trust_ring: "ring-a")
      {:ok, bob} = CallContext.new(principal: "bob", trust_ring: "ring-b")

      {:ok, pub_req} = Request.new(source: :github, key: {:pr, 1}, cache_scope: :public)

      {:ok, ring_req} =
        Request.new(source: :github, key: {:pr, 1}, cache_scope: {:ring, "ring-a"})

      {:ok, priv_req} = Request.new(source: :github, key: {:pr, 1}, cache_scope: :principal)

      assert DataAccess.cache_key(pub_req, alice) == DataAccess.cache_key(pub_req, bob)
      assert {:ok, {{:ring, "ring-a"}, :github, {:pr, 1}}} = DataAccess.cache_key(ring_req, alice)
      assert {:error, :trust_ring_mismatch} = DataAccess.cache_key(ring_req, bob)

      {:ok, alice_key} = DataAccess.cache_key(priv_req, alice)
      {:ok, bob_key} = DataAccess.cache_key(priv_req, bob)
      assert alice_key != bob_key
    end
  end
end
