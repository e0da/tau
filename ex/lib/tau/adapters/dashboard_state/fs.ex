defmodule Tau.Adapters.DashboardState.Fs do
  @moduledoc """
  Local filesystem adapter for `Tau.Contracts.DashboardState`.

  Polls `<state_dir>/<kind>/<id>.json` (`decision`, `pr`, `bug`), decodes records via
  stdlib `JSON`, and broadcasts `{:dashboard_state_updated, records}` to subscribers
  whenever the snapshot changes.
  """

  use GenServer

  alias Tau.Contracts.DashboardState

  @behaviour DashboardState

  @kinds ~w(decision pr bug)
  @default_poll_ms 500

  @type state :: %{
          state_dir: String.t() | nil,
          poll_interval_ms: pos_integer() | :manual,
          records: %{String.t() => DashboardState.state_record()},
          subscribers: %{pid() => reference()}
        }

  @spec start_link(keyword()) :: GenServer.on_start()
  def start_link(opts \\ []) do
    {gen_opts, init_opts} = Keyword.split(opts, [:name])
    GenServer.start_link(__MODULE__, init_opts, gen_opts)
  end

  @impl DashboardState
  def list(server) do
    GenServer.call(server, :list)
  end

  @impl DashboardState
  def get(server, key) when is_binary(key) do
    GenServer.call(server, {:get, key})
  end

  @impl DashboardState
  def subscribe(server) do
    GenServer.call(server, {:subscribe, self()})
  end

  @doc """
  Triggers an immediate synchronous re-scan of `state_dir` and returns the current records.
  """
  @spec refresh(GenServer.server()) :: [DashboardState.state_record()]
  def refresh(server) do
    GenServer.call(server, :refresh)
  end

  @impl GenServer
  def init(opts) do
    state_dir =
      Keyword.get_lazy(opts, :state_dir, fn -> System.get_env("TAU_DASHBOARD_STATE_DIR") end)

    poll_interval_ms = Keyword.get(opts, :poll_interval_ms, @default_poll_ms)

    state = %{
      state_dir: state_dir,
      poll_interval_ms: poll_interval_ms,
      records: load_records(state_dir),
      subscribers: %{}
    }

    schedule_poll(poll_interval_ms)
    {:ok, state}
  end

  @impl GenServer
  def handle_call(:list, _from, state) do
    {:reply, sorted_records(state.records), state}
  end

  def handle_call({:get, key}, _from, state) do
    {:reply, Map.fetch(state.records, key), state}
  end

  def handle_call({:subscribe, pid}, _from, state) do
    subscribers =
      if Map.has_key?(state.subscribers, pid) do
        state.subscribers
      else
        ref = Process.monitor(pid)
        Map.put(state.subscribers, pid, ref)
      end

    {:reply, :ok, %{state | subscribers: subscribers}}
  end

  def handle_call(:refresh, _from, state) do
    new_state = rescan(state)
    {:reply, sorted_records(new_state.records), new_state}
  end

  @impl GenServer
  def handle_info(:poll, state) do
    new_state = rescan(state)
    schedule_poll(new_state.poll_interval_ms)
    {:noreply, new_state}
  end

  def handle_info({:DOWN, _ref, :process, pid, _reason}, state) do
    {:noreply, %{state | subscribers: Map.delete(state.subscribers, pid)}}
  end

  defp rescan(state) do
    next_records = load_records(state.state_dir)

    if next_records == state.records do
      state
    else
      sorted = sorted_records(next_records)

      Enum.each(Map.keys(state.subscribers), fn pid ->
        send(pid, {:dashboard_state_updated, sorted})
      end)

      %{state | records: next_records}
    end
  end

  defp schedule_poll(:manual), do: :ok

  defp schedule_poll(interval_ms) when is_integer(interval_ms) and interval_ms > 0 do
    Process.send_after(self(), :poll, interval_ms)
    :ok
  end

  defp sorted_records(records_map) do
    records_map
    |> Map.values()
    |> Enum.sort_by(& &1["key"])
  end

  defp load_records(nil), do: %{}

  defp load_records(state_dir) when is_binary(state_dir) do
    @kinds
    |> Enum.flat_map(fn kind ->
      dir = Path.join(state_dir, kind)

      case File.ls(dir) do
        {:ok, files} ->
          files
          |> Enum.filter(&String.ends_with?(&1, ".json"))
          |> Enum.map(&Path.join(dir, &1))

        {:error, _reason} ->
          []
      end
    end)
    |> Enum.reduce(%{}, fn path, acc ->
      case read_record(path) do
        {:ok, %{"key" => key} = record} -> Map.put(acc, key, record)
        :error -> acc
      end
    end)
  end

  defp read_record(path) do
    with {:ok, raw} <- File.read(path),
         {:ok, decoded} <- JSON.decode(raw),
         true <- DashboardState.valid_envelope?(decoded) do
      {:ok, decoded}
    else
      _ -> :error
    end
  end
end
