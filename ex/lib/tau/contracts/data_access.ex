defmodule Tau.Contracts.DataAccess do
  @moduledoc """
  Pure Sans-IO contracts for Composable Async Data Access:
  `CallContext`, `cache_scope`, `effect_class`, `Request`, and `Done | Blocked` step results.
  """

  @type cache_scope :: :public | {:ring, String.t()} | :principal
  @type effect_class :: :read | :idempotent_write | :mutation

  defmodule CallContext do
    @moduledoc """
    Explicit edge-verified caller identity, trust ring, and deadline context.
    Never carried in telemetry baggage (CI2).
    """

    @enforce_keys [:principal, :trust_ring]
    defstruct [:principal, :trust_ring, :deadline_ms, :trace_id, :idempotency_key]

    @type t :: %__MODULE__{
            principal: String.t(),
            trust_ring: String.t(),
            deadline_ms: integer() | nil,
            trace_id: String.t() | nil,
            idempotency_key: String.t() | nil
          }

    @spec new(map() | keyword()) :: {:ok, t()} | {:error, atom()}
    def new(attrs) when is_list(attrs), do: attrs |> Map.new() |> new()

    def new(%{} = attrs) do
      principal = Map.get(attrs, :principal)
      trust_ring = Map.get(attrs, :trust_ring)
      deadline_ms = Map.get(attrs, :deadline_ms)
      trace_id = Map.get(attrs, :trace_id)
      idempotency_key = Map.get(attrs, :idempotency_key)

      with :ok <- validate_non_empty(principal, :invalid_principal),
           :ok <- validate_non_empty(trust_ring, :invalid_trust_ring),
           :ok <- validate_optional_int(deadline_ms, :invalid_deadline_ms),
           :ok <- validate_optional_non_empty(trace_id, :invalid_trace_id),
           :ok <- validate_optional_non_empty(idempotency_key, :invalid_idempotency_key) do
        {:ok,
         %__MODULE__{
           principal: principal,
           trust_ring: trust_ring,
           deadline_ms: deadline_ms,
           trace_id: trace_id,
           idempotency_key: idempotency_key
         }}
      end
    end

    defp validate_non_empty(val, _err) when is_binary(val) and byte_size(val) > 0, do: :ok
    defp validate_non_empty(_val, err), do: {:error, err}

    defp validate_optional_non_empty(nil, _err), do: :ok
    defp validate_optional_non_empty(val, err), do: validate_non_empty(val, err)

    defp validate_optional_int(nil, _err), do: :ok
    defp validate_optional_int(val, _err) when is_integer(val), do: :ok
    defp validate_optional_int(_val, err), do: {:error, err}
  end

  defmodule Request do
    @moduledoc """
    A single typed data-access request targeting a named source.
    """

    alias Tau.Contracts.DataAccess

    @enforce_keys [:source, :key, :effect_class, :cache_scope]
    defstruct [:source, :key, :effect_class, :cache_scope, :payload]

    @type t :: %__MODULE__{
            source: atom(),
            key: term(),
            effect_class: DataAccess.effect_class(),
            cache_scope: DataAccess.cache_scope(),
            payload: term()
          }

    @spec new(map() | keyword()) :: {:ok, t()} | {:error, atom()}
    def new(attrs) when is_list(attrs), do: attrs |> Map.new() |> new()

    def new(%{} = attrs) do
      source = Map.get(attrs, :source)
      key = Map.get(attrs, :key)
      effect_class = Map.get(attrs, :effect_class, :read)
      cache_scope = Map.get(attrs, :cache_scope, :principal)
      payload = Map.get(attrs, :payload)

      with :ok <- validate_source(source),
           :ok <- validate_key(key),
           :ok <- validate_effect_class(effect_class),
           :ok <- validate_cache_scope(cache_scope) do
        {:ok,
         %__MODULE__{
           source: source,
           key: key,
           effect_class: effect_class,
           cache_scope: cache_scope,
           payload: payload
         }}
      end
    end

    defp validate_source(source) when is_atom(source) and not is_nil(source), do: :ok
    defp validate_source(_), do: {:error, :invalid_source}

    defp validate_key(nil), do: {:error, :invalid_key}
    defp validate_key(_), do: :ok

    defp validate_effect_class(ec) do
      if DataAccess.valid_effect_class?(ec),
        do: :ok,
        else: {:error, :invalid_effect_class}
    end

    defp validate_cache_scope(scope) do
      if DataAccess.valid_cache_scope?(scope),
        do: :ok,
        else: {:error, :invalid_cache_scope}
    end
  end

  defmodule Done do
    @moduledoc "Terminal stepper result carrying the final computed value."
    @enforce_keys [:value]
    defstruct [:value]

    @type t :: %__MODULE__{value: term()}
  end

  defmodule Blocked do
    @moduledoc "Suspended stepper result declaring one round of requests and the next state."
    @enforce_keys [:requests, :next]
    defstruct [:requests, :next]

    @type t :: %__MODULE__{requests: [Request.t()], next: term()}
  end

  @spec valid_effect_class?(term()) :: boolean()
  def valid_effect_class?(ec) when ec in [:read, :idempotent_write, :mutation], do: true
  def valid_effect_class?(_), do: false

  @spec valid_cache_scope?(term()) :: boolean()
  def valid_cache_scope?(:public), do: true
  def valid_cache_scope?(:principal), do: true
  def valid_cache_scope?({:ring, name}) when is_binary(name) and byte_size(name) > 0, do: true
  def valid_cache_scope?(_), do: false

  @spec memoizable?(effect_class()) :: boolean()
  def memoizable?(:read), do: true
  def memoizable?(_), do: false

  @spec cacheable?(effect_class()) :: boolean()
  def cacheable?(:read), do: true
  def cacheable?(_), do: false

  @spec retryable?(effect_class(), CallContext.t()) :: boolean()
  def retryable?(:read, %CallContext{}), do: true

  def retryable?(:idempotent_write, %CallContext{idempotency_key: key})
      when is_binary(key) and byte_size(key) > 0,
      do: true

  def retryable?(_effect_class, %CallContext{}), do: false

  @doc """
  Derives a deterministic, scope-isolated cache key (CI2).
  Refuses cross-ring reads when the caller's `trust_ring` does not match `{:ring, name}`.
  """
  @spec cache_key(Request.t(), CallContext.t()) :: {:ok, tuple()} | {:error, :trust_ring_mismatch}
  def cache_key(%Request{source: source, key: key, cache_scope: :public}, %CallContext{}) do
    {:ok, {:public, source, key}}
  end

  def cache_key(
        %Request{source: source, key: key, cache_scope: {:ring, ring}},
        %CallContext{trust_ring: ring}
      ) do
    {:ok, {{:ring, ring}, source, key}}
  end

  def cache_key(%Request{cache_scope: {:ring, _ring}}, %CallContext{}) do
    {:error, :trust_ring_mismatch}
  end

  def cache_key(
        %Request{source: source, key: key, cache_scope: :principal},
        %CallContext{principal: principal}
      ) do
    {:ok, {{:principal, principal}, source, key}}
  end
end
