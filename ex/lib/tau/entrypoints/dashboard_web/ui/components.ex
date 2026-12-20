defmodule Tau.Entrypoints.DashboardWeb.UI.Components do
  @moduledoc """
  Closed semantic UI components for `Tau.Entrypoints.DashboardWeb.UI` (#638).

  All components accept only closed typed attributes and explicit ARIA properties.
  `:global` attributes are forbidden by policy.
  """

  use Phoenix.Component

  @tones ~w(neutral info accent success warn danger)

  attr(:title, :string, required: true)
  attr(:tone, :string, default: "neutral", values: @tones)
  attr(:aria_label, :string, default: nil)
  slot(:inner_block)

  def banner(assigns) do
    ~H"""
    <section role="region" aria-label={@aria_label} class={"tau-banner tau-tone--#{@tone}"}>
      <div class="tau-banner__title">{@title}</div>
      <div :if={@inner_block != []} class="tau-cluster tau-cluster--tight tau-align--center">
        {render_slot(@inner_block)}
      </div>
    </section>
    """
  end

  attr(:tone, :string, default: "neutral", values: @tones)
  attr(:aria_label, :string, default: nil)
  slot(:inner_block, required: true)

  def pill(assigns) do
    ~H"""
    <span class={"tau-pill tau-tone--#{@tone}"} aria-label={@aria_label}>
      {render_slot(@inner_block)}
    </span>
    """
  end

  attr(:title, :string, default: nil)
  attr(:tone, :string, default: "neutral", values: @tones)
  attr(:aria_label, :string, default: nil)
  attr(:role, :string, default: "region")
  slot(:header)
  slot(:inner_block, required: true)

  def section(assigns) do
    ~H"""
    <section role={@role} aria-label={@aria_label} class={"tau-section tau-tone--#{@tone}"}>
      <h3 :if={@title} class="tau-section__title">{@title}</h3>
      <div :if={@header != []}>{render_slot(@header)}</div>
      {render_slot(@inner_block)}
    </section>
    """
  end

  attr(:tone, :string, default: "neutral", values: @tones)
  attr(:type, :string, default: "button", values: ~w(button submit reset))
  attr(:phx_click, :string, default: nil)
  attr(:phx_value_id, :string, default: nil)
  attr(:phx_value_answer, :string, default: nil)
  attr(:aria_label, :string, default: nil)
  attr(:aria_expanded, :boolean, default: nil)
  attr(:disabled, :boolean, default: false)
  slot(:inner_block, required: true)

  def button(assigns) do
    ~H"""
    <button
      type={@type}
      class={"tau-btn tau-tone--#{@tone}"}
      phx-click={@phx_click}
      phx-value-id={@phx_value_id}
      phx-value-answer={@phx_value_answer}
      aria-label={@aria_label}
      aria-expanded={@aria_expanded}
      disabled={@disabled}
    >
      {render_slot(@inner_block)}
    </button>
    """
  end

  attr(:title, :string, required: true)
  attr(:tone, :string, default: "neutral", values: @tones)
  attr(:aria_label, :string, default: nil)
  attr(:role, :string, default: "region")
  slot(:meta)
  slot(:actions)
  slot(:details)
  slot(:inner_block)

  def card(assigns) do
    ~H"""
    <article role={@role} aria-label={@aria_label} class={"tau-card tau-tone--#{@tone}"}>
      <h2 class="tau-card__title">{@title}</h2>
      <div :if={@meta != []} class="tau-card__meta">
        {render_slot(@meta)}
      </div>
      <div :if={@actions != []} class="tau-action-bar">
        {render_slot(@actions)}
      </div>
      <div :if={@details != []} class="tau-card__details">
        {render_slot(@details)}
      </div>
      <div :if={@inner_block != []}>
        {render_slot(@inner_block)}
      </div>
    </article>
    """
  end

  attr(:tone, :string, default: "neutral", values: @tones)
  slot(:inner_block, required: true)

  def badge(assigns) do
    ~H"""
    <span class={"tau-badge tau-tone--#{@tone}"}>
      {render_slot(@inner_block)}
    </span>
    """
  end

  attr(:rows, :list, required: true)
  attr(:aria_label, :string, required: true)
  slot(:col, required: true)

  def data_table(assigns) do
    ~H"""
    <table class="tau-table" aria-label={@aria_label}>
      <tbody>
        <tr :for={row <- @rows}>
          <td :for={col <- @col}>{render_slot(col, row)}</td>
        </tr>
      </tbody>
    </table>
    """
  end

  attr(:title, :string, required: true)
  attr(:tone, :string, default: "danger", values: @tones)
  attr(:aria_label, :string, default: nil)
  attr(:role, :string, default: "region")
  slot(:actions)
  slot(:inner_block, required: true)

  def alert(assigns) do
    ~H"""
    <section role={@role} aria-label={@aria_label} class={"tau-alert tau-tone--#{@tone}"}>
      <div class="tau-alert__header">
        <h3 class="tau-alert__title">{@title}</h3>
        <div :if={@actions != []} class="tau-action-bar">
          {render_slot(@actions)}
        </div>
      </div>
      {render_slot(@inner_block)}
    </section>
    """
  end

  attr(:message, :string, required: true)
  attr(:aria_label, :string, default: nil)

  def empty_state(assigns) do
    ~H"""
    <div class="tau-empty" aria-label={@aria_label}>
      {@message}
    </div>
    """
  end

  attr(:aria_label, :string, default: nil)
  slot(:status)
  slot(:actions)
  slot(:inner_block)

  def toolbar(assigns) do
    ~H"""
    <div class="tau-toolbar" aria-label={@aria_label}>
      <div :if={@status != []}>{render_slot(@status)}</div>
      <div :if={@actions != []} class="tau-action-bar">{render_slot(@actions)}</div>
      <div :if={@inner_block != []}>{render_slot(@inner_block)}</div>
    </div>
    """
  end

  attr(:aria_live, :string, default: "polite", values: ~w(polite assertive off))
  slot(:inner_block, required: true)

  def status_line(assigns) do
    ~H"""
    <div role="status" aria-live={@aria_live} class="tau-status-line">
      {render_slot(@inner_block)}
    </div>
    """
  end

  attr(:label, :string, required: true)
  attr(:value, :string, default: nil)
  attr(:mono, :boolean, default: false)
  slot(:inner_block)

  def kv_row(assigns) do
    ~H"""
    <div class="tau-kv-row">
      <strong>{@label}:</strong>
      <%= if @mono do %>
        <code class="tau-kv-row__mono">{@value || render_slot(@inner_block)}</code>
      <% else %>
        <span>{@value || render_slot(@inner_block)}</span>
      <% end %>
    </div>
    """
  end

  attr(:aria_label, :string, default: nil)
  slot(:inner_block, required: true)

  def action_bar(assigns) do
    ~H"""
    <div class="tau-action-bar" aria-label={@aria_label}>
      {render_slot(@inner_block)}
    </div>
    """
  end

  attr(:aria_label, :string, default: nil)
  attr(:mono, :boolean, default: false)
  slot(:inner_block, required: true)

  def list_group(assigns) do
    ~H"""
    <ul class={if @mono, do: "tau-list tau-list--mono", else: "tau-list"} aria-label={@aria_label}>
      {render_slot(@inner_block)}
    </ul>
    """
  end

  attr(:tone, :string, default: "neutral", values: @tones)
  attr(:mono, :boolean, default: false)
  attr(:data_card_id, :string, default: nil)
  slot(:inner_block, required: true)

  def list_item(assigns) do
    item_class =
      cond do
        assigns.mono and assigns.tone == "success" ->
          "tau-list__item tau-list__item--mono tau-list__item--success"

        assigns.mono ->
          "tau-list__item tau-list__item--mono"

        assigns.tone == "accent" ->
          "tau-list__item tau-list__item--accent"

        assigns.tone == "success" ->
          "tau-list__item tau-list__item--success"

        true ->
          "tau-list__item"
      end

    assigns = assign(assigns, :item_class, item_class)

    ~H"""
    <li class={@item_class} data-card-id={@data_card_id}>
      {render_slot(@inner_block)}
    </li>
    """
  end
end
