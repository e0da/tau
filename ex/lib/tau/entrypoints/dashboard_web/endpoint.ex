defmodule Tau.Entrypoints.DashboardWeb.Endpoint do
  @moduledoc """
  Phoenix Endpoint for the Live Dashboard and Attention Deck (#543).
  """

  use Phoenix.Endpoint, otp_app: :tau

  @session_options [
    store: :cookie,
    key: "_tau_dashboard_key",
    signing_salt: "tau_dashboard_salt"
  ]

  socket("/live", Phoenix.LiveView.Socket,
    websocket: [connect_info: [session: @session_options]],
    longpoll: false
  )

  plug(Plug.Static,
    at: "/assets",
    from: {:phoenix, "priv/static"},
    only: ~w(phoenix.min.js)
  )

  plug(Plug.Static,
    at: "/assets",
    from: {:phoenix_live_view, "priv/static"},
    only: ~w(phoenix_live_view.min.js)
  )

  plug(Plug.Parsers,
    parsers: [:urlencoded, :multipart, :json],
    pass: ["*/*"],
    json_decoder: Jason
  )

  plug(Plug.MethodOverride)
  plug(Plug.Head)
  plug(Plug.Session, @session_options)
  plug(Tau.Entrypoints.DashboardWeb.Router)
end
