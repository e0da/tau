defmodule Tau.Domain.StepperTest do
  use ExUnit.Case, async: true

  alias Tau.Contracts.DataAccess.{Blocked, Done, Request}
  alias Tau.Domain.Stepper

  defp read_req(source, key) do
    {:ok, req} = Request.new(source: source, key: key, effect_class: :read, cache_scope: :public)
    req
  end

  defp write_req(source, key, effect_class) do
    {:ok, req} =
      Request.new(source: source, key: key, effect_class: effect_class, cache_scope: :principal)

    req
  end

  test "runs multi-round live branching, batches reads per round, and memoizes duplicates" do
    step_fn = fn
      {:start, repo}, nil ->
        %Blocked{requests: [read_req(:github, {:open_prs, repo})], next: {:have_open_prs, repo}}

      {:have_open_prs, repo}, resp ->
        prs = Map.fetch!(resp, {:github, {:open_prs, repo}})
        reqs = Enum.map(prs, fn num -> read_req(:github, {:pr, repo, num}) end)

        %Blocked{
          requests: reqs ++ [read_req(:github, {:open_prs, repo})],
          next: {:have_details, repo, prs}
        }

      {:have_details, repo, prs}, resp ->
        titles = Enum.map(prs, fn num -> Map.fetch!(resp, {:github, {:pr, repo, num}}) end)
        %Done{value: titles}
    end

    {:ok, agent} = Agent.start_link(fn -> [] end)

    dispatch_fn = fn reqs ->
      Agent.update(agent, fn rounds -> rounds ++ [Enum.map(reqs, & &1.key)] end)

      results =
        Map.new(reqs, fn
          %Request{source: :github, key: {:open_prs, "e0da/tau"} = k} ->
            {{:github, k}, [10, 20]}

          %Request{source: :github, key: {:pr, "e0da/tau", n} = k} ->
            {{:github, k}, "PR ##{n}"}
        end)

      {:ok, results}
    end

    assert {:ok, ["PR #10", "PR #20"], memo} =
             Stepper.run({:start, "e0da/tau"}, step_fn, dispatch_fn)

    # Round 1 fetched open_prs; Round 2 batched both PRs and did NOT re-fetch open_prs (memo hit).
    assert Agent.get(agent, & &1) == [
             [{:open_prs, "e0da/tau"}],
             [{:pr, "e0da/tau", 10}, {:pr, "e0da/tau", 20}]
           ]

    # Persisted-memo offline replay (CI8): zero driver calls!
    replay_dispatch = fn _reqs -> flunk("replay should not dispatch") end

    assert {:ok, ["PR #10", "PR #20"], ^memo} =
             Stepper.run({:start, "e0da/tau"}, step_fn, replay_dispatch, memo: memo)
  end

  test "enforces CI3: writes must own their round and invalidate source memo" do
    mixed_step = fn :start, nil ->
      %Blocked{
        requests: [read_req(:github, :a), write_req(:github, :b, :mutation)],
        next: :done
      }
    end

    assert {:error, :writes_must_own_round} =
             Stepper.run(:start, mixed_step, fn _ -> {:ok, %{}} end)

    empty_step = fn :start, nil -> %Blocked{requests: [], next: :done} end
    assert {:error, :empty_round} = Stepper.run(:start, empty_step, fn _ -> {:ok, %{}} end)

    write_then_read = fn
      :read1, nil ->
        %Blocked{requests: [read_req(:github, :pr1)], next: :mutate}

      :mutate, _ ->
        %Blocked{requests: [write_req(:github, :merge_pr1, :idempotent_write)], next: :read2}

      :read2, _ ->
        %Blocked{requests: [read_req(:github, :pr1)], next: :finish}

      :finish, resp ->
        %Done{value: Map.fetch!(resp, {:github, :pr1})}
    end

    {:ok, counter} = Agent.start_link(fn -> 0 end)

    dispatch = fn
      [%Request{effect_class: :read, key: :pr1}] ->
        n = Agent.get_and_update(counter, fn c -> {c + 1, c + 1} end)
        {:ok, %{{:github, :pr1} => "v#{n}"}}

      [%Request{effect_class: :idempotent_write, key: :merge_pr1}] ->
        {:ok, %{{:github, :merge_pr1} => :merged}}
    end

    assert {:ok, "v2", _memo} = Stepper.run(:read1, write_then_read, dispatch)
  end
end
