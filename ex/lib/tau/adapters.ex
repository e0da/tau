defmodule Tau.Adapters do
  @moduledoc """
  Hexagonal boundary for outbound IO adapters (`ex/lib/tau/adapters/`).
  """

  use Boundary,
    top_level?: true,
    deps: [Tau.Contracts, Tau.Domain],
    exports: [
      FleetCi.Postgres,
      FleetCi.PublicationSweep,
      GitHubApp.CheckRuns,
      GitHubApp.Vault,
      Journal.AuthorityPolicy,
      Journal.Postgres,
      Journal.OutboxRelay,
      SeatPool.Memory,
      SeatPool.Postgres,
      Dashboard.LedgerJsonl,
      Dashboard.ViewFs,
      Dashboard.GenericForge,
      DashboardConfig
    ]
end
