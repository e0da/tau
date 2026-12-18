defmodule Tau.Entrypoints.DashboardWeb.DashboardLive do
  @moduledoc """
  LiveView rendering declarative dashboard views from `$TAU_DASHBOARD_VIEWS_DIR`
  over live tracked-state records from `$TAU_DASHBOARD_STATE_DIR` (`e0da/tau#543`).
  """

  use Phoenix.LiveView

  alias Tau.Composition.Dashboard
  alias Tau.Domain.DashboardView
  alias Tau.Entrypoints.DashboardWeb.Components

  @impl Phoenix.LiveView
  def mount(params, session, socket) do
    state_server = Map.get(session, "state_server", Dashboard.state_server())
    views_server = Map.get(session, "views_server", Dashboard.views_server())

    if connected?(socket) do
      Dashboard.subscribe_state(state_server)
      Dashboard.subscribe_views(views_server)
    end

    records = Dashboard.list_records(state_server)
    views = Dashboard.list_views(views_server)
    active_view = select_view(views, Map.get(params, "view_id"))

    socket =
      socket
      |> assign(:state_server, state_server)
      |> assign(:views_server, views_server)
      |> assign(:records, records)
      |> assign(:views, views)
      |> assign(:active_view, active_view)
      |> assign(:page_title, (active_view && active_view["title"]) || "Tau Live Dashboard")
      |> assign(:channel, :recommended)
      |> assign(:my_order, [])
      |> assign(:dismissed_ids, MapSet.new())
      |> assign(:expanded_more, false)

    {:ok, socket}
  end

  @impl Phoenix.LiveView
  def handle_info({:dashboard_state_updated, records}, socket) do
    {:noreply, assign(socket, :records, records)}
  end

  def handle_info({:dashboard_views_updated, views}, socket) do
    current_id = socket.assigns.active_view && socket.assigns.active_view["id"]
    active_view = select_view(views, current_id)

    socket =
      socket
      |> assign(:views, views)
      |> assign(:active_view, active_view)
      |> assign(:page_title, (active_view && active_view["title"]) || "Tau Live Dashboard")

    {:noreply, socket}
  end

  @impl Phoenix.LiveView
  def handle_event("toggle_channel", %{"channel" => channel}, socket) do
    next_channel = if channel == "my_order", do: :my_order, else: :recommended
    {:noreply, assign(socket, :channel, next_channel)}
  end

  def handle_event("toggle_more", _params, socket) do
    {:noreply, assign(socket, :expanded_more, not socket.assigns.expanded_more)}
  end

  def handle_event("skip_card", %{"id" => card_id}, socket) do
    cards = active_catch_up_cards(socket.assigns)
    ids = Enum.map(cards, & &1.id)
    next_order = (List.delete(ids, card_id) ++ [card_id]) |> Enum.uniq()

    {:noreply,
     socket
     |> assign(:my_order, next_order)
     |> assign(:channel, :my_order)
     |> assign(:expanded_more, false)}
  end

  def handle_event("act_card", %{"id" => card_id}, socket) do
    dismissed = MapSet.put(socket.assigns.dismissed_ids, card_id)
    {:noreply, socket |> assign(:dismissed_ids, dismissed) |> assign(:expanded_more, false)}
  end

  @impl Phoenix.LiveView
  def render(assigns) do
    ~H"""
    <main role="main" aria-label={@page_title}>
      <header>
        <h1>{@page_title}</h1>
        <%= if length(@views) > 1 do %>
          <nav aria-label="Dashboard views">
            <%= for v <- @views do %>
              <a href={"/views/#{v["id"]}"}>{v["title"]}</a>
            <% end %>
          </nav>
        <% end %>
      </header>

      <%= if @active_view do %>
        <%= for section <- @active_view["sections"] do %>
          <%= case section["component"] do %>
            <% "catch_up_stack" -> %>
              <Components.catch_up_stack
                id={section["id"]}
                title={section["title"]}
                cards={catch_up_cards_for_section(section, @records, @channel, @my_order, @dismissed_ids)}
                channel={@channel}
                expanded_more={@expanded_more}
              />
            <% "decision_card_list" -> %>
              <Components.decision_card_list
                id={section["id"]}
                title={section["title"]}
                records={DashboardView.query_records(@records, section["query"] || %{}, section["sort"] || [])}
              />
            <% "pr_stack_table" -> %>
              <Components.pr_stack_table
                id={section["id"]}
                title={section["title"]}
                records={DashboardView.query_records(@records, section["query"] || %{}, section["sort"] || [])}
              />
            <% "pr_table" -> %>
              <Components.pr_table
                id={section["id"]}
                title={section["title"]}
                records={DashboardView.query_records(@records, section["query"] || %{}, section["sort"] || [])}
              />
            <% "bug_table" -> %>
              <Components.bug_table
                id={section["id"]}
                title={section["title"]}
                records={DashboardView.query_records(@records, section["query"] || %{}, section["sort"] || [])}
              />
          <% end %>
        <% end %>
      <% else %>
        <p role="status">No dashboard views loaded.</p>
      <% end %>
    </main>
    """
  end

  defp select_view([], _view_id), do: nil
  defp select_view(views, nil), do: List.first(views)

  defp select_view(views, view_id) do
    Enum.find(views, fn v -> v["id"] == view_id end) || List.first(views)
  end

  defp active_catch_up_cards(%{active_view: %{"sections" => sections}} = assigns) do
    case Enum.find(sections, fn s -> s["component"] == "catch_up_stack" end) do
      nil ->
        []

      section ->
        catch_up_cards_for_section(
          section,
          assigns.records,
          assigns.channel,
          assigns.my_order,
          assigns.dismissed_ids
        )
    end
  end

  defp active_catch_up_cards(_assigns), do: []

  defp catch_up_cards_for_section(section, records, channel, my_order, dismissed_ids) do
    bands = Map.get(section, "bands", [])

    records
    |> DashboardView.build_catch_up_cards(bands)
    |> Enum.reject(fn card -> MapSet.member?(dismissed_ids, card.id) end)
    |> DashboardView.order_cards(channel, my_order)
  end
end
