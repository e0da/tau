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
    <section
      role={if @aria_label, do: @role, else: nil}
      aria-label={@aria_label}
      class={"tau-section tau-tone--#{@tone}"}
    >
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
    tone_class =
      case assigns.tone do
        "accent" -> "tau-list__item--accent"
        "success" -> "tau-list__item--success"
        "danger" -> "tau-list__item--danger"
        _ -> nil
      end

    item_class =
      ["tau-list__item", if(assigns.mono, do: "tau-list__item--mono"), tone_class]
      |> Enum.reject(&is_nil/1)
      |> Enum.join(" ")

    assigns = assign(assigns, :item_class, item_class)

    ~H"""
    <li class={@item_class} data-card-id={@data_card_id}>
      {render_slot(@inner_block)}
    </li>
    """
  end

  attr(:active, :string, default: "dashboard", values: ~w(dashboard journal model))
  attr(:aria_label, :string, default: "Primary Navigation")

  def nav_bar(assigns) do
    ~H"""
    <nav class="tau-nav" aria-label={@aria_label}>
      <a
        href="/"
        class={if @active == "dashboard", do: "tau-nav__link tau-nav__link--active", else: "tau-nav__link"}
        aria-current={if @active == "dashboard", do: "page", else: nil}
      >
        Attention Deck
      </a>
      <a
        href="/journal"
        class={if @active == "journal", do: "tau-nav__link tau-nav__link--active", else: "tau-nav__link"}
        aria-current={if @active == "journal", do: "page", else: nil}
      >
        Durable Journal
      </a>
      <a
        href="/model"
        class={if @active == "model", do: "tau-nav__link tau-nav__link--active", else: "tau-nav__link"}
        aria-current={if @active == "model", do: "page", else: nil}
      >
        Model Room
      </a>
    </nav>
    """
  end

  attr(:id, :string, required: true)
  attr(:phx_change, :string, default: nil)
  attr(:phx_submit, :string, default: nil)
  attr(:aria_label, :string, default: nil)
  slot(:inner_block, required: true)

  def filter_form(assigns) do
    ~H"""
    <form
      id={@id}
      class="tau-filter-form"
      phx-change={@phx_change}
      phx-submit={@phx_submit}
      aria-label={@aria_label}
    >
      {render_slot(@inner_block)}
    </form>
    """
  end

  attr(:name, :string, required: true)
  attr(:label, :string, required: true)
  attr(:value, :string, default: "")
  attr(:placeholder, :string, default: nil)
  attr(:type, :string, default: "text", values: ~w(text number search))

  def text_input(assigns) do
    ~H"""
    <label class="tau-field">
      <span class="tau-field__label">{@label}</span>
      <input
        type={@type}
        name={@name}
        value={@value}
        placeholder={@placeholder}
        class="tau-field__input"
      />
    </label>
    """
  end
end
