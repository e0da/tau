defmodule Tau.Composition.Dashboard do
  @moduledoc """
  Composition root wiring `Tau.Adapters.DashboardState.Fs` and `Tau.Adapters.DashboardViews.Fs`
  for `Tau.Entrypoints.DashboardWeb` so entrypoints never import adapters directly.
  """

  alias Tau.Adapters.DashboardState.Fs, as: StateFs
  alias Tau.Adapters.DashboardViews.Fs, as: ViewsFs

  @state_name Tau.Dashboard.StateServer
  @views_name Tau.Dashboard.ViewsServer

  @spec state_server() :: atom()
  def state_server, do: @state_name

  @spec views_server() :: atom()
  def views_server, do: @views_name

  @spec child_specs(keyword()) :: [Supervisor.child_spec()]
  def child_specs(opts \\ []) do
    state_opts = Keyword.get(opts, :state_opts, []) |> Keyword.put_new(:name, @state_name)
    views_opts = Keyword.get(opts, :views_opts, []) |> Keyword.put_new(:name, @views_name)

    [
      {StateFs, state_opts},
      {ViewsFs, views_opts}
    ]
  end

  @spec list_records(GenServer.server()) :: [map()]
  def list_records(server \\ @state_name), do: StateFs.list(server)

  @spec subscribe_state(GenServer.server()) :: :ok
  def subscribe_state(server \\ @state_name), do: StateFs.subscribe(server)

  @spec list_views(GenServer.server()) :: [map()]
  def list_views(server \\ @views_name), do: ViewsFs.list(server)

  @spec subscribe_views(GenServer.server()) :: :ok
  def subscribe_views(server \\ @views_name), do: ViewsFs.subscribe(server)
end
