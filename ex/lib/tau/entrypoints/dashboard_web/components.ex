defmodule Tau.Entrypoints.DashboardWeb.Components do
  @moduledoc """
  Shared accessible ARIA components for the tau Live Dashboard (`e0da/tau#543`).

  Provides `catch_up_stack/1`, `decision_card_list/1`, `pr_stack_table/1`, `pr_table/1`,
  and `bug_table/1` with explicit ARIA landmarks, roles, and keyboard/button equivalents
  so both humans and browser automation can drive every interaction.
  """

  use Phoenix.Component

  alias Tau.Domain.DashboardView

  attr(:id, :string, required: true)
  attr(:title, :string, required: true)
  attr(:cards, :list, required: true)
  attr(:channel, :atom, required: true)
  attr(:expanded_more, :boolean, default: false)

  def catch_up_stack(assigns) do
    assigns =
      assigns
      |> assign(:total, length(assigns.cards))
      |> assign(:current, List.first(assigns.cards))

    ~H"""
    <section id={@id} role="region" aria-label={@title} class="tau-section tau-catch-up-stack">
      <div class="tau-section-header">
        <h2>{@title}</h2>
        <div role="group" aria-label="Sort channel" class="tau-channel-toggle">
          <button
            type="button"
            phx-click="toggle_channel"
            phx-value-channel="recommended"
            aria-pressed={to_string(@channel == :recommended)}
          >
            Recommended
          </button>
          <button
            type="button"
            phx-click="toggle_channel"
            phx-value-channel="my_order"
            aria-pressed={to_string(@channel == :my_order)}
          >
            My order
          </button>
        </div>
        <p aria-live="polite" class="tau-stack-position">
          <%= if @total == 0 do %>
            0 of 0 — all caught up
          <% else %>
            1 of {@total}
          <% end %>
        </p>
      </div>

      <%= if @current do %>
        <article
          id={"card-#{@current.id}"}
          role="region"
          aria-label={@current.headline}
          class="tau-card"
        >
          <header class="tau-card-header">
            <span class="tau-tier-badge" data-tier={@current.tier}>{@current.tier}</span>
            <span class="tau-band-label">{@current.band_title}</span>
            <h3>{@current.headline}</h3>
          </header>
          <p class="tau-card-why">{@current.why}</p>
          <p class="tau-card-cost">Cost: {@current.cost}</p>
          <%= if @channel == :recommended and @current.weight_reason do %>
            <p class="tau-weight-reason">
              Weight {@current.weight}: {@current.weight_reason}
            </p>
          <% end %>

          <%= if @current.rows != [] do %>
            <dl class="tau-card-rows">
              <%= for row <- Enum.take(@current.rows, 3) do %>
                <dt>{row["label"]}</dt>
                <dd>
                  <%= if row["url"] do %>
                    <a href={row["url"]} target="_blank" rel="noopener noreferrer">{row["value"]}</a>
                  <% else %>
                    {row["value"]}
                  <% end %>
                </dd>
              <% end %>
            </dl>
          <% end %>

          <%= if @current.more != [] do %>
            <button type="button" phx-click="toggle_more" aria-expanded={to_string(@expanded_more)}>
              <%= if @expanded_more, do: "Less", else: "More" %>
            </button>
            <%= if @expanded_more do %>
              <dl class="tau-card-more">
                <%= for row <- @current.more do %>
                  <dt>{row["label"]}</dt>
                  <dd>{row["value"]}</dd>
                <% end %>
              </dl>
            <% end %>
          <% end %>

          <div role="group" aria-label="Card actions" class="tau-card-actions">
            <button type="button" phx-click="skip_card" phx-value-id={@current.id}>
              Skip / Later
            </button>
            <button type="button" phx-click="act_card" phx-value-id={@current.id}>
              Act / Done
            </button>
            <%= for ak <- @current.answer_keys do %>
              <button
                type="button"
                phx-click="act_card"
                phx-value-id={@current.id}
                phx-value-key={ak["key"]}
              >
                [{ak["key"]}] {ak["label"]}
              </button>
            <% end %>
          </div>
        </article>
      <% end %>
    </section>
    """
  end

  attr(:id, :string, required: true)
  attr(:title, :string, required: true)
  attr(:records, :list, required: true)

  def decision_card_list(assigns) do
    ~H"""
    <section id={@id} role="region" aria-label={@title} class="tau-section">
      <h2>{@title}</h2>
      <%= if @records == [] do %>
        <p>No open decisions.</p>
      <% else %>
        <div class="tau-decision-list">
          <%= for rec <- @records do %>
            <article role="region" aria-label={rec["data"]["headline"]} class="tau-card">
              <span class="tau-tier-badge">{rec["data"]["tier"]}</span>
              <h3>{rec["data"]["headline"]}</h3>
              <p>{rec["data"]["why"]}</p>
              <p>Cost: {rec["data"]["cost"]}</p>
            </article>
          <% end %>
        </div>
      <% end %>
    </section>
    """
  end

  attr(:id, :string, required: true)
  attr(:title, :string, required: true)
  attr(:records, :list, required: true)

  def pr_stack_table(assigns) do
    assigns = assign(assigns, :stacks, DashboardView.group_pr_stacks(assigns.records))

    ~H"""
    <section id={@id} role="region" aria-label={@title} class="tau-section">
      <h2>{@title}</h2>
      <%= if @stacks == [] do %>
        <p>No PR stacks.</p>
      <% else %>
        <table aria-label={@title}>
          <thead>
            <tr>
              <th scope="col">Stack</th>
              <th scope="col">PR</th>
              <th scope="col">Owner</th>
              <th scope="col">Checks</th>
              <th scope="col">Status</th>
            </tr>
          </thead>
          <tbody>
            <%= for stack <- @stacks, pr <- stack.prs do %>
              <tr>
                <td>{stack.stack_id}</td>
                <td>
                  <a href={pr["data"]["url"]} target="_blank" rel="noopener noreferrer">
                    {pr["data"]["repo"]}#{pr["data"]["number"]} — {pr["data"]["title"]}
                  </a>
                  <%= if pr["data"]["is_merge_point"] do %>
                    <span class="tau-badge">merge point</span>
                  <% end %>
                </td>
                <td>{pr["data"]["owner"] || pr["data"]["author"]}</td>
                <td>
                  {pr["data"]["ci"]}
                  <%= if is_list(pr["data"]["checks"]) and pr["data"]["checks"] != [] do %>
                    ({Enum.join(pr["data"]["checks"], ", ")})
                  <% end %>
                </td>
                <td>
                  <%= if pr["data"]["draft"], do: "draft", else: "ready" %> · {pr["data"]["review_decision"]}
                </td>
              </tr>
            <% end %>
          </tbody>
        </table>
      <% end %>
    </section>
    """
  end

  attr(:id, :string, required: true)
  attr(:title, :string, required: true)
  attr(:records, :list, required: true)

  def pr_table(assigns) do
    ~H"""
    <section id={@id} role="region" aria-label={@title} class="tau-section">
      <h2>{@title}</h2>
      <%= if @records == [] do %>
        <p>No pull requests.</p>
      <% else %>
        <table aria-label={@title}>
          <thead>
            <tr>
              <th scope="col">PR</th>
              <th scope="col">Author</th>
              <th scope="col">CI</th>
              <th scope="col">Review</th>
            </tr>
          </thead>
          <tbody>
            <%= for pr <- @records do %>
              <tr>
                <td>
                  <a href={pr["data"]["url"]} target="_blank" rel="noopener noreferrer">
                    {pr["data"]["repo"]}#{pr["data"]["number"]} — {pr["data"]["title"]}
                  </a>
                </td>
                <td>{pr["data"]["author"]}</td>
                <td>{pr["data"]["ci"]}</td>
                <td>{pr["data"]["review_decision"]}</td>
              </tr>
            <% end %>
          </tbody>
        </table>
      <% end %>
    </section>
    """
  end

  attr(:id, :string, required: true)
  attr(:title, :string, required: true)
  attr(:records, :list, required: true)

  def bug_table(assigns) do
    ~H"""
    <section id={@id} role="region" aria-label={@title} class="tau-section">
      <h2>{@title}</h2>
      <%= if @records == [] do %>
        <p>No open bugs.</p>
      <% else %>
        <table aria-label={@title}>
          <thead>
            <tr>
              <th scope="col">ID</th>
              <th scope="col">Title</th>
              <th scope="col">Tracker</th>
              <th scope="col">Priority</th>
              <th scope="col">Owner</th>
            </tr>
          </thead>
          <tbody>
            <%= for bug <- @records do %>
              <tr>
                <td>
                  <a href={bug["data"]["url"]} target="_blank" rel="noopener noreferrer">
                    {bug["data"]["id"]}
                  </a>
                </td>
                <td>{bug["data"]["title"]}</td>
                <td>{bug["data"]["tracker"] || "issue"}</td>
                <td>{bug["data"]["priority"] || bug["data"]["severity"] || "—"}</td>
                <td>{bug["data"]["owner"] || "unassigned"}</td>
              </tr>
            <% end %>
          </tbody>
        </table>
      <% end %>
    </section>
    """
  end
end
