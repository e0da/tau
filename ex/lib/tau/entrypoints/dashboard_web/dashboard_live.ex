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

  import Tau.Entrypoints.DashboardWeb.UI.Components
  import Tau.Entrypoints.DashboardWeb.UI.Patterns
  import Tau.Entrypoints.DashboardWeb.UI.Primitives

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
    <.inset phx_window_keydown="keydown" aria_label={@deck.view.title}>
      <.nav_bar active="dashboard" />
      <.triage_queue>
        <:budget>
          <.banner title={@deck.view.title} aria_label="Attention Budget Banner">
            <.pill>Active Slot: {@deck.budget.active_concern || "unassigned"}</.pill>
            <.pill>Remaining: {@deck.budget.remaining_minutes}m</.pill>
            <.pill tone="accent">Channel: {channel_label(@deck.active_channel)}</.pill>
          </.banner>
        </:budget>

        <:heading>
          <.section aria_label="Active Deck Channel">
            <.toolbar>
              <:status>
                <.status_line>
                  <%= if length(@ids) > 0 do %>
                    Card 1 of {length(@ids)} ({@deck.active_channel})
                  <% else %>
                    Deck empty ({@deck.active_channel})
                  <% end %>
                </.status_line>
              </:status>
              <:actions>
                <.button
                  tone="accent"
                  phx_click="toggle_channel"
                  aria_label="Toggle deck channel"
                >
                  Switch to {other_channel_label(@deck.active_channel)}
                </.button>
                <.button
                  tone="warn"
                  phx_click="validate_deck"
                  aria_label="Validate deck"
                >
                  Validate Deck
                </.button>
              </:actions>
            </.toolbar>

            <%= if @top_card do %>
              <.card title={@top_card.title} tone="accent" aria_label="Card Detail Panel">
                <:meta>
                  <.pill>Concern: {@top_card.concern}</.pill>
                  <.pill>Weight: {@top_card.weight}</.pill>
                  <.pill>Kind: {@top_card.kind}</.pill>
                  <%= if @deck.active_channel == :recommended do %>
                    <.pill tone="info">
                      {weight_reason(@top_card, @deck.budget.active_concern)}
                    </.pill>
                  <% end %>
                </:meta>
                <:actions>
                  <.button phx_click="swipe_left" aria_label="Swipe left to defer">
                    Defer
                  </.button>
                  <.button
                    tone="success"
                    phx_click="answer_card"
                    phx_value_id={@top_card.id}
                    phx_value_answer="y"
                    aria_label="Swipe right to answer yes"
                  >
                    Answer Yes (y)
                  </.button>
                  <.button
                    phx_click="toggle_expand"
                    aria_label="Expand card details"
                    aria_expanded={@expanded}
                  >
                    <%= if @expanded, do: "Show less", else: "Show more" %>
                  </.button>
                </:actions>
                <:details :if={@expanded}>
                  <.stack gap="inline" aria_label="Expanded Card Evidence">
                    <.kv_row label="Card ID" value={@top_card.id} mono={true} />
                    <.kv_row label="URL" value={@top_card.url} mono={true} />
                    <.kv_row
                      :if={@top_card.metadata["state"]}
                      label="State"
                      value={@top_card.metadata["state"]}
                    />
                    <.kv_row
                      :if={@top_card.metadata["blocked_on"]}
                      label="Blocked on"
                      value={@top_card.metadata["blocked_on"]}
                    />
                    <.kv_row
                      :if={@top_card.links != []}
                      label="Links"
                      value={Enum.join(@top_card.links, ", ")}
                    />
                  </.stack>
                </:details>
              </.card>
            <% else %>
              <.empty_state message="No active cards in this channel." />
            <% end %>
          </.section>
        </:heading>

        <:priority>
          <.section aria_label="Above Fold Queue Section">
            <.list_group aria_label="Above Fold Queue">
              <.list_item
                :for={{card, idx} <- Enum.with_index(@visible_cards)}
                data_card_id={card.id}
                tone={if idx == 0, do: "accent", else: "neutral"}
              >
                <span>{idx + 1}. {card.title}</span>
                <.pill>{card.concern} · w={card.weight}</.pill>
              </.list_item>
            </.list_group>
          </.section>
        </:priority>

        <:context>
          <.stack gap="default">
            <.alert
              :if={@validation_errors != nil}
              title={"Batch Validation Errors (#{length(@validation_errors)} cards with problems)"}
              tone="danger"
              aria_label="Validation Results"
            >
              <:actions>
                <.button phx_click="clear_validation" aria_label="Dismiss validation">
                  Dismiss
                </.button>
              </:actions>
              <.list_group>
                <.list_item :for={err <- @validation_errors} tone="danger">
                  <span>
                    <strong>{err.card_id}</strong>: missing {Enum.join(err.missing, ", ")}
                  </span>
                </.list_item>
              </.list_group>
            </.alert>

            <.section title="Activity / Ledger (JSONL)" aria_label="Activity Ledger">
              <.list_group mono={true}>
                <.list_item
                  :for={ev <- @recent_ledger}
                  mono={true}
                  tone={if ev.type == "card.answered", do: "success", else: "neutral"}
                >
                  {format_ledger_jsonl(ev)}
                </.list_item>
              </.list_group>
            </.section>

            <.section aria_label="Summary Tables">
              <.split gap="default" columns="auto">
                <.section title={"PR Stacks (#{length(@pr_stacks)})"} aria_label="PR Stacks Section">
                  <.data_table rows={@pr_stacks} aria_label="PR Stacks">
                    <:col :let={c}>{c.title}</:col>
                  </.data_table>
                </.section>
                <.section
                  title={"Reviews Owed (#{length(@reviews_owed)})"}
                  aria_label="Reviews Owed Section"
                >
                  <.data_table rows={@reviews_owed} aria_label="Reviews Owed">
                    <:col :let={c}>{c.title}</:col>
                    <:col :let={c}>{c.review_type}</:col>
                  </.data_table>
                </.section>
                <.section title={"Open Bugs (#{length(@open_bugs)})"} aria_label="Open Bugs Section">
                  <.data_table rows={@open_bugs} aria_label="Open Bugs">
                    <:col :let={c}>{c.title}</:col>
                  </.data_table>
                </.section>
              </.split>
            </.section>
          </.stack>
        </:context>
      </.triage_queue>
    </.inset>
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
