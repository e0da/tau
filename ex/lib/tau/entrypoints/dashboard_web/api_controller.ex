defmodule Tau.Entrypoints.DashboardWeb.ApiController do
  @moduledoc """
  JSON HTTP endpoints for the thin Python CLI (`tau deck` / `tau dashboard`) (#543).
  """

  use Phoenix.Controller, formats: [:json]

  alias Tau.Composition.Dashboard
  alias Tau.Contracts.Dashboard.Card

  def create_intent(conn, params) do
    server = dashboard_server(conn)

    card = %Card{
      id: Map.fetch!(params, "id"),
      kind: Map.fetch!(params, "kind"),
      concern: Map.get(params, "concern", "ops"),
      title: Map.get(params, "title"),
      url: Map.get(params, "url"),
      weight: Map.get(params, "weight", 10),
      evidence: Map.get(params, "evidence", %{})
    }

    case Dashboard.admit_card(server, card) do
      {:ok, _state} ->
        conn |> put_status(:created) |> json(%{status: "admitted", card_id: card.id})

      {:settled, _state} ->
        conn |> put_status(:ok) |> json(%{status: "settled", card_id: card.id})

      {:refused, _state} ->
        conn |> put_status(:forbidden) |> json(%{status: "refused", card_id: card.id})

      {:error, {:validation_failed, missing}} ->
        conn |> put_status(:unprocessable_entity) |> json(%{status: "invalid", missing: missing})
    end
  end

  def validate_deck(conn, %{"cards" => raw_cards}) when is_list(raw_cards) do
    cards =
      Enum.map(raw_cards, fn raw ->
        %Card{
          id: Map.get(raw, "id", ""),
          kind: Map.get(raw, "kind", "review"),
          concern: Map.get(raw, "concern", "review"),
          title: Map.get(raw, "title"),
          url: Map.get(raw, "url"),
          evidence: Map.get(raw, "evidence", %{})
        }
      end)

    case Dashboard.validate_deck(cards) do
      :ok ->
        json(conn, %{valid: true, errors: []})

      {:error, errors} ->
        conn |> put_status(:unprocessable_entity) |> json(%{valid: false, errors: errors})
    end
  end

  def answer_card(conn, %{"id" => card_id, "answer" => answer} = params) do
    server = dashboard_server(conn)
    opts = if intent = Map.get(params, "intent"), do: [intent: intent], else: []

    case Dashboard.answer_card(server, card_id, answer, opts) do
      {:ok, _state} ->
        json(conn, %{status: "answered", card_id: card_id, answer: answer})

      {:error, :not_found} ->
        conn |> put_status(:not_found) |> json(%{error: "card_not_found"})
    end
  end

  defp dashboard_server(conn) do
    Map.get(
      conn.private,
      :dashboard_server,
      Application.get_env(:tau, :dashboard_server, Dashboard)
    )
  end
end
