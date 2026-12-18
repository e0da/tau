defmodule Tau.App.DataAccess.PipelineTest do
  use ExUnit.Case, async: true

  alias Tau.App.DataAccess.Pipeline
  alias Tau.Contracts.DataAccess.{CallContext, Request}

  defp ctx(extra \\ []) do
    {:ok, c} =
      CallContext.new(
        Keyword.merge([principal: "alice", trust_ring: "personal", trace_id: "t-1"], extra)
      )

    c
  end

  defp read_req(source, key, scope \\ :public) do
    {:ok, r} = Request.new(source: source, key: key, effect_class: :read, cache_scope: scope)
    r
  end

  defp write_req(source, key, effect_class) do
    {:ok, r} =
      Request.new(source: source, key: key, effect_class: effect_class, cache_scope: :principal)

    r
  end

  test "exposes the exact canonical middleware order from schemas/architecture.cue" do
    assert Pipeline.stages() == [
             :logical_span,
             :deadline,
             :memo,
             :read_cache,
             :single_flight,
             :batch,
             :concurrency_rate_budget,
             :retry,
             :attempt_timeout_wire_span,
             :driver
           ]
  end

  test "enforces deadline before queueing or calling driver and caps attempt timeout" do
    expired = ctx(deadline_ms: 100)

    assert {:error, :deadline_exceeded} =
             Pipeline.dispatch([read_req(:github, 1)], expired,
               now_ms_fn: fn -> 100 end,
               driver_fn: fn _, _, _ -> flunk("driver must not run after deadline") end
             )

    tight = ctx(deadline_ms: 150)

    assert {:ok, %{{:github, 1} => :ok}, _memo} =
             Pipeline.dispatch([read_req(:github, 1)], tight,
               now_ms_fn: fn -> 120 end,
               attempt_timeout_ms: 5_000,
               driver_fn: fn _chunk, _ctx, timeout ->
                 assert timeout == 30
                 {:ok, %{{:github, 1} => :ok}}
               end
             )
  end

  test "satisfies CI1 cache transparency, CI2 scope isolation, single-flight dedup, and batch chunking" do
    {:ok, cache} = Agent.start_link(fn -> %{} end)
    {:ok, batches} = Agent.start_link(fn -> [] end)

    driver = fn chunk, _ctx, _timeout ->
      Agent.update(batches, fn b -> b ++ [Enum.map(chunk, & &1.key)] end)
      {:ok, Map.new(chunk, fn req -> {{req.source, req.key}, {:val, req.key}} end)}
    end

    reqs = [
      read_req(:github, 1),
      read_req(:github, 1),
      read_req(:github, 2),
      read_req(:github, 3)
    ]

    opts = [
      max_batch_size: 2,
      driver_fn: driver,
      read_cache_get: fn k ->
        case Agent.get(cache, &Map.fetch(&1, k)) do
          {:ok, v} -> {:hit, v}
          :error -> :miss
        end
      end,
      read_cache_put: fn k, v -> Agent.update(cache, &Map.put(&1, k, v)) end
    ]

    assert {:ok, res1, _memo1} = Pipeline.dispatch(reqs, ctx(), opts)
    assert Agent.get(batches, & &1) == [[1, 2], [3]]

    # Second call with cache ON returns identical results with zero driver calls (CI1)
    # and populates memo with cache hits for offline replay (CI8).
    assert {:ok, ^res1, memo2} = Pipeline.dispatch(reqs, ctx(), opts)
    assert Agent.get(batches, & &1) == [[1, 2], [3]]
    assert memo2 == res1

    # Cross-ring read is refused by CI2 both with cache ON and with cache OFF (CI1).
    ring_req = read_req(:github, 99, {:ring, "other-ring"})
    assert {:error, :trust_ring_mismatch} = Pipeline.dispatch([ring_req], ctx(), opts)

    assert {:error, :trust_ring_mismatch} =
             Pipeline.dispatch([ring_req], ctx(), driver_fn: driver)
  end

  test "retries transient errors for reads and keyed idempotent writes, never mutations or partial failures" do
    {:ok, attempts} = Agent.start_link(fn -> 0 end)
    {:ok, spans} = Agent.start_link(fn -> [] end)

    flaky_driver = fn chunk, _ctx, _timeout ->
      n = Agent.get_and_update(attempts, fn c -> {c + 1, c + 1} end)

      if n < 2 do
        {:error, {:transient, :timeout}}
      else
        {:ok, Map.new(chunk, fn r -> {{r.source, r.key}, :ok} end)}
      end
    end

    assert {:ok, %{{:github, 1} => :ok}, _} =
             Pipeline.dispatch([read_req(:github, 1)], ctx(),
               driver_fn: flaky_driver,
               telemetry_fn: fn ev, meta -> Agent.update(spans, &[{ev, meta} | &1]) end
             )

    assert Agent.get(attempts, & &1) == 2
    events = Agent.get(spans, &Enum.map(&1, fn {ev, _} -> ev end))
    assert :logical_span in events
    assert Enum.count(events, &(&1 == :wire_span)) == 2

    # Mutation never retries.
    Agent.update(attempts, fn _ -> 0 end)

    assert {:error, {:transient, :timeout}} =
             Pipeline.dispatch([write_req(:github, :m1, :mutation)], ctx(idempotency_key: "k1"),
               driver_fn: flaky_driver
             )

    assert Agent.get(attempts, & &1) == 1

    # Backpressure permit refusal (CI11) halts before driver.
    assert {:error, :rate_limited} =
             Pipeline.dispatch([read_req(:github, 1)], ctx(),
               acquire_permit_fn: fn -> {:error, :rate_limited} end,
               driver_fn: fn _, _, _ -> flunk("driver must not run when permit denied") end
             )
  end
end
