defmodule Tau.Adapters.DashboardState.FsTest do
  use ExUnit.Case, async: true

  alias Tau.Adapters.DashboardState.Fs
  alias Tau.Contracts.DashboardState

  @fixtures_dir Path.expand("../../../../../schemas/conformance/dashboard-state", __DIR__)

  setup do
    tmp_dir =
      Path.join(System.tmp_dir!(), "tau_dashboard_state_#{System.unique_integer([:positive])}")

    File.mkdir_p!(tmp_dir)
    on_exit(fn -> File.rm_rf!(tmp_dir) end)
    {:ok, state_dir: tmp_dir}
  end

  defp copy_fixture!(state_dir, kind, fixture_file, target_name) do
    kind_dir = Path.join(state_dir, kind)
    File.mkdir_p!(kind_dir)
    src = Path.join(@fixtures_dir, fixture_file)
    dst = Path.join(kind_dir, target_name)
    File.cp!(src, dst)
    dst
  end

  test "valid_envelope?/1 accepts valid records and rejects malformed maps" do
    raw = File.read!(Path.join(@fixtures_dir, "decision-valid.json"))
    record = JSON.decode!(raw)
    assert DashboardState.valid_envelope?(record)
    refute DashboardState.valid_envelope?(Map.put(record, "key", "bug/wrong-prefix"))
    refute DashboardState.valid_envelope?(%{"schema_version" => "2"})
    refute DashboardState.valid_envelope?(:not_a_map)
  end

  test "loads conformance fixtures, supports get/2, and ignores corrupt files", %{state_dir: dir} do
    copy_fixture!(dir, "decision", "decision-valid.json", "dec-001.json")
    copy_fixture!(dir, "pr", "pr-valid.json", "e0da__tau__541.json")
    copy_fixture!(dir, "bug", "bug-valid.json", "linear__ENG-101.json")
    File.write!(Path.join([dir, "bug", "corrupt.json"]), "{not valid json")

    {:ok, pid} = Fs.start_link(state_dir: dir, poll_interval_ms: :manual)

    records = Fs.list(pid)

    assert Enum.map(records, & &1["key"]) == [
             "bug/linear__ENG-101",
             "decision/dec-001",
             "pr/e0da__tau__541"
           ]

    assert {:ok, %{"kind" => "pr"}} = Fs.get(pid, "pr/e0da__tau__541")
    assert :error = Fs.get(pid, "pr/missing")
  end

  test "broadcasts live updates to subscribers on add and delete, and cleans up dead subscribers",
       %{
         state_dir: dir
       } do
    {:ok, pid} = Fs.start_link(state_dir: dir, poll_interval_ms: 25)
    assert Fs.list(pid) == []

    assert :ok = Fs.subscribe(pid)
    assert :ok = Fs.subscribe(pid)

    dead_sub =
      spawn(fn ->
        :ok = Fs.subscribe(pid)
      end)

    ref = Process.monitor(dead_sub)
    assert_receive {:DOWN, ^ref, :process, ^dead_sub, :normal}

    dst = copy_fixture!(dir, "decision", "decision-valid.json", "dec-001.json")
    assert_receive {:dashboard_state_updated, [%{"key" => "decision/dec-001"}]}, 500

    # No-op refresh does not emit duplicate update.
    assert [%{"key" => "decision/dec-001"}] = Fs.refresh(pid)
    refute_receive {:dashboard_state_updated, _}, 50

    File.rm!(dst)
    assert_receive {:dashboard_state_updated, []}, 500
  end

  test "handles nil state_dir gracefully" do
    {:ok, pid} = Fs.start_link(state_dir: nil, poll_interval_ms: :manual)
    assert Fs.list(pid) == []
  end
end
