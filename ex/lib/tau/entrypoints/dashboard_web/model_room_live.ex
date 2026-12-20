defmodule Tau.Entrypoints.DashboardWeb.ModelRoomLive do
  @moduledoc """
  Zoomable whole-system Model Room Phoenix LiveView (#638).

  Reads the exported `schemas/system_model.cue` spine snapshot and lets the operator
  zoom between the whole-system overview (Processes, Backing Services, Stores with
  OntoClean role & scope badges, Control Surfaces, Assumptions, and GSN Claims) and
  focused detail for any spine ID.
  """

  use Phoenix.LiveView

  import Tau.Entrypoints.DashboardWeb.UI.Components
  import Tau.Entrypoints.DashboardWeb.UI.Patterns
  import Tau.Entrypoints.DashboardWeb.UI.Primitives

  @repo_root Path.expand("../../../../..", __DIR__)

  @impl true
  def mount(_params, session, socket) do
    loader =
      Map.get(
        session,
        "system_model_loader",
        Application.get_env(:tau, :system_model_loader, &load_system_model/0)
      )

    {model, load_error} = normalize_loaded_model(loader.())

    {:ok,
     assign(socket,
       page_title: "Tau Live Dashboard — Model Room",
       model: model,
       model_unavailable: load_error != nil,
       load_error: load_error,
       selected_id: nil
     )}
  end

  @impl true
  def handle_event("select_node", %{"id" => spine_id}, socket) when is_binary(spine_id) do
    case find_entity(socket.assigns.model, spine_id) do
      nil -> {:noreply, socket}
      _entity -> {:noreply, assign(socket, selected_id: spine_id)}
    end
  end

  @impl true
  def handle_event("select_node", _params, socket) do
    {:noreply, socket}
  end

  @impl true
  def handle_event("zoom_overview", _params, socket) do
    {:noreply, assign(socket, selected_id: nil)}
  end

  @impl true
  def render(assigns) do
    processes = sorted_entries(assigns.model, "processes")
    backing_services = sorted_entries(assigns.model, "backing_services")
    stores = sorted_entries(assigns.model, "stores")
    surfaces = sorted_entries(assigns.model, "surfaces")
    assumptions = sorted_entries(assigns.model, "assumptions")
    claims = sorted_entries(assigns.model, "claims")

    selected_entity =
      if assigns.selected_id, do: find_entity(assigns.model, assigns.selected_id), else: nil

    linked_claims =
      if assigns.selected_id,
        do: find_linked_claims(claims, assigns.selected_id),
        else: []

    linked_assumptions =
      if selected_entity,
        do: find_linked_assumptions(assumptions, selected_entity, linked_claims),
        else: []

    assigns =
      assign(assigns,
        processes: processes,
        backing_services: backing_services,
        stores: stores,
        surfaces: surfaces,
        assumptions: assumptions,
        claims: claims,
        selected_entity: selected_entity,
        linked_claims: linked_claims,
        linked_assumptions: linked_assumptions
      )

    ~H"""
    <.inset aria_label="Whole-System Model Room">
      <.nav_bar active="model" />
      <.index_detail aria_label="Model Room Explorer">
        <:heading>
          <.banner title="Whole-System Model Room" aria_label="Model Room Header">
            <.pill>Processes: {length(@processes)}</.pill>
            <.pill>Services: {length(@backing_services)}</.pill>
            <.pill>Stores: {length(@stores)}</.pill>
            <.pill>Surfaces: {length(@surfaces)}</.pill>
            <.pill>Assumptions: {length(@assumptions)}</.pill>
            <.pill tone="accent">Claims: {length(@claims)}</.pill>
          </.banner>
        </:heading>

        <:summary>
          <.section aria_label="Model Room Zoom Controls">
            <.toolbar>
              <:status>
                <.status_line>
                  <%= if @selected_id do %>
                    Zoom: Detail ({@selected_id})
                  <% else %>
                    Zoom: Whole-System Overview
                  <% end %>
                </.status_line>
              </:status>
              <:actions>
                <.button
                  :if={@selected_id}
                  tone="accent"
                  phx_click="zoom_overview"
                  aria_label="Zoom out to overview"
                >
                  Back to Overview
                </.button>
              </:actions>
            </.toolbar>

            <%= if @model_unavailable do %>
              <.alert
                title="System Model Unavailable"
                tone="warn"
                aria_label="System Model Unavailable"
              >
                <.empty_state message={@load_error || "System model snapshot is unavailable."} />
              </.alert>
            <% else %>
              <%= if @selected_entity do %>
                <.card
                  title={@selected_id}
                  tone="accent"
                  aria_label="Selected Spine Entity Detail"
                >
                  <:meta>
                    <.badge tone="info">{@selected_entity.category}</.badge>
                    <.badge :if={@selected_entity.data["role"]} tone="accent">
                      role: {@selected_entity.data["role"]}
                    </.badge>
                    <.badge :if={@selected_entity.data["scope"]} tone="neutral">
                      scope: {@selected_entity.data["scope"]}
                    </.badge>
                    <.badge :if={@selected_entity.data["status"]} tone="warn">
                      status: {@selected_entity.data["status"]}
                    </.badge>
                  </:meta>
                  <:details>
                    <.stack gap="inline" aria_label="Entity Properties">
                      <.kv_row
                        :if={@selected_entity.data["workspace"]}
                        label="Workspace"
                        value={@selected_entity.data["workspace"]}
                      />
                      <.kv_row
                        :if={@selected_entity.data["kind"]}
                        label="Kind"
                        value={@selected_entity.data["kind"]}
                      />
                      <.kv_row
                        :if={@selected_entity.data["description"]}
                        label="Description"
                        value={@selected_entity.data["description"]}
                      />
                      <.kv_row
                        :if={@selected_entity.data["statement"]}
                        label="Statement"
                        value={@selected_entity.data["statement"]}
                      />
                      <.kv_row
                        :if={@selected_entity.data["goal"]}
                        label="Goal"
                        value={@selected_entity.data["goal"]}
                      />
                      <.kv_row
                        :if={@selected_entity.data["property_class"]}
                        label="Property Class"
                        value={@selected_entity.data["property_class"]}
                      />
                      <.kv_row
                        :if={@selected_entity.data["conformance_bridge"]}
                        label="Conformance Bridge"
                        value={@selected_entity.data["conformance_bridge"]}
                        mono={true}
                      />
                      <.kv_row
                        :if={present_list?(@selected_entity.data["open_defeaters"])}
                        label="Open Defeaters"
                        value={Enum.join(@selected_entity.data["open_defeaters"], "; ")}
                      />
                      <.kv_row
                        :if={@selected_entity.data["owner_process"]}
                        label="Owner Process"
                        value={@selected_entity.data["owner_process"]}
                        mono={true}
                      />
                      <.kv_row
                        :if={@selected_entity.data["hosted_by"]}
                        label="Hosted By"
                        value={@selected_entity.data["hosted_by"]}
                        mono={true}
                      />
                      <.kv_row
                        :if={@selected_entity.data["intent_owner"]}
                        label="Intent Owner"
                        value={@selected_entity.data["intent_owner"]}
                      />
                      <.kv_row
                        :if={@selected_entity.data["owner"]}
                        label="Owner"
                        value={@selected_entity.data["owner"]}
                      />
                      <.kv_row
                        :if={present_list?(@selected_entity.data["bound_to"])}
                        label="Bound To"
                        value={Enum.join(@selected_entity.data["bound_to"], ", ")}
                        mono={true}
                      />
                      <.kv_row
                        :if={present_list?(@selected_entity.data["supervised_children"])}
                        label="Supervised Children"
                        value={Enum.join(@selected_entity.data["supervised_children"], ", ")}
                        mono={true}
                      />
                    </.stack>
                  </:details>
                </.card>
              <% else %>
                <.split gap="default" columns="two" aria_label="System Spine Overview">
                  <.section title={"Processes (#{length(@processes)})"} aria_label="Processes Section">
                    <.list_group>
                      <.list_item :for={{id, proc} <- @processes}>
                        <.button
                          phx_click="select_node"
                          phx_value_id={id}
                          aria_label={"Zoom into #{id}"}
                        >
                          {id}
                        </.button>
                        <.badge tone="info">{proc["workspace"]} · {proc["kind"]}</.badge>
                      </.list_item>
                    </.list_group>
                  </.section>

                  <.section
                    title={"Backing Services (#{length(@backing_services)})"}
                    aria_label="Backing Services Section"
                  >
                    <.list_group>
                      <.list_item :for={{id, svc} <- @backing_services}>
                        <.button
                          phx_click="select_node"
                          phx_value_id={id}
                          aria_label={"Zoom into #{id}"}
                        >
                          {id}
                        </.button>
                        <.badge tone="neutral">{svc["kind"]}</.badge>
                      </.list_item>
                    </.list_group>
                  </.section>

                  <.section title={"Stores (#{length(@stores)})"} aria_label="Stores Section">
                    <.list_group>
                      <.list_item :for={{id, store} <- @stores}>
                        <.button
                          phx_click="select_node"
                          phx_value_id={id}
                          aria_label={"Zoom into #{id}"}
                        >
                          {id}
                        </.button>
                        <.cluster gap="inline">
                          <.badge tone={role_tone(store["role"])}>role: {store["role"]}</.badge>
                          <.badge tone="neutral">scope: {store["scope"]}</.badge>
                        </.cluster>
                      </.list_item>
                    </.list_group>
                  </.section>

                  <.section
                    title={"Control Surfaces (#{length(@surfaces)})"}
                    aria_label="Control Surfaces Section"
                  >
                    <.list_group>
                      <.list_item :for={{id, surf} <- @surfaces}>
                        <.button
                          phx_click="select_node"
                          phx_value_id={id}
                          aria_label={"Zoom into #{id}"}
                        >
                          {id}
                        </.button>
                        <.badge tone="neutral">{surf["kind"]}</.badge>
                      </.list_item>
                    </.list_group>
                  </.section>
                </.split>
              <% end %>
            <% end %>
          </.section>
        </:summary>

        <:metadata>
          <.section
            title={
              if @selected_entity,
                do: "Linked Assumptions (#{length(@linked_assumptions)})",
                else: "Assumptions (#{length(@assumptions)})"
            }
            aria_label="Assumptions Section"
          >
            <% visible_assumptions =
              if @selected_entity, do: @linked_assumptions, else: @assumptions %>
            <%= if visible_assumptions == [] do %>
              <.empty_state message="No linked assumptions for this entity." />
            <% else %>
              <.list_group>
                <.list_item :for={{id, assumption} <- visible_assumptions}>
                  <.button
                    phx_click="select_node"
                    phx_value_id={id}
                    aria_label={"Zoom into #{id}"}
                  >
                    {id}
                  </.button>
                  <.badge tone={assumption_tone(assumption["status"])}>
                    {assumption["status"]} · {assumption["owner"]}
                  </.badge>
                </.list_item>
              </.list_group>
            <% end %>
          </.section>
        </:metadata>

        <:related>
          <.section
            title={
              if @selected_entity,
                do: "Linked GSN Claims (#{length(@linked_claims)})",
                else: "GSN Claims (#{length(@claims)})"
            }
            aria_label="GSN Claims Section"
          >
            <% visible_claims = if @selected_entity, do: @linked_claims, else: @claims %>
            <%= if visible_claims == [] do %>
              <.empty_state message="No linked GSN claims for this entity." />
            <% else %>
              <.list_group>
                <.list_item
                  :for={{id, claim} <- visible_claims}
                  tone={if present_list?(claim["open_defeaters"]), do: "danger", else: "success"}
                >
                  <.button
                    phx_click="select_node"
                    phx_value_id={id}
                    aria_label={"Zoom into #{id}"}
                  >
                    {id}
                  </.button>
                  <.cluster gap="inline">
                    <.badge tone="info">req: {claim["required_evidence"]}</.badge>
                    <.badge tone="success">obs: {claim["observed_evidence"]}</.badge>
                    <.badge
                      :if={present_list?(claim["open_defeaters"])}
                      tone="danger"
                    >
                      defeaters: {length(claim["open_defeaters"])}
                    </.badge>
                  </.cluster>
                </.list_item>
              </.list_group>
            <% end %>
          </.section>
        </:related>
      </.index_detail>
    </.inset>
    """
  end

  defp normalize_loaded_model({:ok, model}) when is_map(model) and map_size(model) > 0 do
    {model, nil}
  end

  defp normalize_loaded_model({:ok, _empty}) do
    {%{}, "System model snapshot is empty."}
  end

  defp normalize_loaded_model({:error, reason}) do
    {%{}, to_string(reason)}
  end

  defp normalize_loaded_model(model) when is_map(model) and map_size(model) > 0 do
    {model, nil}
  end

  defp normalize_loaded_model(_other) do
    {%{}, "System model snapshot is unavailable."}
  end

  defp load_system_model do
    case System.get_env("TAU_SYSTEM_MODEL_JSON") do
      path when is_binary(path) and path != "" ->
        load_system_model_json_file(path)

      _ ->
        load_system_model_from_cue()
    end
  end

  defp load_system_model_json_file(path) do
    with {:ok, raw} <- File.read(path),
         {:ok, decoded} when is_map(decoded) <- Jason.decode(raw) do
      {:ok, decoded}
    else
      {:error, reason} -> {:error, "Failed to load TAU_SYSTEM_MODEL_JSON: #{inspect(reason)}"}
      _ -> {:error, "TAU_SYSTEM_MODEL_JSON did not decode to a JSON object."}
    end
  end

  defp load_system_model_from_cue do
    schemas_dir = Path.join(@repo_root, "schemas")

    cond do
      System.find_executable("cue") == nil ->
        {:error, "System model export unavailable: `cue` executable not found."}

      not File.dir?(schemas_dir) ->
        {:error, "System model export unavailable: schemas directory not found."}

      true ->
        run_cue_export()
    end
  end

  defp run_cue_export do
    case System.cmd("cue", ["export", "./schemas", "-e", "system_model", "--out", "json"],
           cd: @repo_root
         ) do
      {json, 0} ->
        case Jason.decode(json) do
          {:ok, decoded} when is_map(decoded) -> {:ok, decoded}
          _ -> {:error, "System model export produced invalid JSON."}
        end

      {_output, status} ->
        {:error, "System model export exited with status #{status}."}
    end
  rescue
    e in ErlangError ->
      {:error, "System model export failed: #{Exception.message(e)}"}
  end

  defp sorted_entries(model, section) when is_map(model) do
    case Map.get(model, section) do
      entries when is_map(entries) -> Enum.sort_by(entries, fn {id, _} -> id end)
      _ -> []
    end
  end

  defp sorted_entries(_model, _section), do: []

  defp find_entity(model, spine_id) when is_map(model) and is_binary(spine_id) do
    sections = [
      {"processes", "process"},
      {"backing_services", "backing_service"},
      {"stores", "store"},
      {"surfaces", "surface"},
      {"assumptions", "assumption"},
      {"claims", "claim"}
    ]

    Enum.find_value(sections, fn {key, category} ->
      with section when is_map(section) <- Map.get(model, key),
           data when is_map(data) <- Map.get(section, spine_id) do
        %{id: spine_id, category: category, data: data}
      else
        _ -> nil
      end
    end)
  end

  defp find_entity(_model, _spine_id), do: nil

  defp find_linked_claims(claims, spine_id) do
    Enum.filter(claims, fn {claim_id, claim} ->
      claim_id == spine_id or
        spine_id in Map.get(claim, "subjects", []) or
        spine_id in Map.get(claim, "assumptions", [])
    end)
  end

  defp find_linked_assumptions(assumptions, selected_entity, linked_claims) do
    claim_assumption_ids =
      linked_claims
      |> Enum.flat_map(fn {_id, claim} -> Map.get(claim, "assumptions", []) end)
      |> MapSet.new()

    Enum.filter(assumptions, fn {id, _data} ->
      id == selected_entity.id or MapSet.member?(claim_assumption_ids, id)
    end)
  end

  defp present_list?(list) when is_list(list) and list != [], do: true
  defp present_list?(_), do: false

  defp role_tone("owner"), do: "accent"
  defp role_tone("outbox"), do: "info"
  defp role_tone("mirror"), do: "warn"
  defp role_tone(_), do: "neutral"

  defp assumption_tone("verified"), do: "success"
  defp assumption_tone("monitored"), do: "info"
  defp assumption_tone(_), do: "warn"
end
