defmodule Tau.Entrypoints.DashboardWeb.Router do
  @moduledoc """
  Phoenix Router for the tau Live Dashboard (`e0da/tau#543`).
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

  scope "/", Tau.Entrypoints.DashboardWeb do
    pipe_through(:browser)

    live("/", DashboardLive, :index)
    live("/views/:view_id", DashboardLive, :show)
  end
end
