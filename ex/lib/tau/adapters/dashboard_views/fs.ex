defmodule Tau.Adapters.DashboardViews.Fs do
  @moduledoc """
  Local filesystem adapter for `Tau.Contracts.DashboardViews`.

  Polls `$TAU_DASHBOARD_VIEWS_DIR` for `.json`, `.yaml`, and `.yml` view definitions and
  broadcasts `{:dashboard_views_updated, views}` to subscribers on any change (live hot-reload).
  """

  use GenServer

  alias Tau.Contracts.DashboardViews

  @behaviour DashboardViews

  @default_poll_ms 500
  @extensions ~w(.json .yaml .yml)

  @spec start_link(keyword()) :: GenServer.on_start()
  def start_link(opts \\ []) do
    {gen_opts, init_opts} = Keyword.split(opts, [:name])
    GenServer.start_link(__MODULE__, init_opts, gen_opts)
  end

  @impl DashboardViews
  def list(server), do: GenServer.call(server, :list)

  @impl DashboardViews
  def get(server, view_id) when is_binary(view_id), do: GenServer.call(server, {:get, view_id})

  @impl DashboardViews
  def subscribe(server), do: GenServer.call(server, {:subscribe, self()})

  @spec refresh(GenServer.server()) :: [DashboardViews.view_def()]
  def refresh(server), do: GenServer.call(server, :refresh)

  @impl GenServer
  def init(opts) do
    views_dir =
      Keyword.get_lazy(opts, :views_dir, fn -> System.get_env("TAU_DASHBOARD_VIEWS_DIR") end)

    poll_interval_ms = Keyword.get(opts, :poll_interval_ms, @default_poll_ms)

    state = %{
      views_dir: views_dir,
      poll_interval_ms: poll_interval_ms,
      views: load_views(views_dir),
      subscribers: %{}
    }

    schedule_poll(poll_interval_ms)
    {:ok, state}
  end

  @impl GenServer
  def handle_call(:list, _from, state), do: {:reply, sorted_views(state.views), state}

  def handle_call({:get, view_id}, _from, state),
    do: {:reply, Map.fetch(state.views, view_id), state}

  def handle_call({:subscribe, pid}, _from, state) do
    subscribers =
      if Map.has_key?(state.subscribers, pid) do
        state.subscribers
      else
        Map.put(state.subscribers, pid, Process.monitor(pid))
      end

    {:reply, :ok, %{state | subscribers: subscribers}}
  end

  def handle_call(:refresh, _from, state) do
    next_state = rescan(state)
    {:reply, sorted_views(next_state.views), next_state}
  end

  @impl GenServer
  def handle_info(:poll, state) do
    next_state = rescan(state)
    schedule_poll(next_state.poll_interval_ms)
    {:noreply, next_state}
  end

  def handle_info({:DOWN, _ref, :process, pid, _reason}, state) do
    {:noreply, %{state | subscribers: Map.delete(state.subscribers, pid)}}
  end

  defp rescan(state) do
    next_views = load_views(state.views_dir)

    if next_views == state.views do
      state
    else
      sorted = sorted_views(next_views)

      Enum.each(Map.keys(state.subscribers), fn pid ->
        send(pid, {:dashboard_views_updated, sorted})
      end)

      %{state | views: next_views}
    end
  end

  defp schedule_poll(:manual), do: :ok

  defp schedule_poll(interval_ms) when is_integer(interval_ms) and interval_ms > 0 do
    Process.send_after(self(), :poll, interval_ms)
    :ok
  end

  defp sorted_views(views_map) do
    views_map |> Map.values() |> Enum.sort_by(& &1["id"])
  end

  defp load_views(nil), do: %{}

  defp load_views(views_dir) when is_binary(views_dir) do
    case File.ls(views_dir) do
      {:ok, files} -> load_view_files(views_dir, files)
      {:error, _reason} -> %{}
    end
  end

  defp load_view_files(views_dir, files) do
    files
    |> Enum.filter(fn f -> Path.extname(f) in @extensions end)
    |> Enum.map(&Path.join(views_dir, &1))
    |> Enum.reduce(%{}, &put_valid_view/2)
  end

  defp put_valid_view(path, acc) do
    case read_view(path) do
      {:ok, %{"id" => id} = view} -> Map.put(acc, id, view)
      :error -> acc
    end
  end

  defp read_view(path) do
    decoded =
      case Path.extname(path) do
        ".json" ->
          with {:ok, raw} <- File.read(path), do: JSON.decode(raw)

        ext when ext in [".yaml", ".yml"] ->
          YamlElixir.read_from_file(path)
      end

    case decoded do
      {:ok, map} -> if DashboardViews.valid_view?(map), do: {:ok, map}, else: :error
      _ -> :error
    end
  end
end
