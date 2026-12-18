defmodule Tau.App.DataAccess.Pipeline do
  @moduledoc """
  Fixed-order Composable Async Data Access middleware pipeline (CI6, CI10).

  Stages execute in the exact canonical order locked in `schemas/architecture.cue`:
  1. `logical_span`
  2. `deadline`
  3. `memo`
  4. `read_cache`
  5. `single_flight`
  6. `batch`
  7. `concurrency_rate_budget`
  8. `retry` (ONLY here, directly above `attempt_timeout_wire_span` -> `driver`)
  9. `attempt_timeout_wire_span`
  10. `driver`
  """

  alias Tau.Contracts.DataAccess
  alias Tau.Contracts.DataAccess.{CallContext, Request}

  @stages [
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

  @max_retry_cap 3

  @spec stages() :: [atom()]
  def stages, do: @stages

  @doc """
  Dispatches a round of requests through the fixed canonical middleware stack.
  Returns `{:ok, results_map, updated_memo}` or `{:error, reason}`.
  """
  @spec dispatch([Request.t()], CallContext.t(), keyword()) ::
          {:ok, %{{atom(), term()} => term()}, %{{atom(), term()} => term()}} | {:error, term()}
  def dispatch(requests, %CallContext{} = ctx, opts) when is_list(requests) and is_list(opts) do
    emit_telemetry = Keyword.get(opts, :telemetry_fn, fn _event, _meta -> :ok end)
    now_ms_fn = Keyword.get(opts, :now_ms_fn, fn -> System.monotonic_time(:millisecond) end)
    start_ms = now_ms_fn.()

    result = run_from_deadline(requests, ctx, opts, now_ms_fn, emit_telemetry)

    emit_telemetry.(:logical_span, %{
      trace_id: ctx.trace_id,
      request_count: length(requests),
      duration_ms: max(0, now_ms_fn.() - start_ms),
      status: if(match?({:ok, _, _}, result), do: :ok, else: :error)
    })

    result
  end

  defp run_from_deadline(requests, %CallContext{} = ctx, opts, now_ms_fn, emit_telemetry) do
    memo = Keyword.get(opts, :memo, %{})
    max_batch_size = Keyword.get(opts, :max_batch_size, 50)

    with :ok <- check_deadline(ctx, now_ms_fn),
         :ok <- validate_scopes(requests, ctx),
         {memo_hits, after_memo} = split_memo(requests, memo),
         {:ok, cache_hits, after_cache} <- split_read_cache(after_memo, ctx, opts),
         chunks = after_cache |> single_flight_dedup() |> batch_requests(max_batch_size),
         {:ok, fetched} <- dispatch_chunks(chunks, ctx, opts, now_ms_fn, emit_telemetry) do
      store_read_cache(after_cache, fetched, ctx, opts)
      next_memo = memo |> Map.merge(cache_hits) |> update_memo(after_cache, fetched)
      all_results = memo_hits |> Map.merge(cache_hits) |> Map.merge(fetched)
      {:ok, build_response(requests, all_results), next_memo}
    end
  end

  defp validate_scopes(requests, ctx) do
    Enum.reduce_while(requests, :ok, fn req, :ok ->
      case DataAccess.cache_key(req, ctx) do
        {:ok, _} -> {:cont, :ok}
        {:error, reason} -> {:halt, {:error, reason}}
      end
    end)
  end

  defp build_response(requests, all_results) do
    Map.new(requests, fn req ->
      k = {req.source, req.key}
      {k, Map.fetch!(all_results, k)}
    end)
  end

  defp check_deadline(%CallContext{deadline_ms: nil}, _now_ms_fn), do: :ok

  defp check_deadline(%CallContext{deadline_ms: deadline_ms}, now_ms_fn) do
    if now_ms_fn.() < deadline_ms, do: :ok, else: {:error, :deadline_exceeded}
  end

  defp split_memo(requests, memo) do
    {hits, misses} =
      Enum.reduce(requests, {%{}, []}, fn req, {h, m} ->
        split_memo_req(req, memo, h, m)
      end)

    {hits, Enum.reverse(misses)}
  end

  defp split_memo_req(req, memo, hits, misses) do
    k = {req.source, req.key}

    if DataAccess.memoizable?(req.effect_class) and Map.has_key?(memo, k) do
      {Map.put(hits, k, Map.fetch!(memo, k)), misses}
    else
      {hits, [req | misses]}
    end
  end

  defp split_read_cache(requests, ctx, opts) do
    case Keyword.get(opts, :read_cache_get) do
      nil -> {:ok, %{}, requests}
      get_fn when is_function(get_fn, 1) -> lookup_read_cache(requests, ctx, get_fn)
    end
  end

  defp lookup_read_cache(requests, ctx, get_fn) do
    requests
    |> Enum.reduce_while({:ok, %{}, []}, fn req, {:ok, hits, misses} ->
      resolve_cache_entry(req, ctx, get_fn, hits, misses)
    end)
    |> finalize_cache_lookup()
  end

  defp finalize_cache_lookup({:ok, hits, misses}), do: {:ok, hits, Enum.reverse(misses)}
  defp finalize_cache_lookup({:error, _} = err), do: err

  defp resolve_cache_entry(req, ctx, get_fn, hits, misses) do
    if DataAccess.cacheable?(req.effect_class) do
      lookup_cacheable_entry(req, ctx, get_fn, hits, misses)
    else
      {:cont, {:ok, hits, [req | misses]}}
    end
  end

  defp lookup_cacheable_entry(req, ctx, get_fn, hits, misses) do
    case DataAccess.cache_key(req, ctx) do
      {:ok, ckey} -> apply_cache_lookup(req, get_fn.(ckey), hits, misses)
      {:error, reason} -> {:halt, {:error, reason}}
    end
  end

  defp apply_cache_lookup(req, {:hit, value}, hits, misses),
    do: {:cont, {:ok, Map.put(hits, {req.source, req.key}, value), misses}}

  defp apply_cache_lookup(req, :miss, hits, misses),
    do: {:cont, {:ok, hits, [req | misses]}}

  defp store_read_cache(requests, fetched, ctx, opts) do
    case Keyword.get(opts, :read_cache_put) do
      nil ->
        :ok

      put_fn when is_function(put_fn, 2) ->
        Enum.each(requests, &put_cache_entry(&1, fetched, ctx, put_fn))
    end
  end

  defp put_cache_entry(req, fetched, ctx, put_fn) do
    if DataAccess.cacheable?(req.effect_class) do
      with {:ok, ckey} <- DataAccess.cache_key(req, ctx),
           {:ok, val} <- Map.fetch(fetched, {req.source, req.key}) do
        put_fn.(ckey, val)
      end
    end
  end

  defp single_flight_dedup(requests) do
    {reads, writes} = Enum.split_with(requests, &(&1.effect_class == :read))
    Enum.uniq_by(reads, &{&1.source, &1.key}) ++ writes
  end

  defp batch_requests(requests, max_batch_size)
       when is_integer(max_batch_size) and max_batch_size > 0 do
    {reads, writes} = Enum.split_with(requests, &(&1.effect_class == :read))

    read_chunks =
      reads
      |> Enum.group_by(& &1.source)
      |> Enum.sort_by(fn {source, _} -> source end)
      |> Enum.flat_map(fn {_source, group} -> Enum.chunk_every(group, max_batch_size) end)

    write_chunks = Enum.map(writes, &[&1])
    read_chunks ++ write_chunks
  end

  defp dispatch_chunks(chunks, ctx, opts, now_ms_fn, emit_telemetry) do
    retry_cfg = %{
      driver_fn: Keyword.fetch!(opts, :driver_fn),
      acquire_permit: Keyword.get(opts, :acquire_permit_fn, fn -> :ok end),
      max_attempts: min(Keyword.get(opts, :max_attempts, @max_retry_cap), @max_retry_cap),
      base_timeout_ms: Keyword.get(opts, :attempt_timeout_ms, 5_000),
      now_ms_fn: now_ms_fn,
      emit_telemetry: emit_telemetry
    }

    Enum.reduce_while(chunks, {:ok, %{}}, fn chunk, {:ok, acc} ->
      dispatch_one_chunk(chunk, ctx, retry_cfg, acc)
    end)
  end

  defp dispatch_one_chunk(chunk, ctx, cfg, acc) do
    with :ok <- cfg.acquire_permit.(),
         {:ok, chunk_result} <- dispatch_with_retry(chunk, ctx, cfg, 1) do
      {:cont, {:ok, Map.merge(acc, chunk_result)}}
    else
      {:error, reason} -> {:halt, {:error, reason}}
    end
  end

  defp dispatch_with_retry(chunk, ctx, cfg, attempt) do
    with :ok <- check_deadline(ctx, cfg.now_ms_fn) do
      eff_timeout = effective_timeout(ctx, cfg.now_ms_fn, cfg.base_timeout_ms)
      start_ms = cfg.now_ms_fn.()
      result = cfg.driver_fn.(chunk, ctx, eff_timeout)

      cfg.emit_telemetry.(:wire_span, %{
        trace_id: ctx.trace_id,
        attempt: attempt,
        batch_size: length(chunk),
        timeout_ms: eff_timeout,
        duration_ms: max(0, cfg.now_ms_fn.() - start_ms),
        status: if(match?({:ok, _}, result), do: :ok, else: :error)
      })

      handle_attempt_result(result, chunk, ctx, cfg, attempt)
    end
  end

  defp handle_attempt_result({:ok, map}, _chunk, _ctx, _cfg, _attempt), do: {:ok, map}

  defp handle_attempt_result({:error, {:transient, _}} = err, chunk, ctx, cfg, attempt) do
    if attempt < cfg.max_attempts and chunk_retryable?(chunk, ctx) do
      dispatch_with_retry(chunk, ctx, cfg, attempt + 1)
    else
      err
    end
  end

  defp handle_attempt_result({:error, _} = err, _chunk, _ctx, _cfg, _attempt), do: err

  defp effective_timeout(%CallContext{deadline_ms: nil}, _now_ms_fn, base_timeout_ms),
    do: base_timeout_ms

  defp effective_timeout(%CallContext{deadline_ms: deadline_ms}, now_ms_fn, base_timeout_ms) do
    min(base_timeout_ms, max(1, deadline_ms - now_ms_fn.()))
  end

  defp chunk_retryable?(chunk, ctx) do
    Enum.all?(chunk, fn req -> DataAccess.retryable?(req.effect_class, ctx) end)
  end

  defp update_memo(memo, requests, fetched) do
    Enum.reduce(requests, memo, &update_memo_entry(&1, &2, fetched))
  end

  defp update_memo_entry(req, acc, fetched) do
    if DataAccess.memoizable?(req.effect_class) do
      Map.put(acc, {req.source, req.key}, Map.fetch!(fetched, {req.source, req.key}))
    else
      invalidate_source_memo(acc, req.source)
    end
  end

  defp invalidate_source_memo(memo, source) do
    Map.reject(memo, fn {{src, _}, _} -> src == source end)
  end
end
