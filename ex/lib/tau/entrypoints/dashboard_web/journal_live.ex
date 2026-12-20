defmodule Tau.Entrypoints.DashboardWeb.JournalLive do
  @moduledoc """
  Live browsable and filterable Phoenix LiveView for durable journal records (#638).

  Subscribes to `Tau.PubSub` `"journal:outbox"` for live updates when new records are
  captured and relayed, and renders strictly inside the locked `DashboardWeb.UI` boundary.
  """

  use Phoenix.LiveView

  import Tau.Entrypoints.DashboardWeb.UI.Components
  import Tau.Entrypoints.DashboardWeb.UI.Patterns
  import Tau.Entrypoints.DashboardWeb.UI.Primitives

  alias Tau.Composition.Journal

  @outbox_topic "journal:outbox"
  @max_bigint 9_223_372_036_854_775_807
  @max_payload_bytes 8_192

  @impl true
  def mount(_params, session, socket) do
    pubsub =
      Map.get(
        session,
        "journal_pubsub",
        Application.get_env(:tau, :journal_pubsub) ||
          Application.get_env(:tau, :dashboard_pubsub, Tau.PubSub)
      )

    query_fn =
      Map.get(
        session,
        "journal_query_fn",
        Application.get_env(:tau, :journal_query_fn, &default_query/2)
      )

    allowed_visibilities =
      Map.get(
        session,
        "journal_visibilities",
        Application.get_env(:tau, :journal_visibilities, ["public"])
      )

    if connected?(socket) and pubsub_alive?(pubsub) do
      Phoenix.PubSub.subscribe(pubsub, @outbox_topic)
    end

    filters = default_filters()
    {records, query_error} = fetch_records(query_fn, allowed_visibilities, filters)

    {:ok,
     assign(socket,
       page_title: "Tau Live Dashboard — Journal",
       query_fn: query_fn,
       allowed_visibilities: allowed_visibilities,
       filters: filters,
       records: records,
       query_error: query_error,
       selected_record: List.first(records),
       last_outbox_seq: nil
     )}
  end

  @impl true
  def handle_event("filter", params, socket) when is_map(params) do
    filters = %{
      kind: normalize_filter(Map.get(params, "kind")),
      subject_id: normalize_filter(Map.get(params, "subject_id")),
      since_seq: normalize_filter(Map.get(params, "since_seq")),
      search: normalize_filter(Map.get(params, "search"))
    }

    {records, query_error} =
      fetch_records(socket.assigns.query_fn, socket.assigns.allowed_visibilities, filters)

    {:noreply,
     assign(socket,
       filters: filters,
       records: records,
       query_error: query_error,
       selected_record: preserve_selection(socket.assigns.selected_record, records)
     )}
  end

  @impl true
  def handle_event("filter", _params, socket) do
    {:noreply, socket}
  end

  @impl true
  def handle_event("clear_filters", _params, socket) do
    filters = default_filters()

    {records, query_error} =
      fetch_records(socket.assigns.query_fn, socket.assigns.allowed_visibilities, filters)

    {:noreply,
     assign(socket,
       filters: filters,
       records: records,
       query_error: query_error,
       selected_record: List.first(records)
     )}
  end

  @impl true
  def handle_event("select_record", %{"id" => record_id}, socket) when is_binary(record_id) do
    selected =
      Enum.find(socket.assigns.records, fn rec ->
        to_string(record_field(rec, "record_id")) == record_id
      end)

    {:noreply, assign(socket, selected_record: selected)}
  end

  @impl true
  def handle_event("select_record", _params, socket) do
    {:noreply, socket}
  end

  @impl true
  def handle_info({:journal_outbox_published, seq}, socket) do
    {records, query_error} =
      fetch_records(
        socket.assigns.query_fn,
        socket.assigns.allowed_visibilities,
        socket.assigns.filters
      )

    {:noreply,
     assign(socket,
       records: records,
       query_error: query_error,
       selected_record: preserve_selection(socket.assigns.selected_record, records),
       last_outbox_seq: seq
     )}
  end

  @impl true
  def render(assigns) do
    ~H"""
    <.inset aria_label="Durable Journal">
      <.nav_bar active="journal" />
      <.timeline_inspector aria_label="Journal Stream Inspector">
        <:heading>
          <.banner title="Durable Journal Stream" aria_label="Journal Header">
            <.pill tone="info">Topic: journal:outbox</.pill>
            <.pill tone="accent">Records: {length(@records)}</.pill>
            <.pill :if={@last_outbox_seq} tone="success">
              Live Seq: #{@last_outbox_seq}
            </.pill>
          </.banner>
        </:heading>

        <:status>
          <.section title="Filter Journal Records" aria_label="Journal Filters">
            <.filter_form
              id="journal-filter-form"
              phx_change="filter"
              phx_submit="filter"
              aria_label="Journal Filter Form"
            >
              <.text_input
                name="kind"
                label="Kind"
                value={@filters.kind}
                placeholder="e.g. pr.snapshot"
              />
              <.text_input
                name="subject_id"
                label="Subject ID"
                value={@filters.subject_id}
                placeholder="e.g. pr:123"
              />
              <.text_input
                name="since_seq"
                label="Since Seq"
                type="number"
                value={@filters.since_seq}
                placeholder="0"
              />
              <.text_input
                name="search"
                label="Search"
                type="search"
                value={@filters.search}
                placeholder="Match id, kind, payload"
              />
              <.button phx_click="clear_filters" aria_label="Clear journal filters">
                Clear Filters
              </.button>
            </.filter_form>
          </.section>
        </:status>

        <:timeline>
          <.section title={"Records (#{length(@records)})"} aria_label="Journal Records List">
            <.alert
              :if={@query_error}
              title="Journal Query Error"
              tone="warn"
              aria_label="Journal Query Error"
            >
              <.empty_state message={@query_error} />
            </.alert>
            <%= if @records == [] do %>
              <.empty_state message="No journal records match the current filters." />
            <% else %>
              <.list_group aria_label="Journal Timeline">
                <.list_item
                  :for={rec <- @records}
                  tone={if selected?(rec, @selected_record), do: "accent", else: "neutral"}
                >
                  <.cluster gap="tight" justify="between">
                    <.badge tone="info">#{record_field(rec, "journal_seq")}</.badge>
                    <strong>{record_kind(rec)}</strong>
                    <.pill>{subject_id(rec)}</.pill>
                    <.pill tone="neutral">{visibility(rec)}</.pill>
                  </.cluster>
                  <.button
                    phx_click="select_record"
                    phx_value_id={to_string(record_field(rec, "record_id"))}
                    aria_label={"Inspect record #{record_field(rec, "record_id")}"}
                  >
                    Inspect
                  </.button>
                </.list_item>
              </.list_group>
            <% end %>
          </.section>
        </:timeline>

        <:detail>
          <.section title="Record Detail" aria_label="Journal Record Detail">
            <%= if @selected_record do %>
              <.card
                title={record_kind(@selected_record)}
                tone="info"
                aria_label="Selected Journal Record"
              >
                <:meta>
                  <.badge tone="accent">Seq #{record_field(@selected_record, "journal_seq")}</.badge>
                  <.pill>{visibility(@selected_record)}</.pill>
                  <.pill>{record_timestamp(@selected_record)}</.pill>
                </:meta>
                <:details>
                  <.stack gap="inline" aria_label="Journal Record Metadata">
                    <.kv_row
                      label="Record ID"
                      value={to_string(record_field(@selected_record, "record_id"))}
                      mono={true}
                    />
                    <.kv_row label="Subject ID" value={subject_id(@selected_record)} mono={true} />
                    <.kv_row
                      label="Payload"
                      value={format_payload(record_field(@selected_record, "payload"))}
                      mono={true}
                    />
                  </.stack>
                </:details>
              </.card>
            <% else %>
              <.empty_state message="Select a journal record to inspect its metadata and payload." />
            <% end %>
          </.section>
        </:detail>
      </.timeline_inspector>
    </.inset>
    """
  end

  defp default_filters do
    %{kind: "", subject_id: "", since_seq: "", search: ""}
  end

  defp normalize_filter(val) when is_binary(val), do: String.trim(val)
  defp normalize_filter(val) when is_integer(val) or is_float(val), do: to_string(val)
  defp normalize_filter(_), do: ""

  defp fetch_records(query_fn, allowed_visibilities, filters) do
    query_filters =
      %{}
      |> maybe_put(:kind, filters.kind)
      |> maybe_put(:subject_id, filters.subject_id)
      |> maybe_put_int(:since_seq, filters.since_seq)

    case safe_query(query_fn, allowed_visibilities, query_filters) do
      {:ok, records} ->
        {filter_by_search(records, filters.search), nil}

      {:error, reason} ->
        {[], reason}
    end
  end

  defp safe_query(query_fn, allowed_visibilities, query_filters) do
    case query_fn.(allowed_visibilities, query_filters) do
      records when is_list(records) -> {:ok, records}
      {:ok, records} when is_list(records) -> {:ok, records}
      {:error, reason} -> {:error, to_string(reason)}
      _ -> {:error, "Journal query returned an unexpected result."}
    end
  rescue
    e in [Postgrex.Error, DBConnection.ConnectionError, RuntimeError] ->
      {:error, "Journal query unavailable: #{Exception.message(e)}"}
  end

  defp default_query(allowed_visibilities, filters) do
    case Process.whereis(Tau.Journal.Repo) do
      nil ->
        []

      _pid ->
        try do
          Journal.query(Tau.Journal.Repo, allowed_visibilities, filters)
        rescue
          e in [Postgrex.Error, DBConnection.ConnectionError, RuntimeError] ->
            {:error, "Journal database unavailable: #{Exception.message(e)}"}
        end
    end
  end

  defp pubsub_alive?(nil), do: false
  defp pubsub_alive?(name) when is_atom(name), do: Process.whereis(name) != nil
  defp pubsub_alive?(_), do: true

  defp maybe_put(map, _key, ""), do: map
  defp maybe_put(map, key, val), do: Map.put(map, key, val)

  defp maybe_put_int(map, _key, ""), do: map

  defp maybe_put_int(map, key, raw) do
    case Integer.parse(raw) do
      {n, ""} when n >= 0 and n <= @max_bigint -> Map.put(map, key, n)
      _ -> map
    end
  end

  defp filter_by_search(records, ""), do: records

  defp filter_by_search(records, query) do
    needle = String.downcase(query)

    Enum.filter(records, fn rec ->
      haystack =
        [
          record_field(rec, "record_id"),
          record_kind(rec),
          subject_id(rec),
          format_payload(record_field(rec, "payload"))
        ]
        |> Enum.map_join(" ", &to_string/1)
        |> String.downcase()

      String.contains?(haystack, needle)
    end)
  end

  defp preserve_selection(nil, records), do: List.first(records)

  defp preserve_selection(selected, records) do
    selected_id = record_field(selected, "record_id")

    Enum.find(records, fn rec -> record_field(rec, "record_id") == selected_id end) ||
      List.first(records)
  end

  defp selected?(_rec, nil), do: false

  defp selected?(rec, selected) do
    record_field(rec, "record_id") == record_field(selected, "record_id")
  end

  defp record_field(rec, key) when is_map(rec) do
    Map.get(rec, key) || Map.get(rec, String.to_atom(key))
  end

  defp record_field(_rec, _key), do: nil

  defp subject_field(rec, key) do
    case record_field(rec, "subject") do
      subject when is_map(subject) -> record_field(subject, key)
      _ -> nil
    end
  end

  defp record_kind(rec) do
    to_string(subject_field(rec, "kind") || record_field(rec, "kind") || "unknown")
  end

  defp subject_id(rec) do
    to_string(
      subject_field(rec, "external_id") ||
        subject_field(rec, "id") ||
        record_field(rec, "subject_id") ||
        "unassigned"
    )
  end

  defp record_timestamp(rec) do
    to_string(
      record_field(rec, "observed_at") ||
        record_field(rec, "source_updated_at") ||
        record_field(rec, "recorded_at") ||
        "unknown"
    )
  end

  defp visibility(rec) do
    to_string(
      subject_field(rec, "visibility") ||
        record_field(rec, "visibility") ||
        "public"
    )
  end

  defp format_payload(nil), do: "{}"

  defp format_payload(payload) when is_binary(payload) do
    truncate_payload(payload)
  end

  defp format_payload(payload) do
    encoded =
      case Jason.encode(payload) do
        {:ok, json} -> json
        {:error, _reason} -> inspect(payload)
      end

    truncate_payload(encoded)
  end

  defp truncate_payload(str) when byte_size(str) > @max_payload_bytes do
    String.slice(str, 0, @max_payload_bytes) <> "... (truncated)"
  end

  defp truncate_payload(str), do: str
end
