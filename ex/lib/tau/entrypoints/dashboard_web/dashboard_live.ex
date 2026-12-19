defmodule Tau.Entrypoints.DashboardWeb.DashboardLive do
  @moduledoc """
  ARIA-first Phoenix LiveView for the Live Dashboard and Attention Deck (#543).

  Satisfies the ARIA-first accessibility contract:
  - Labelled landmark regions (`aria-label`) for attention-budget bar, active deck channel,
    card detail panel, and summary tables.
  - Live region (`aria-live="polite"`) announcing stack position (`Card 1 of N`).
  - First-class keyboard (`phx-window-keydown`) and accessible button equivalents for
    swipe-left defer, swipe-right answer, channel toggle, and expand/collapse.
  - Fold discipline: at most 3 rows above the fold per card with explicit expand control.
  """

  use Phoenix.LiveView

  alias Tau.Composition.Dashboard

  @impl true
  def mount(_params, session, socket) do
    server =
      Map.get(
        session,
        "dashboard_server",
        Application.get_env(:tau, :dashboard_server, Dashboard)
      )

    pubsub = Map.get(session, "dashboard_pubsub", Application.get_env(:tau, :dashboard_pubsub))

    if connected?(socket) and pubsub do
      Phoenix.PubSub.subscribe(pubsub, Dashboard.topic())
    end

    deck = Dashboard.get_state(server)

    {:ok,
     assign(socket,
       server: server,
       deck: deck,
       expanded: false
     )}
  end

  @impl true
  def handle_event("toggle_channel", _params, socket) do
    deck = Dashboard.toggle_channel(socket.assigns.server)
    {:noreply, assign(socket, deck: deck)}
  end

  @impl true
  def handle_event("swipe_left", _params, socket) do
    deck = Dashboard.swipe_left(socket.assigns.server)
    {:noreply, assign(socket, deck: deck)}
  end

  @impl true
  def handle_event("answer_card", %{"id" => card_id, "answer" => answer}, socket) do
    case Dashboard.answer_card(socket.assigns.server, card_id, answer) do
      {:ok, deck} -> {:noreply, assign(socket, deck: deck, expanded: false)}
      {:error, _} -> {:noreply, socket}
    end
  end

  @impl true
  def handle_event("toggle_expand", _params, socket) do
    {:noreply, assign(socket, expanded: not socket.assigns.expanded)}
  end

  @impl true
  def handle_event("keydown", %{"key" => key}, socket) do
    case key do
      "t" ->
        handle_event("toggle_channel", %{}, socket)

      "ArrowLeft" ->
        handle_event("swipe_left", %{}, socket)

      "y" ->
        case current_card(socket.assigns.deck) do
          nil -> {:noreply, socket}
          card -> handle_event("answer_card", %{"id" => card.id, "answer" => "y"}, socket)
        end

      _ ->
        {:noreply, socket}
    end
  end

  @impl true
  def handle_info({:deck_updated, deck}, socket) do
    {:noreply, assign(socket, deck: deck)}
  end

  @impl true
  def render(assigns) do
    ids = active_ids(assigns.deck)
    top_card = current_card(assigns.deck)

    visible_cards =
      ids
      |> Enum.take(min(assigns.deck.view.max_above_fold, 3))
      |> Enum.map(&Map.fetch!(assigns.deck.cards, &1))

    all_open = assigns.deck.cards |> Map.values() |> Enum.filter(&(&1.status == :open))

    assigns =
      assign(assigns,
        ids: ids,
        top_card: top_card,
        visible_cards: visible_cards,
        pr_stacks: Enum.filter(all_open, &(&1.kind == "pr_stack")),
        open_bugs: Enum.filter(all_open, &(&1.kind == "bug")),
        reviews_owed: Enum.filter(all_open, &(&1.review_type in [:direct, :team]))
      )

    ~H"""
    <main phx-window-keydown="keydown" aria-label={@deck.view.title}>
      <section role="region" aria-label="Attention Budget Banner">
        <span>Active Slot: {@deck.budget.active_concern || "unassigned"}</span>
        <span>Remaining: {@deck.budget.remaining_minutes}m</span>
      </section>

      <section role="region" aria-label="Active Deck Channel">
        <div role="status" aria-live="polite">
          <%= if length(@ids) > 0 do %>
            Card 1 of {length(@ids)} ({@deck.active_channel})
          <% else %>
            Deck empty ({@deck.active_channel})
          <% end %>
        </div>

        <button type="button" phx-click="toggle_channel" aria-label="Toggle deck channel">
          Switch Channel
        </button>

        <%= if @top_card do %>
          <article role="region" aria-label="Card Detail Panel">
            <h2>{@top_card.title}</h2>
            <p>Concern: {@top_card.concern} | Weight: {@top_card.weight}</p>
            <button type="button" phx-click="swipe_left" aria-label="Swipe left to defer">
              Defer
            </button>
            <button
              type="button"
              phx-click="answer_card"
              phx-value-id={@top_card.id}
              phx-value-answer="y"
              aria-label="Swipe right to answer yes"
            >
              Answer Yes (y)
            </button>
            <button type="button" phx-click="toggle_expand" aria-label="Expand card details">
              <%= if @expanded, do: "Collapse", else: "Expand" %>
            </button>
            <%= if @expanded do %>
              <div aria-label="Expanded Card Evidence">
                URL: {@top_card.url}
              </div>
            <% end %>
          </article>
        <% end %>

        <ul aria-label="Above Fold Queue">
          <%= for card <- @visible_cards do %>
            <li data-card-id={card.id}>{card.title}</li>
          <% end %>
        </ul>
      </section>

      <section role="region" aria-label="Summary Tables">
        <table aria-label="PR Stacks">
          <tbody>
            <%= for c <- @pr_stacks do %>
              <tr><td>{c.title}</td></tr>
            <% end %>
          </tbody>
        </table>
        <table aria-label="Reviews Owed">
          <tbody>
            <%= for c <- @reviews_owed do %>
              <tr><td>{c.title}</td><td>{c.review_type}</td></tr>
            <% end %>
          </tbody>
        </table>
        <table aria-label="Open Bugs">
          <tbody>
            <%= for c <- @open_bugs do %>
              <tr><td>{c.title}</td></tr>
            <% end %>
          </tbody>
        </table>
      </section>
    </main>
    """
  end

  defp active_ids(deck) do
    case deck.active_channel do
      :my_order -> deck.my_order
      :recommended -> deck.recommended
    end
  end

  defp current_card(deck) do
    case active_ids(deck) do
      [first | _] -> Map.get(deck.cards, first)
      [] -> nil
    end
  end
end
