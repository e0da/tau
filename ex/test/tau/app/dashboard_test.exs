defmodule Tau.App.DashboardTest do
  use ExUnit.Case, async: true

  alias Tau.Adapters.Dashboard.LedgerJsonl
  alias Tau.App.Dashboard
  alias Tau.Contracts.Dashboard.{Card, DeckState, PolicyConfig, PolicyRule}
  alias Tau.Contracts.DataAccess.{CallContext, Request}

  @ts "2026-12-18T20:00:00Z"

  test "resolve_entities/3 delegates to DataAccess.Pipeline with memoization" do
    ctx = %CallContext{principal: "user-1", trust_ring: "default", trace_id: "t-1"}
    req = %Request{source: :forge, key: "pr-1", cache_scope: :public, effect_class: :read}
    calls = :counters.new(1, [])

    driver = fn reqs, _ctx, _timeout_ms ->
      :counters.add(calls, 1, 1)
      {:ok, Map.new(reqs, fn r -> {{r.source, r.key}, %{id: r.key, title: "PR 1"}} end)}
    end

    assert {:ok, res1, memo1} = Dashboard.resolve_entities([req], ctx, driver_fn: driver)
    assert res1[{:forge, "pr-1"}].title == "PR 1"
    assert :counters.get(calls, 1) == 1

    assert {:ok, res2, _memo2} =
             Dashboard.resolve_entities([req], ctx, driver_fn: driver, memo: memo1)

    assert res2[{:forge, "pr-1"}].title == "PR 1"
    assert :counters.get(calls, 1) == 1
  end

  test "admit_card/4 and answer_card/6 atomically append to JSONL ledger" do
    tmp =
      Path.join(
        System.tmp_dir!(),
        "tau_dashboard_app_#{System.unique_integer([:positive])}.jsonl"
      )

    on_exit(fn -> File.rm(tmp) end)

    policy = %PolicyConfig{
      forbidden_kinds: ["blocked"],
      policy_rules: [%PolicyRule{id: "r1", kind: "auto", action: :settle, reason: "auto"}]
    }

    state = %DeckState{policy: policy}

    card = %Card{
      id: "c1",
      kind: "review",
      concern: "review",
      title: "PR 1",
      url: "https://example.test/1"
    }

    assert :ok == Dashboard.validate_deck([card])
    assert {:ok, state} = Dashboard.admit_card(state, card, @ts, {LedgerJsonl, tmp})

    auto_card = %Card{
      id: "c2",
      kind: "auto",
      concern: "ops",
      title: "Auto",
      url: "https://example.test/2"
    }

    assert {:settled, state} = Dashboard.admit_card(state, auto_card, @ts, {LedgerJsonl, tmp})

    refused_card = %Card{
      id: "c3",
      kind: "blocked",
      concern: "ops",
      title: "No",
      url: "https://example.test/3"
    }

    assert {:refused, state} = Dashboard.admit_card(state, refused_card, @ts, {LedgerJsonl, tmp})

    assert {:ok, state} =
             Dashboard.answer_card(state, "c1", "y", @ts, {LedgerJsonl, tmp}, intent: "draft-yes")

    assert state.my_order == []
    assert state.recommended == []

    assert {:ok, events} = LedgerJsonl.read_all(tmp)

    assert Enum.map(events, & &1.type) == [
             "card.sent",
             "policy.settled",
             "card.refused",
             "card.answered"
           ]
  end
end
