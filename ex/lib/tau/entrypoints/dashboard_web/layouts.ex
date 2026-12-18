defmodule Tau.Entrypoints.DashboardWeb.Layouts do
  @moduledoc """
  Minimal accessible HTML root layout for `Tau.Entrypoints.DashboardWeb`.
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
        <title>{assigns[:page_title] || "Tau Live Dashboard"}</title>
      </head>
      <body>
        {@inner_content}
      </body>
    </html>
    """
  end
end
