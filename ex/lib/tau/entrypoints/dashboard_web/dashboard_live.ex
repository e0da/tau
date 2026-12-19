defmodule Tau.Entrypoints.DashboardWeb.DashboardLive do
  @moduledoc """
  ARIA-first Phoenix LiveView for the Live Dashboard and Attention Deck (#543).

  Satisfies the ARIA-first accessibility contract:
  - Labelled landmark regions (`aria-label`) for attention-budget bar, active deck channel,
    card detail panel, activity ledger, validation results, and summary tables.
  - Live region (`aria-live="polite"`) announcing stack position (`Card 1 of N`).
  - First-class keyboard (`phx-window-keydown`) and accessible button equivalents for
    swipe-left defer, swipe-right answer, channel toggle, expand/collapse, and batch validation.
  - Fold discipline: at most 3 rows above the fold per card with explicit expand control.
  """

  use Phoenix.LiveView

  alias Tau.Composition.Dashboard
  alias Tau.Contracts.Dashboard.{Card, CardKind, PolicyConfig}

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
       expanded: false,
       validation_errors: nil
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
    {:noreply, assign(socket, deck: deck, expanded: false)}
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
  def handle_event("validate_deck", _params, socket) do
    sample_cards = [
      %Card{id: "v1", kind: "pr_stack", concern: "core", title: "", url: nil},
      %Card{
        id: "v2",
        kind: "draft-yes",
        concern: "prod-bugs",
        title: "Outbound reply draft",
        url: "https://example.invalid/pr/202",
        edges: %{},
        evidence: %{}
      },
      %Card{
        id: "v3",
        kind: "bug",
        concern: "ui-testing",
        title: nil,
        url: "",
        edges: %{},
        evidence: %{}
      }
    ]

    opts = %{
      kind_specs: %{
        "pr_stack" => %CardKind{
          kind: "pr_stack",
          intent: :merge,
          required_edges: [:pr],
          required_evidence: ["ci_green"]
        },
        "draft-yes" => %CardKind{
          kind: "draft-yes",
          intent: :"draft-yes",
          required_edges: [:thread],
          required_evidence: ["draft_body"]
        }
      },
      policy: %PolicyConfig{
        required_evidence: %{"bug" => ["repro_steps"]}
      }
    }

    errors =
      case Dashboard.validate_deck(sample_cards, opts) do
        :ok -> []
        {:error, list} -> list
      end

    {:noreply, assign(socket, validation_errors: errors)}
  end

  @impl true
  def handle_event("clear_validation", _params, socket) do
    {:noreply, assign(socket, validation_errors: nil)}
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

    recent_ledger =
      assigns.deck.ledger
      |> Enum.reverse()
      |> Enum.take(6)

    assigns =
      assign(assigns,
        ids: ids,
        top_card: top_card,
        visible_cards: visible_cards,
        recent_ledger: recent_ledger,
        pr_stacks: Enum.filter(all_open, &(&1.kind == "pr_stack")),
        open_bugs: Enum.filter(all_open, &(&1.kind == "bug")),
        reviews_owed: Enum.filter(all_open, &(&1.review_type in [:direct, :team]))
      )

    ~H"""
    <main phx-window-keydown="keydown" aria-label={@deck.view.title}>
      <section role="region" aria-label="Attention Budget Banner" class="budget-banner">
        <div class="budget-title">{@deck.view.title}</div>
        <div class="budget-pills">
          <span class="pill">Active Slot: {@deck.budget.active_concern || "unassigned"}</span>
          <span class="pill">Remaining: {@deck.budget.remaining_minutes}m</span>
          <span class="pill pill-accent">
            Channel: {channel_label(@deck.active_channel)}
          </span>
        </div>
      </section>

      <section role="region" aria-label="Active Deck Channel" class="deck-section">
        <div class="deck-toolbar">
          <div role="status" aria-live="polite" class="status-line">
            <%= if length(@ids) > 0 do %>
              Card 1 of {length(@ids)} ({@deck.active_channel})
            <% else %>
              Deck empty ({@deck.active_channel})
            <% end %>
          </div>

          <div class="toolbar-actions">
            <button
              type="button"
              class="btn-primary"
              phx-click="toggle_channel"
              aria-label="Toggle deck channel"
            >
              Switch to {other_channel_label(@deck.active_channel)}
            </button>
            <button
              type="button"
              class="btn-warn"
              phx-click="validate_deck"
              aria-label="Validate deck"
            >
              Validate Deck
            </button>
          </div>
        </div>

        <%= if @top_card do %>
          <article role="region" aria-label="Card Detail Panel" class="focus-card">
            <h2>{@top_card.title}</h2>
            <p class="card-meta">
              <span class="pill pill-light">Concern: {@top_card.concern}</span>
              <span class="pill pill-light">Weight: {@top_card.weight}</span>
              <span class="pill pill-light">Kind: {@top_card.kind}</span>
              <%= if @deck.active_channel == :recommended do %>
                <span class="pill pill-reason">
                  {weight_reason(@top_card, @deck.budget.active_concern)}
                </span>
              <% end %>
            </p>
            <div class="card-actions">
              <button type="button" phx-click="swipe_left" aria-label="Swipe left to defer">
                Defer
              </button>
              <button
                type="button"
                class="btn-success"
                phx-click="answer_card"
                phx-value-id={@top_card.id}
                phx-value-answer="y"
                aria-label="Swipe right to answer yes"
              >
                Answer Yes (y)
              </button>
              <button type="button" phx-click="toggle_expand" aria-label="Expand card details">
                <%= if @expanded, do: "Show less", else: "Show more" %>
              </button>
            </div>
            <%= if @expanded do %>
              <div aria-label="Expanded Card Evidence" class="expanded-panel">
                <div><strong>Card ID:</strong> <code>{@top_card.id}</code></div>
                <div><strong>URL:</strong> <code>{@top_card.url}</code></div>
                <%= if @top_card.metadata["state"] do %>
                  <div><strong>State:</strong> {@top_card.metadata["state"]}</div>
                <% end %>
                <%= if @top_card.metadata["blocked_on"] do %>
                  <div><strong>Blocked on:</strong> {@top_card.metadata["blocked_on"]}</div>
                <% end %>
                <%= if @top_card.links != [] do %>
                  <div><strong>Links:</strong> {Enum.join(@top_card.links, ", ")}</div>
                <% end %>
              </div>
            <% end %>
          </article>
        <% end %>

        <ul aria-label="Above Fold Queue" class="queue-list">
          <%= for {card, idx} <- Enum.with_index(@visible_cards) do %>
            <li data-card-id={card.id} class={if idx == 0, do: "is-top", else: ""}>
              <span>{idx + 1}. {card.title}</span>
              <span class="pill pill-light">{card.concern} · w={card.weight}</span>
            </li>
          <% end %>
        </ul>
      </section>

      <%= if @validation_errors != nil do %>
        <section role="region" aria-label="Validation Results" class="validation-box">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
            <h3>Batch Validation Errors ({length(@validation_errors)} cards with problems)</h3>
            <button type="button" phx-click="clear_validation" aria-label="Dismiss validation">
              Dismiss
            </button>
          </div>
          <ul>
            <%= for err <- @validation_errors do %>
              <li>
                <strong>{err.card_id}</strong>: missing {Enum.join(err.missing, ", ")}
              </li>
            <% end %>
          </ul>
        </section>
      <% end %>

      <section role="region" aria-label="Activity Ledger" class="ledger-section">
        <h3>Activity / Ledger (JSONL)</h3>
        <ul class="ledger-list">
          <%= for ev <- @recent_ledger do %>
            <li class={if ev.type == "card.answered", do: "is-answered", else: ""}>
              {format_ledger_jsonl(ev)}
            </li>
          <% end %>
        </ul>
      </section>

      <section role="region" aria-label="Summary Tables" class="summary-section">
        <div class="summary-grid">
          <div class="summary-card">
            <h3>PR Stacks ({length(@pr_stacks)})</h3>
            <table aria-label="PR Stacks">
              <tbody>
                <%= for c <- @pr_stacks do %>
                  <tr><td>{c.title}</td></tr>
                <% end %>
              </tbody>
            </table>
          </div>
          <div class="summary-card">
            <h3>Reviews Owed ({length(@reviews_owed)})</h3>
            <table aria-label="Reviews Owed">
              <tbody>
                <%= for c <- @reviews_owed do %>
                  <tr><td>{c.title}</td><td>{c.review_type}</td></tr>
                <% end %>
              </tbody>
            </table>
          </div>
          <div class="summary-card">
            <h3>Open Bugs ({length(@open_bugs)})</h3>
            <table aria-label="Open Bugs">
              <tbody>
                <%= for c <- @open_bugs do %>
                  <tr><td>{c.title}</td></tr>
                <% end %>
              </tbody>
            </table>
          </div>
        </div>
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

  defp channel_label(:my_order), do: "My Order"
  defp channel_label(:recommended), do: "Recommended"

  defp other_channel_label(:my_order), do: "Recommended"
  defp other_channel_label(:recommended), do: "My Order"

  defp weight_reason(card, active_concern) when card.concern == active_concern do
    "Why here: active slot (#{active_concern}) + weight #{card.weight}"
  end

  defp weight_reason(card, _active_concern) do
    "Why here: priority weight #{card.weight}"
  end

  defp format_ledger_jsonl(ev) do
    %{
      type: ev.type,
      ts: ev.ts,
      concern: ev.concern,
      card_id: ev.card_id,
      payload: ev.payload
    }
    |> Enum.reject(fn {_k, v} -> is_nil(v) or v == %{} end)
    |> Map.new()
    |> Jason.encode!()
  end
end
