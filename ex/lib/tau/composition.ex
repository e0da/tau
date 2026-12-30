defmodule Tau.Composition do
  @moduledoc """
  Composition root wiring `Tau.Adapters` into `Tau.App` for `Tau.Entrypoints` (TEP-0004).
  """

  use Boundary,
    top_level?: true,
    deps: [Tau.Contracts, Tau.Domain, Tau.App, Tau.Adapters],
    exports: [FleetCi, Journal, Dashboard]
end
