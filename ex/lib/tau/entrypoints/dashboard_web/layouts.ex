defmodule Tau.Entrypoints.DashboardWeb.Layouts do
  @moduledoc """
  Root HTML layout for the Tau Live Dashboard (#543).
  Embeds crisp, self-contained CSS and connects Phoenix LiveView over WebSocket.
  """

  use Phoenix.Component

  def root(assigns) do
    ~H"""
    <!DOCTYPE html>
    <html lang="en">
      <head>
        <meta charset="utf-8" />
        <meta name="viewport" content="width=device-width, initial-scale=1" />
        <meta name="csrf-token" content={Plug.CSRFProtection.get_csrf_token()} />
        <title>Tau Live Dashboard — Attention Deck</title>
        <style>
          :root {
            --bg: #f8fafc;
            --surface: #ffffff;
            --surface-muted: #f1f5f9;
            --border: #e2e8f0;
            --text: #0f172a;
            --text-muted: #475569;
            --accent: #2563eb;
            --accent-hover: #1d4ed8;
            --success: #15803d;
            --success-bg: #dcfce7;
            --warn: #b45309;
            --warn-bg: #fef3c7;
            --danger: #b91c1c;
            --danger-bg: #fee2e2;
            --radius: 10px;
          }
          * { box-sizing: border-box; }
          body {
            margin: 0;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
            background: var(--bg);
            color: var(--text);
            line-height: 1.5;
          }
          main {
            max-width: 1040px;
            margin: 0 auto;
            padding: 20px 24px 40px;
            display: flex;
            flex-direction: column;
            gap: 18px;
          }
          .budget-banner {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 12px;
            background: #0f172a;
            color: #f8fafc;
            padding: 14px 20px;
            border-radius: var(--radius);
            box-shadow: 0 2px 8px rgba(15, 23, 42, 0.12);
          }
          .budget-title {
            font-weight: 700;
            font-size: 1.05rem;
            letter-spacing: -0.01em;
          }
          .budget-pills {
            display: flex;
            flex-wrap: wrap;
            gap: 10px;
            align-items: center;
          }
          .pill {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            padding: 4px 10px;
            border-radius: 999px;
            font-size: 0.85rem;
            font-weight: 600;
            background: rgba(255, 255, 255, 0.14);
            color: #f8fafc;
          }
          .pill-accent { background: var(--accent); color: #fff; }
          .pill-light {
            background: var(--surface-muted);
            color: var(--text);
            border: 1px solid var(--border);
          }
          .pill-reason {
            background: #eff6ff;
            color: #1e40af;
            border: 1px solid #bfdbfe;
          }
          .deck-section {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: var(--radius);
            padding: 18px 20px;
            box-shadow: 0 1px 3px rgba(15, 23, 42, 0.05);
          }
          .deck-toolbar {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 12px;
            margin-bottom: 14px;
            padding-bottom: 12px;
            border-bottom: 1px solid var(--border);
          }
          .status-line {
            font-weight: 600;
            font-size: 0.95rem;
            color: var(--text-muted);
          }
          .toolbar-actions {
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
          }
          button {
            font: inherit;
            font-size: 0.875rem;
            font-weight: 600;
            padding: 7px 14px;
            border-radius: 7px;
            border: 1px solid var(--border);
            background: var(--surface);
            color: var(--text);
            cursor: pointer;
            transition: background 0.12s ease, border-color 0.12s ease;
          }
          button:hover { background: var(--surface-muted); border-color: #cbd5e1; }
          button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
          button.btn-primary {
            background: var(--accent);
            border-color: var(--accent);
            color: #ffffff;
          }
          button.btn-primary:hover { background: var(--accent-hover); }
          button.btn-success {
            background: var(--success);
            border-color: var(--success);
            color: #ffffff;
          }
          button.btn-success:hover { background: #166534; }
          button.btn-warn {
            background: var(--warn-bg);
            border-color: #fcd34d;
            color: var(--warn);
          }
          .focus-card {
            background: #f8fafc;
            border: 2px solid var(--accent);
            border-radius: var(--radius);
            padding: 18px 20px;
            margin-bottom: 16px;
          }
          .focus-card h2 {
            margin: 0 0 8px;
            font-size: 1.2rem;
            line-height: 1.35;
          }
          .card-meta {
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
            align-items: center;
            margin: 0 0 14px;
            font-size: 0.88rem;
            color: var(--text-muted);
          }
          .card-actions {
            display: flex;
            flex-wrap: wrap;
            gap: 10px;
            align-items: center;
          }
          .expanded-panel {
            margin-top: 14px;
            padding: 12px 14px;
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 8px;
            font-size: 0.88rem;
            display: grid;
            gap: 6px;
          }
          .expanded-panel code {
            font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
            font-size: 0.82rem;
            background: var(--surface-muted);
            padding: 2px 6px;
            border-radius: 4px;
          }
          .queue-list {
            list-style: none;
            padding: 0;
            margin: 0;
            display: grid;
            gap: 6px;
          }
          .queue-list li {
            display: flex;
            justify-content: space-between;
            align-items: center;
            padding: 8px 12px;
            background: var(--surface-muted);
            border-radius: 6px;
            font-size: 0.9rem;
          }
          .queue-list li.is-top {
            border-left: 4px solid var(--accent);
            font-weight: 600;
            background: #eff6ff;
          }
          .validation-box {
            background: var(--danger-bg);
            border: 1px solid #fca5a5;
            color: var(--danger);
            border-radius: var(--radius);
            padding: 14px 18px;
          }
          .validation-box h3 { margin: 0 0 8px; font-size: 1rem; }
          .validation-box ul { margin: 0; padding-left: 20px; }
          .validation-box li { margin-bottom: 4px; font-size: 0.9rem; }
          .ledger-section {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: var(--radius);
            padding: 16px 20px;
          }
          .ledger-section h3, .summary-section h3 {
            margin: 0 0 10px;
            font-size: 0.95rem;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: var(--text-muted);
          }
          .ledger-list {
            list-style: none;
            padding: 0;
            margin: 0;
            display: flex;
            flex-direction: column;
            gap: 6px;
            font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
            font-size: 0.8rem;
          }
          .ledger-list li {
            padding: 7px 10px;
            background: #0f172a;
            color: #e2e8f0;
            border-radius: 6px;
            overflow-x: auto;
            white-space: nowrap;
          }
          .ledger-list li.is-answered {
            background: #052e16;
            color: #bbf7d0;
            border-left: 4px solid #22c55e;
          }
          .summary-grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
            gap: 14px;
          }
          .summary-card {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: var(--radius);
            padding: 14px 16px;
          }
          table {
            width: 100%;
            border-collapse: collapse;
            font-size: 0.85rem;
          }
          td {
            padding: 6px 4px;
            border-top: 1px solid var(--border);
          }
          tr:first-child td { border-top: none; }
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
