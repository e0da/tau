defmodule Tau.Entrypoints do
  @moduledoc """
  Hexagonal boundary for inbound entrypoints and OTP supervision (`ex/lib/tau/entrypoints/`).
  Never imports `Tau.Adapters` directly.
  """

  use Boundary,
    top_level?: true,
    deps: [Tau.Contracts, Tau.Composition],
    exports: [
      Journal.Supervisor,
      Journal.Router,
      DashboardWeb.Endpoint,
      DashboardWeb.Router,
      DashboardWeb.Layouts,
      DashboardWeb.DashboardLive,
      DashboardWeb.JournalLive,
      DashboardWeb.ModelRoomLive,
      DashboardWeb.ApiController,
      DashboardWeb.UI.Primitives,
      DashboardWeb.UI.Components,
      DashboardWeb.UI.Patterns
    ]
end
