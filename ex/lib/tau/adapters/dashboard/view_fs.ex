defmodule Tau.Adapters.Dashboard.ViewFs do
  @moduledoc """
  Filesystem JSON adapter implementing `Tau.Contracts.Dashboard.ViewStore`.
  """

  @behaviour Tau.Contracts.Dashboard.ViewStore

  alias Tau.Contracts.Dashboard.ViewDef

  @impl true
  def load_views(dir) when is_binary(dir) do
    case File.ls(dir) do
      {:ok, entries} ->
        views =
          entries
          |> Enum.filter(&String.ends_with?(&1, ".json"))
          |> Enum.sort()
          |> Enum.map(fn file ->
            dir |> Path.join(file) |> File.read!() |> decode_view()
          end)

        {:ok, views}

      {:error, :enoent} ->
        {:ok, []}

      {:error, reason} ->
        {:error, reason}
    end
  end

  @impl true
  def save_view(dir, %ViewDef{} = view) when is_binary(dir) do
    File.mkdir_p!(dir)

    encoded =
      %{
        "id" => view.id,
        "title" => view.title,
        "default_channel" => Atom.to_string(view.default_channel),
        "fold_linked_entities" => view.fold_linked_entities,
        "concerns" => view.concerns,
        "max_above_fold" => view.max_above_fold
      }
      |> :json.encode()
      |> IO.iodata_to_binary()

    File.write(Path.join(dir, "#{view.id}.json"), encoded <> "\n", [:utf8])
  end

  defp decode_view(raw) do
    data = :json.decode(raw)

    channel =
      case Map.get(data, "default_channel", "my_order") do
        "recommended" -> :recommended
        _ -> :my_order
      end

    %ViewDef{
      id: Map.fetch!(data, "id"),
      title: Map.fetch!(data, "title"),
      default_channel: channel,
      fold_linked_entities: Map.get(data, "fold_linked_entities", true),
      concerns: Map.get(data, "concerns", []),
      max_above_fold: Map.get(data, "max_above_fold", 3)
    }
  end
end
