defmodule Tau.Adapters do
  @moduledoc """
  Hexagonal boundary for outbound IO adapters (`ex/lib/tau/adapters/`).
  """

  use Boundary,
    top_level?: true,
    deps: [Tau.Contracts],
    exports: [DashboardState.Fs, Journal.Postgres, Journal.OutboxRelay]
end
