defmodule Tau.Entrypoints do
  @moduledoc """
  Hexagonal boundary for inbound entrypoints and OTP supervision (`ex/lib/tau/entrypoints/`).
  Never imports `Tau.Adapters` directly.
  """

  use Boundary,
    top_level?: true,
    deps: [Tau.Contracts, Tau.Domain, Tau.App],
    exports: [Journal.Supervisor, Journal.Router]
end
