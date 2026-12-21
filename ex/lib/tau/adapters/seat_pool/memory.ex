defmodule Tau.Adapters.SeatPool.Memory do
  @moduledoc """
  In-memory GenServer reference adapter for `Tau.Contracts.SeatPool` (`#667`).

  Serializes all seat mutations through a single OTP process, delegating state
  transitions to `Tau.Domain.CapabilitySeat`. Intended for deterministic unit
  and conformance testing.
  """

  use GenServer

  @behaviour Tau.Contracts.SeatPool

  alias Tau.Domain.CapabilitySeat

  @doc """
  Starts an in-memory seat pool GenServer.

  Options:
  - `:name` — optional registered process name
  - `:specs` — optional list of initial seat specifications (default `[]`)
  - `:now` — optional initial non-negative timestamp for `:specs` (default `0`)
  """
  @spec start_link(keyword()) :: GenServer.on_start()
  def start_link(opts \\ []) do
    {gen_opts, init_opts} = Keyword.split(opts, [:name])
    GenServer.start_link(__MODULE__, init_opts, gen_opts)
  end

  @impl Tau.Contracts.SeatPool
  def register_seat(server, spec), do: register_seat(server, spec, 0)

  @impl Tau.Contracts.SeatPool
  def register_seat(server, spec, now) do
    GenServer.call(server, {:register_seat, spec, now})
  end

  @impl Tau.Contracts.SeatPool
  def get_seat(server, seat_id) do
    GenServer.call(server, {:get_seat, seat_id})
  end

  @impl Tau.Contracts.SeatPool
  def checkout(server, seat_id, ring, lease_owner, now) do
    GenServer.call(server, {:checkout, seat_id, ring, lease_owner, now})
  end

  @impl Tau.Contracts.SeatPool
  def release(server, seat_id, ring, lease_owner) do
    release(server, seat_id, ring, lease_owner, System.os_time(:second))
  end

  @impl Tau.Contracts.SeatPool
  def release(server, seat_id, ring, lease_owner, now) do
    GenServer.call(server, {:release, seat_id, ring, lease_owner, now})
  end

  @impl Tau.Contracts.SeatPool
  def mark_auth_expired(server, seat_id, ring, now) do
    mark_auth_expired(server, seat_id, ring, now, "session_expired")
  end

  @impl Tau.Contracts.SeatPool
  def mark_auth_expired(server, seat_id, ring, now, reason) do
    GenServer.call(server, {:mark_auth_expired, seat_id, ring, now, reason})
  end

  @impl Tau.Contracts.SeatPool
  def escalate_human_vnc(server, seat_id, ring, intent_id, now) do
    GenServer.call(server, {:escalate_human_vnc, seat_id, ring, intent_id, now})
  end

  @impl Tau.Contracts.SeatPool
  def complete_human_reauth(server, seat_id, ring, now) do
    GenServer.call(server, {:complete_human_reauth, seat_id, ring, now})
  end

  @impl GenServer
  def init(opts) do
    specs = Keyword.get(opts, :specs, [])
    now = Keyword.get(opts, :now, 0)

    case CapabilitySeat.from_specs(specs, now) do
      {:ok, pool} -> {:ok, pool}
      {:error, reason} -> {:stop, reason}
    end
  end

  @impl GenServer
  def handle_call({:register_seat, spec, now}, _from, pool) do
    case CapabilitySeat.register_seat(pool, spec, now) do
      {:ok, next_pool, seat} -> {:reply, {:ok, seat}, next_pool}
      {:error, reason} -> {:reply, {:error, reason}, pool}
    end
  end

  def handle_call({:get_seat, seat_id}, _from, pool) do
    {:reply, CapabilitySeat.get_seat(pool, seat_id), pool}
  end

  def handle_call({:checkout, seat_id, ring, lease_owner, now}, _from, pool) do
    case CapabilitySeat.checkout(pool, seat_id, ring, lease_owner, now) do
      {:ok, next_pool, seat} -> {:reply, {:ok, seat}, next_pool}
      {:error, reason} -> {:reply, {:error, reason}, pool}
    end
  end

  def handle_call({:release, seat_id, ring, lease_owner, now}, _from, pool) do
    case CapabilitySeat.release(pool, seat_id, ring, lease_owner, now) do
      {:ok, next_pool, seat} -> {:reply, {:ok, seat}, next_pool}
      {:error, reason} -> {:reply, {:error, reason}, pool}
    end
  end

  def handle_call({:mark_auth_expired, seat_id, ring, now, reason}, _from, pool) do
    case CapabilitySeat.mark_auth_expired(pool, seat_id, ring, now, reason) do
      {:ok, next_pool, seat} -> {:reply, {:ok, seat}, next_pool}
      {:error, err} -> {:reply, {:error, err}, pool}
    end
  end

  def handle_call({:escalate_human_vnc, seat_id, ring, intent_id, now}, _from, pool) do
    case CapabilitySeat.escalate_human_vnc(pool, seat_id, ring, intent_id, now) do
      {:ok, next_pool, _seat, ticket} -> {:reply, {:ok, ticket}, next_pool}
      {:error, reason} -> {:reply, {:error, reason}, pool}
    end
  end

  def handle_call({:complete_human_reauth, seat_id, ring, now}, _from, pool) do
    case CapabilitySeat.complete_human_reauth(pool, seat_id, ring, now) do
      {:ok, next_pool, _seat, resumed} -> {:reply, {:ok, resumed}, next_pool}
      {:error, reason} -> {:reply, {:error, reason}, pool}
    end
  end
end
