defmodule Tau.Entrypoints.Journal.Supervisor do
  @moduledoc """
  OTP supervisor for the `tau` durable journal service (`#403`).
  """

  use Supervisor

  alias Tau.Composition.Journal

  @spec start_link(keyword()) :: Supervisor.on_start()
  def start_link(opts) do
    {name, opts} = Keyword.pop(opts, :name)
    Supervisor.start_link(__MODULE__, opts, name: name)
  end

  @impl true
  def init(opts) do
    {relay_name, relay_opts} = Keyword.pop(opts, :relay_name)
    relay_opts = if relay_name, do: Keyword.put(relay_opts, :name, relay_name), else: relay_opts

    children = [
      Journal.relay_child_spec(relay_opts)
    ]

    Supervisor.init(children, strategy: :one_for_one)
  end
end
