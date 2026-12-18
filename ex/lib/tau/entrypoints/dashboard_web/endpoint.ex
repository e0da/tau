defmodule Tau.Entrypoints.DashboardWeb.Endpoint do
  @moduledoc """
  Phoenix Endpoint for the tau Live Dashboard (`e0da/tau#543`), served via Bandit.
  """

  use Phoenix.Endpoint, otp_app: :tau

  @session_options [
    store: :cookie,
    key: "_tau_dashboard_key",
    signing_salt: "tau_dash_salt",
    same_site: "Lax"
  ]

  socket("/live", Phoenix.LiveView.Socket,
    websocket: [connect_info: [session: @session_options]],
    longpoll: false
  )

  plug(Plug.Session, @session_options)
  plug(Tau.Entrypoints.DashboardWeb.Router)
end
