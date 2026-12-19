defmodule Tau.Adapters.Dashboard.GenericForge do
  @moduledoc """
  Generic data-driven adapter implementing `ForgeResolver` and `TrackerResolver`.
  Accepts a source map (`%{prs: [...], tickets: [...], entities: %{...}}`) so
  overlays can plug in any forge or tracker without hardcoding provider names.
  """

  @behaviour Tau.Contracts.Dashboard.ForgeResolver
  @behaviour Tau.Contracts.Dashboard.TrackerResolver

  @impl Tau.Contracts.Dashboard.ForgeResolver
  def fetch_pull_requests(%{prs: prs}) when is_list(prs), do: {:ok, prs}
  def fetch_pull_requests(_), do: {:ok, []}

  @impl Tau.Contracts.Dashboard.ForgeResolver
  def fetch_entity(%{entities: entities}, kind, id) when is_map(entities) do
    case Map.fetch(entities, {kind, id}) do
      {:ok, entity} -> {:ok, entity}
      :error -> {:error, :not_found}
    end
  end

  def fetch_entity(_, _kind, _id), do: {:error, :not_found}

  @impl Tau.Contracts.Dashboard.TrackerResolver
  def fetch_tickets(%{tickets: tickets}) when is_list(tickets), do: {:ok, tickets}
  def fetch_tickets(_), do: {:ok, []}

  @impl Tau.Contracts.Dashboard.TrackerResolver
  def fetch_ticket(%{tickets: tickets}, id) when is_list(tickets) do
    case Enum.find(tickets, &(&1.id == id)) do
      nil -> {:error, :not_found}
      ticket -> {:ok, ticket}
    end
  end

  def fetch_ticket(_, _id), do: {:error, :not_found}
end
