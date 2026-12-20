defmodule Tau.Entrypoints.DashboardWeb.UI.Primitives do
  @moduledoc """
  Closed layout primitives for `Tau.Entrypoints.DashboardWeb.UI` (#638).

  Matches `design_tokens.layout_primitives.allowed` in `schemas/design_tokens.cue`
  (`stack`, `cluster`, `sidebar`, `split`, `grid`, `panel`, `inset`).
  Every spacing, alignment, surface, radius, and border attribute is a closed enum
  backed by semantic tokens. `:global` attributes are intentionally forbidden so
  app views cannot inject ad-hoc classes or inline styles.
  """

  use Phoenix.Component

  attr(:gap, :string, default: "default", values: ~w(inline tight default loose section))
  attr(:align, :string, default: "stretch", values: ~w(stretch start center end))
  attr(:aria_label, :string, default: nil)
  attr(:role, :string, default: nil)
  slot(:inner_block, required: true)

  def stack(assigns) do
    ~H"""
    <div
      class={"tau-stack tau-stack--#{@gap} tau-align--#{@align}"}
      role={@role}
      aria-label={@aria_label}
    >
      {render_slot(@inner_block)}
    </div>
    """
  end

  attr(:gap, :string, default: "tight", values: ~w(inline tight default loose))
  attr(:justify, :string, default: "start", values: ~w(start between end))
  attr(:align, :string, default: "center", values: ~w(start center end stretch))
  attr(:aria_label, :string, default: nil)
  slot(:inner_block, required: true)

  def cluster(assigns) do
    ~H"""
    <div
      class={"tau-cluster tau-cluster--#{@gap} tau-justify--#{@justify} tau-align--#{@align}"}
      aria-label={@aria_label}
    >
      {render_slot(@inner_block)}
    </div>
    """
  end

  attr(:gap, :string, default: "default", values: ~w(tight default loose))
  attr(:side, :string, default: "left", values: ~w(left right))
  attr(:aria_label, :string, default: nil)
  slot(:aside, required: true)
  slot(:inner_block, required: true)

  def sidebar(assigns) do
    ~H"""
    <div
      class={"tau-sidebar tau-sidebar--#{@gap} tau-sidebar--#{@side}"}
      aria-label={@aria_label}
    >
      <aside class="tau-sidebar__aside">{render_slot(@aside)}</aside>
      <div class="tau-sidebar__main">{render_slot(@inner_block)}</div>
    </div>
    """
  end

  attr(:gap, :string, default: "default", values: ~w(tight default loose))
  attr(:columns, :string, default: "auto", values: ~w(auto two three))
  attr(:aria_label, :string, default: nil)
  slot(:inner_block, required: true)

  def split(assigns) do
    ~H"""
    <div
      class={"tau-split tau-split--#{@gap} tau-split--#{@columns}"}
      aria-label={@aria_label}
    >
      {render_slot(@inner_block)}
    </div>
    """
  end

  attr(:gap, :string, default: "default", values: ~w(tight default loose))
  attr(:columns, :string, default: "auto", values: ~w(auto two three))
  attr(:aria_label, :string, default: nil)
  slot(:inner_block, required: true)

  def grid(assigns) do
    ~H"""
    <div
      class={"tau-grid tau-grid--#{@gap} tau-grid--#{@columns}"}
      aria-label={@aria_label}
    >
      {render_slot(@inner_block)}
    </div>
    """
  end

  attr(:level, :string, default: "elevated", values: ~w(canvas panel elevated inset))
  attr(:padding, :string, default: "card_pad", values: ~w(none tight default card_pad loose))
  attr(:radius, :string, default: "md", values: ~w(sm md lg))
  attr(:border, :string, default: "subtle", values: ~w(none subtle default strong))
  attr(:aria_label, :string, default: nil)
  attr(:role, :string, default: nil)
  slot(:inner_block, required: true)

  def panel(assigns) do
    ~H"""
    <div
      class={"tau-panel tau-surface--#{@level} tau-pad--#{@padding} tau-radius--#{@radius} tau-border--#{@border}"}
      role={@role}
      aria-label={@aria_label}
    >
      {render_slot(@inner_block)}
    </div>
    """
  end

  attr(:gutter, :string, default: "page", values: ~w(none tight default page))
  attr(:aria_label, :string, default: nil)
  attr(:phx_window_keydown, :string, default: nil)
  slot(:inner_block, required: true)

  def inset(assigns) do
    ~H"""
    <main
      class={"tau-inset tau-inset--#{@gutter}"}
      aria-label={@aria_label}
      phx-window-keydown={@phx_window_keydown}
    >
      {render_slot(@inner_block)}
    </main>
    """
  end
end
