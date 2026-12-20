defmodule Tau.Entrypoints.DashboardWeb.Layouts do
  @moduledoc """
  Root HTML layout for the Tau Live Dashboard (#543, #638).
  Embeds generated `tokens.css` (from `schemas/design_tokens.cue`) plus
  token-only semantic component CSS and connects Phoenix LiveView over WebSocket.
  """

  use Phoenix.Component

  @tokens_css_path Path.expand("../../../../priv/static/tokens.css", __DIR__)
  @external_resource @tokens_css_path
  @tokens_css File.read!(@tokens_css_path)

  def root(assigns) do
    assigns = assign(assigns, :tokens_css, @tokens_css)

    ~H"""
    <!DOCTYPE html>
    <html lang="en">
      <head>
        <meta charset="utf-8" />
        <meta name="viewport" content="width=device-width, initial-scale=1" />
        <meta name="csrf-token" content={Plug.CSRFProtection.get_csrf_token()} />
        <title>{assigns[:page_title] || "Tau Live Dashboard"}</title>
        <style>
          {Phoenix.HTML.raw(@tokens_css)}
          * { box-sizing: border-box; }
          body {
            margin: 0;
            font: var(--type-body);
            background: var(--surface-canvas);
            color: var(--ink-primary);
          }

          /* Layout Primitives */
          .tau-inset {
            max-width: 65rem;
            margin: 0 auto;
            display: flex;
            flex-direction: column;
            gap: var(--space-default);
          }
          .tau-inset--none { padding: 0; }
          .tau-inset--tight { padding: var(--space-tight); }
          .tau-inset--default { padding: var(--space-default); }
          .tau-inset--page { padding: var(--space-page-gutter); }

          .tau-stack { display: flex; flex-direction: column; }
          .tau-stack--inline { gap: var(--space-inline); }
          .tau-stack--tight { gap: var(--space-tight); }
          .tau-stack--default { gap: var(--space-default); }
          .tau-stack--loose { gap: var(--space-loose); }
          .tau-stack--section { gap: var(--space-section); }
          .tau-align--stretch { align-items: stretch; }
          .tau-align--start { align-items: flex-start; }
          .tau-align--center { align-items: center; }
          .tau-align--end { align-items: flex-end; }

          .tau-cluster { display: flex; flex-wrap: wrap; }
          .tau-cluster--inline { gap: var(--space-inline); }
          .tau-cluster--tight { gap: var(--space-tight); }
          .tau-cluster--default { gap: var(--space-default); }
          .tau-cluster--loose { gap: var(--space-loose); }
          .tau-justify--start { justify-content: flex-start; }
          .tau-justify--between { justify-content: space-between; }
          .tau-justify--end { justify-content: flex-end; }

          .tau-sidebar { display: grid; grid-template-columns: minmax(14rem, 18rem) minmax(0, 1fr); }
          .tau-sidebar--right { grid-template-columns: minmax(0, 1fr) minmax(14rem, 18rem); }
          .tau-sidebar--right .tau-sidebar__aside { order: 2; }
          .tau-sidebar--tight { gap: var(--space-tight); }
          .tau-sidebar--default { gap: var(--space-default); }
          .tau-sidebar--loose { gap: var(--space-loose); }

          .tau-split, .tau-grid { display: grid; }
          .tau-split--tight, .tau-grid--tight { gap: var(--space-tight); }
          .tau-split--default, .tau-grid--default { gap: var(--space-default); }
          .tau-split--loose, .tau-grid--loose { gap: var(--space-loose); }
          .tau-split--auto, .tau-grid--auto { grid-template-columns: repeat(auto-fit, minmax(16rem, 1fr)); }
          .tau-split--two, .tau-grid--two { grid-template-columns: repeat(2, minmax(0, 1fr)); }
          .tau-split--three, .tau-grid--three { grid-template-columns: repeat(3, minmax(0, 1fr)); }

          .tau-panel { color: var(--ink-primary); }
          .tau-surface--canvas { background: var(--surface-canvas); }
          .tau-surface--panel { background: var(--surface-panel); }
          .tau-surface--elevated { background: var(--surface-elevated); }
          .tau-surface--inset { background: var(--surface-inset); }
          .tau-pad--none { padding: 0; }
          .tau-pad--tight { padding: var(--space-tight); }
          .tau-pad--default { padding: var(--space-default); }
          .tau-pad--card_pad { padding: var(--space-card-pad); }
          .tau-pad--loose { padding: var(--space-loose); }
          .tau-radius--sm { border-radius: var(--radius-sm); }
          .tau-radius--md { border-radius: var(--radius-md); }
          .tau-radius--lg { border-radius: var(--radius-lg); }
          .tau-border--none { border: none; }
          .tau-border--subtle { border: 1px solid var(--border-subtle); }
          .tau-border--default { border: 1px solid var(--border-default); }
          .tau-border--strong { border: 1px solid var(--border-strong); }

          /* Semantic Components */
          .tau-banner {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: var(--space-default);
            padding: var(--space-card-pad) var(--space-loose);
            border-radius: var(--radius-md);
            background: var(--ink-primary);
            color: var(--ink-inverse);
          }
          .tau-banner.tau-tone--accent { background: var(--status-info); color: var(--ink-inverse); }
          .tau-banner.tau-tone--success { background: var(--status-pass); color: var(--ink-inverse); }
          .tau-banner.tau-tone--danger { background: var(--status-fail); color: var(--ink-inverse); }
          .tau-banner__title { font: var(--type-heading); }

          .tau-pill, .tau-badge {
            display: inline-flex;
            align-items: center;
            gap: var(--space-inline);
            padding: var(--space-inline) var(--space-tight);
            border-radius: var(--radius-lg);
            font: var(--type-label);
          }
          .tau-pill.tau-tone--neutral, .tau-badge.tau-tone--neutral {
            background: var(--surface-panel);
            color: var(--ink-primary);
            border: 1px solid var(--border-subtle);
          }
          .tau-pill.tau-tone--info, .tau-badge.tau-tone--info {
            background: var(--surface-panel);
            color: var(--status-info);
            border: 1px solid var(--status-info);
          }
          .tau-pill.tau-tone--accent, .tau-badge.tau-tone--accent {
            background: var(--status-info);
            color: var(--ink-inverse);
            border: 1px solid var(--status-info);
          }
          .tau-pill.tau-tone--success, .tau-badge.tau-tone--success {
            background: var(--status-pass);
            color: var(--ink-inverse);
            border: 1px solid var(--status-pass);
          }
          .tau-pill.tau-tone--warn, .tau-badge.tau-tone--warn {
            background: var(--surface-panel);
            color: var(--status-abstain);
            border: 1px solid var(--status-abstain);
          }
          .tau-pill.tau-tone--danger, .tau-badge.tau-tone--danger {
            background: var(--surface-panel);
            color: var(--status-fail);
            border: 1px solid var(--status-fail);
          }

          .tau-section {
            background: var(--surface-elevated);
            color: var(--ink-primary);
            border: 1px solid var(--border-subtle);
            border-radius: var(--radius-md);
            padding: var(--space-card-pad);
          }
          .tau-section.tau-tone--info, .tau-section.tau-tone--accent { border-color: var(--status-info); }
          .tau-section.tau-tone--success { border-color: var(--status-pass); }
          .tau-section.tau-tone--warn { border-color: var(--status-abstain); }
          .tau-section.tau-tone--danger { border-color: var(--status-fail); }
          .tau-section__title {
            margin: 0 0 var(--space-tight);
            font: var(--type-label);
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: var(--ink-muted);
          }

          .tau-toolbar {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: var(--space-default);
            margin-bottom: var(--space-default);
            padding-bottom: var(--space-tight);
            border-bottom: 1px solid var(--border-subtle);
          }
          .tau-status-line {
            font: var(--type-label);
            color: var(--ink-secondary);
          }
          .tau-action-bar {
            display: flex;
            flex-wrap: wrap;
            gap: var(--space-tight);
            align-items: center;
          }

          .tau-btn {
            font: var(--type-label);
            padding: var(--space-tight) var(--space-default);
            border-radius: var(--radius-sm);
            border: 1px solid var(--border-default);
            background: var(--surface-elevated);
            color: var(--ink-primary);
            cursor: pointer;
          }
          .tau-btn:focus-visible {
            outline: 2px solid var(--status-info);
            outline-offset: 2px;
          }
          .tau-btn.tau-tone--accent {
            background: var(--status-info);
            border-color: var(--status-info);
            color: var(--ink-inverse);
          }
          .tau-btn.tau-tone--success {
            background: var(--status-pass);
            border-color: var(--status-pass);
            color: var(--ink-inverse);
          }
          .tau-btn.tau-tone--warn {
            background: var(--surface-panel);
            border-color: var(--status-abstain);
            color: var(--ink-primary);
          }
          .tau-btn.tau-tone--danger {
            background: var(--status-fail);
            border-color: var(--status-fail);
            color: var(--ink-inverse);
          }

          .tau-card {
            background: var(--surface-canvas);
            color: var(--ink-primary);
            border: 2px solid var(--border-default);
            border-radius: var(--radius-md);
            padding: var(--space-card-pad);
            display: flex;
            flex-direction: column;
            gap: var(--space-tight);
          }
          .tau-card.tau-tone--info, .tau-card.tau-tone--accent { border-color: var(--status-info); }
          .tau-card.tau-tone--success { border-color: var(--status-pass); }
          .tau-card.tau-tone--warn { border-color: var(--status-abstain); }
          .tau-card.tau-tone--danger { border-color: var(--status-fail); }
          .tau-card__title { margin: 0; font: var(--type-heading); color: var(--ink-primary); }
          .tau-card__meta {
            display: flex;
            flex-wrap: wrap;
            gap: var(--space-tight);
            align-items: center;
            margin: 0;
          }
          .tau-card__details {
            padding: var(--space-tight) var(--space-default);
            background: var(--surface-elevated);
            color: var(--ink-primary);
            border: 1px solid var(--border-subtle);
            border-radius: var(--radius-sm);
            display: grid;
            gap: var(--space-inline);
          }

          .tau-kv-row { font: var(--type-body); color: var(--ink-primary); }
          .tau-kv-row__mono {
            font: var(--type-mono);
            background: var(--surface-panel);
            padding: 0 var(--space-inline);
            border-radius: var(--radius-sm);
          }

          .tau-alert {
            border-radius: var(--radius-md);
            padding: var(--space-card-pad);
            display: flex;
            flex-direction: column;
            gap: var(--space-tight);
            background: var(--surface-panel);
            color: var(--ink-primary);
            border: 1px solid var(--border-default);
          }
          .tau-alert.tau-tone--info, .tau-alert.tau-tone--accent {
            border-color: var(--status-info);
            border-left: 4px solid var(--status-info);
          }
          .tau-alert.tau-tone--success {
            border-color: var(--status-pass);
            border-left: 4px solid var(--status-pass);
          }
          .tau-alert.tau-tone--warn {
            border-color: var(--status-abstain);
            border-left: 4px solid var(--status-abstain);
          }
          .tau-alert.tau-tone--danger {
            border-color: var(--status-fail);
            border-left: 4px solid var(--status-fail);
          }
          .tau-alert__header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: var(--space-tight);
          }
          .tau-alert__title { margin: 0; font: var(--type-heading); color: var(--ink-primary); }

          .tau-list {
            list-style: none;
            padding: 0;
            margin: 0;
            display: flex;
            flex-direction: column;
            gap: var(--space-inline);
          }
          .tau-list--mono { font: var(--type-mono); }
          .tau-list__item {
            display: flex;
            justify-content: space-between;
            align-items: center;
            padding: var(--space-tight) var(--space-default);
            background: var(--surface-panel);
            color: var(--ink-primary);
            border-radius: var(--radius-sm);
          }
          .tau-list__item--accent {
            border-left: 4px solid var(--status-info);
            font-weight: 600;
          }
          .tau-list__item--success {
            border-left: 4px solid var(--status-pass);
            background: var(--surface-inset);
          }
          .tau-list__item--danger {
            border-left: 4px solid var(--status-fail);
            color: var(--ink-primary);
          }
          .tau-list__item--mono {
            background: var(--ink-primary);
            color: var(--ink-inverse);
            overflow-x: auto;
            white-space: nowrap;
          }

          .tau-table {
            width: 100%;
            border-collapse: collapse;
            font: var(--type-body);
          }
          .tau-table td {
            padding: var(--space-inline) var(--space-tight);
            border-top: 1px solid var(--border-subtle);
          }
          .tau-table tr:first-child td { border-top: none; }

          .tau-empty {
            color: var(--ink-muted);
            font: var(--type-body);
            padding: var(--space-default);
          }

          /* Navigation & Filter Form */
          .tau-nav {
            display: flex;
            flex-wrap: wrap;
            gap: var(--space-tight);
            align-items: center;
          }
          .tau-nav__link {
            font: var(--type-label);
            padding: var(--space-inline) var(--space-default);
            border-radius: var(--radius-sm);
            border: 1px solid var(--border-subtle);
            background: var(--surface-elevated);
            color: var(--ink-primary);
            text-decoration: none;
          }
          .tau-nav__link--active {
            background: var(--status-info);
            border-color: var(--status-info);
            color: var(--ink-inverse);
          }

          .tau-filter-form {
            display: flex;
            flex-wrap: wrap;
            gap: var(--space-tight);
            align-items: flex-end;
          }
          .tau-field {
            display: flex;
            flex-direction: column;
            gap: var(--space-inline);
          }
          .tau-field__label {
            font: var(--type-label);
            color: var(--ink-secondary);
          }
          .tau-field__input {
            font: var(--type-body);
            padding: var(--space-inline) var(--space-tight);
            border-radius: var(--radius-sm);
            border: 1px solid var(--border-default);
            background: var(--surface-canvas);
            color: var(--ink-primary);
          }

          /* Page Patterns */
          .tau-pattern {
            display: flex;
            flex-direction: column;
            gap: var(--space-default);
          }
        </style>
        <script src="/assets/phoenix.min.js"></script>
        <script src="/assets/phoenix_live_view.min.js"></script>
        <script>
          window.addEventListener("DOMContentLoaded", function() {
            var csrfToken = document.querySelector("meta[name='csrf-token']").getAttribute("content");
            var liveSocket = new window.LiveView.LiveSocket("/live", window.Phoenix.Socket, {
              params: { _csrf_token: csrfToken }
            });
            liveSocket.connect();
            window.liveSocket = liveSocket;
          });
        </script>
      </head>
      <body>
        {@inner_content}
      </body>
    </html>
    """
  end
end
