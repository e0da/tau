defmodule Tau.Contracts.DashboardViews do
  @moduledoc """
  Port for reading and hot-reloading declarative Live Dashboard view definitions (`e0da/tau#543`).
  """

  @type view_def :: %{required(String.t()) => term()}

  @callback list(server :: GenServer.server()) :: [view_def()]
  @callback get(server :: GenServer.server(), view_id :: String.t()) :: {:ok, view_def()} | :error
  @callback subscribe(server :: GenServer.server()) :: :ok

  @doc """
  Returns true when a decoded map has the required dashboard view definition fields.
  """
  @spec valid_view?(term()) :: boolean()
  def valid_view?(%{
        "schema_version" => "1",
        "id" => id,
        "title" => title,
        "sections" => sections
      })
      when is_binary(id) and id != "" and is_binary(title) and title != "" and
             is_list(sections) and sections != [] do
    true
  end

  def valid_view?(_other), do: false
end
