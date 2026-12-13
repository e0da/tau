defmodule Tau.Entrypoints.Application do
  @moduledoc """
  OTP Application entrypoint for the `tau` Elixir workspace (`#403`).
  """

  use Application

  alias Tau.Entrypoints.Journal.Runtime

  @impl true
  def start(_type, _args) do
    children = Runtime.children_from_env(System.get_env())
    Supervisor.start_link(children, strategy: :one_for_one, name: Tau.Supervisor)
  end
end
