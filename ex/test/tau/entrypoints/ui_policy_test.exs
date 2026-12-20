defmodule Tau.Entrypoints.UIPolicyTest do
  use ExUnit.Case, async: true

  import Phoenix.Component, only: [sigil_H: 2]
  import Phoenix.LiveViewTest, only: [rendered_to_string: 1]

  alias Tau.Entrypoints.DashboardWeb.UI.{Components, Patterns, Primitives}

  @dashboard_web_dir Path.expand("../../../lib/tau/entrypoints/dashboard_web", __DIR__)
  @design_tokens_cue Path.expand("../../../../schemas/design_tokens.cue", __DIR__)
  @layout_primitives ~w(stack cluster frame split surface)

  defp max_nesting_depth_from_cue do
    content = File.read!(@design_tokens_cue)

    case Regex.run(~r/max_nesting_depth:\s*(\d+)/, content) do
      [_, digits] -> String.to_integer(digits)
      _ -> raise "Could not parse max_nesting_depth from #{@design_tokens_cue}"
    end
  end

  defp extract_heex_blocks(source) do
    Regex.scan(~r/~H"""(.*?)"""/s, source)
    |> Enum.map(fn [_, body] -> body end)
  end

  defp find_raw_styling_violations(source) do
    source
    |> extract_heex_blocks()
    |> Enum.flat_map(fn block ->
      Regex.scan(~r/\b(class|style)\s*=/, block)
      |> Enum.map(fn [match | _] -> String.trim(match) end)
    end)
  end

  defp find_global_attr_violations(source) do
    Regex.scan(~r/\battr\b[^\n]*:global\b/, source)
    |> Enum.map(&hd/1)
  end

  defp max_layout_primitive_depth(source) do
    primitive_pattern = Enum.join(@layout_primitives, "|")
    tag_regex = ~r/<(\/)?\.(#{primitive_pattern})\b([^>]*?)(\/)?>/s

    source
    |> extract_heex_blocks()
    |> Enum.map(fn block ->
      {_, max_depth} =
        Regex.scan(tag_regex, block)
        |> Enum.reduce({0, 0}, fn
          [_, "/", _name | _], {depth, peak} ->
            {max(depth - 1, 0), peak}

          [_, "", _name, _attrs, "/"], {depth, peak} ->
            {depth, max(peak, depth + 1)}

          [_, "", _name, _attrs], {depth, peak} ->
            next = depth + 1
            {next, max(peak, next)}
        end)

      max_depth
    end)
    |> Enum.max(fn -> 0 end)
  end

  defp find_raw_color_violations(source) do
    stripped = Regex.replace(~r/@(?:module)?doc\s+""".*?"""/s, source, "")

    Regex.scan(~r/(?:#[0-9a-fA-F]{3,8}\b|\b(?:rgb|rgba|hsl|oklch)\s*\()/i, stripped)
    |> Enum.map(&hd/1)
  end

  describe "executable UI policy linter on dashboard_web" do
    test "Rule 1: every *_live.ex outside ui/ has zero class= and zero style= in ~H templates" do
      live_files = Path.wildcard(Path.join(@dashboard_web_dir, "*_live.ex"))
      assert live_files != []

      for path <- live_files do
        violations = path |> File.read!() |> find_raw_styling_violations()
        assert violations == [], "Raw styling found in #{path}: #{inspect(violations)}"
      end
    end

    test "Rule 2: every module under ui/ has zero :global attr declarations" do
      ui_files = Path.wildcard(Path.join([@dashboard_web_dir, "ui", "**", "*.ex"]))
      assert ui_files != []

      for path <- ui_files do
        violations = path |> File.read!() |> find_global_attr_violations()
        assert violations == [], "Forbidden :global attr found in #{path}: #{inspect(violations)}"
      end
    end

    test "Rule 3: layout primitive nesting depth in every *_live.ex is <= max_nesting_depth" do
      limit = max_nesting_depth_from_cue()
      assert limit == 3

      for path <- Path.wildcard(Path.join(@dashboard_web_dir, "*_live.ex")) do
        depth = path |> File.read!() |> max_layout_primitive_depth()

        assert depth <= limit,
               "Layout primitive nesting depth #{depth} exceeds policy limit #{limit} in #{path}"
      end
    end

    test "Rule 4: no raw color literals (#hex, rgb, rgba, hsl, oklch) in dashboard_web Elixir files" do
      ex_files = Path.wildcard(Path.join([@dashboard_web_dir, "**", "*.ex"]))
      assert ex_files != []

      for path <- ex_files do
        violations = path |> File.read!() |> find_raw_color_violations()
        assert violations == [], "Raw color literals found in #{path}: #{inspect(violations)}"
      end
    end
  end

  describe "policy linter negative checks (catches synthetic violations)" do
    test "catches raw class= and style= in ~H templates" do
      bad_live = ~S'''
      def render(assigns) do
        ~H"""
        <div class="ad-hoc" style="color: red;">oops</div>
        """
      end
      '''

      assert find_raw_styling_violations(bad_live) == ["class=", "style="]
    end

    test "catches :global attr declarations in UI modules" do
      bad_ui = """
      attr :rest, :global, include: ~w(class style)
      """

      assert length(find_global_attr_violations(bad_ui)) == 1
    end

    test "catches layout primitive nesting exceeding max_nesting_depth" do
      deep_live = ~S'''
      def render(assigns) do
        ~H"""
        <.frame>
          <.stack>
            <.split>
              <.surface>
                too deep
              </.surface>
            </.split>
          </.stack>
        </.frame>
        """
      end
      '''

      assert max_layout_primitive_depth(deep_live) == 4
      assert max_layout_primitive_depth(deep_live) > max_nesting_depth_from_cue()
    end

    test "catches raw hex, rgb, rgba, hsl, and oklch color literals" do
      bad_css = """
      .a { color: #ff00aa; background: rgb(1, 2, 3); border-color: rgba(0,0,0,0.5); }
      .b { color: hsl(120, 50%, 50%); background: oklch(0.5 0.1 200); }
      """

      violations = find_raw_color_violations(bad_css)
      assert "#ff00aa" in violations
      assert Enum.any?(violations, &String.starts_with?(&1, "rgb("))
      assert Enum.any?(violations, &String.starts_with?(&1, "rgba("))
      assert Enum.any?(violations, &String.starts_with?(&1, "hsl("))
      assert Enum.any?(violations, &String.starts_with?(&1, "oklch("))
    end
  end

  describe "UI boundary primitives, components, and patterns" do
    test "renders primitives, components, and all three page patterns" do
      assigns = %{}

      primitives_html =
        rendered_to_string(~H"""
        <Primitives.cluster gap="default" justify="between">
          <Primitives.surface level="panel" padding="tight" radius="sm" border="default">
            <Components.badge tone="info">Badge</Components.badge>
            <Components.action_bar aria_label="Bar">
              <Components.empty_state message="Nothing here" />
            </Components.action_bar>
          </Primitives.surface>
        </Primitives.cluster>
        """)

      assert primitives_html =~ "tau-cluster--default"
      assert primitives_html =~ "tau-surface--panel"
      assert primitives_html =~ "Badge"
      assert primitives_html =~ "Nothing here"

      index_html =
        rendered_to_string(~H"""
        <Patterns.index_detail aria_label="Index">
          <:heading>PR #1</:heading>
          <:summary>Ready</:summary>
          <:metadata>abc123</:metadata>
          <:related>Metrics</:related>
        </Patterns.index_detail>
        """)

      assert index_html =~ "PR #1"
      assert index_html =~ "Metrics"

      timeline_html =
        rendered_to_string(~H"""
        <Patterns.timeline_inspector aria_label="Timeline">
          <:heading>Snapshot</:heading>
          <:status>Pass</:status>
          <:timeline>12:00</:timeline>
          <:detail>Checks</:detail>
        </Patterns.timeline_inspector>
        """)

      assert timeline_html =~ "Snapshot"
      assert timeline_html =~ "Checks"
    end
  end
end
