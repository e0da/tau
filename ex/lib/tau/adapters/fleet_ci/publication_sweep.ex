defmodule Tau.Adapters.FleetCi.PublicationSweep do
  @moduledoc "Supervised, paged replay of durable Fleet CI publish intents."

  use GenServer
  require Logger

  @spec start_link(keyword()) :: GenServer.on_start()
  def start_link(opts), do: GenServer.start_link(__MODULE__, opts)

  @impl true
  def init(opts) do
    state = %{
      read_page: Keyword.fetch!(opts, :read_page),
      interval_ms: Keyword.fetch!(opts, :interval_ms),
      cursor: nil
    }

    schedule(state.interval_ms)
    {:ok, state}
  end

  @impl true
  def handle_info(:sweep, state) do
    next = next_cursor(state.read_page.(state.cursor))
    schedule(state.interval_ms)
    {:noreply, %{state | cursor: next}}
  end

  defp next_cursor({:ok, %{next_after: cursor, results: results}}) do
    unresolved = Enum.count(results, &match?({_id, {:error, _reason}}, &1))

    if unresolved > 0 do
      Logger.debug("Fleet CI publication page left #{unresolved} intents unresolved")
    end

    cursor
  end

  defp next_cursor({:error, _reason}) do
    Logger.warning("Fleet CI publication page read failed; restarting sweep")
    nil
  end

  defp schedule(interval_ms), do: Process.send_after(self(), :sweep, interval_ms)
end
