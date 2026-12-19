defmodule Tau.Composition.Dashboard do
  @moduledoc """
  Composition root and live OTP state holder for the Live Dashboard and Attention Deck (#543).
  Wires `Tau.Adapters.Dashboard.*` into `Tau.App.Dashboard` and `Tau.Domain.Dashboard`,
  and broadcasts state updates over `Phoenix.PubSub`.
  """

  use GenServer

  alias Tau.Adapters.Dashboard.{LedgerJsonl, ViewFs}
  alias Tau.Adapters.DashboardConfig
  alias Tau.App.Dashboard, as: App
  alias Tau.Contracts.Dashboard.{Card, ViewDef}
  alias Tau.Domain.Dashboard, as: Domain

  @topic "dashboard:updates"

  def topic, do: @topic

  def start_link(opts) do
    name = Keyword.get(opts, :name, __MODULE__)
    GenServer.start_link(__MODULE__, opts, name: name)
  end

  def get_state(server \\ __MODULE__), do: GenServer.call(server, :get_state)
  def toggle_channel(server \\ __MODULE__), do: GenServer.call(server, :toggle_channel)
  def swipe_left(server \\ __MODULE__), do: GenServer.call(server, :swipe_left)

  def admit_card(
        server \\ __MODULE__,
        %Card{} = card,
        ts \\ DateTime.utc_now() |> DateTime.to_iso8601()
      ) do
    GenServer.call(server, {:admit_card, card, ts})
  end

  def answer_card(server \\ __MODULE__, card_id, answer, opts \\ []) do
    ts = Keyword.get(opts, :ts, DateTime.utc_now() |> DateTime.to_iso8601())
    GenServer.call(server, {:answer_card, card_id, answer, ts, opts})
  end

  def remove_closed_subject(server \\ __MODULE__, card_id) do
    GenServer.call(server, {:remove_closed_subject, card_id})
  end

  def validate_deck(cards, opts \\ %{}), do: App.validate_deck(cards, opts)

  def reload_view(server \\ __MODULE__, %ViewDef{} = view) do
    GenServer.call(server, {:reload_view, view})
  end

  def load_views(dir), do: ViewFs.load_views(dir)

  def load_config(path \\ "config/dashboard/default.cue", opts \\ []) do
    App.load_config(DashboardConfig, path, opts)
  end

  @impl true
  def init(opts) do
    ledger_path = Keyword.fetch!(opts, :ledger_path)
    pubsub = Keyword.get(opts, :pubsub)

    case resolve_initial_state(opts) do
      {:ok, state} -> {:ok, %{deck: state, ledger_path: ledger_path, pubsub: pubsub}}
      {:error, reason} -> {:stop, reason}
    end
  end

  defp resolve_initial_state(opts) do
    case Keyword.fetch(opts, :initial_state) do
      {:ok, initial} ->
        {:ok, initial}

      :error ->
        config_path = Keyword.get(opts, :config_path, "config/dashboard/default.cue")

        case load_config(config_path, opts) do
          {:ok, config} -> {:ok, App.deck_state_from_config(config)}
          {:error, reason} -> {:error, reason}
        end
    end
  end

  @impl true
  def handle_call(:get_state, _from, s), do: {:reply, s.deck, s}

  @impl true
  def handle_call(:toggle_channel, _from, s) do
    next_deck = Domain.toggle_channel(s.deck)
    broadcast(s.pubsub, next_deck)
    {:reply, next_deck, %{s | deck: next_deck}}
  end

  @impl true
  def handle_call(:swipe_left, _from, s) do
    next_deck = Domain.swipe_left(s.deck)
    broadcast(s.pubsub, next_deck)
    {:reply, next_deck, %{s | deck: next_deck}}
  end

  @impl true
  def handle_call({:admit_card, card, ts}, _from, s) do
    case App.admit_card(s.deck, card, ts, {LedgerJsonl, s.ledger_path}) do
      {tag, next_deck} when tag in [:ok, :settled, :refused] ->
        broadcast(s.pubsub, next_deck)
        {:reply, {tag, next_deck}, %{s | deck: next_deck}}

      {:error, reason} ->
        {:reply, {:error, reason}, s}
    end
  end

  @impl true
  def handle_call({:answer_card, card_id, answer, ts, opts}, _from, s) do
    case App.answer_card(s.deck, card_id, answer, ts, {LedgerJsonl, s.ledger_path}, opts) do
      {:ok, next_deck} ->
        broadcast(s.pubsub, next_deck)
        {:reply, {:ok, next_deck}, %{s | deck: next_deck}}

      {:error, reason} ->
        {:reply, {:error, reason}, s}
    end
  end

  @impl true
  def handle_call({:remove_closed_subject, card_id}, _from, s) do
    next_deck = Domain.remove_closed_subject(s.deck, card_id)
    broadcast(s.pubsub, next_deck)
    {:reply, next_deck, %{s | deck: next_deck}}
  end

  @impl true
  def handle_call({:reload_view, view}, _from, s) do
    next_deck = %{s.deck | view: view}
    broadcast(s.pubsub, next_deck)
    {:reply, next_deck, %{s | deck: next_deck}}
  end

  defp broadcast(nil, _deck), do: :ok

  defp broadcast(pubsub, deck) do
    Phoenix.PubSub.broadcast(pubsub, @topic, {:deck_updated, deck})
  end
end
