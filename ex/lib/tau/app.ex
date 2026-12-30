defmodule Tau.App do
  @moduledoc """
  Hexagonal boundary for transport-agnostic application context modules (`ex/lib/tau/app/`).
  """

  use Boundary,
    top_level?: true,
    deps: [Tau.Contracts, Tau.Domain],
    exports: [DataAccess.Pipeline, FleetCi, Journal, Dashboard]
end
