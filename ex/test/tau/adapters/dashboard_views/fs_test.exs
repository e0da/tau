defmodule Tau.Adapters.DashboardViews.FsTest do
  use ExUnit.Case, async: true

  alias Tau.Adapters.DashboardViews.Fs
  alias Tau.Contracts.DashboardViews

  @view_fixture Path.expand(
                  "../../../../../schemas/conformance/dashboard-view/needs-maintainer.json",
                  __DIR__
                )

  setup do
    tmp_dir =
      Path.join(System.tmp_dir!(), "tau_dashboard_views_#{System.unique_integer([:positive])}")

    File.mkdir_p!(tmp_dir)
    on_exit(fn -> File.rm_rf!(tmp_dir) end)
    {:ok, views_dir: tmp_dir}
  end

  test "valid_view?/1 validates required view fields" do
    view = @view_fixture |> File.read!() |> JSON.decode!()
    assert DashboardViews.valid_view?(view)
    refute DashboardViews.valid_view?(Map.put(view, "sections", []))
    refute DashboardViews.valid_view?(:invalid)
  end

  test "loads JSON and YAML views and hot-reloads on file change", %{views_dir: dir} do
    File.cp!(@view_fixture, Path.join(dir, "needs-maintainer.json"))
    {:ok, pid} = Fs.start_link(views_dir: dir, poll_interval_ms: 25)

    assert [%{"id" => "needs-maintainer"}] = Fs.list(pid)
    assert {:ok, %{"title" => "Needs the Maintainer"}} = Fs.get(pid, "needs-maintainer")
    assert :error = Fs.get(pid, "missing")

    assert :ok = Fs.subscribe(pid)

    yaml_path = Path.join(dir, "ops.yaml")

    File.write!(yaml_path, """
    schema_version: "1"
    id: ops
    title: Ops Board
    sections:
      - id: bugs
        title: Bugs
        component: bug_table
        query:
          kind: bug
    """)

    assert_receive {:dashboard_views_updated, views}, 500
    assert Enum.map(views, & &1["id"]) == ["needs-maintainer", "ops"]

    # No-op refresh does not broadcast.
    assert length(Fs.refresh(pid)) == 2
    refute_receive {:dashboard_views_updated, _}, 50
  end

  test "handles nil views_dir gracefully" do
    {:ok, pid} = Fs.start_link(views_dir: nil, poll_interval_ms: :manual)
    assert Fs.list(pid) == []
  end
end
