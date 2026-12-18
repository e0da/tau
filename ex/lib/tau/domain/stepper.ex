defmodule Tau.Domain.Stepper do
  @moduledoc """
  Pure Sans-IO `Done | Blocked` round-based stepper (Haxl-style).

  Enforces:
  - CI3 (Writes-Own-Round): a `Blocked` round is either a non-empty list of `:read`
    requests OR a single write (`:idempotent_write` / `:mutation`).
  - CI1 / CI8 (Always-on per-run Memo & Replay): `:read` results are memoized per run
    and returned alongside the final value for deterministic offline replay; writes
    never memoize and invalidate memoized entries for their target source.
  """

  alias Tau.Contracts.DataAccess.{Blocked, Done, Request}

  @type memo :: %{{atom(), term()} => term()}
  @type step_fn :: (term(), term() -> Done.t() | Blocked.t())
  @type dispatch_fn :: ([Request.t()] ->
                          {:ok, %{required({atom(), term()}) => term()}} | {:error, term()})

  @spec run(term(), step_fn(), dispatch_fn(), keyword()) ::
          {:ok, term(), memo()} | {:error, term()}
  def run(initial_state, step_fn, dispatch_fn, opts \\ [])
      when is_function(step_fn, 2) and is_function(dispatch_fn, 1) do
    memo = Keyword.get(opts, :memo, %{})
    loop(initial_state, nil, step_fn, dispatch_fn, memo)
  end

  defp loop(state, last_response, step_fn, dispatch_fn, memo) do
    case step_fn.(state, last_response) do
      %Done{value: value} ->
        {:ok, value, memo}

      %Blocked{requests: requests, next: next_state} ->
        with {:ok, kind} <- classify_round(requests),
             {:ok, response, next_memo} <- execute_round(kind, requests, dispatch_fn, memo) do
          loop(next_state, response, step_fn, dispatch_fn, next_memo)
        end
    end
  end

  defp classify_round([]), do: {:error, :empty_round}

  defp classify_round([%Request{effect_class: ec}]) when ec in [:idempotent_write, :mutation] do
    {:ok, :write}
  end

  defp classify_round(requests) when is_list(requests) do
    if Enum.all?(requests, &match?(%Request{effect_class: :read}, &1)) do
      {:ok, :read_batch}
    else
      {:error, :writes_must_own_round}
    end
  end

  defp execute_round(:read_batch, requests, dispatch_fn, memo) do
    missing =
      requests
      |> Enum.reject(&Map.has_key?(memo, {&1.source, &1.key}))
      |> Enum.uniq_by(&{&1.source, &1.key})

    with {:ok, fetched} <- fetch_missing(missing, dispatch_fn) do
      next_memo = Map.merge(memo, fetched)

      response =
        Map.new(requests, fn req ->
          {{req.source, req.key}, Map.fetch!(next_memo, {req.source, req.key})}
        end)

      {:ok, response, next_memo}
    end
  end

  defp execute_round(:write, [%Request{source: source, key: key} = req], dispatch_fn, memo) do
    with {:ok, result_map} <- dispatch_fn.([req]) do
      next_memo = Map.reject(memo, fn {{memo_source, _}, _} -> memo_source == source end)
      {:ok, Map.fetch!(result_map, {source, key}), next_memo}
    end
  end

  defp fetch_missing([], _dispatch_fn), do: {:ok, %{}}
  defp fetch_missing(missing, dispatch_fn), do: dispatch_fn.(missing)
end
