defmodule Tau.Entrypoints.DashboardWeb.DashboardLiveTest do
  use ExUnit.Case, async: false

  import Phoenix.ConnTest
  import Phoenix.LiveViewTest

  alias Tau.Adapters.DashboardState.Fs, as: StateFs
  alias Tau.Adapters.DashboardViews.Fs, as: ViewsFs
  alias Tau.Composition.Dashboard
  alias Tau.Entrypoints.DashboardWeb.Endpoint

  @endpoint Endpoint
  @state_fixtures Path.expand("../../../../../schemas/conformance/dashboard-state", __DIR__)
  @view_fixture Path.expand(
                  "../../../../../schemas/conformance/dashboard-view/needs-maintainer.json",
                  __DIR__
                )

  setup do
    base = Path.join(System.tmp_dir!(), "tau_lv_#{System.unique_integer([:positive])}")
    state_dir = Path.join(base, "state")
    views_dir = Path.join(base, "views")

    for sub <- ~w(decision pr bug), do: File.mkdir_p!(Path.join(state_dir, sub))
    File.mkdir_p!(views_dir)

    File.cp!(
      Path.join(@state_fixtures, "decision-valid.json"),
      Path.join([state_dir, "decision", "dec-001.json"])
    )

    File.cp!(
      Path.join(@state_fixtures, "pr-valid.json"),
      Path.join([state_dir, "pr", "e0da__tau__541.json"])
    )

    File.cp!(
      Path.join(@state_fixtures, "bug-valid.json"),
      Path.join([state_dir, "bug", "linear__ENG-101.json"])
    )

    File.cp!(@view_fixture, Path.join(views_dir, "needs-maintainer.json"))

    start_supervised!(Endpoint)

    for spec <-
          Dashboard.child_specs(
            state_opts: [state_dir: state_dir, poll_interval_ms: :manual],
            views_opts: [views_dir: views_dir, poll_interval_ms: :manual]
          ) do
      start_supervised!(spec)
    end

    on_exit(fn -> File.rm_rf!(base) end)
    {:ok, state_dir: state_dir, views_dir: views_dir}
  end

  test "renders all 5 ARIA components, supports channel toggle/skip/act, and hot-reloads views",
       %{
         views_dir: views_dir
       } do
    {:ok, view, html} = live(build_conn(), "/")

    assert html =~ "Needs the Maintainer"
    assert html =~ ~s(aria-label="Catch-up Stack")
    assert html =~ ~s(aria-label="Decision Cards")
    assert html =~ ~s(aria-label="Ready PR Stacks")
    assert html =~ ~s(aria-label="Reviews Owed")
    assert html =~ ~s(aria-label="Open Bugs")
    assert html =~ "Approve stack #542 merge point"
    assert html =~ "1 of 3"

    # Toggle channel to My order and back to Recommended.
    view |> element("button", "My order") |> render_click()
    assert render(view) =~ ~s(aria-pressed="true")

    view |> element("button", "Recommended") |> render_click()
    assert render(view) =~ "Weight 100: Blocks downstream release"

    # Skip current card moves it to the back in My order.
    view |> element("button", "Skip / Later") |> render_click()
    assert render(view) =~ "PR Stack e0da/tau#542"

    # Act on current card dismisses it and updates counter.
    view |> element("button", "Act / Done") |> render_click()
    assert render(view) =~ "1 of 2"

    # Live view hot-reload: edit view JSON on disk and refresh views server.
    updated_view =
      @view_fixture
      |> File.read!()
      |> JSON.decode!()
      |> Map.put("title", "Hot Reloaded Maintainer View")

    File.write!(Path.join(views_dir, "needs-maintainer.json"), JSON.encode!(updated_view))
    ViewsFs.refresh(Dashboard.views_server())
    assert render(view) =~ "Hot Reloaded Maintainer View"

    # Live state refresh propagates to LiveView.
    StateFs.refresh(Dashboard.state_server())
    assert render(view) =~ "Hot Reloaded Maintainer View"
  end
end
