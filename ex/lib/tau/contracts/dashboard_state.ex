defmodule Tau.Contracts.DashboardState do
  @moduledoc """
  Port for reading and subscribing to Live Dashboard tracked-state records (`e0da/tau#543`).

  Slice 1 reads a local tracked-state directory (`TAU_DASHBOARD_STATE_DIR`) via
  `Tau.Adapters.DashboardState.Fs`; later slices swap to NATS JetStream `bus.state` KV
  without changing views or components.
  """

  @type state_record :: %{required(String.t()) => term()}

  @callback list(server :: GenServer.server()) :: [state_record()]
  @callback get(server :: GenServer.server(), key :: String.t()) :: {:ok, state_record()} | :error
  @callback subscribe(server :: GenServer.server()) :: :ok

  @valid_kinds ~w(decision pr bug)

  @doc """
  Returns true when a decoded JSON map has the required dashboard envelope fields.
  """
  @spec valid_envelope?(term()) :: boolean()
  def valid_envelope?(%{
        "schema_version" => "1",
        "key" => key,
        "kind" => kind,
        "updated_at" => updated_at,
        "source" => source,
        "visibility" => visibility,
        "data" => data
      })
      when is_binary(key) and kind in @valid_kinds and is_binary(updated_at) and
             is_binary(source) and is_binary(visibility) and is_map(data) do
    String.starts_with?(key, kind <> "/")
  end

  def valid_envelope?(_other), do: false
end
