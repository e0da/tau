defmodule Tau.Entrypoints.Journal.Supervisor do
  @moduledoc """
  OTP supervisor for the `tau` durable journal service (`#403`).
  """

  use Supervisor

  alias Tau.App.Journal

  @spec start_link(keyword()) :: Supervisor.on_start()
  def start_link(opts) do
    {name, opts} = Keyword.pop(opts, :name)
    Supervisor.start_link(__MODULE__, opts, name: name)
  end

  @impl true
  def init(opts) do
    children = [
      Journal.relay_child_spec(opts)
    ]

    Supervisor.init(children, strategy: :one_for_one)
  end
end
