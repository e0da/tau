defmodule Tau.DashboardConfigTest do
  use ExUnit.Case, async: true

  alias Tau.Adapters.DashboardConfig
  alias Tau.App.Dashboard, as: App
  alias Tau.Composition.Dashboard, as: Comp

  @repo_root Path.expand("../../..", __DIR__)
  @default_config Path.join(@repo_root, "config/dashboard/default.cue")

  test "loads production config/dashboard/default.cue against schemas/dashboard.cue" do
    assert {:ok, config} = DashboardConfig.load()
    assert [%{kind: "pr_review", intent: :review}] = config.card_kinds
    assert [%{id: "default", default_channel: :my_order}] = config.views
    assert config.attention_budget.slot_duration_minutes == 30
    assert config.attention_budget.rotation_order == ["delivery"]
    assert config.card_policy.required_evidence == %{"pr_review" => ["ci_green"]}
  end

  test "editing a copied CUE dashboard config drives runtime DeckState channel and budget" do
    tmp_dir = Path.join(System.tmp_dir!(), "tau_dash_cfg_#{System.unique_integer([:positive])}")
    File.mkdir_p!(tmp_dir)
    on_exit(fn -> File.rm_rf!(tmp_dir) end)

    tmp_config = Path.join(tmp_dir, "custom_dashboard.cue")
    ledger_path = Path.join(tmp_dir, "ledger.jsonl")

    edited =
      @default_config
      |> File.read!()
      |> String.replace(
        ~s(default_channel:      "my_order"),
        ~s(default_channel:      "recommended")
      )
      |> String.replace("slot_duration_minutes: 30", "slot_duration_minutes: 45")
      |> String.replace(
        ~s(title:                "Attention Deck"),
        ~s(title:                "Custom Deck")
      )

    File.write!(tmp_config, edited)

    assert {:ok, loaded} = App.load_config(DashboardConfig, tmp_config, root: @repo_root)
    assert hd(loaded.views).default_channel == :recommended
    assert loaded.attention_budget.slot_duration_minutes == 45

    {:ok, pid} =
      Comp.start_link(
        name: :"dash_cfg_test_#{System.unique_integer([:positive])}",
        ledger_path: ledger_path,
        config_path: tmp_config,
        root: @repo_root
      )

    state = Comp.get_state(pid)
    assert state.active_channel == :recommended
    assert state.view.title == "Custom Deck"
    assert state.budget.slot_duration_minutes == 45
    assert state.budget.remaining_minutes == 45
  end

  test "rejects invalid CUE dashboard config via cue vet" do
    tmp_dir = Path.join(System.tmp_dir!(), "tau_dash_bad_#{System.unique_integer([:positive])}")
    File.mkdir_p!(tmp_dir)
    on_exit(fn -> File.rm_rf!(tmp_dir) end)

    bad_config = Path.join(tmp_dir, "bad.cue")
    File.write!(bad_config, "unknown_field: 123\n")

    assert {:error, {:cue_vet_failed, _status, _msg}} =
             DashboardConfig.load(bad_config, root: @repo_root)
  end
end
