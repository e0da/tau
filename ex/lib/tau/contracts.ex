defmodule Tau.Contracts do
  @moduledoc """
  Hexagonal boundary for pure, Sans-IO contracts (`ex/lib/tau/contracts/`).
  """

  use Boundary,
    top_level?: true,
    deps: [],
    exports: [DataAccess, DashboardState, DashboardViews, Journal]
end
