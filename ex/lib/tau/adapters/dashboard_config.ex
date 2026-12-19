defmodule Tau.Adapters.DashboardConfig do
  @moduledoc """
  CUE schema-validated runtime loader for `config/dashboard/default.cue` (#543, #591).
  Validates against `schemas/dashboard.cue` (`#DashboardConfig`) via `cue vet` and `cue export`.
  """

  @behaviour Tau.Contracts.Dashboard.ConfigStore

  alias Tau.Contracts.Dashboard.{
    AttentionBudget,
    CardKind,
    Config,
    PolicyConfig,
    PolicyRule,
    ViewDef
  }

  @default_config_path "config/dashboard/default.cue"
  @default_schema_path "schemas/dashboard.cue"

  @impl true
  @spec load(String.t(), keyword()) :: {:ok, Config.t()} | {:error, term()}
  def load(path \\ @default_config_path, opts \\ []) when is_binary(path) do
    root = Keyword.get(opts, :root, File.cwd!())
    schema_opt = Keyword.get(opts, :schema_path, @default_schema_path)

    with {:ok, resolved_config, work_root} <- resolve_file(path, root),
         {:ok, resolved_schema, _} <- resolve_file(schema_opt, work_root),
         {:ok, exported_json} <- cue_export_raw(resolved_config, work_root),
         :ok <- cue_vet_json(resolved_schema, exported_json, work_root),
         {:ok, payload} <- Jason.decode(exported_json) do
      {:ok, parse_config(payload)}
    end
  end

  defp resolve_file(path, root) do
    if Path.type(path) == :absolute do
      if File.regular?(path) do
        {:ok, path, root}
      else
        {:error, {:file_not_found, path}}
      end
    else
      find_upward(path, Path.expand(root))
    end
  end

  defp find_upward(rel_path, dir) do
    candidate = Path.join(dir, rel_path)

    if File.regular?(candidate) do
      {:ok, candidate, dir}
    else
      parent = Path.dirname(dir)

      if parent == dir do
        {:error, {:file_not_found, candidate}}
      else
        find_upward(rel_path, parent)
      end
    end
  end

  defp cue_export_raw(config_path, cwd) do
    case System.cmd(
           "cue",
           ["export", config_path, "--out", "json"],
           cd: cwd,
           stderr_to_stdout: true
         ) do
      {out, 0} -> {:ok, out}
      {out, status} -> {:error, {:cue_export_failed, status, String.trim(out)}}
    end
  end

  defp cue_vet_json(schema_path, json_body, cwd) do
    tmp_json =
      Path.join(System.tmp_dir!(), "tau_dash_vet_#{System.unique_integer([:positive])}.json")

    try do
      File.write!(tmp_json, json_body)

      case System.cmd(
             "cue",
             ["vet", "-c", "-d", "#DashboardConfig", schema_path, tmp_json],
             cd: cwd,
             stderr_to_stdout: true
           ) do
        {_out, 0} -> :ok
        {out, status} -> {:error, {:cue_vet_failed, status, String.trim(out)}}
      end
    after
      File.rm(tmp_json)
    end
  end

  defp parse_config(payload) do
    %Config{
      card_kinds: Enum.map(Map.get(payload, "card_kinds", []), &parse_card_kind/1),
      views: Enum.map(Map.get(payload, "views", []), &parse_view/1),
      attention_budget: parse_budget(Map.get(payload, "attention_budget", %{})),
      card_policy: parse_policy(Map.get(payload, "card_policy", %{}))
    }
  end

  defp parse_card_kind(raw) do
    %CardKind{
      kind: raw["kind"],
      intent: parse_intent(raw["intent"]),
      required_edges: Enum.map(raw["required_edges"] || [], &parse_edge/1),
      optional_edges: Enum.map(raw["optional_edges"] || [], &parse_edge/1),
      required_evidence: raw["required_evidence"] || [],
      max_above_fold: raw["max_above_fold"] || 3
    }
  end

  defp parse_view(raw) do
    %ViewDef{
      id: raw["id"],
      title: raw["title"],
      default_channel: parse_channel(raw["default_channel"]),
      fold_linked_entities: Map.get(raw, "fold_linked_entities", true),
      concerns: raw["concerns"] || [],
      max_above_fold: raw["max_above_fold"] || 3
    }
  end

  defp parse_budget(raw) do
    slot_minutes = raw["slot_duration_minutes"] || 30
    rotation = raw["rotation_order"] || []

    targets =
      raw
      |> Map.get("concerns", [])
      |> Map.new(fn c -> {c["concern"], c["target_minutes"]} end)

    %AttentionBudget{
      slot_duration_minutes: slot_minutes,
      targets: targets,
      rotation_order: rotation,
      active_concern: List.first(rotation),
      remaining_minutes: slot_minutes
    }
  end

  defp parse_policy(raw) do
    rules =
      raw
      |> Map.get("policy_rules", [])
      |> Enum.map(fn r ->
        %PolicyRule{
          id: r["id"],
          kind: r["kind"],
          action: parse_policy_action(r["action"]),
          reason: r["reason"] || ""
        }
      end)

    %PolicyConfig{
      forbidden_kinds: raw["forbidden_kinds"] || [],
      policy_rules: rules,
      required_evidence: raw["required_evidence"] || %{}
    }
  end

  defp parse_channel("recommended"), do: :recommended
  defp parse_channel(_), do: :my_order

  defp parse_intent("triage"), do: :triage
  defp parse_intent("review"), do: :review
  defp parse_intent("approve"), do: :approve
  defp parse_intent("draft-yes"), do: :"draft-yes"
  defp parse_intent("resolve"), do: :resolve
  defp parse_intent("acknowledge"), do: :acknowledge
  defp parse_intent(other), do: other

  defp parse_edge("ticket"), do: :ticket
  defp parse_edge("pr"), do: :pr
  defp parse_edge("owner"), do: :owner
  defp parse_edge("stack"), do: :stack
  defp parse_edge("evidence"), do: :evidence

  defp parse_policy_action("settle"), do: :settle
  defp parse_policy_action("refuse"), do: :refuse
  defp parse_policy_action("require_draft_yes"), do: :require_draft_yes
end
