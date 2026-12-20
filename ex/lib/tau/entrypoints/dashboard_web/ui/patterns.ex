defmodule Tau.Entrypoints.DashboardWeb.UI.Patterns do
  @moduledoc """
  Page-pattern components matching `schemas/ui.cue` layout patterns (#638).

  Required slots mirror the `required: true` slot declarations in `schemas/ui.cue`:
  - `triage_queue`: `heading` (required), `priority` (required), `context`, `budget`
  - `index_detail`: `heading` (required), `summary` (required), `metadata`, `related`
  - `timeline_inspector`: `heading` (required), `status` (required), `timeline` (required), `detail`
  """

  use Phoenix.Component

  attr(:aria_label, :string, default: nil)
  slot(:heading, required: true)
  slot(:priority, required: true)
  slot(:context)
  slot(:budget)

  def triage_queue(assigns) do
    ~H"""
    <div class="tau-pattern" aria-label={@aria_label}>
      <div :if={@budget != []}>{render_slot(@budget)}</div>
      <div>{render_slot(@heading)}</div>
      <div>{render_slot(@priority)}</div>
      <div :if={@context != []}>{render_slot(@context)}</div>
    </div>
    """
  end

  attr(:aria_label, :string, default: nil)
  slot(:heading, required: true)
  slot(:summary, required: true)
  slot(:metadata)
  slot(:related)

  def index_detail(assigns) do
    ~H"""
    <div class="tau-pattern" aria-label={@aria_label}>
      <div>{render_slot(@heading)}</div>
      <div>{render_slot(@summary)}</div>
      <div :if={@metadata != []}>{render_slot(@metadata)}</div>
      <div :if={@related != []}>{render_slot(@related)}</div>
    </div>
    """
  end

  attr(:aria_label, :string, default: nil)
  slot(:heading, required: true)
  slot(:status, required: true)
  slot(:timeline, required: true)
  slot(:detail)

  def timeline_inspector(assigns) do
    ~H"""
    <div class="tau-pattern" aria-label={@aria_label}>
      <div>{render_slot(@heading)}</div>
      <div>{render_slot(@status)}</div>
      <div>{render_slot(@timeline)}</div>
      <div :if={@detail != []}>{render_slot(@detail)}</div>
    </div>
    """
  end
end
