defmodule Tau.Domain do
  @moduledoc """
  Hexagonal boundary for pure, Sans-IO domain logic (`ex/lib/tau/domain/`).
  Depends only on `Tau.Contracts`.
  """

  use Boundary,
    top_level?: true,
    deps: [Tau.Contracts],
    exports: [Journal, Stepper, Dashboard, GithubEvent, {CapabilitySeat, []}]
end
