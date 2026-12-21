defmodule Tau.Adapters do
  @moduledoc """
  Hexagonal boundary for outbound IO adapters (`ex/lib/tau/adapters/`).
  """

  use Boundary,
    top_level?: true,
    deps: [Tau.Contracts, Tau.Domain],
    exports: [
      Journal.Postgres,
      Journal.OutboxRelay,
      Dashboard.LedgerJsonl,
      Dashboard.ViewFs,
      Dashboard.GenericForge,
      DashboardConfig
    ]
end
