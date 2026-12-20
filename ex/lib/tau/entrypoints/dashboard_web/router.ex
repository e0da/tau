defmodule Tau.Entrypoints.DashboardWeb.Router do
  @moduledoc """
  Phoenix Router for the Live Dashboard LiveView and thin-CLI JSON API (#543).
  """

  use Phoenix.Router, helpers: false
  import Phoenix.LiveView.Router

  pipeline :browser do
    plug(:accepts, ["html"])
    plug(:fetch_session)
    plug(:fetch_live_flash)
    plug(:put_root_layout, html: {Tau.Entrypoints.DashboardWeb.Layouts, :root})
    plug(:protect_from_forgery)
    plug(:put_secure_browser_headers)
  end

  pipeline :api do
    plug(:accepts, ["json"])
  end

  scope "/", Tau.Entrypoints.DashboardWeb do
    pipe_through(:browser)

    live("/", DashboardLive, :index)
    live("/journal", JournalLive, :index)
    live("/model", ModelRoomLive, :index)
  end

  scope "/api", Tau.Entrypoints.DashboardWeb do
    pipe_through(:api)

    post("/intents", ApiController, :create_intent)
    post("/deck/validate", ApiController, :validate_deck)
    post("/cards/:id/answer", ApiController, :answer_card)
  end
end
