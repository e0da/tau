defmodule Tau.Adapters.Dashboard.LedgerJsonl do
  @moduledoc """
  Append-only JSONL file adapter implementing `Tau.Contracts.Dashboard.LedgerStore`.
  """

  @behaviour Tau.Contracts.Dashboard.LedgerStore

  alias Tau.Contracts.Dashboard.LedgerEvent

  @impl true
  def append(path, %LedgerEvent{} = event) when is_binary(path) do
    File.mkdir_p!(Path.dirname(path))

    line =
      %{
        "type" => event.type,
        "ts" => event.ts,
        "concern" => event.concern,
        "card_id" => event.card_id,
        "payload" => stringify_keys(event.payload)
      }
      |> :json.encode()
      |> IO.iodata_to_binary()

    File.write(path, line <> "\n", [:append, :utf8])
  end

  @impl true
  def read_all(path) when is_binary(path) do
    case File.read(path) do
      {:ok, content} ->
        events =
          content
          |> String.split("\n", trim: true)
          |> Enum.map(&decode_event/1)

        {:ok, events}

      {:error, :enoent} ->
        {:ok, []}

      {:error, reason} ->
        {:error, reason}
    end
  end

  defp decode_event(line) do
    data = :json.decode(line)

    %LedgerEvent{
      type: Map.fetch!(data, "type"),
      ts: Map.fetch!(data, "ts"),
      concern: Map.get(data, "concern"),
      card_id: Map.get(data, "card_id"),
      payload: Map.get(data, "payload", %{})
    }
  end

  defp stringify_keys(map) when is_map(map) do
    Map.new(map, fn
      {k, v} when is_atom(k) -> {Atom.to_string(k), stringify_keys(v)}
      {k, v} -> {k, stringify_keys(v)}
    end)
  end

  defp stringify_keys(list) when is_list(list), do: Enum.map(list, &stringify_keys/1)

  defp stringify_keys(atom) when is_atom(atom) and not is_boolean(atom) and not is_nil(atom),
    do: Atom.to_string(atom)

  defp stringify_keys(other), do: other
end
