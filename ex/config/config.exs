import Config

config :tau, Tau.Entrypoints.DashboardWeb.Endpoint,
  adapter: Bandit.PhoenixAdapter,
  http: [ip: {127, 0, 0, 1}, port: 4000],
  secret_key_base: String.duplicate("a", 64),
  live_view: [signing_salt: "tau_dash_lv"],
  render_errors: [formats: [html: Phoenix.Controller], layout: false],
  server: false

config :phoenix, :json_library, JSON
