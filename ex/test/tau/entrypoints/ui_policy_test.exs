defmodule Tau.Entrypoints.UIPolicyTest do
  use ExUnit.Case, async: true

  import Phoenix.Component, only: [sigil_H: 2]
  import Phoenix.LiveViewTest, only: [rendered_to_string: 1]

  alias Tau.Entrypoints.DashboardWeb.UI.{Components, Patterns, Primitives}

  @repo_root Path.expand("../../../..", __DIR__)
  @dashboard_web_dir Path.expand("../../../lib/tau/entrypoints/dashboard_web", __DIR__)
  @static_dir Path.expand("../../../priv/static", __DIR__)
  @tokens_css_path Path.join(@static_dir, "tokens.css")
  @infra_files MapSet.new(~w(endpoint.ex router.ex api_controller.ex layouts.ex))
  @ui_modules [Primitives, Components, Patterns]

  defp load_layout_primitives_policy do
    {json, 0} =
      System.cmd(
        "cue",
        ["export", "./schemas", "-e", "design_tokens.layout_primitives", "--out", "json"],
        cd: @repo_root
      )

    Jason.decode!(json)
  end

  defp app_view_files do
    @dashboard_web_dir
    |> Path.join("**/*.ex")
    |> Path.wildcard()
    |> Enum.reject(fn path ->
      rel = Path.relative_to(path, @dashboard_web_dir)
      parts = Path.split(rel)
      "ui" in parts or MapSet.member?(@infra_files, Path.basename(path))
    end)
  end

  defp extract_heex_blocks(source) do
    ast = Code.string_to_quoted!(source)

    {_, blocks} =
      Macro.prewalk(ast, [], fn
        {:sigil_H, _, [{:<<>>, _, parts}, _]} = node, acc ->
          text =
            parts
            |> Enum.filter(&is_binary/1)
            |> Enum.join()

          {node, [text | acc]}

        node, acc ->
          {node, acc}
      end)

    Enum.reverse(blocks)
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
    ast = Code.string_to_quoted!(source)

    {_, violations} =
      Macro.prewalk(ast, [], fn
        {:attr, _, args} = node, acc when is_list(args) ->
          if :global in args do
            {node, [Macro.to_string(node) | acc]}
          else
            {node, acc}
          end

        node, acc ->
          {node, acc}
      end)

    Enum.reverse(violations)
  end

  # Balanced-brace HEEx tag scanner that skips quoted strings and `{...}` expressions
  # so `>` inside `{a > b}` never prematurely terminates a tag.
  defp scan_heex_tags(template) when is_binary(template) do
    do_scan_tags(template, [])
    |> Enum.reverse()
  end

  defp do_scan_tags(<<>>, acc), do: acc

  defp do_scan_tags(<<"<!--", rest::binary>>, acc) do
    case :binary.split(rest, "-->") do
      [_, after_comment] -> do_scan_tags(after_comment, acc)
      [_] -> acc
    end
  end

  defp do_scan_tags(<<"<", rest::binary>>, acc) do
    case read_tag_body(rest, 0, nil, []) do
      {:ok, tag_body, remaining} -> do_scan_tags(remaining, [tag_body | acc])
      :eof -> acc
    end
  end

  defp do_scan_tags(<<_c::utf8, rest::binary>>, acc), do: do_scan_tags(rest, acc)

  defp read_tag_body(<<>>, _brace_depth, _quote, _buf), do: :eof

  defp read_tag_body(<<"\\", c::utf8, rest::binary>>, brace_depth, quote_char, buf)
       when not is_nil(quote_char) do
    read_tag_body(rest, brace_depth, quote_char, [<<c::utf8>>, "\\" | buf])
  end

  defp read_tag_body(<<q::utf8, rest::binary>>, brace_depth, q, buf) when q in [?", ?'] do
    read_tag_body(rest, brace_depth, nil, [<<q::utf8>> | buf])
  end

  defp read_tag_body(<<q::utf8, rest::binary>>, brace_depth, nil, buf) when q in [?", ?'] do
    read_tag_body(rest, brace_depth, q, [<<q::utf8>> | buf])
  end

  defp read_tag_body(<<"{", rest::binary>>, brace_depth, nil, buf) do
    read_tag_body(rest, brace_depth + 1, nil, ["{" | buf])
  end

  defp read_tag_body(<<"}", rest::binary>>, brace_depth, nil, buf) when brace_depth > 0 do
    read_tag_body(rest, brace_depth - 1, nil, ["}" | buf])
  end

  defp read_tag_body(<<">", rest::binary>>, 0, nil, buf) do
    {:ok, buf |> Enum.reverse() |> IO.iodata_to_binary(), rest}
  end

  defp read_tag_body(<<c::utf8, rest::binary>>, brace_depth, quote_char, buf) do
    read_tag_body(rest, brace_depth, quote_char, [<<c::utf8>> | buf])
  end

  defp parse_primitive_tag(tag_body, allowed_set) do
    trimmed = String.trim(tag_body)
    closing? = String.starts_with?(trimmed, "/")
    self_closing? = String.ends_with?(trimmed, "/")
    body = trimmed |> String.trim_leading("/") |> String.trim_trailing("/")

    case Regex.run(~r/^(?:[A-Z][A-Za-z0-9_.]*)?\.([a-z][a-z0-9_]*)\b/, body) do
      [_, name] -> classify_primitive_tag(name, allowed_set, closing?, self_closing?)
      _ -> :ignore
    end
  end

  defp classify_primitive_tag(name, allowed_set, closing?, self_closing?) do
    cond do
      not MapSet.member?(allowed_set, name) -> :ignore
      closing? -> {:close, name}
      self_closing? -> {:self_close, name}
      true -> {:open, name}
    end
  end

  defp max_layout_primitive_depth(source, allowed_primitives) do
    allowed_set = MapSet.new(allowed_primitives)

    source
    |> extract_heex_blocks()
    |> Enum.map(&block_max_primitive_depth(&1, allowed_set))
    |> Enum.max(fn -> 0 end)
  end

  defp block_max_primitive_depth(block, allowed_set) do
    {_, peak} =
      block
      |> scan_heex_tags()
      |> Enum.reduce({0, 0}, &step_primitive_depth(&1, &2, allowed_set))

    peak
  end

  defp step_primitive_depth(tag, {depth, peak}, allowed_set) do
    case parse_primitive_tag(tag, allowed_set) do
      {:close, _} -> {max(depth - 1, 0), peak}
      {:self_close, _} -> {depth, max(peak, depth + 1)}
      {:open, _} -> {depth + 1, max(peak, depth + 1)}
      :ignore -> {depth, peak}
    end
  end

  defp find_raw_color_violations(source) do
    stripped = Regex.replace(~r/@(?:module)?doc\s+""".*?"""/s, source, "")

    Regex.scan(
      ~r/(?:#[0-9a-fA-F]{3,8}\b|\b(?:rgb|rgba|hsl|hsla|oklch|oklab|lab|lch|hwb)\s*\()/i,
      stripped
    )
    |> Enum.map(&hd/1)
  end

  defp defined_css_vars(tokens_css) do
    Regex.scan(~r/(--[a-z0-9-]+)\s*:/, tokens_css)
    |> Enum.map(fn [_, var_name] -> var_name end)
    |> MapSet.new()
  end

  defp find_undefined_css_vars(css_source, defined_vars) do
    Regex.scan(~r/var\(\s*(--[a-z0-9-]+)\s*(?:,|\))/, css_source)
    |> Enum.map(fn [_, var_name] -> var_name end)
    |> Enum.uniq()
    |> Enum.reject(&MapSet.member?(defined_vars, &1))
  end

  describe "executable UI policy linter on dashboard_web" do
    test "Rule 0: UI.Primitives components match schemas/design_tokens.cue layout_primitives.allowed" do
      policy = load_layout_primitives_policy()
      allowed = Enum.sort(policy["allowed"])

      implemented =
        Primitives.__components__()
        |> Map.keys()
        |> Enum.map(&Atom.to_string/1)
        |> Enum.sort()

      assert implemented == allowed
    end

    test "Rule 1: every app view outside ui/ has zero class= and zero style= in any ~H sigil" do
      views = app_view_files()
      assert views != []

      for path <- views do
        violations = path |> File.read!() |> find_raw_styling_violations()
        assert violations == [], "Raw styling found in #{path}: #{inspect(violations)}"
      end
    end

    test "Rule 2: every module under ui/ has zero :global attr declarations (AST + metadata)" do
      ui_files = Path.wildcard(Path.join([@dashboard_web_dir, "ui", "**", "*.ex"]))
      assert ui_files != []

      for path <- ui_files do
        violations = path |> File.read!() |> find_global_attr_violations()
        assert violations == [], "Forbidden :global attr found in #{path}: #{inspect(violations)}"
      end

      for mod <- @ui_modules,
          {comp_name, %{attrs: attrs}} <- mod.__components__(),
          %{name: attr_name, type: type} <- attrs do
        refute type == :global,
               "Forbidden :global attr #{inspect(attr_name)} on #{inspect(mod)}.#{comp_name}/1"
      end
    end

    test "Rule 3: layout primitive nesting depth in every app view is <= max_nesting_depth" do
      policy = load_layout_primitives_policy()
      limit = policy["max_nesting_depth"]
      allowed = policy["allowed"]
      assert limit == 3

      for path <- app_view_files() do
        depth = path |> File.read!() |> max_layout_primitive_depth(allowed)

        assert depth <= limit,
               "Layout primitive nesting depth #{depth} exceeds policy limit #{limit} in #{path}"
      end
    end

    test "Rule 4: no raw color literals in dashboard_web Elixir files and all CSS var(--*) exist in tokens.css" do
      ex_files = Path.wildcard(Path.join([@dashboard_web_dir, "**", "*.ex"]))
      assert ex_files != []

      for path <- ex_files do
        violations = path |> File.read!() |> find_raw_color_violations()
        assert violations == [], "Raw color literals found in #{path}: #{inspect(violations)}"
      end

      defined_vars = @tokens_css_path |> File.read!() |> defined_css_vars()
      layouts_path = Path.join(@dashboard_web_dir, "layouts.ex")

      static_css_files =
        @static_dir
        |> Path.join("**/*.css")
        |> Path.wildcard()
        |> Enum.reject(&(&1 == @tokens_css_path))

      for path <- [layouts_path | static_css_files] do
        undefined = path |> File.read!() |> find_undefined_css_vars(defined_vars)

        assert undefined == [],
               "Undefined CSS custom properties in #{path}: #{inspect(undefined)}"
      end
    end
  end

  describe "policy linter negative checks (catches synthetic violations)" do
    test "catches single-line ~H class= and style= in app views" do
      bad_live = ~S'''
      def render(assigns) do
        ~H"<div class='x' style='color: red;'>oops</div>"
      end
      '''

      assert find_raw_styling_violations(bad_live) == ["class=", "style="]
    end

    test "catches multi-line formatted :global attr declarations in UI modules" do
      bad_ui = """
      defmodule FakeUI do
        attr(
          :rest,
          :global,
          include: ~w(class style)
        )
      end
      """

      assert length(find_global_attr_violations(bad_ui)) == 1
    end

    test "catches module-qualified layout primitives exceeding max_nesting_depth and handles > inside {...}" do
      policy = load_layout_primitives_policy()
      allowed = policy["allowed"]
      limit = policy["max_nesting_depth"]

      deep_live = ~S'''
      def render(assigns) do
        ~H"""
        <Primitives.inset>
          <UI.Primitives.stack>
            <Tau.Entrypoints.DashboardWeb.UI.Primitives.split>
              <Primitives.panel>
                too deep
              </Primitives.panel>
            </Tau.Entrypoints.DashboardWeb.UI.Primitives.split>
          </UI.Primitives.stack>
        </Primitives.inset>
        """
      end
      '''

      assert max_layout_primitive_depth(deep_live, allowed) == 4
      assert max_layout_primitive_depth(deep_live, allowed) > limit

      expr_gt_live = ~S'''
      def render(assigns) do
        ~H"""
        <.stack aria_label={if @a > @b, do: "high", else: "low"}>
          <.panel>ok</.panel>
        </.stack>
        """
      end
      '''

      assert max_layout_primitive_depth(expr_gt_live, allowed) == 2
    end

    test "catches hsla/oklab raw color literals and undefined var(--missing-token)" do
      bad_css = """
      .a { color: #ff00aa; background: hsla(120, 50%, 50%, 0.5); border-color: oklab(0.5 0.1 0.1); }
      .b { color: var(--missing-token); }
      """

      violations = find_raw_color_violations(bad_css)
      assert "#ff00aa" in violations
      assert Enum.any?(violations, &String.starts_with?(&1, "hsla("))
      assert Enum.any?(violations, &String.starts_with?(&1, "oklab("))

      defined_vars = @tokens_css_path |> File.read!() |> defined_css_vars()
      assert find_undefined_css_vars(bad_css, defined_vars) == ["--missing-token"]
    end
  end

  describe "UI boundary primitives, components, and patterns" do
    test "renders all layout primitives, semantic components, and page patterns" do
      assigns = %{}

      primitives_html =
        rendered_to_string(~H"""
        <Primitives.cluster gap="default" justify="between">
          <Primitives.panel level="panel" padding="tight" radius="sm" border="default">
            <Primitives.sidebar side="left" gap="tight">
              <:aside>Nav</:aside>
              <Primitives.grid columns="two" gap="tight">
                <Components.badge tone="info">Badge</Components.badge>
                <Components.action_bar aria_label="Bar">
                  <Components.empty_state message="Nothing here" />
                </Components.action_bar>
              </Primitives.grid>
            </Primitives.sidebar>
          </Primitives.panel>
        </Primitives.cluster>
        """)

      assert primitives_html =~ "tau-cluster--default"
      assert primitives_html =~ "tau-panel tau-surface--panel"
      assert primitives_html =~ "tau-sidebar--left"
      assert primitives_html =~ "tau-grid--two"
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
